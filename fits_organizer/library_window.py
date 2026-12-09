"""
library_window.py
=================

**Pantalla principal**: la Biblioteca. Árbol de la librería (cámara / año / sesión / objeto) y su calibración.

* Aquí vive la **organización de archivos** de los objetos seleccionados (uno o varios): Importar, ORGANIZE FILES,
  PREPARE FOR APP / RESTORE FROM ALL, Rechazadas a la Papelera y Deimportar (modo pruebas). Siempre con resumen y
  confirmación antes de mover (``library_ops.py``, sin Qt); devolver de ``all/`` no la pide.
* **Revisar tomas** abre la ventana de revisión (``main.MainWindow``: visor Blink y análisis) con **un** objeto como
  Carpeta Raíz; al cerrarla se vuelve aquí y se actualizan las cifras de ese objeto.

La librería elegida se recuerda en ``fits_organizer_settings.json`` (``library_base``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QMainWindow, QMessageBox, QProgressBar, QProgressDialog, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import file_organizer as fo
from . import i18n
from . import import_log as il
from . import library as lib
from . import library_ops as ops
from . import main as M
from .i18n import plural, tr
from .import_dialog import ImportDialog
from .importer import human_size
from .workers import TaskWorker

PATH_ROLE = Qt.UserRole                  # carpeta del objeto (solo en filas de objeto y de filtro)
COL_NAME, COL_FRAMES, COL_TIME, COL_OK, COL_BAD, COL_NEW, COL_NIGHTS = range(7)
ORGANIZE, TOGGLE, TRASH = "organize", "toggle", "trash"
SUMMARY_MAX_OBJECTS = 8                  # más objetos: el detalle va en «Mostrar detalles»


def _nights_text(nights) -> str:
    ordered = sorted(nights)
    if len(ordered) <= 2:
        return ", ".join(ordered)
    return f"{len(ordered)}: {ordered[0]} … {ordered[-1]}"


def _scan_objects(paths: list, progress=None, cancelled=lambda: False) -> list:
    """``(carpeta, LibraryObject | None)`` de los objetos que hay que refrescar (None: ya no tiene tomas)."""
    out = []
    for n, path in enumerate(paths):
        if cancelled():
            break
        if progress:
            progress(n, len(paths), Path(path).name)
        try:
            obj = lib.scan_object(path, cancelled=cancelled)
        except Exception:  # noqa: BLE001 - se queda como estaba
            continue
        if not cancelled():
            out.append((Path(path), obj if obj.total.frames else None))
    return out


class LibraryWindow(QMainWindow):
    def __init__(self, base: Optional[str] = None):
        super().__init__()
        self.setWindowTitle(M.APP_NAME)
        self.resize(1200, 760)
        settings = M.load_settings()
        if base is None:
            base = settings.get("library_base") or settings.get("import_base") or ""
        self.base: Optional[Path] = Path(base) if base and Path(base).is_dir() else None
        self.scan: Optional[lib.LibraryScan] = None
        self.review: Optional["M.MainWindow"] = None     # ventana de revisión abierta
        self.offer_restore = True                        # preguntar una vez si hay tomas en all/
        self._worker: Optional[TaskWorker] = None        # escaneo (en la barra inferior)
        self._task: Optional[TaskWorker] = None          # mover / papelera / deimportar (diálogo modal)
        self._build_ui()
        self._build_menu()
        self._update_buttons()
        self.rescan()

    # ------------------------------------------------------------------ UI #
    def _build_ui(self) -> None:
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        self.btn_import = QPushButton("📥 " + tr("Importar", "Import"))
        self.btn_import.setObjectName("primary")
        self.btn_import.setToolTip(tr(
            "Trae las tomas nuevas (USB del ASIAIR / Stellavita, otro USB o una carpeta) a la librería",
            "Brings the new frames (ASIAIR / Stellavita USB, any other USB or a folder) into the library"))
        self.btn_choose = QPushButton("📂 " + tr("Seleccionar librería", "Select library"))
        self.btn_choose.setObjectName("primary")
        self.btn_choose.setToolTip(tr("Elige la carpeta raíz de tu librería (se recuerda)",
                                      "Choose the root folder of your library (it is remembered)"))
        self.btn_rescan = QPushButton("⟳ " + tr("Actualizar", "Refresh"))
        # Solo en modo pruebas: deshacer la última importación (import_log.py)
        self.btn_undo_import = QPushButton("↩ " + tr("Deimportar", "Undo import"))
        self.btn_undo_import.setToolTip(tr("Modo pruebas: deshace la última importación y deja las carpetas como antes",
                                           "Test mode: undoes the last import and leaves the folders as they were"))
        self.base_label = M.ElidedLabel("")
        self.base_label.setObjectName("muted")
        self.base_label.setMinimumWidth(120)
        self.lang_combo = QComboBox()
        self.lang_combo.setObjectName("language")
        for code, name in i18n.LANGUAGES.items():
            self.lang_combo.addItem(name, code)
        self.lang_combo.setCurrentIndex(max(self.lang_combo.findData(i18n.language()), 0))
        self.lang_combo.setToolTip(tr("Idioma de la interfaz", "Interface language"))
        self.lang_combo.activated.connect(self._on_language_chosen)
        for w in (self.btn_import, self.btn_choose, self.btn_rescan, self.btn_undo_import):
            head.addWidget(w)
        self.btn_undo_import.setVisible(M.test_mode())
        head.addWidget(self.base_label, 1)
        head.addWidget(self.lang_combo)
        lay.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels([tr("Objeto / filtro", "Object / filter"), tr("Tomas", "Frames"),
                                   tr("Integración", "Integration"), tr("Aceptadas", "Accepted"),
                                   tr("Rechazadas", "Rejected"), tr("Sin analizar", "Not analyzed"),
                                   tr("Noches", "Nights")])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setAlternatingRowColors(True)
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Interactive)
        self.tree.setColumnWidth(COL_NAME, 330)
        for col, width in ((COL_FRAMES, 80), (COL_TIME, 120), (COL_OK, 100), (COL_BAD, 100), (COL_NEW, 110)):
            self.tree.setColumnWidth(col, width)
        lay.addWidget(self.tree, 1)

        self.notes = QLabel()
        self.notes.setObjectName("muted")
        self.notes.setWordWrap(True)
        lay.addWidget(self.notes)

        scan_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress_label = M.ElidedLabel("")
        self.progress_label.setObjectName("muted")
        self.btn_cancel = QPushButton(tr("Cancelar", "Cancel"))
        scan_row.addWidget(self.progress, 1)
        scan_row.addWidget(self.progress_label, 1)
        scan_row.addWidget(self.btn_cancel)
        lay.addLayout(scan_row)

        foot = QHBoxLayout()
        self.btn_organize = QPushButton(M.ORGANIZE_TEXT)
        self.btn_organize.setObjectName("primary")
        self.btn_toggle = QPushButton("PREPARE FOR APP")
        self.btn_toggle.setObjectName("toggle")
        self.btn_trash = QPushButton()
        self.btn_trash.setObjectName("danger")
        self.selection_label = M.ElidedLabel("")
        self.selection_label.setObjectName("muted")
        self.selection_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.btn_review = QPushButton("🔍 " + tr("Revisar tomas", "Review frames"))
        self.btn_review.setObjectName("primary")
        self.btn_review.setToolTip(tr("Abre el visor Blink y el análisis del objeto seleccionado (uno solo)",
                                      "Opens the Blink viewer and the analysis of the selected object (only one)"))
        foot.addWidget(self.btn_organize)
        foot.addWidget(self.btn_toggle)
        foot.addWidget(self.btn_trash)
        foot.addWidget(self.selection_label, 1)
        foot.addWidget(self.btn_review)
        lay.addLayout(foot)
        self.setCentralWidget(central)
        self.statusBar().showMessage(tr("Listo", "Ready"))

        self.btn_import.clicked.connect(self.open_import)
        self.btn_choose.clicked.connect(self.choose_base)
        self.btn_rescan.clicked.connect(self.rescan)
        self.btn_undo_import.clicked.connect(self.undo_last_import)
        self.btn_cancel.clicked.connect(self._cancel_scan)
        self.btn_organize.clicked.connect(lambda: self.start_action(ORGANIZE))
        self.btn_toggle.clicked.connect(lambda: self.start_action(TOGGLE))
        self.btn_trash.clicked.connect(lambda: self.start_action(TRASH))
        self.btn_review.clicked.connect(self.review_selected)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.itemDoubleClicked.connect(lambda *_a: self.review_selected())
        for w in (self.progress, self.progress_label, self.btn_cancel):
            w.setVisible(False)

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu(tr("&Archivo", "&File"))
        for text, key, fn in ((tr("Seleccionar librería…", "Select library…"), QKeySequence.Open, self.choose_base),
                              (tr("Importar tomas…", "Import frames…"), QKeySequence("Ctrl+I"), self.open_import),
                              (tr("Actualizar", "Refresh"), QKeySequence(Qt.Key_F5), self.rescan)):
            act = QAction(text, self)
            act.setShortcut(key)
            act.triggered.connect(lambda _=False, f=fn: f())
            act.setMenuRole(QAction.NoRole)
            menu.addAction(act)
        menu.addSeparator()
        act_quit = QAction(tr("Salir", "Quit"), self)
        act_quit.setShortcut(QKeySequence.Quit)
        act_quit.setMenuRole(QAction.QuitRole)           # macOS: va al menú de la app (⌘Q)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_quit)

    # ------------------------------------------------------------- estado #
    def _busy(self) -> bool:
        return self._worker is not None or self._task is not None or self.review is not None

    def _objects(self) -> dict:
        return {str(o.path): o for o in (self.scan.objects if self.scan else [])}

    def selected_paths(self) -> list[str]:
        """Carpetas de los objetos seleccionados (una fila de filtro cuenta como su objeto), en orden del árbol."""
        chosen = {item.data(COL_NAME, PATH_ROLE) for item in self.tree.selectedItems()}
        return [path for path in self._objects() if path in chosen]

    def _update_buttons(self) -> None:
        idle = not self._busy()
        paths = self.selected_paths()
        objects = [self._objects()[p] for p in paths]
        self.btn_import.setEnabled(idle)
        self.btn_choose.setEnabled(idle)
        self.btn_rescan.setEnabled(idle and self.base is not None)
        self.btn_undo_import.setEnabled(idle)
        self.lang_combo.setEnabled(idle)
        self.btn_review.setEnabled(idle and len(paths) == 1)
        self.btn_organize.setEnabled(idle and bool(paths))
        prepared = {o.prepared for o in objects}
        self.btn_toggle.setText("RESTORE FROM ALL" if prepared == {True} else "PREPARE FOR APP")
        self.btn_toggle.setEnabled(idle and len(prepared) == 1)
        if prepared == {True}:
            tip = tr("Devuelve las tomas de all/ a light/<FILTRO>/", "Moves the frames in all/ back to light/<FILTER>/")
        elif len(prepared) == 2:
            tip = tr("Unos objetos están en all/ y otros no: selecciónalos por separado",
                     "Some objects are in all/ and others are not: select them separately")
        else:
            tip = tr("Para Astro Pixel Processor: mueve las aceptadas de light/<FILTRO>/ a all/, de forma temporal",
                     "For Astro Pixel Processor: temporarily moves the accepted frames from light/<FILTER>/ to all/")
        self.btn_toggle.setToolTip(tip)
        n_bad = sum(o.total.rejected for o in objects)
        self.btn_trash.setEnabled(idle and n_bad > 0)
        self.btn_trash.setText("🗑 " + tr("Enviar Rechazadas a la Papelera ({n})", "Send Rejected to Trash ({n})",
                                          n=n_bad))
        if len(paths) == 1:
            self.selection_label.setText(objects[0].name)
        elif paths:
            self.selection_label.setText(tr("{n} objetos seleccionados (revisar: solo uno)",
                                            "{n} objects selected (review: only one)", n=len(paths)))
        else:
            self.selection_label.setText(tr("Selecciona uno o varios objetos", "Select one or more objects"))

    # -------------------------------------------------------------- escaneo #
    def choose_base(self) -> None:
        if self._busy():
            return
        start = str(self.base) if self.base else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self, tr("Seleccionar librería (carpeta raíz)", "Select library (root folder)"), start)
        if folder:
            self.set_base(Path(folder))

    def set_base(self, base: Path) -> None:
        self.base = Path(base)
        M.save_settings(library_base=str(self.base))
        self.rescan()

    def rescan(self) -> None:
        if self._busy():
            return
        self.scan = None
        self.tree.clear()
        self.notes.setText("")
        if self.base is None:
            self.base_label.setText("")
            self.notes.setText(tr("Elige tu librería con «Seleccionar librería».",
                                  "Choose your library with “Select library”."))
            self._update_buttons()
            return
        self.base_label.setText(str(self.base))
        self._start_scan(TaskWorker(lib.scan_library, self.base, parent=self), self._on_scan)

    def refresh_objects(self, paths: list) -> None:
        """Vuelve a leer solo esos objetos (tras revisarlos o moverlos), conservando la selección."""
        if self._busy() or self.scan is None or not paths:
            self._update_buttons()
            return
        self._start_scan(TaskWorker(_scan_objects, [Path(p) for p in paths], parent=self), self._on_refreshed)

    def _start_scan(self, worker: TaskWorker, on_result: Callable) -> None:
        self._worker = worker
        worker.progress.connect(self._on_progress)
        worker.result.connect(on_result)
        worker.error.connect(self._on_scan_error)
        for w in (self.progress, self.progress_label, self.btn_cancel):
            w.setVisible(True)
        self._update_buttons()
        worker.start()

    def _finish_scan(self) -> None:
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
        for w in (self.progress, self.progress_label, self.btn_cancel):
            w.setVisible(False)
        self._update_buttons()

    def _cancel_scan(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress_label.setText(text)

    def _on_scan_error(self, text: str) -> None:
        self._finish_scan()
        self.notes.setText(tr("No se pudo escanear la carpeta: {e}", "Could not scan the folder: {e}",
                              e=text.strip().splitlines()[-1]))

    def _on_scan(self, scan: lib.LibraryScan) -> None:
        self.scan = scan
        self._finish_scan()
        self._fill(scan)
        if self.offer_restore and not scan.cancelled:
            self.offer_restore = False
            QTimer.singleShot(0, self._offer_restore)

    def _on_refreshed(self, results: list) -> None:
        self._finish_scan()
        if self.scan is None:
            return
        updated = dict(results)
        self.scan.objects = [obj for obj in (updated.get(o.path, o) for o in self.scan.objects) if obj is not None]
        self._fill(self.scan)

    # ----------------------------------------------------------------- árbol #
    def _row(self, parent, name: str, stats: lib.Stats, path: Path) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [
            name, str(stats.frames), lib.format_duration(stats.seconds), str(stats.accepted), str(stats.rejected),
            str(stats.unanalyzed), "   " + _nights_text(stats.nights)])
        item.setData(COL_NAME, PATH_ROLE, str(path))
        for col in (COL_FRAMES, COL_TIME, COL_OK, COL_BAD, COL_NEW):
            item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        item.setToolTip(COL_NIGHTS, "\n".join(sorted(stats.nights)))
        item.setToolTip(COL_OK, tr("Integración aceptada: {t}", "Accepted integration: {t}",
                                   t=lib.format_duration(stats.accepted_seconds)))
        return item

    def _section(self, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(self.tree, [text])
        item.setFirstColumnSpanned(True)
        font = item.font(COL_NAME)
        font.setBold(True)
        item.setFont(COL_NAME, font)
        item.setExpanded(True)
        item.setFlags(Qt.ItemIsEnabled)
        return item

    def _object_row(self, parent, obj: lib.LibraryObject, selected: set) -> None:
        name = obj.name + ("  ⚠ all/" if obj.prepared else "")
        row = self._row(parent, name, obj.total, obj.path)
        extra = []
        if obj.prepared:
            extra.append(tr("tomas en all/ (preparado para APP)", "frames in all/ (prepared for APP)"))
        if not obj.has_session:
            extra.append(tr("sin sesión de análisis", "no analysis session"))
        if obj.session_error:
            extra.append(tr("JSON de sesión ilegible", "unreadable session JSON"))
        if obj.calibration_inside:
            extra.append(plural(obj.calibration_inside, "{n} toma de calibración dentro (no cuenta)",
                                "{n} tomas de calibración dentro (no cuentan)",
                                "{n} calibration frame inside (not counted)",
                                "{n} calibration frames inside (not counted)"))
        if obj.ignored:
            extra.append(plural(obj.ignored, "{n} FITS ignorado", "{n} FITS ignorados",
                                "{n} FITS ignored", "{n} FITS ignored"))
        row.setToolTip(COL_NAME, "\n".join([str(obj.path)] + extra))
        for filt in sorted(obj.filters, key=str.lower):
            self._row(row, filt, obj.filters[filt], obj.path)
        row.setExpanded(True)
        row.setSelected(str(obj.path) in selected)

    def _group(self, parent, text: str, tip: str = "") -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [text])
        item.setFirstColumnSpanned(True)
        item.setFlags(Qt.ItemIsEnabled)
        item.setToolTip(COL_NAME, tip)
        item.setExpanded(True)
        return item

    def object_items(self) -> list:
        """Filas de objeto del árbol (las que cuelgan de una sesión y las de la disposición anterior)."""
        known = self._objects()
        out: list = []

        def walk(item) -> None:
            if item.data(COL_NAME, PATH_ROLE) in known:
                out.append(item)
                return
            for i in range(item.childCount()):
                walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        return out

    def _fill(self, scan: lib.LibraryScan) -> None:
        selected = {item.data(COL_NAME, PATH_ROLE) for item in self.tree.selectedItems()}
        self.tree.blockSignals(True)
        self.tree.clear()
        objects = self._section(tr("Objetos ({n})", "Objects ({n})", n=len(scan.objects)))
        in_session: dict = {}
        for obj in scan.objects:
            if obj.session:
                in_session.setdefault(obj.path.parent, []).append(obj)
        cameras: dict = {}
        years: dict = {}
        for session in scan.sessions:
            camera = cameras.get(session.camera)
            if camera is None:
                camera = cameras[session.camera] = self._group(objects, "📷 " + session.camera)
            year = years.get((session.camera, session.year))
            if year is None:
                year = years[(session.camera, session.year)] = self._group(camera, session.year)
            text = session.name + "  ·  Flats " + str(session.flats)
            if session.darkflats:
                text += "  ·  DarkFlats " + str(session.darkflats)
            node = self._group(year, text, str(session.path))
            for obj in in_session.get(session.path, []):
                self._object_row(node, obj, selected)
        for obj in scan.objects:
            if not obj.session:
                self._object_row(objects, obj, selected)

        total = sum(b.files for b in scan.calibration)
        calib = self._section(tr("Calibración ({n} archivos)", "Calibration ({n} files)", n=total))
        for kind in lib.CALIB_KINDS:
            batches = [b for b in scan.calibration if b.kind == kind]
            if not batches:
                continue
            group = QTreeWidgetItem(calib, [kind, str(sum(b.files for b in batches))])
            group.setTextAlignment(COL_FRAMES, Qt.AlignRight | Qt.AlignVCenter)
            group.setFlags(Qt.ItemIsEnabled)
            for batch in batches:
                row = QTreeWidgetItem(group, [batch.name, str(batch.files)])
                row.setTextAlignment(COL_FRAMES, Qt.AlignRight | Qt.AlignVCenter)
                row.setToolTip(COL_NAME, f"{batch.path}\n{human_size(batch.bytes)}")
                row.setFlags(Qt.ItemIsEnabled)
            group.setExpanded(True)
        # Con un solo objeto queda seleccionado
        if len(scan.objects) == 1:
            self.tree.blockSignals(False)
            rows = self.object_items()
            if rows:
                rows[0].setSelected(True)
        self.tree.blockSignals(False)

        notes = []
        if scan.cancelled:
            notes.append(tr("Escaneo cancelado: la lista está incompleta.", "Scan cancelled: the list is incomplete."))
        elif not scan.objects:
            notes.append(tr("La librería está vacía: usa «Importar».", "The library is empty: use “Import”.")
                         if not scan.other_folders else
                         tr("No hay objetos con tomas en esta carpeta.", "There are no objects with frames in this folder."))
        if scan.other_folders:
            notes.append(tr("Carpetas sin tomas: {names}", "Folders without frames: {names}",
                            names=", ".join(scan.other_folders)))
        if scan.loose_files:
            notes.append(plural(scan.loose_files, "{n} FITS suelto en la raíz (no se lista)",
                                "{n} FITS sueltos en la raíz (no se listan)",
                                "{n} loose FITS in the root (not listed)",
                                "{n} loose FITS in the root (not listed)"))
        for name, text in scan.errors:
            notes.append(tr("No se pudo leer {name}: {e}", "Could not read {name}: {e}", name=name, e=text))
        self.notes.setText("  ·  ".join(notes))
        self._update_buttons()

    # ------------------------------------------------------------- revisar #
    def review_selected(self) -> None:
        paths = self.selected_paths()
        if len(paths) == 1 and not self._busy():
            self.open_review(Path(paths[0]))

    def _new_review(self, on_closed: Callable) -> "M.MainWindow":
        win = M.MainWindow()
        win.setWindowModality(Qt.ApplicationModal)
        win.closed.connect(on_closed)
        self.review = win
        self._update_buttons()
        win.showMaximized()
        return win

    def _review_gone(self) -> None:
        win, self.review = self.review, None
        if win is not None:
            win.deleteLater()

    def open_review(self, path: Path) -> None:
        """Ventana de revisión (Blink y análisis) con ``path`` como Carpeta Raíz; al cerrarla se refresca el objeto.
        Si quedaron tomas en ``all/``, antes vuelven a su filtro."""
        path = Path(path)
        restored = None
        if fo.is_prepared(path):
            restored = ops.restore_objects([path])

        def closed() -> None:
            self._review_gone()
            self.activateWindow()
            QTimer.singleShot(0, lambda: self.refresh_objects([path]))

        win = self._new_review(closed)
        win._load_root(path)
        if restored is not None:
            self.statusBar().showMessage(tr("{n} tomas devueltas de all/ a light/", "{n} frames moved back from all/ to light/",
                                            n=restored.moved))
            if restored.errors:
                QMessageBox.warning(self, M.APP_NAME, "\n".join(restored.errors[:30]))

    # ------------------------------------------------------------ importar #
    def open_import(self) -> None:
        """Importar a la librería elegida (si no hay ninguna, primero se elige)."""
        if self._busy():
            return
        if self.base is None:
            self.choose_base()
            if self.base is None or self._busy():
                if self.base is None:
                    return
                self._cancel_scan()
                self._finish_scan()
        settings = dict(M.load_settings(), library_base=str(self.base))
        dlg = ImportDialog(self, settings, M.save_settings, str(self.base))
        dlg.exec()
        self.rescan()

    # ---------------------------------------------------------------- all/ #
    def _offer_restore(self) -> None:
        """Al abrir: si quedaron objetos en ``all/`` (preparados para APP o un cierre a medias) ofrece devolverlos."""
        prepared = [o for o in (self.scan.objects if self.scan else []) if o.prepared]
        if not prepared or self._busy():
            return
        box = QMessageBox(QMessageBox.Warning, M.APP_NAME,
                          tr("Hay tomas en all/", "There are frames in all/"), parent=self)
        box.setInformativeText(
            tr("Estos objetos están preparados para APP (sus tomas están en all/):\n{l}\n\n"
               "¿Devolverlas a light/<FILTRO>/? Si aún estás apilando en APP, déjalas.",
               "These objects are prepared for APP (their frames are in all/):\n{l}\n\n"
               "Move them back to light/<FILTER>/? If you are still stacking in APP, leave them.",
               l="\n".join(f"· {o.name}  ({o.session or o.path.name})" for o in prepared[:12])))
        restore = box.addButton(tr("Devolver a su filtro", "Move back to filters"), QMessageBox.AcceptRole)
        leave = box.addButton(tr("Dejar en all/", "Leave in all/"), QMessageBox.RejectRole)
        box.setDefaultButton(restore)
        box.setEscapeButton(leave)
        box.exec()
        if box.clickedButton() is restore:
            self._restore([str(o.path) for o in prepared])

    def _restore(self, paths: list) -> None:
        verb = tr("Moviendo", "Moving")
        self._run_task(TaskWorker(ops.restore_objects, paths, parent=self), f"{verb}…", verb,
                       lambda rep, _c: self._on_action_done(TOGGLE, rep, paths))

    # --------------------------------------------------- organizar archivos #
    def _run_task(self, worker: TaskWorker, title: str, verb: str, on_done: Callable) -> None:
        """Tarea con diálogo de progreso modal. ``on_done(resultado, cancelada)`` al terminar el hilo."""
        dlg = QProgressDialog(title, tr("Cancelar", "Cancel"), 0, 0, self)
        dlg.setWindowTitle(M.MainWindow._progress_title(verb, 0, 0))
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(460)
        result: list = []

        def on_progress(done: int, total: int, msg: str) -> None:
            dlg.setLabelText(msg)
            dlg.setWindowTitle(M.MainWindow._progress_title(verb, done, total))
            dlg.setMaximum(max(total, 1))
            dlg.setValue(min(done, max(total, 1)))

        def finished() -> None:
            cancelled = worker.cancelled()          # antes de cerrar el diálogo (cerrar emite «canceled»)
            dlg.close()
            worker.deleteLater()
            self._task = None
            self._update_buttons()
            if result:
                on_done(result[0], cancelled)

        def failed(text: str) -> None:
            QMessageBox.critical(self, M.APP_NAME,
                                 tr("Se produjo un error:", "An error occurred:") + f"\n\n{text[-2000:]}")

        worker.progress.connect(on_progress)
        worker.result.connect(result.append)
        worker.error.connect(failed)
        worker.finished.connect(finished)
        dlg.canceled.connect(worker.cancel)
        self._task = worker
        self._update_buttons()
        dlg.show()
        worker.start()

    def start_action(self, kind: str) -> None:
        """ORGANIZE FILES / SEND TO SINGLE FOLDER / REORGANIZE / Papelera sobre los objetos seleccionados: primero
        se leen (sin mover nada), se muestra el resumen y solo al confirmar se mueve."""
        paths = self.selected_paths()
        if self._busy() or not paths:
            return
        mode = fo.MODE_ORGANIZED
        if kind == TOGGLE:
            if self.btn_toggle.text() == "RESTORE FROM ALL":
                self._restore(paths)
                return
            mode = fo.MODE_ALL
        legacy = M.load_settings().get(M.LEGACY_SESSION)

        def loaded(states: list, cancelled: bool) -> None:
            if not cancelled:
                self._confirm(kind, mode, states)

        self._run_task(TaskWorker(ops.load_objects, paths, legacy, parent=self),
                       tr("Leyendo los objetos…", "Reading the objects…"), tr("Leyendo", "Reading"), loaded)

    def _plan_text(self, kind: str, mode: str, state: ops.ObjectState, plan: ops.ObjectPlan) -> str:
        """Resumen de un objeto para el diálogo de confirmación."""
        if state.error:
            return f"{state.name}: ⚠ {state.error}"
        parts = []
        if kind == TRASH:
            parts.append(plural(plan.rejected, "{n} rechazada a la Papelera", "{n} rechazadas a la Papelera",
                                "{n} rejected to the Trash", "{n} rejected to the Trash"))
        else:
            if mode == fo.MODE_ALL:
                parts.append(tr("{n} aceptadas → all/", "{n} accepted → all/", n=plan.accepted_moves))
            else:
                detail = ", ".join(f"{name} {n}" for name, n in plan.filters.items())
                parts.append(tr("{n} aceptadas → light/<FILTRO>/", "{n} accepted → light/<FILTER>/",
                                n=plan.accepted_moves) + (f" ({detail})" if detail else ""))
            parts.append(tr("{n} rechazadas → rejected/", "{n} rejected → rejected/", n=plan.rejected_moves))
            if plan.in_place:
                parts.append(tr("{n} ya en su sitio", "{n} already in place", n=plan.in_place))
        text = f"{state.name} · " + tr("nivel {l}", "level {l}", l=state.level) + "\n   " + " · ".join(parts)
        if kind != TRASH:
            if plan.unjudged:
                text += "\n   " + tr("{n} sin analizar (sin veredicto): solo se ordenan",
                                     "{n} not analyzed (no verdict): they are only sorted", n=plan.unjudged)
            if plan.leave_rejected:
                text += "\n   " + tr("{n} de las aceptadas están en rejected/ y salen de ahí",
                                     "{n} of the accepted are in rejected/ and leave it", n=plan.leave_rejected)
            if plan.previews:
                text += "\n   " + tr("{n} vistas previas JPG/PNG → previews/", "{n} JPG/PNG previews → previews/",
                                     n=plan.previews)
        if plan.calibration:
            text += "\n   " + tr("{n} de calibración dentro de la carpeta no se tocan",
                                 "{n} calibration files inside the folder are left alone", n=plan.calibration)
        return text

    def _confirm(self, kind: str, mode: str, states: list) -> None:
        previews = kind == ORGANIZE
        plans = [(s, ops.plan_object(s, mode, previews)) for s in states]
        usable = [p for s, p in plans if not s.error]
        texts = [self._plan_text(kind, mode, s, p) for s, p in plans]
        if kind == TRASH:
            name = tr("Enviar Rechazadas a la Papelera", "Send Rejected to Trash")
            total = sum(p.rejected for p in usable)
            question = tr("¿Enviar {n} tomas rechazadas a la Papelera del sistema?",
                          "Send {n} rejected frames to the system Trash?", n=total)
            footer = tr("Se quitan de la sesión y se pueden recuperar desde la Papelera.",
                        "They are removed from the session and can be recovered from the Trash.")
            ok_text = M.trash_key_text()
        else:
            name = M.ORGANIZE_TEXT if kind == ORGANIZE else self.btn_toggle.text()
            total = sum(p.moves for p in usable)
            question = tr("¿Mover {n} archivos de {o} objetos?", "Move {n} files of {o} objects?",
                          n=total, o=len(usable))
            footer = tr("Solo se mueven archivos dentro de la carpeta de cada objeto; nunca se sobrescribe ni se borra.",
                        "Files are only moved inside each object's folder; nothing is overwritten or deleted.")
            ok_text = tr("Mover", "Move")
        title = f"{M.APP_NAME} · {name}"
        if not usable or (kind == TRASH and not total):
            QMessageBox.information(self, title, "\n\n".join(texts) or tr("No hay nada que hacer.",
                                                                          "There is nothing to do."))
            return
        box = QMessageBox(QMessageBox.Warning if kind == TRASH else QMessageBox.Question, title, question,
                          parent=self)
        shown = texts[:SUMMARY_MAX_OBJECTS]
        if len(texts) > len(shown):
            shown.append(tr("… y {n} objetos más (ver detalles)", "… and {n} more objects (see details)",
                            n=len(texts) - len(shown)))
            box.setDetailedText("\n\n".join(texts))
        box.setInformativeText("\n\n".join(shown + [footer]))
        ok = box.addButton(ok_text, QMessageBox.DestructiveRole if kind == TRASH else QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        if kind == TRASH:
            worker = TaskWorker(ops.trash_rejected, states, parent=self)
            verb = tr("Enviando a la Papelera", "Sending to Trash")
        else:
            worker = TaskWorker(ops.move_objects, states, mode, previews, parent=self)
            verb = tr("Moviendo", "Moving")
        paths = [str(s.root) for s in states]
        self._run_task(worker, f"{verb}…", verb, lambda rep, _c: self._on_action_done(kind, rep, paths))

    def _on_action_done(self, kind: str, rep: ops.RunReport, paths: list) -> None:
        if kind == TRASH:
            msg = tr("{n} tomas enviadas a la Papelera", "{n} frames sent to the Trash", n=rep.trashed)
        else:
            msg = tr("{n} archivos movidos en {o} objetos", "{n} files moved in {o} objects",
                     n=rep.moved, o=rep.objects)
        if rep.previews:
            msg += " · " + tr("{n} previews a {d}/", "{n} previews to {d}/", n=rep.previews, d=fo.PREVIEWS_DIR)
        if rep.cancelled:
            msg += " · " + tr("cancelado", "cancelled")
        self.statusBar().showMessage(msg)
        if rep.errors:
            QMessageBox.warning(self, M.APP_NAME, tr("Algunos archivos no se pudieron procesar:",
                                                     "Some files could not be processed:")
                                + "\n\n" + "\n".join(rep.errors[:30]))
        self.refresh_objects(paths)

    # ------------------------------------------- deimportar (modo pruebas) #
    def undo_last_import(self) -> None:
        """Deshace la última importación de la carpeta base, con resumen y confirmación (Cancelar por defecto)."""
        if self._busy():
            return
        title = tr("Deimportar", "Undo import")
        settings = M.load_settings()
        base = settings.get("last_import_base") or settings.get("import_base")
        record = il.last_import(base) if base else None
        if record is None:
            QMessageBox.information(self, title, tr("No hay ninguna importación que deshacer en la librería.",
                                                    "There is no import to undo in the library."))
            return
        plan = il.plan_undo(record)
        if plan.blockers:
            QMessageBox.warning(self, title, "\n\n".join(plan.blockers))
            return
        what = tr("Se devolverán {n} archivos a su ruta original en el origen y se quitarán de la librería.",
                  "{n} files will be returned to their original path on the source and removed from the library.",
                  n=plan.files) if plan.move else \
            tr("Se borrarán de la librería las {n} copias que creó la importación (el origen no se toca).",
               "The {n} copies created by the import will be deleted from the library (the source is not touched).",
               n=plan.files)
        info = [what,
                tr("Importación: {d} · {a}", "Import: {d} · {a}", d=plan.started.replace("T", " "),
                   a=tr("mover", "move") if plan.move else tr("copiar", "copy")),
                tr("Objetos: {o}", "Objects: {o}", o=", ".join(plan.objects) or "—"),
                tr("Origen: {s}", "Source: {s}", s=", ".join(plan.sources)),
                tr("Librería: {b}", "Library: {b}", b=plan.base),
                tr("Tamaño: {s}", "Size: {s}", s=human_size(plan.total_bytes)),
                tr("También se quita lo que organizar y el análisis hayan generado de esas tomas.",
                   "What organizing and the analysis generated for those frames is removed too.")]
        if plan.problems:
            info.append("⚠ " + "\n⚠ ".join(plan.problems[:8]))
        box = QMessageBox(QMessageBox.Warning, title, tr("¿Deshacer la última importación?", "Undo the last import?"),
                          parent=self)
        box.setInformativeText("\n\n".join(info))
        ok = box.addButton(tr("Deimportar", "Undo import"), QMessageBox.DestructiveRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return

        def done(rep: "il.UndoReport", _cancelled: bool) -> None:
            self.statusBar().showMessage(" · ".join(rep.lines()))
            text = "\n".join(rep.lines())
            if rep.errors:
                QMessageBox.warning(self, title, text + "\n\n" + "\n".join(rep.errors[:20]))
            else:
                QMessageBox.information(self, title, text)
            self.rescan()

        self._run_task(TaskWorker(il.undo_import, record, parent=self),
                       tr("Deshaciendo la importación…", "Undoing the import…"), tr("Deshaciendo", "Undoing"), done)

    # ------------------------------------------------------------ idioma #
    def _on_language_chosen(self, _index: int) -> None:
        code = self.lang_combo.currentData()
        if code == i18n.language() or self._busy():
            return
        M.save_settings(language=code)
        switch_language(self, code)

    # ------------------------------------------------------------- cierre #
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._task is not None:                       # moviendo archivos: no cerrar a medias
            event.ignore()
            return
        if self._worker is not None:
            self._worker.cancel()
            self._finish_scan()
        super().closeEvent(event)


_WINDOWS: list = []     # ventana principal viva (se sustituye al cambiar de idioma)


def switch_language(old: LibraryWindow, code: str) -> LibraryWindow:
    """Pone el idioma ``code`` y sustituye ``old`` por una ventana nueva con la misma carpeta base."""
    base = str(old.base) if old.base else ""
    maximized = old.isMaximized()
    geom = old.geometry()
    i18n.set_language(code)
    new = LibraryWindow(base)
    new.offer_restore = old.offer_restore
    if maximized:
        new.showMaximized()
    else:
        new.setGeometry(geom)
        new.show()
    _WINDOWS[:] = [new]
    old.close()
    old.deleteLater()
    return new


def show_library(root_arg: Optional[Path] = None) -> LibraryWindow:
    """Abre la pantalla principal. Con ``root_arg`` (carpeta en la línea de órdenes) abre además su revisión."""
    win = LibraryWindow()
    _WINDOWS[:] = [win]
    win.showMaximized()
    if root_arg is not None:
        def review() -> None:
            current = _WINDOWS[0]
            if current._worker is not None:              # primero termina el escaneo inicial
                QTimer.singleShot(100, review)
                return
            current.open_review(root_arg)

        QTimer.singleShot(0, review)
    return win
