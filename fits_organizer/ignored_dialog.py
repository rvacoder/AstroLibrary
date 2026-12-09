"""
ignored_dialog.py
=================

Diálogo «Archivos ignorados»: lista los archivos de la Carpeta Raíz que la app **no trata como tomas**
(apilados, masters de calibración, intermedios procesados, FITS sin imagen, vistas previas JPG/PNG de las tomas
—que ORGANIZE FILES lleva a ``previews/``— y archivos que no son FITS),
con su motivo, y permite forzar por archivo FITS «Tratar como toma» o «Ignorar».

No toca el disco: devuelve las decisiones y ``MainWindow`` las guarda en ``fits_organizer_session.json``
(``ignore_overrides``) y recarga la carpeta.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView,
                               QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import stack_detect as sd
from .i18n import plural, tr

CHOICE_AUTO = 0
CHOICE_FRAME = 1
CHOICE_IGNORE = 2


def _size_text(n: Optional[int]) -> str:
    if n is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class IgnoredFilesDialog(QDialog):
    """Lista de ignorados. ``overrides()`` = decisiones nuevas ``{rel_path: action|None}``."""

    @staticmethod
    def columns() -> tuple:
        return (tr("Archivo", "File"), tr("Tipo", "Type"), tr("Tamaño", "Size"),
                tr("Motivo (señales)", "Reason (signals)"), tr("Decisión", "Decision"))

    def __init__(self, items: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Archivos ignorados · Fits Organizer", "Ignored files · Fits Organizer"))
        self.resize(1100, 520)
        self._items = list(items)
        self._combos: dict[int, QComboBox] = {}

        lay = QVBoxLayout(self)
        n_forced_frame = sum(1 for it in self._items if it.override == sd.OVERRIDE_FRAME)
        n_prev = sum(1 for it in self._items if it.kind == sd.KIND_PREVIEW)
        n_prev_move = sum(1 for it in self._items if getattr(it, "to_move", False))
        n_ign = len(self._items) - n_forced_frame
        head_txt = "<b>" + plural(n_ign, "{n} archivo ignorado", "{n} archivos ignorados",
                                  "{n} ignored file", "{n} ignored files") + "</b>"
        if self._items:
            head_txt += f" ({sd.summary_text([i for i in self._items if i.override != sd.OVERRIDE_FRAME])})"
        if n_forced_frame:
            head_txt += plural(n_forced_frame, " · {n} tratado como toma a mano", " · {n} tratados como toma a mano",
                               " · {n} treated as a frame by hand", " · {n} treated as frames by hand")
        head_txt += tr("<br>No se analizan, no salen en la lista ni en el Blink, no cuentan en el resumen y "
                       "<b>nunca se mueven ni se envían a la Papelera</b> (ORGANIZE FILES, SEND TO SINGLE FOLDER, "
                       "REORGANIZE, Supr / ⌫). Se quedan donde están.",
                       "<br>They are not analyzed, not shown in the list or the Blink, not counted in the summary "
                       "and <b>never moved or sent to the Trash</b> (ORGANIZE FILES, SEND TO SINGLE FOLDER, "
                       "REORGANIZE, Del / ⌫). They stay where they are.")
        if n_prev:
            head_txt += (plural(n_prev, "<br><b>Excepción: {n} vista previa</b> ", "<br><b>Excepción: {n} vistas previas</b> ",
                                "<br><b>Exception: {n} preview</b> ", "<br><b>Exception: {n} previews</b> ")
                         + tr("(JPG/PNG pequeños con el mismo nombre que una toma, p. ej. los de ASIAIR): ",
                              "(small JPG/PNG with the same name as a frame, e.g. ASIAIR ones): ")
                         + (tr("<b>{n} se moverán a previews/</b> con ORGANIZE FILES",
                               "<b>{n} will be moved to previews/</b> with ORGANIZE FILES", n=n_prev_move)
                            if n_prev_move else tr("ya están en previews/", "already in previews/"))
                         + tr(". SEND TO SINGLE FOLDER, REORGANIZE y la Papelera no las tocan.",
                              ". SEND TO SINGLE FOLDER, REORGANIZE and the Trash do not touch them."))
        head = QLabel(head_txt)
        head.setWordWrap(True)
        lay.addWidget(head)

        cols = self.columns()
        t = QTableWidget(len(self._items), len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.verticalHeader().setVisible(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        t.setColumnWidth(0, 330)
        order = {sd.KIND_STACK: 0, sd.KIND_MASTER: 1, sd.KIND_PROCESSED: 2, sd.KIND_NO_IMAGE: 3,
                 sd.KIND_FORCED: 4, sd.KIND_PREVIEW: 5, sd.KIND_NOT_FITS: 6}
        self._items.sort(key=lambda it: (it.override == sd.OVERRIDE_FRAME, order.get(it.kind, 9),
                                         it.rel_path.lower()))
        for r, it in enumerate(self._items):
            name = QTableWidgetItem(it.rel_path)
            name.setToolTip(str(it.path))
            kind = QTableWidgetItem(it.label + (f" · {it.score} pts" if it.is_fits and it.score else ""))
            if it.kind == sd.KIND_MASTER:
                kind.setForeground(QColor("#e0a040"))
            size = QTableWidgetItem(_size_text(it.size))
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            why = QTableWidgetItem(it.reason_text() or "—")
            why.setToolTip("\n".join(it.reasons))
            for c, item in enumerate((name, kind, size, why)):
                t.setItem(r, c, item)
            if it.is_fits:
                cb = QComboBox()
                auto = (tr("Automático: ignorar", "Automatic: ignore") if it.detected_kind
                        else tr("Automático: toma", "Automatic: frame"))
                cb.addItems([auto, tr("Tratar como toma", "Treat as frame"), tr("Ignorar", "Ignore")])
                cb.setCurrentIndex({None: CHOICE_AUTO, sd.OVERRIDE_FRAME: CHOICE_FRAME,
                                    sd.OVERRIDE_IGNORE: CHOICE_IGNORE}.get(it.override, CHOICE_AUTO))
                cb.setToolTip(tr("Tratar como toma: se analiza, se cuenta y se mueve como cualquier toma.\n"
                                 "Ignorar: no se toca nunca. Automático: lo decide la detección.",
                                 "Treat as frame: it is analyzed, counted and moved like any frame.\n"
                                 "Ignore: it is never touched. Automatic: the detection decides."))
                t.setCellWidget(r, 4, cb)
                self._combos[r] = cb
            elif it.kind == sd.KIND_PREVIEW:
                na = QTableWidgetItem(tr("→ previews/ al organizar", "→ previews/ when organizing") if it.to_move
                                      else tr("Ya en previews/", "Already in previews/"))
                na.setForeground(QColor("#7fd3ff" if it.to_move else "#888888"))
                t.setItem(r, 4, na)
            else:
                na = QTableWidgetItem(tr("— (no es FITS)", "— (not FITS)"))
                na.setForeground(QColor("#888888"))
                t.setItem(r, 4, na)
        self.table = t
        lay.addWidget(t, 1)

        foot = QLabel(tr("Los cambios se guardan en fits_organizer_session.json de esta carpeta y la carpeta se recarga. "
                         "La detección suma puntos por señales del header (nº de tomas combinadas, software de "
                         "apilado, EXPTIME total, claves de integración, HISTORY…), del nombre y de la carpeta; "
                         "se ignora con {n} puntos y al menos una señal fuerte.",
                         "Changes are saved in this folder's fits_organizer_session.json and the folder is reloaded. "
                         "The detection adds points for header signals (number of combined frames, stacking "
                         "software, total EXPTIME, integration keys, HISTORY…), the name and the folder; a file "
                         "is ignored with {n} points and at least one strong signal.", n=sd.IGNORE_THRESHOLD))
        foot.setWordWrap(True)
        foot.setStyleSheet("color: #9a9a9a;")
        lay.addWidget(foot)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText(tr("Guardar y recargar", "Save and reload"))
        bb.button(QDialogButtonBox.Cancel).setText(tr("Cerrar", "Close"))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.buttons = bb
        lay.addWidget(bb)

    def overrides(self) -> dict[str, Optional[str]]:
        """Solo los archivos cuya decisión cambió: ``{rel_path: "frame" | "ignore" | None (automático)}``."""
        out: dict[str, Optional[str]] = {}
        for r, cb in self._combos.items():
            it = self._items[r]
            new = {CHOICE_AUTO: None, CHOICE_FRAME: sd.OVERRIDE_FRAME,
                   CHOICE_IGNORE: sd.OVERRIDE_IGNORE}[cb.currentIndex()]
            if new != it.override:
                out[it.rel_path] = new
        return out

    def set_choice(self, rel_path: str, choice: int) -> bool:
        """Para pruebas: cambia la decisión de una fila."""
        for r, it in enumerate(self._items):
            if it.rel_path == rel_path and r in self._combos:
                self._combos[r].setCurrentIndex(choice)
                return True
        return False
