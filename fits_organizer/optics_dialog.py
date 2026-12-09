"""
optics_dialog.py
================

Diálogos del tren óptico (coma de campo):

- ``ask_corrector(parent, mode, filters)``: la pregunta «¿Tu sistema lleva corrector o
  reductor?» que se hace **solo** cuando se detecta coma y ese tren óptico no tiene
  respuesta guardada.
- ``OpticsDialog``: revisar / cambiar las respuestas guardadas por tren óptico y el
  tamaño de la región central (Edición → Corrector / región central…, y el botón del
  panel de rechazo).
"""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import field_check as fc
from .i18n import tr

APP_NAME = "Fits Organizer"
def answers() -> list[tuple[str, Optional[bool]]]:
    return [(tr("Sin respuesta", "No answer"), None),
            (tr("Sí, lleva corrector / reductor", "Yes, it has a corrector / reducer"), True),
            (tr("No, sin corrector", "No, without corrector"), False)]


def ask_corrector(parent, mode: fc.FieldMode, filters: list[str]) -> Optional[bool]:
    """Pregunta Sí / No. Devuelve None si el usuario cierra sin contestar (se preguntará otra vez)."""
    d = mode.diagnosis
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle(tr("Coma de campo · {app}", "Field coma · {app}", app=APP_NAME))
    box.setText(tr("Se detectó coma marcada en las esquinas. ¿Tu sistema lleva corrector o reductor?",
                   "Strong coma was detected in the corners. Does your setup have a corrector or reducer?"))
    extra = [tr("Equipo: {t}", "Equipment: {t}", t=mode.train_label),
             tr("Filtros: {f}", "Filters: {f}", f=", ".join(filters))]
    if d.d_ecc is not None and d.fwhm_ratio is not None:
        extra.append(tr("Excentricidad borde − centro {de:+.2f}, FWHM borde/centro ×{fr:.2f}, elongación {o} "
                        "(mediana de {n} tomas).",
                        "Eccentricity edge − center {de:+.2f}, FWHM edge/center ×{fr:.2f}, {o} elongation "
                        "(median of {n} frames).", de=d.d_ecc, fr=d.fwhm_ratio, o=d.orientation, n=d.n_sample))
    extra.append(tr("Sea cual sea la respuesta, la calidad se mide en el {pct} % central para que la coma no rechace "
                    "tomas. La respuesta se recuerda para este equipo (Edición → Corrector / región central… para "
                    "cambiarla).",
                    "Whatever the answer, quality is measured in the central {pct} % so that coma does not reject "
                    "frames. The answer is remembered for this equipment (Edit → Corrector / central region… to "
                    "change it).", pct=fc.get_optics_settings().central_pct))
    box.setInformativeText("\n\n".join(extra))
    yes = box.addButton(tr("Sí", "Yes"), QMessageBox.YesRole)
    no = box.addButton(tr("No", "No"), QMessageBox.NoRole)
    later = box.addButton(tr("Preguntar más tarde", "Ask me later"), QMessageBox.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(later)
    box.exec()
    clicked = box.clickedButton()
    if clicked is yes:
        return True
    if clicked is no:
        return False
    return None


def warn_spacing(parent, mode: fc.FieldMode) -> None:
    d = mode.diagnosis
    txt = tr("Indicaste que el equipo lleva corrector o reductor, pero las estrellas de las esquinas siguen "
             "alargadas.\n\nSuele deberse a un espaciado (backfocus) incorrecto entre el corrector y el sensor",
             "You said the setup has a corrector or reducer, but the stars in the corners are still "
             "elongated.\n\nThis is usually caused by wrong spacing (backfocus) between the corrector and the sensor")
    if d.tilt:
        txt += tr(", o a inclinación del sensor (el lado {side} está peor)", ", or by sensor tilt (the {side} side is worse)",
                  side=d.worse_side)
    txt += tr(". Las tomas se evalúan en la región central para no rechazarlas por ello.",
              ". Frames are evaluated in the central region so they are not rejected for it.")
    QMessageBox.warning(parent, tr("Posible problema de espaciado · {app}", "Possible spacing problem · {app}",
                                   app=APP_NAME), txt)


class OpticsDialog(QDialog):
    """Respuestas guardadas por tren óptico + tamaño de la región central."""

    def __init__(self, optics: fc.OpticsSettings, session: dict, parent=None):
        """``session``: {clave: (etiqueta, [(filtro, FieldMode)])} del equipo de la carpeta abierta."""
        super().__init__(parent)
        self.setWindowTitle(tr("Corrector / región central · {app}", "Corrector / central region · {app}", app=APP_NAME))
        self.resize(760, 420)
        self.optics = optics.copy()
        lay = QVBoxLayout(self)

        intro = QLabel(tr("Cuando un filtro muestra <b>coma o curvatura de campo</b> (estrellas alargadas y más gordas "
                          "en las esquinas, igual en todas las tomas), FWHM, excentricidad, SNR y desviación de "
                          "redondez se miden solo en la <b>región central</b>. Sin corrector, además se relajan los "
                          "límites del equipo. Con corrector y coma se avisa de un posible problema de espaciado o "
                          "inclinación.",
                          "When a filter shows <b>field coma or curvature</b> (stars elongated and fatter in the "
                          "corners, the same in every frame), FWHM, eccentricity, SNR and roundness deviation are "
                          "measured only in the <b>central region</b>. Without a corrector the equipment limits are "
                          "also relaxed. With a corrector and coma, a possible spacing or tilt problem is reported."))
        intro.setWordWrap(True)
        lay.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Región central (ancho y alto):", "Central region (width and height):")))
        self.combo_pct = QComboBox()
        for p in fc.CENTRAL_CHOICES:
            self.combo_pct.addItem(f"{p} %" + (tr(" (recomendado)", " (recommended)") if p == fc.DEFAULT_CENTRAL else ""), p)
        self.combo_pct.setCurrentIndex(self.combo_pct.findData(self.optics.central_pct))
        row.addWidget(self.combo_pct)
        row.addStretch(1)
        lay.addLayout(row)

        keys = list(dict.fromkeys(list(session.keys()) + list(self.optics.trains.keys())))
        self.table = QTableWidget(len(keys), 3)
        self.table.setHorizontalHeaderLabels([tr("Equipo (focal · cámara · TELESCOP)", "Equipment (focal · camera · TELESCOP)"),
                                              tr("¿Corrector / reductor?", "Corrector / reducer?"),
                                              tr("En la carpeta abierta", "In the open folder")])
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self._keys = keys
        self._combos: list[QComboBox] = []
        for r, key in enumerate(keys):
            label = session.get(key, (None, []))[0] or (self.optics.trains.get(key) or {}).get("label") or key
            it = QTableWidgetItem(label)
            it.setFlags(Qt.ItemIsEnabled)
            it.setToolTip(key)
            self.table.setItem(r, 0, it)
            cb = QComboBox()
            for text, val in answers():
                cb.addItem(text, val)
            cb.setCurrentIndex([v for _t, v in answers()].index(self.optics.corrector(key)))
            self.table.setCellWidget(r, 1, cb)
            self._combos.append(cb)
            here = session.get(key, (None, []))[1]
            txt = "; ".join(f"{name}: {fc.status_labels()[m.diagnosis.status].lower()}" for name, m in here) or "—"
            it2 = QTableWidgetItem(txt)
            it2.setFlags(Qt.ItemIsEnabled)
            it2.setToolTip("\n".join(f"{name}: {m.diagnosis.describe()}" for name, m in here))
            self.table.setItem(r, 2, it2)
        lay.addWidget(self.table, 1)
        if not keys:
            lay.addWidget(QLabel(tr("Todavía no hay equipos: abre y analiza una carpeta.", "No equipment yet: open and analyze a folder.")))

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText(tr("Guardar", "Save"))
        bb.button(QDialogButtonBox.Cancel).setText(tr("Cancelar", "Cancel"))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._session = session

    def result_settings(self) -> fc.OpticsSettings:
        o = self.optics.copy()
        o.central_pct = int(self.combo_pct.currentData())
        for key, cb in zip(self._keys, self._combos):
            label = self._session.get(key, (None, []))[0] or (o.trains.get(key) or {}).get("label", "")
            o.set_corrector(key, cb.currentData(), label)
        return o


def session_trains(modes: dict) -> dict:
    """{clave: (etiqueta, [(filtro, FieldMode)])} a partir de los modos por filtro."""
    out: dict = {}
    for name, m in sorted(modes.items()):
        if not m.train_key:
            continue
        out.setdefault(m.train_key, (m.train_label, []))[1].append((name, m))
    return out


def field_html(modes: dict) -> str:
    """Bloque HTML con el diagnóstico de campo por filtro (panel de rechazo)."""
    if not modes:
        return ""
    rows = []
    for name, m in sorted(modes.items()):
        d = m.diagnosis
        st = fc.status_labels()[d.status]
        region = tr("{p} % central", "central {p} %", p=m.central_pct) if m.central_pct else tr("imagen completa", "full image")
        ans = {True: tr("con corrector", "with corrector"), False: tr("sin corrector", "without corrector"),
               None: tr("sin respuesta", "no answer")}[m.corrector]
        notes = "".join(f"<li>{html.escape(n)}</li>" for n in m.notes)
        rows.append(f"<tr><td><b>{html.escape(name)}</b></td><td>{html.escape(st)}</td><td>{region}</td>"
                    f"<td>{ans}</td><td>{html.escape(d.describe())}<ul>{notes}</ul></td></tr>")
    return (tr("<h3>Campo (coma / curvatura / inclinación / viñeteo)</h3>",
               "<h3>Field (coma / curvature / tilt / vignetting)</h3>")
            + "<table border='0' cellspacing='2' cellpadding='3'><tr>"
            + tr("<th>Filtro</th><th>Diagnóstico</th><th>Se mide en</th><th>Equipo</th><th>Detalle</th>",
                 "<th>Filter</th><th>Diagnosis</th><th>Measured in</th><th>Equipment</th><th>Detail</th>")
            + "</tr>" + "".join(rows) + "</table>")
