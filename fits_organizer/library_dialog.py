"""
library_dialog.py
=================

Vista «Biblioteca»: árbol de los objetos de una carpeta base y de la calibración disponible. **Solo lectura**
(el escaneo está en ``library.py``, sin Qt). «Analizar en el visor» cierra la vista y la ventana principal abre
el objeto como Carpeta Raíz (``open_path``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from . import library as lib
from .i18n import plural, tr
from .importer import human_size
from .workers import TaskWorker

PATH_ROLE = Qt.UserRole                  # carpeta del objeto (solo en filas de objeto y de filtro)
COL_NAME, COL_FRAMES, COL_TIME, COL_OK, COL_BAD, COL_NEW, COL_NIGHTS = range(7)


def _nights_text(nights) -> str:
    ordered = sorted(nights)
    if len(ordered) <= 2:
        return ", ".join(ordered)
    return f"{len(ordered)}: {ordered[0]} … {ordered[-1]}"


class LibraryDialog(QDialog):
    def __init__(self, parent=None, base: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Biblioteca", "Library"))
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(1100, 720)
        self.base: Optional[Path] = Path(base) if base and Path(base).is_dir() else None
        self.open_path: Optional[Path] = None        # objeto que la app debe abrir al cerrar
        self.scan: Optional[lib.LibraryScan] = None
        self._worker: Optional[TaskWorker] = None

        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        self.base_label = QLabel()
        self.base_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.btn_choose = QPushButton("📂 " + tr("Elegir carpeta base", "Choose base folder"))
        self.btn_rescan = QPushButton("⟳ " + tr("Actualizar", "Refresh"))
        head.addWidget(self.base_label, 1)
        head.addWidget(self.btn_choose)
        head.addWidget(self.btn_rescan)
        lay.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels([tr("Objeto / filtro", "Object / filter"), tr("Tomas", "Frames"),
                                   tr("Integración", "Integration"), tr("Aceptadas", "Accepted"),
                                   tr("Rechazadas", "Rejected"), tr("Sin analizar", "Not analyzed"),
                                   tr("Noches", "Nights")])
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

        foot = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("muted")
        self.btn_cancel = QPushButton(tr("Cancelar", "Cancel"))
        foot.addWidget(self.progress, 1)
        foot.addWidget(self.progress_label, 1)
        foot.addWidget(self.btn_cancel)
        foot.addStretch(1)
        self.btn_open = QPushButton("🔍 " + tr("Analizar en el visor", "Open in viewer"))
        self.btn_open.setObjectName("primary")
        self.btn_open.setEnabled(False)
        self.btn_close = QPushButton(tr("Cerrar", "Close"))
        foot.addWidget(self.btn_open)
        foot.addWidget(self.btn_close)
        lay.addLayout(foot)
        for b in (self.btn_choose, self.btn_rescan, self.btn_cancel, self.btn_close):
            b.setAutoDefault(False)

        self.btn_choose.clicked.connect(self.choose_base)
        self.btn_rescan.clicked.connect(self.rescan)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_close.clicked.connect(self.reject)
        self.btn_open.clicked.connect(self.open_selected)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self.tree.itemDoubleClicked.connect(lambda *_a: self.open_selected())

        self._set_scanning(False)
        self.rescan()

    # -------------------------------------------------------------- escaneo #
    def choose_base(self) -> None:
        start = str(self.base) if self.base else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self, tr("Carpeta base (donde viven tus objetos)", "Base folder (where your objects live)"), start)
        if folder:
            self.base = Path(folder)
            self.rescan()

    def rescan(self) -> None:
        if self._worker is not None:
            return
        self.tree.clear()
        self.scan = None
        self.notes.setText("")
        if self.base is None:
            self.base_label.setText(tr("Elige la carpeta base para ver tus objetos.",
                                       "Choose the base folder to see your objects."))
            self.btn_rescan.setEnabled(False)
            return
        self.base_label.setText(str(self.base))
        self._worker = TaskWorker(lib.scan_library, self.base, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.result.connect(self._on_result)
        self._worker.error.connect(self._on_error)
        self._set_scanning(True)
        self._worker.start()

    def _set_scanning(self, on: bool) -> None:
        for w in (self.progress, self.progress_label, self.btn_cancel):
            w.setVisible(on)
        self.btn_choose.setEnabled(not on)
        self.btn_rescan.setEnabled(not on and self.base is not None)

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress_label.setText(text)

    def _cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _finish_worker(self) -> None:
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
        self._set_scanning(False)

    def _on_error(self, text: str) -> None:
        self._finish_worker()
        self.notes.setText(tr("No se pudo escanear la carpeta: {e}", "Could not scan the folder: {e}",
                              e=text.strip().splitlines()[-1]))

    def _on_result(self, scan: lib.LibraryScan) -> None:
        self._finish_worker()
        self.scan = scan
        self._fill(scan)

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
        return item

    def _fill(self, scan: lib.LibraryScan) -> None:
        self.tree.clear()
        objects = self._section(tr("Objetos ({n})", "Objects ({n})", n=len(scan.objects)))
        for obj in scan.objects:
            row = self._row(objects, obj.name, obj.total, obj.path)
            extra = []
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
            for name in sorted(obj.filters, key=str.lower):
                self._row(row, name, obj.filters[name], obj.path)
            row.setExpanded(True)

        total = sum(b.files for b in scan.calibration)
        calib = self._section(tr("Calibración ({n} archivos)", "Calibration ({n} files)", n=total))
        for kind in lib.CALIB_KINDS:
            batches = [b for b in scan.calibration if b.kind == kind]
            if not batches:
                continue
            group = QTreeWidgetItem(calib, [kind, str(sum(b.files for b in batches))])
            group.setTextAlignment(COL_FRAMES, Qt.AlignRight | Qt.AlignVCenter)
            for batch in batches:
                row = QTreeWidgetItem(group, [batch.name, str(batch.files)])
                row.setTextAlignment(COL_FRAMES, Qt.AlignRight | Qt.AlignVCenter)
                row.setToolTip(COL_NAME, f"{batch.path}\n{human_size(batch.bytes)}")
            group.setExpanded(True)

        notes = []
        if scan.cancelled:
            notes.append(tr("Escaneo cancelado: la lista está incompleta.", "Scan cancelled: the list is incomplete."))
        elif not scan.objects:
            notes.append(tr("No hay objetos con tomas en esta carpeta.", "There are no objects with frames in this folder."))
        if scan.other_folders:
            notes.append(tr("Carpetas sin tomas: {names}", "Folders without frames: {names}",
                            names=", ".join(scan.other_folders)))
        if scan.loose_files:
            notes.append(plural(scan.loose_files, "{n} FITS suelto en la carpeta base (no se lista)",
                                "{n} FITS sueltos en la carpeta base (no se listan)",
                                "{n} loose FITS in the base folder (not listed)",
                                "{n} loose FITS in the base folder (not listed)"))
        for name, text in scan.errors:
            notes.append(tr("No se pudo leer {name}: {e}", "Could not read {name}: {e}", name=name, e=text))
        self.notes.setText("  ·  ".join(notes))

    # --------------------------------------------------------------- acciones #
    def _selected_path(self) -> Optional[str]:
        items = self.tree.selectedItems()
        return items[0].data(COL_NAME, PATH_ROLE) if items else None

    def _on_selection(self) -> None:
        self.btn_open.setEnabled(bool(self._selected_path()))

    def open_selected(self) -> None:
        path = self._selected_path()
        if path:
            self.open_path = Path(path)
            self.accept()

    def done(self, result: int) -> None:  # noqa: D401 - API de Qt (cierre por cualquier vía)
        if self._worker is not None:
            self._worker.cancel()
            self._finish_worker()
        super().done(result)
