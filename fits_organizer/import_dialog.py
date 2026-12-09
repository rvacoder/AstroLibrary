"""
import_dialog.py
================

Diálogo «Importar»: trae las tomas nuevas (USB del ASIAIR / Stellavita o cualquier carpeta) a la carpeta base.

Pasos: 1) elegir origen (modo Automático = unidades detectadas, modo Manual = arrastrar o elegir carpeta) y qué
importar y copiar / mover (la carpeta base se elige antes de abrir el diálogo, ver ``main.open_import``) → 2) resumen obligatorio → 3) progreso (hilo aparte, cancelable) → 4) informe, que pregunta qué objetos
analizar. El trabajo lo hace ``importer.py`` (sin Qt) y cada importación queda registrada (``import_log.py``).
"""

from __future__ import annotations

import dataclasses
import html
import threading
import traceback
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QStackedWidget, QTextBrowser,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import importer as im
from .i18n import plural, tr
from .import_log import ImportJournal

PAGE_SELECT, PAGE_SUMMARY, PAGE_PROGRESS, PAGE_REPORT = range(4)
KEY_ROLE = Qt.UserRole
NOOBJ_KEY = (im.KIND_LIGHT, None)       # grupo de lights sin objeto deducible: el usuario escribe el nombre


class _Worker(QThread):
    """Ejecuta ``fn(progress=…, cancelled=…)`` en un hilo; ``progress`` y ``result`` llevan objetos Python."""

    progress = Signal(object)
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn: Callable, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401 - API de Qt
        try:
            self.result.emit(self._fn(progress=self.progress.emit, cancelled=self._cancel.is_set))
        except Exception:  # noqa: BLE001
            self.error.emit(traceback.format_exc())


class DropZone(QFrame):
    """Zona rectangular: arrastrar archivos o carpetas, o clic para elegir una carpeta."""

    dropped = Signal(list)
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(130)
        self.setStyleSheet("#dropZone { border: 2px dashed #6b7a99; border-radius: 10px; background: #1d2230; }"
                           "#dropZone[hover=true] { border-color: #5aa0ff; background: #232b40; }")
        lay = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet("font-size: 15px; font-weight: 600; border: none; background: transparent;")
        self.sub = QLabel()
        self.sub.setAlignment(Qt.AlignCenter)
        self.sub.setObjectName("muted")
        self.sub.setStyleSheet("border: none; background: transparent;")
        lay.addStretch(1)
        lay.addWidget(self.title)
        lay.addWidget(self.sub)
        lay.addStretch(1)
        self.set_texts(tr("Arrastra aquí las carpetas o los FITS nuevos", "Drop the new folders or FITS files here"),
                       tr("o haz clic para elegir una carpeta (normalmente la del USB)",
                          "or click to choose a folder (usually the one on the USB drive)"))

    def set_texts(self, title: str, sub: str) -> None:
        self.title.setText(title)
        self.sub.setText(sub)

    def _hover(self, on: bool) -> None:
        self.setProperty("hover", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, _e) -> None:  # noqa: N802
        self._hover(False)

    def dropEvent(self, e) -> None:  # noqa: N802
        self._hover(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


def _eta_text(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


class ImportDialog(QDialog):
    def __init__(self, parent, settings: dict, save_settings: Callable, start_dir: str = "",
                 drives_provider: Optional[Callable] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Importar tomas", "Import frames"))
        self.resize(1020, 760)
        self.setSizeGripEnabled(True)
        self._save = save_settings
        self._start_dir = start_dir
        self._drives = drives_provider or im.detect_drives
        self._worker: Optional[_Worker] = None
        self._scan: Optional[im.ScanResult] = None
        self._source: Optional[im.SourceInfo] = None
        self._plan: Optional[im.ImportPlan] = None
        self._report: Optional[im.ImportReport] = None
        self.analyze_paths: list = []               # objetos que la app debe analizar al cerrar (los que marcó el usuario)
        self.analyze_organize = False               # … y además organizar (casilla ORGANIZAR)
        self._journal: Optional[ImportJournal] = None
        self._noobj_name: Optional[str] = None      # nombre escrito para las lights sin objeto
        self.base = Path(settings["import_base"]) if settings.get("import_base") else None
        self._remembered = settings.get("import_action") in (im.ACTION_COPY, im.ACTION_MOVE) \
            and bool(settings.get("import_remember"))
        self._action = settings.get("import_action") if self._remembered else im.ACTION_COPY
        self._organize = bool(settings.get("import_organize")) if self._remembered else False
        self._build()
        self.refresh_sources()

    # ---------------------------------------------------------------- UI #
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        self.pages.addWidget(self._build_select())
        self.pages.addWidget(self._build_summary())
        self.pages.addWidget(self._build_progress())
        self.pages.addWidget(self._build_report())

    def _build_select(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        modes = QHBoxLayout()
        self.btn_auto = QPushButton(tr("Automático (USB / discos externos)", "Automatic (USB / external drives)"))
        self.btn_manual = QPushButton(tr("Manual (arrastrar o elegir carpeta)", "Manual (drop or choose a folder)"))
        group = QButtonGroup(self)
        for i, b in enumerate((self.btn_auto, self.btn_manual)):
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            group.addButton(b, i)
            modes.addWidget(b)
        modes.addStretch(1)
        self.btn_auto.setChecked(True)
        group.idClicked.connect(self._on_mode)
        lay.addLayout(modes)

        self.mode_stack = QStackedWidget()
        # Automático
        auto = QWidget()
        al = QVBoxLayout(auto)
        al.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Unidades externas con tomas FITS (ASIAIR, Stellavita u otras):",
                                "External drives with FITS frames (ASIAIR, Stellavita or others):")))
        row.addStretch(1)
        self.btn_refresh = QPushButton("⟳ " + tr("Actualizar", "Refresh"))
        self.btn_refresh.clicked.connect(self.refresh_sources)
        row.addWidget(self.btn_refresh)
        al.addLayout(row)
        self.source_list = QListWidget()
        self.source_list.setMaximumHeight(110)
        self.source_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.source_list.currentRowChanged.connect(self._on_source_picked)
        al.addWidget(self.source_list)
        self.mode_stack.addWidget(auto)
        # Manual
        self.drop = DropZone()
        self.drop.dropped.connect(self.load_paths)
        self.drop.clicked.connect(self._pick_source_folder)
        self.mode_stack.addWidget(self.drop)
        lay.addWidget(self.mode_stack)

        self.scan_label = QLabel()
        self.scan_label.setObjectName("muted")
        self.scan_label.setWordWrap(True)
        self.btn_scan_cancel = QPushButton(tr("Cancelar", "Cancel"))
        self.btn_scan_cancel.setVisible(False)
        self.btn_scan_cancel.clicked.connect(self._cancel_scan)
        srow = QHBoxLayout()
        srow.addWidget(self.scan_label, 1)
        srow.addWidget(self.btn_scan_cancel)
        lay.addLayout(srow)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Qué importar", "What to import"), tr("Archivos", "Files"),
                                   tr("Tamaño", "Size"), tr("Noches", "Nights"), tr("Detalle", "Details")])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 330)
        self.tree.setColumnWidth(1, 70)
        self.tree.setColumnWidth(2, 90)
        self.tree.setColumnWidth(3, 200)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tree.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.tree, 1)

        # Zona inferior: qué hacer con los archivos (la carpeta base ya se eligió al pulsar Importar)
        box = QFrame()
        box.setObjectName("panel")
        bl = QVBoxLayout(box)
        r2 = QHBoxLayout()
        self.rb_copy = QRadioButton(tr("COPIAR ARCHIVOS", "COPY FILES"))
        self.rb_move = QRadioButton(tr("MOVER ARCHIVOS", "MOVE FILES"))
        (self.rb_move if self._action == im.ACTION_MOVE else self.rb_copy).setChecked(True)
        self.chk_organize = QCheckBox(tr("ORGANIZAR", "ORGANIZE"))
        self.chk_organize.setChecked(self._organize)
        self.chk_remember = QCheckBox(tr("Recordar mi elección", "Remember my choice"))
        self.chk_remember.setChecked(self._remembered)
        r2.addWidget(self.rb_copy)
        r2.addWidget(self.rb_move)
        r2.addSpacing(18)
        r2.addWidget(self.chk_organize)
        r2.addStretch(1)
        r2.addWidget(self.chk_remember)
        bl.addLayout(r2)
        lay.addWidget(box)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QPushButton(tr("Cancelar", "Cancel"))
        b_cancel.clicked.connect(self.reject)
        self.btn_next = QPushButton(tr("Continuar", "Continue"))
        self.btn_next.setObjectName("primary")
        self.btn_next.clicked.connect(self.go_summary)
        btns.addWidget(b_cancel)
        btns.addWidget(self.btn_next)
        lay.addLayout(btns)
        self._update_next()
        return page

    def _build_summary(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.summary_view = QTextBrowser()
        lay.addWidget(self.summary_view, 1)
        row = QHBoxLayout()
        b_back = QPushButton(tr("← Volver", "← Back"))
        b_back.clicked.connect(lambda: self.pages.setCurrentIndex(PAGE_SELECT))
        self.btn_go = QPushButton()
        self.btn_go.setObjectName("primary")
        self.btn_go.clicked.connect(self.start_import)
        row.addWidget(b_back)
        row.addStretch(1)
        row.addWidget(self.btn_go)
        lay.addLayout(row)
        return page

    def _build_progress(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        self.prog_title = QLabel()
        self.prog_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.prog_file = QLabel()
        self.prog_file.setObjectName("muted")
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 1000)
        self.prog_stats = QLabel()
        self.btn_cancel_run = QPushButton(tr("Cancelar", "Cancel"))
        self.btn_cancel_run.clicked.connect(self._cancel_run)
        for w in (self.prog_title, self.prog_file, self.prog_bar, self.prog_stats):
            lay.addWidget(w)
        lay.addWidget(self.btn_cancel_run, 0, Qt.AlignRight)
        lay.addStretch(2)
        return page

    def _build_report(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.report_view = QTextBrowser()
        lay.addWidget(self.report_view, 1)
        self.ask_box = QWidget()
        al = QVBoxLayout(self.ask_box)
        al.setContentsMargins(0, 0, 0, 0)
        self.ask_title = QLabel()
        self.ask_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.ask_hint = QLabel()
        self.ask_hint.setObjectName("muted")
        self.ask_hint.setWordWrap(True)
        self.object_list = QListWidget()
        self.object_list.setMaximumHeight(150)
        self.object_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.object_list.itemChanged.connect(self._update_analyze)
        for w in (self.ask_title, self.ask_hint, self.object_list):
            al.addWidget(w)
        lay.addWidget(self.ask_box)
        row = QHBoxLayout()
        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.accept)
        self.btn_analyze = QPushButton()
        self.btn_analyze.setObjectName("primary")
        self.btn_analyze.clicked.connect(self._analyze_selected)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        row.addWidget(self.btn_analyze)
        lay.addLayout(row)
        return page

    # -------------------------------------------------------- origen #
    def _on_mode(self, idx: int) -> None:
        self.mode_stack.setCurrentIndex(idx)
        self._clear_scan()
        if idx == 0:
            self._on_source_picked(self.source_list.currentRow())

    def _clear_scan(self) -> None:
        self._scan = self._source = None
        self.tree.clear()
        self.scan_label.setText("")
        self._update_next()

    def refresh_sources(self) -> None:
        """Busca unidades con carpetas de ASIAIR / Stellavita (en un hilo: una unidad lenta no congela la ventana)."""
        self.source_list.clear()
        self.source_list.addItem(tr("Buscando unidades…", "Looking for drives…"))
        self.btn_refresh.setEnabled(False)

        def work(progress, cancelled):
            found = []
            for d in self._drives():
                if cancelled():
                    break
                for s in im.recognize_source(Path(d), cancelled=cancelled):
                    found.append((s, im.drive_label(Path(d))))
            return found

        self._run(work, self._sources_found, busy=False)

    def _sources_found(self, found: list) -> None:
        self.btn_refresh.setEnabled(True)
        self.source_list.blockSignals(True)
        self.source_list.clear()
        for src, label in found:
            text = f"{src.drive}  —  {src.name}" + (f"  ({label})" if label else "")
            if src.kind == im.SRC_GENERIC:
                text += "  ·  " + tr("formato desconocido: se buscan FITS en toda la unidad",
                                     "unknown layout: FITS files are searched on the whole drive")
            it = QListWidgetItem(text)
            it.setData(KEY_ROLE, src)
            self.source_list.addItem(it)
        self.source_list.blockSignals(False)
        if not found:
            it = QListWidgetItem(tr("No hay ninguna unidad externa (USB o tarjeta) con tomas FITS. Conéctala y pulsa Actualizar. "
                                    "Los discos internos y de red no se recorren: usa el modo Manual.",
                                    "No external drive (USB or card) with FITS frames. Plug it in and press Refresh. "
                                    "Internal and network drives are not searched: use Manual mode."))
            it.setFlags(Qt.NoItemFlags)
            it.setToolTip(it.text())
            self.source_list.addItem(it)
        elif len(found) == 1 and self.btn_auto.isChecked():
            self.source_list.setCurrentRow(0)

    def _on_source_picked(self, row: int) -> None:
        it = self.source_list.item(row) if row >= 0 else None
        src = it.data(KEY_ROLE) if it is not None else None
        if isinstance(src, im.SourceInfo):
            self.load_source(src)

    def load_source(self, src: im.SourceInfo) -> None:
        self._start_scan(lambda progress, cancelled: im.scan_source(src, progress=_scan_cb(progress), cancelled=cancelled),
                         src)

    def load_paths(self, paths: list) -> None:
        self.btn_manual.setChecked(True)
        self.mode_stack.setCurrentIndex(1)
        self._start_scan(lambda progress, cancelled: im.scan_paths(paths, progress=_scan_cb(progress), cancelled=cancelled),
                         None)

    def _pick_source_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Carpeta con las tomas nuevas", "Folder with the new frames"),
                                                  self._start_dir)
        if folder:
            self.load_paths([folder])

    def _start_scan(self, fn: Callable, src: Optional[im.SourceInfo]) -> None:
        self.tree.clear()
        self._scan = None
        self._source = src
        self._noobj_name = None
        self.scan_label.setText(tr("Buscando archivos FITS…", "Looking for FITS files…"))
        self.btn_scan_cancel.setVisible(True)
        self._update_next()

        def on_progress(p):
            if p[1] == 0:
                self.scan_label.setText(tr("Buscando archivos FITS… {d} encontrados", "Looking for FITS files… {d} found", d=p[0]))
            else:
                self.scan_label.setText(tr("Leyendo encabezados… {d} de {t}", "Reading headers… {d} of {t}", d=p[0], t=p[1]))

        self._run(fn, self._scan_done, on_progress=on_progress)

    def _cancel_scan(self) -> None:
        """Cancela la búsqueda / lectura de encabezados (en discos grandes puede tardar): se queda lo ya leído."""
        if self._worker is not None:
            self._worker.cancel()
            self.btn_scan_cancel.setEnabled(False)
            self.scan_label.setText(tr("Cancelando…", "Cancelling…"))

    def _scan_done(self, result: im.ScanResult) -> None:
        self.btn_scan_cancel.setVisible(False)
        self.btn_scan_cancel.setEnabled(True)
        self._scan = result
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = im.summarize(result.items)
        titles = {im.KIND_LIGHT: "Lights", im.KIND_DARK: "Darks", im.KIND_FLAT: "Flats",
                  im.KIND_DARKFLAT: "DarkFlats", im.KIND_BIAS: "Bias"}
        parents: dict = {}
        for g in groups:
            parent = parents.get(g.kind)
            if parent is None:
                parent = QTreeWidgetItem(self.tree, [titles[g.kind]])
                parent.setFlags(parent.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                parent.setCheckState(0, Qt.Checked)
                parent.setExpanded(True)
                f = parent.font(0)
                f.setBold(True)
                parent.setFont(0, f)
                parents[g.kind] = parent
            detail = ", ".join(f"{k} ×{v}" for k, v in sorted(g.filters.items()))
            if g.naxis:
                detail += "  ·  " + " / ".join("×".join(map(str, s)) for s in sorted(g.naxis)) + " px"
            title = g.title if g.title is not None else self._noobj_text()
            row = QTreeWidgetItem(parent, [title, str(g.files), im.human_size(g.bytes), ", ".join(g.nights), detail])
            row.setData(0, KEY_ROLE, g.key)
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
            if g.selectable:
                row.setCheckState(0, Qt.Checked)
            else:       # lights sin objeto: se escribe el nombre con doble clic y entonces se marcan solas
                row.setFlags(row.flags() | Qt.ItemIsEditable)
                row.setCheckState(0, Qt.Unchecked)
                row.setToolTip(0, tr("Doble clic para escribir el nombre del objeto", "Double-click to type the object name"))
                f = row.font(0)
                f.setItalic(True)
                row.setFont(0, f)
        self.tree.blockSignals(False)
        self._describe_scan(result)
        self._update_next()

    @staticmethod
    def _noobj_text() -> str:
        return tr("Sin objeto", "No object")

    def _on_item_changed(self, item: QTreeWidgetItem, col: int) -> None:
        """Lights sin objeto: normaliza el nombre escrito (``IC 342`` → ``IC342``); sin nombre válido no se importan."""
        if col == 0 and item.data(0, KEY_ROLE) == NOOBJ_KEY:
            text = item.text(0).strip()
            name = None if text in ("", self._noobj_text()) else im.normalize_object(text)
            self.tree.blockSignals(True)
            self._noobj_name = name
            item.setText(0, name or self._noobj_text())
            f = item.font(0)
            f.setItalic(name is None)
            item.setFont(0, f)
            if name and item.checkState(0) == Qt.Unchecked and text != self._noobj_text():
                item.setCheckState(0, Qt.Checked)
            elif name is None:
                item.setCheckState(0, Qt.Unchecked)
            self.tree.blockSignals(False)
        self._update_next()

    def _describe_scan(self, r: im.ScanResult) -> None:
        parts = [plural(len(r.items), "{n} archivo FITS reconocido", "{n} archivos FITS reconocidos",
                        "{n} FITS file recognized", "{n} FITS files recognized")]
        if r.unreadable or r.unclassified or r.unsafe:
            parts.append(plural(len(r.unreadable) + len(r.unclassified) + len(r.unsafe), "{n} omitido", "{n} omitidos",
                                "{n} skipped", "{n} skipped"))
        if self._source is not None:
            bad = im.creator_mismatch(self._source, r.creators)
            if bad:
                parts.append("⚠ " + tr("CREATOR = {c} no coincide con {s}", "CREATOR = {c} does not match {s}",
                                       c=bad, s=self._source.name))
        if not r.items:
            parts = [tr("No se encontraron FITS que importar en ese origen.", "No FITS files to import were found there.")]
        self.scan_label.setText(" · ".join(parts))

    # ------------------------------------------------- selección / base #
    def selected_keys(self) -> set:
        keys = set()
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                ch = parent.child(j)
                key = ch.data(0, KEY_ROLE)
                if ch.checkState(0) == Qt.Checked and ch.flags() & Qt.ItemIsUserCheckable \
                        and (key != NOOBJ_KEY or self._noobj_name):
                    keys.add(key)
        return keys

    def _update_next(self) -> None:
        ok = bool(self._scan and self._scan.items and self.selected_keys() and self.base and self._worker is None)
        self.btn_next.setEnabled(ok)

    def set_base(self, path: Path) -> None:
        self.base = Path(path)
        self._save(import_base=str(self.base))
        self._update_next()

    def organize(self) -> bool:
        return self.chk_organize.isChecked()

    def action(self) -> str:
        return im.ACTION_MOVE if self.rb_move.isChecked() else im.ACTION_COPY

    # ------------------------------------------------------- resumen #
    def go_summary(self) -> None:
        if not (self._scan and self.base):
            return
        keys = self.selected_keys()
        items = []
        for i in self._scan.items:
            if i.kind == im.KIND_LIGHT and i.obj is None and NOOBJ_KEY in keys:
                items.append(dataclasses.replace(i, obj=self._noobj_name))      # nombre escrito por el usuario
            elif im.group_key(i) in keys:
                items.append(i)
        move = self.action() == im.ACTION_MOVE
        scan, src, base = self._scan, self._source, self.base
        self.btn_next.setEnabled(False)
        self.scan_label.setText(tr("Preparando el resumen…", "Preparing the summary…"))
        self._run(lambda progress, cancelled: im.build_plan(items, base, move, scan=scan, source=src),
                  self._plan_ready)

    def _plan_ready(self, plan: im.ImportPlan) -> None:
        self._plan = plan
        self._describe_scan(self._scan)
        self._update_next()
        self.summary_view.setHtml(self._summary_html(plan))
        if plan.move:
            self.btn_go.setText(tr("Mover {n} archivos (borra del origen)", "Move {n} files (deletes from the source)",
                                   n=len(plan.to_write) + len(plan.skipped)))
        else:
            self.btn_go.setText(tr("Copiar {n} archivos", "Copy {n} files", n=len(plan.to_write)))
        self.btn_go.setEnabled(plan.ok and (bool(plan.to_write) or plan.move and bool(plan.skipped)))
        self.pages.setCurrentIndex(PAGE_SUMMARY)

    def _summary_html(self, plan: im.ImportPlan) -> str:
        e = html.escape
        h = [f"<h2>{e(tr('Resumen de la importación', 'Import summary'))}</h2>"]
        h.append("<p><b>" + e(tr("Acción:", "Action:")) + "</b> " + e(
            tr("MOVER: tras verificar cada archivo en destino se borra del origen.", "MOVE: after verifying each file at the destination it is deleted from the source.")
            if plan.move else tr("copiar (el origen no se toca).", "copy (the source is left untouched).")) + "</p>")
        h.append("<p><b>" + e(tr("Carpeta base:", "Base folder:")) + "</b> " + e(str(plan.base)) + "</p>")
        h.append("<table cellpadding='4' cellspacing='0' width='100%'><tr style='background:#2a3045'>"
                 f"<th align='left'>{e(tr('Objeto / lote', 'Object / batch'))}</th><th align='left'>{e(tr('Tipo', 'Type'))}</th>"
                 f"<th align='right'>{e(tr('Archivos', 'Files'))}</th><th align='right'>{e(tr('Tamaño', 'Size'))}</th>"
                 f"<th align='left'>{e(tr('Noches', 'Nights'))}</th><th align='left'>{e(tr('Destino', 'Destination'))}</th></tr>")
        for g in plan.rows():
            if g.kind == im.KIND_LIGHT:
                dest = f"{(plan.objects.get(g.title) or plan.base / str(g.title)).name}/{im.LIGHT_DIR}/"
            else:
                dest = f"{im.CALIB_DIR}/{g.kind}/{g.title}/"
            h.append(f"<tr><td>{e(str(g.title))}</td><td>{e(g.kind)}</td><td align='right'>{g.files}</td>"
                     f"<td align='right'>{e(im.human_size(g.bytes))}</td><td>{e(', '.join(g.nights))}</td><td>{e(dest)}</td></tr>")
        h.append("</table>")
        h.append("<p>" + e(tr("A escribir: {n} archivos, {s}.", "To write: {n} files, {s}.",
                              n=len(plan.to_write), s=im.human_size(plan.bytes_to_write))) + "<br>"
                 + e(tr("Espacio libre en destino: {s}.", "Free space at the destination: {s}.", s=im.human_size(plan.free_bytes))) + "<br>"
                 + e(tr("Se saltan por repetidos (mismo nombre y tamaño, no se sobrescribe): {n}.",
                        "Skipped as repeated (same name and size, never overwritten): {n}.", n=len(plan.skipped))) + "</p>")
        if plan.move:
            n_del = len(plan.to_write) + len(plan.skipped)
            h.append("<p style='color:#e8a33d'>" + e(tr(
                "Se borrarán del origen hasta {n} archivos, y solo los que queden verificados en destino (copiados, o ya existentes con el mismo nombre y tamaño). "
                "Lo que falle se queda en el origen. No se tocan logs ni otras carpetas.",
                "Up to {n} files will be deleted from the source, and only those verified at the destination (copied, or already present with the same name and size). "
                "Anything that fails stays on the source. Logs and other folders are not touched.", n=n_del)) + "</p>")
        for w in plan.warnings:
            h.append("<p style='color:#e8a33d'>⚠ " + e(w.text()) + "</p>")
        for b in plan.blockers:
            h.append("<p style='color:#ff6b6b'>⛔ " + e(b) + "</p>")
        if not plan.entries and not plan.blockers:
            h.append("<p style='color:#ff6b6b'>" + e(tr("No hay nada que importar con esa selección.", "There is nothing to import with that selection.")) + "</p>")
        elif not plan.to_write and not plan.blockers:
            h.append("<p>" + e(tr("Todo está ya en la carpeta base.", "Everything is already in the base folder.")) + "</p>")
        return "".join(h)

    # ---------------------------------------------------- ejecución #
    def start_import(self) -> None:
        plan = self._plan
        if plan is None or not plan.ok:
            return
        # Ajustes: la elección de copiar/mover solo se recuerda si el usuario lo marca
        remember = self.chk_remember.isChecked()
        self._save(import_remember=remember, import_action=(self.action() if remember else None),
                   import_organize=(self.chk_organize.isChecked() if remember else None),
                   import_base=str(plan.base), last_import_base=str(plan.base))
        self.prog_title.setText(tr("Moviendo…", "Moving…") if plan.move else tr("Copiando…", "Copying…"))
        self.prog_file.setText("")
        self.prog_bar.setValue(0)
        self.prog_stats.setText("")
        self.btn_cancel_run.setEnabled(True)
        self.pages.setCurrentIndex(PAGE_PROGRESS)
        self._journal = journal = ImportJournal(organize=self.organize())
        self._run(lambda progress, cancelled: im.execute_plan(plan, progress=progress, cancelled=cancelled,
                                                              journal=journal),
                  self._finished, on_progress=self._on_import_progress)

    def _on_import_progress(self, p: im.ImportProgress) -> None:
        total = p.total_bytes or 1
        self.prog_bar.setValue(int(1000 * min(p.done_bytes, total) / total))
        self.prog_file.setText(p.current)
        self.prog_stats.setText(tr("{d} de {t} archivos · {b} de {tb} · {v}/s · quedan {e}",
                                   "{d} of {t} files · {b} of {tb} · {v}/s · {e} left",
                                   d=p.done_files, t=p.total_files, b=im.human_size(p.done_bytes),
                                   tb=im.human_size(p.total_bytes), v=im.human_size(p.speed), e=_eta_text(p.eta)))

    def _cancel_run(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.btn_cancel_run.setEnabled(False)
            self.prog_title.setText(tr("Cancelando… (se termina el archivo en curso)", "Cancelling… (finishing the current file)"))

    def _finished(self, rep: im.ImportReport) -> None:
        self._report = rep
        e = html.escape
        h = [f"<h2>{e(tr('Importación cancelada', 'Import cancelled') if rep.cancelled else tr('Importación terminada', 'Import finished'))}</h2><ul>"]
        h += [f"<li>{e(t)}</li>" for t in rep.lines()]
        h.append("</ul>")
        h.append("<p>" + e(tr("Tiempo: {s} s.", "Time: {s} s.", s=int(rep.elapsed))) + "</p>")
        if rep.errors:
            h.append("<p style='color:#ff6b6b'><b>" + e(tr("Errores (esos archivos NO se borraron del origen):",
                                                           "Errors (those files were NOT deleted from the source):")) + "</b></p><ul>")
            h += [f"<li>{e(p)} — {e(m)}</li>" for p, m in rep.errors[:30]]
            h.append("</ul>")
        self.report_view.setHtml("".join(h))
        self._fill_question(rep)
        self.pages.setCurrentIndex(PAGE_REPORT)

    def _fill_question(self, rep: im.ImportReport) -> None:
        """Pregunta, una sola vez, qué objetos importados analizar (todos marcados)."""
        self.object_list.blockSignals(True)
        self.object_list.clear()
        for obj, path in sorted(rep.objects.items()):
            n = sum(1 for p in rep.new_paths if Path(path) in Path(p).parents)
            it = QListWidgetItem(f"{obj}  —  " + plural(n, "{n} toma nueva", "{n} tomas nuevas",
                                                        "{n} new frame", "{n} new frames"))
            it.setData(KEY_ROLE, (obj, str(path)))
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.object_list.addItem(it)
        self.object_list.blockSignals(False)
        has = self.object_list.count() > 0
        self.ask_box.setVisible(has)
        self.btn_analyze.setVisible(has)
        organize = self.organize()
        self.ask_title.setText(tr("¿Quieres analizar las tomas de algún objeto?",
                                  "Do you want to analyze the frames of any object?"))
        self.ask_hint.setText(
            tr("Los objetos marcados se abren uno a uno, se analizan sus tomas nuevas y se organizan con ORGANIZE FILES "
               "(casilla ORGANIZAR). El último se queda abierto.",
               "The checked objects are opened one by one, their new frames analyzed and organized with ORGANIZE FILES "
               "(ORGANIZE box). The last one stays open.") if organize else
            tr("Los objetos marcados se abren uno a uno y se analizan sus tomas nuevas; no se mueve ningún archivo. "
               "El último se queda abierto.",
               "The checked objects are opened one by one and their new frames analyzed; no file is moved. "
               "The last one stays open."))
        self.btn_analyze.setText(tr("Analizar y organizar", "Analyze and organize") if organize
                                 else tr("Analizar", "Analyze"))
        self.btn_close.setText(tr("No analizar", "Do not analyze") if has else tr("Cerrar", "Close"))
        self._update_analyze()

    def checked_objects(self) -> list:
        """[(objeto, carpeta)] marcados en la pregunta final."""
        items = (self.object_list.item(i) for i in range(self.object_list.count()))
        return [it.data(KEY_ROLE) for it in items if it.checkState() == Qt.Checked]

    def _update_analyze(self, *_args) -> None:
        self.btn_analyze.setEnabled(bool(self.checked_objects()))

    def _analyze_selected(self) -> None:
        chosen = self.checked_objects()
        self.analyze_paths = [Path(p) for _o, p in chosen]
        self.analyze_organize = self.organize()
        if self._journal is not None:
            self._journal.note_analysis([o for o, _p in chosen], self.analyze_organize)
        self.accept()

    # ------------------------------------------------------- hilos #
    def _run(self, fn: Callable, on_result: Callable, on_progress: Optional[Callable] = None, busy: bool = True) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(5000)
        w = _Worker(fn, self)
        self._worker = w
        if on_progress:
            w.progress.connect(on_progress)

        def done(res, w=w):
            if self._worker is w:
                self._worker = None
                on_result(res)
            w.deleteLater()

        def failed(msg, w=w):
            if self._worker is w:
                self._worker = None
            self.btn_refresh.setEnabled(True)
            self.scan_label.setText("")
            QMessageBox.critical(self, tr("Importar", "Import"), msg)
            self.pages.setCurrentIndex(PAGE_SELECT)
            self._update_next()

        w.result.connect(done)
        w.error.connect(failed)
        w.start()

    def reject(self) -> None:
        running = self._worker is not None and self._worker.isRunning()
        if running and self.pages.currentIndex() == PAGE_PROGRESS:
            self._cancel_run()            # no se cierra a media copia: se cancela y el informe lo cierra
            return
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(5000)
        super().reject()

    def done(self, code: int) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(5000)
        super().done(code)


def _scan_cb(progress: Callable) -> Callable:
    return lambda d, t, _name: progress((d, t))
