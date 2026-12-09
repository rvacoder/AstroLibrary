"""
filter_dialog.py
================

Diálogos de filtros (Qt):

* ``FilterConfirmDialog``: una fila por cada nombre distinto del header FILTER con el
  filtro sugerido. El usuario confirma, elige otro de la tabla, crea uno nuevo
  (``NewFilterDialog``) u omite (valores genéricos). Se usa antes del análisis
  (modo ``confirm``) y desde el menú / panel de rechazo (modo ``review``).
* ``NewFilterDialog``: crea una entrada en ``data/user_filters.json`` (tipo, bandas
  con λ central y ancho en nm, nota). ``filters.json`` no se toca.

No guarda los ajustes: devuelve las asignaciones con ``assignments()`` y quien lo
abre las guarda en ``fits_organizer_settings.json``.
"""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import equipment as eq
from . import filter_match as fm
from .i18n import plural, tr

ACCENT = "#4c8dff"
WARN = "#ffb347"
MUTED = "#8a909b"
OK = "#5fd08a"

def status_style() -> dict:
    return {
        fm.STATUS_CONFIRMED: (tr("✔ Confirmado", "✔ Confirmed"), OK),
        fm.STATUS_RECOGNIZED: (tr("✔ Reconocido", "✔ Recognized"), OK),
        fm.STATUS_SUGGESTED: (tr("? Sugerido", "? Suggested"), WARN),
        fm.STATUS_UNKNOWN: (tr("✖ Sin coincidencia", "✖ No match"), "#ff6b6b"),
    }


def generic_text() -> str:
    return tr("— Omitir / usar valores genéricos —", "— Skip / use generic values —")

LINE_PRESETS = {"Ha": 656.3, "OIII": 500.7, "SII": 671.6, "Hb": 486.1, "NII": 658.3,
                "L": 550.0, "R": 640.0, "G": 530.0, "B": 450.0}


def describe_entry(e: Optional[dict]) -> str:
    """Resumen corto de un filtro: tipo · bandas · ancho total."""
    if not e:
        return tr("Sin perfil de filtro: λ 550 nm y tipo genérico (OSC: sin filtro · mono: banda ancha).",
                  "No filter profile: λ 550 nm and generic type (OSC: no filter · mono: broadband).")
    parts = [eq.filter_type_labels().get(e.get("type"), e.get("type") or "?")]
    bands = []
    for b in e.get("bands") or []:
        s = b.get("line") or ""
        if b.get("cwl_nm"):
            s += f" {b['cwl_nm']:g}"
        elif b.get("range_nm"):
            s += f" {b['range_nm'][0]}–{b['range_nm'][1]}"
        if b.get("fwhm_nm"):
            s += f"/{b['fwhm_nm']:g}"
        bands.append(s.strip())
    if bands:
        parts.append(tr("bandas (nm): {b}", "bands (nm): {b}", b=", ".join(bands)))
    elif e.get("channel"):
        parts.append(tr("canal {ch}", "channel {ch}", ch=e["channel"]))
    if e.get("total_bandwidth_nm"):
        parts.append(tr("ancho total {w:g} nm", "total width {w:g} nm", w=e["total_bandwidth_nm"]))
    if e.get("user"):
        parts.append(tr("creado por ti", "created by you"))
    return " · ".join(parts)


def _entry_label(e: dict) -> str:
    man = e.get("manufacturer")
    name = eq.filter_display_name(e)
    if e.get("user"):
        return tr("{name}  [tuyo]", "{name}  [yours]", name=name)
    return name if (not man or name.startswith(man)) else f"{man} · {name}"


# --------------------------------------------------------------------------- #
# Nuevo filtro manual
# --------------------------------------------------------------------------- #

class NewFilterDialog(QDialog):
    """Crea un filtro del usuario. ``entry()`` devuelve el dict (aún sin guardar)."""

    def __init__(self, raw: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Nuevo filtro (manual)", "New filter (manual)"))
        self.setModal(True)
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        intro = QLabel(tr("Se guarda en <code>data/user_filters.json</code> (no se modifica <code>filters.json</code>). "
                          "La λ central de las bandas y su ancho (FWHM) definen la longitud de onda efectiva y el "
                          "ancho de banda total con que se calculan los límites.",
                          "Saved in <code>data/user_filters.json</code> (<code>filters.json</code> is not modified). "
                          "The central λ of the bands and their width (FWHM) define the effective wavelength and "
                          "the total bandwidth used to compute the limits."))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        lay.addWidget(intro)

        form = QFormLayout()
        self.ed_name = QLineEdit(raw)
        self.ed_aliases = QLineEdit(raw)
        self.ed_aliases.setToolTip(tr("Textos del header FILTER que corresponden a este filtro, separados por comas.",
                                         "FILTER header texts that correspond to this filter, separated by commas."))
        self.cb_type = QComboBox()
        for k, v in eq.filter_type_labels().items():
            self.cb_type.addItem(v, k)
        self.cb_type.setCurrentIndex(self.cb_type.findData("multibanda"))
        self.cb_channel = QComboBox()
        self.cb_channel.addItem("—", None)
        for ch in ("L", "R", "G", "B", "Ha", "OIII", "SII", "Hb", "NII"):
            self.cb_channel.addItem(ch, ch)
        form.addRow(tr("Nombre", "Name"), self.ed_name)
        form.addRow(tr("Alias en FILTER", "Aliases in FILTER"), self.ed_aliases)
        form.addRow(tr("Tipo", "Type"), self.cb_type)
        form.addRow(tr("Canal (opcional)", "Channel (optional)"), self.cb_channel)
        lay.addLayout(form)

        lay.addWidget(QLabel(tr("<b>Bandas</b> · línea, λ central (nm), ancho FWHM (nm). "
                                "Escribe Ha / OIII / SII / Hb / NII y la λ se rellena sola.",
                                "<b>Bands</b> · line, central λ (nm), FWHM width (nm). "
                                "Type Ha / OIII / SII / Hb / NII and λ is filled in automatically.")))
        self.t_bands = QTableWidget(0, 3)
        self.t_bands.setHorizontalHeaderLabels([tr("Línea", "Line"), tr("λ central (nm)", "Central λ (nm)"),
                                                tr("Ancho (nm)", "Width (nm)")])
        self.t_bands.verticalHeader().setVisible(False)
        self.t_bands.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.t_bands.itemChanged.connect(self._on_band_edited)
        lay.addWidget(self.t_bands, 1)
        brow = QHBoxLayout()
        b_add = QPushButton(tr("+ Banda", "+ Band"))
        b_del = QPushButton(tr("− Quitar banda", "− Remove band"))
        b_add.clicked.connect(lambda: self._add_band())
        b_del.clicked.connect(self._del_band)
        brow.addWidget(b_add)
        brow.addWidget(b_del)
        brow.addStretch(1)
        lay.addLayout(brow)

        lay.addWidget(QLabel(tr("Nota", "Note")))
        self.ed_note = QPlainTextEdit()
        self.ed_note.setFixedHeight(60)
        lay.addWidget(self.ed_note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton(tr("Cancelar", "Cancel"))
        ok = QPushButton(tr("Guardar filtro", "Save filter"))
        ok.setObjectName("primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self._accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)
        self._entry: Optional[dict] = None
        self._prefill(raw)

    def _prefill(self, raw: str) -> None:
        """Bandas iniciales según los patrones del nombre (Ha, OIII, SII…)."""
        hits = [crit for crit, _s, _r in fm._pattern_hits(raw)]
        lines = [c.split(":")[1] for c in hits if c.startswith("id:nb_")]
        names = {"nb_ha": "Ha", "nb_oiii": "OIII", "nb_sii": "SII", "nb_hb": "Hb", "nb_nii": "NII"}
        for gid in dict.fromkeys(lines):
            if gid in names:
                self._add_band(names[gid], LINE_PRESETS[names[gid]], None)
        if len(self._band_rows()) == 1:
            self.cb_type.setCurrentIndex(self.cb_type.findData("banda_estrecha"))

    def _add_band(self, line: str = "", cwl: Optional[float] = None, width: Optional[float] = None) -> None:
        r = self.t_bands.rowCount()
        self.t_bands.blockSignals(True)
        self.t_bands.insertRow(r)
        for c, v in enumerate((line, "" if cwl is None else f"{cwl:g}", "" if width is None else f"{width:g}")):
            self.t_bands.setItem(r, c, QTableWidgetItem(v))
        self.t_bands.blockSignals(False)

    def _del_band(self) -> None:
        r = self.t_bands.currentRow()
        if r < 0:
            r = self.t_bands.rowCount() - 1
        if r >= 0:
            self.t_bands.removeRow(r)

    def _on_band_edited(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        line = item.text().strip()
        cwl_item = self.t_bands.item(item.row(), 1)
        match = next((k for k in LINE_PRESETS if k.lower() == line.lower()), None)
        if match and (cwl_item is None or not cwl_item.text().strip()):
            self.t_bands.setItem(item.row(), 1, QTableWidgetItem(f"{LINE_PRESETS[match]:g}"))

    def _band_rows(self) -> list:
        return [r for r in range(self.t_bands.rowCount())]

    @staticmethod
    def _num(item: Optional[QTableWidgetItem]) -> Optional[float]:
        txt = (item.text() if item else "").strip().replace(",", ".")
        if not txt:
            return None
        return float(txt)

    def _accept(self) -> None:
        name = self.ed_name.text().strip()
        if not name:
            QMessageBox.warning(self, self.windowTitle(), tr("Escribe un nombre para el filtro.", "Enter a name for the filter."))
            return
        bands = []
        for r in self._band_rows():
            try:
                cwl = self._num(self.t_bands.item(r, 1))
                width = self._num(self.t_bands.item(r, 2))
            except ValueError:
                QMessageBox.warning(self, self.windowTitle(), tr("Banda {n}: número no válido.", "Band {n}: invalid number.", n=r + 1))
                return
            line = (self.t_bands.item(r, 0).text().strip() if self.t_bands.item(r, 0) else "")
            if cwl is None and width is None and not line:
                continue
            if cwl is None or not 300 <= cwl <= 1100:
                QMessageBox.warning(self, self.windowTitle(),
                                    tr("Banda {n}: la λ central debe estar entre 300 y 1100 nm.",
                                       "Band {n}: the central λ must be between 300 and 1100 nm.", n=r + 1))
                return
            if width is not None and not 0.5 <= width <= 500:
                QMessageBox.warning(self, self.windowTitle(),
                                    tr("Banda {n}: el ancho debe estar entre 0.5 y 500 nm (o vacío).",
                                       "Band {n}: the width must be between 0.5 and 500 nm (or empty).", n=r + 1))
                return
            bands.append({"line": line or None, "cwl_nm": cwl, "fwhm_nm": width})
        aliases = [a.strip() for a in self.ed_aliases.text().split(",") if a.strip()]
        self._entry = {
            "name": name, "manufacturer": None, "aliases": aliases or [name],
            "type": self.cb_type.currentData(), "channel": self.cb_channel.currentData(),
            "bands": bands, "notes": self.ed_note.toPlainText().strip() or None,
            "verification": "usuario", "pending": [], "sources": [],
        }
        self.accept()

    def entry(self) -> Optional[dict]:
        return self._entry


# --------------------------------------------------------------------------- #
# Confirmar / revisar filtros detectados
# --------------------------------------------------------------------------- #

class FilterConfirmDialog(QDialog):
    """Confirma o cambia el filtro asignado a cada nombre FILTER detectado.

    ``mode="confirm"``: antes del análisis (Cancelar = no analizar).
    ``mode="review"``: revisar/editar las asignaciones en cualquier momento.
    """

    COL_RAW, COL_N, COL_STATUS, COL_COMBO, COL_NEW, COL_INFO = range(6)

    def __init__(self, detected: list, db: Optional[eq.EquipmentDB] = None, mode: str = "confirm",
                 use_filter: bool = True, parent=None):
        super().__init__(parent)
        self.db = db or eq.get_db()
        self.detected = list(detected)
        self.mode = mode
        self.created: list[dict] = []
        self.setModal(True)
        self.setWindowTitle(tr("Confirmar filtros detectados", "Confirm detected filters") if mode == "confirm"
                            else tr("Revisar filtros detectados", "Review detected filters"))
        self.resize(1240, 170 + 34 * min(12, max(3, len(self.detected))))

        lay = QVBoxLayout(self)
        n_pend = sum(1 for d in self.detected if d.pending)
        if mode == "confirm":
            txt = (plural(n_pend, "<b>{n} nombre del header FILTER sin confirmar.</b> ",
                          "<b>{n} nombres del header FILTER sin confirmar.</b> ",
                          "<b>{n} FILTER header name not confirmed.</b> ", "<b>{n} FILTER header names not confirmed.</b> ")
                   + tr("El análisis con perfil de filtro usa su longitud de onda, ancho de banda y tipo (fondo "
                        "esperado) para los límites. Confirma la sugerencia, elige otro filtro, crea uno nuevo u "
                        "omítelo (valores genéricos). La elección se recuerda para la próxima vez.",
                        "The analysis with a filter profile uses its wavelength, bandwidth and type (expected "
                        "background) for the limits. Confirm the suggestion, choose another filter, create a new "
                        "one or skip it (generic values). The choice is remembered for next time."))
        else:
            txt = tr("Filtro asignado a cada nombre del header FILTER de esta sesión. Los cambios se recuerdan "
                     "en <code>fits_organizer_session.json</code>.",
                     "Filter assigned to each FILTER header name of this session. Changes are remembered "
                     "in <code>fits_organizer_session.json</code>.")
            if not use_filter:
                txt += (f"<br><span style='color:{WARN}'>"
                        + tr("El análisis con perfil de filtro está desactivado (casilla de la barra superior): "
                             "estas asignaciones se usarán cuando lo actives.",
                             "The filter-profile analysis is disabled (checkbox in the top bar): these "
                             "assignments will be used when you enable it.")
                        + "</span>")
        intro = QLabel(txt)
        intro.setWordWrap(True)
        lay.addWidget(intro)

        self.table = QTableWidget(len(self.detected), 6)
        self.table.setHorizontalHeaderLabels(["FILTER (header)", tr("Tomas", "Frames"), tr("Estado", "Status"),
                                              tr("Filtro asignado", "Assigned filter"), "", tr("Detalles", "Details")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        for c in (self.COL_RAW, self.COL_N, self.COL_STATUS, self.COL_NEW):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(self.COL_COMBO, QHeaderView.Interactive)
        hh.setSectionResizeMode(self.COL_INFO, QHeaderView.Stretch)
        self.table.setColumnWidth(self.COL_COMBO, 470)
        self.combos: list[QComboBox] = []
        for r, d in enumerate(self.detected):
            self._fill_row(r, d)
        lay.addWidget(self.table, 1)

        btns = QHBoxLayout()
        self.btn_generic = QPushButton(tr("Omitir los no confirmados (valores genéricos)",
                                          "Skip the unconfirmed ones (generic values)"))
        self.btn_generic.setToolTip(tr("Asigna 'valores genéricos' a los nombres sugeridos o sin coincidencia.",
                                       "Assigns 'generic values' to the suggested or unmatched names."))
        self.btn_generic.clicked.connect(self._all_generic)
        btns.addWidget(self.btn_generic)
        btns.addStretch(1)
        self.btn_cancel = QPushButton(tr("Cancelar", "Cancel") if mode == "confirm"
                                      else tr("Cerrar sin guardar", "Close without saving"))
        self.btn_cancel.setToolTip(tr("No se analiza nada.", "Nothing is analyzed.") if mode == "confirm" else "")
        self.btn_ok = QPushButton(tr("Confirmar y continuar", "Confirm and continue") if mode == "confirm"
                                  else tr("Guardar", "Save"))
        self.btn_ok.setObjectName("primary")
        self.btn_ok.setDefault(True)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self.accept)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_ok)
        lay.addLayout(btns)

    # ----------------------------------------------------------------- filas #
    def _fill_row(self, r: int, d) -> None:
        raw_item = QTableWidgetItem(d.raw if d.raw else tr("(vacío)", "(empty)"))
        tip = tr("Carpeta / grupo: {name}", "Folder / group: {name}", name=d.name)
        if d.instrume:
            tip += f"\nINSTRUME: {d.instrume}"
        raw_item.setToolTip(tip)
        f = raw_item.font()
        f.setBold(True)
        raw_item.setFont(f)
        self.table.setItem(r, self.COL_RAW, raw_item)
        n_item = QTableWidgetItem(str(d.n_frames))
        n_item.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
        self.table.setItem(r, self.COL_N, n_item)
        label, color = status_style().get(d.status, (d.status, MUTED))
        st = QTableWidgetItem(label)
        st.setForeground(QBrush(QColor(color)))
        st.setToolTip({fm.STATUS_CONFIRMED: tr("Lo asignaste antes (se recuerda).", "You assigned it before (remembered)."),
                       fm.STATUS_RECOGNIZED: tr("Alias exacto en la tabla de filtros.", "Exact alias in the filter table."),
                       fm.STATUS_SUGGESTED: tr("Coincidencia aproximada: confírmala o cámbiala.",
                                               "Approximate match: confirm or change it."),
                       fm.STATUS_UNKNOWN: tr("No se parece a ningún filtro conocido: elige uno, crea uno u omítelo.",
                                             "It does not look like any known filter: choose one, create one or skip it."),
                       }.get(d.status, ""))
        self.table.setItem(r, self.COL_STATUS, st)

        combo = QComboBox()
        combo.setMaxVisibleItems(24)
        self._populate_combo(combo, d)
        combo.currentIndexChanged.connect(lambda _i, row=r: self._update_info(row))
        self.table.setCellWidget(r, self.COL_COMBO, combo)
        self.combos.append(combo)
        btn = QPushButton(tr("Nuevo…", "New…"))
        btn.setToolTip(tr("Crear un filtro manual (tipo, λ central, ancho de banda, nota)",
                          "Create a manual filter (type, central λ, bandwidth, note)"))
        btn.clicked.connect(lambda _c=False, row=r: self._new_filter(row))
        self.table.setCellWidget(r, self.COL_NEW, btn)
        self.table.setItem(r, self.COL_INFO, QTableWidgetItem(""))
        self._update_info(r)

    def _populate_combo(self, combo: QComboBox, d, select: Optional[str] = None) -> None:
        combo.blockSignals(True)
        combo.clear()
        cand_ids = set()
        for c in d.candidates:
            if c.score < 0.4:
                continue
            combo.addItem(f"★ {_entry_label(c.entry)}   ({c.score:.0%} · {c.reason})", c.id)
            cand_ids.add(c.id)
        if combo.count():
            combo.insertSeparator(combo.count())
        combo.addItem(generic_text(), eq.GENERIC_FILTER_ID)
        groups = ((tr("Tus filtros", "Your filters"), [f for f in self.db.filters if f.get("user")]),
                  (tr("Productos", "Products"), sorted([f for f in self.db.filters if not f.get("user") and not f.get("generic")],
                                       key=lambda e: (e.get("manufacturer") or "", e.get("name") or ""))),
                  (tr("Genéricos", "Generic"), [f for f in self.db.filters if f.get("generic")]))
        for _title, entries in groups:
            if not entries:
                continue
            combo.insertSeparator(combo.count())
            for e in entries:
                if e.get("id") not in cand_ids:
                    combo.addItem(_entry_label(e), e.get("id"))
        target = select or d.current_id or eq.GENERIC_FILTER_ID
        idx = combo.findData(target)
        combo.setCurrentIndex(idx if idx >= 0 else combo.findData(eq.GENERIC_FILTER_ID))
        combo.blockSignals(False)

    def _update_info(self, r: int) -> None:
        fid = self.combos[r].currentData()
        e = None if fid == eq.GENERIC_FILTER_ID else self.db.filter_by_id(fid)
        it = self.table.item(r, self.COL_INFO)
        if it is not None:
            txt = describe_entry(e)
            it.setText(txt)
            it.setToolTip(txt + ("\n" + e["notes"] if e and e.get("notes") else ""))
            it.setForeground(QBrush(QColor(MUTED if e is None else "#d6d9de")))

    # -------------------------------------------------------------- acciones #
    def _new_filter(self, r: int) -> None:
        d = self.detected[r]
        dlg = NewFilterDialog(d.raw, self)
        if not dlg.exec() or not dlg.entry():
            return
        try:
            saved = self.db.add_user_filter(dlg.entry())
        except OSError as exc:
            QMessageBox.critical(self, self.windowTitle(), tr("No se pudo guardar user_filters.json:\n{exc}",
                                                              "Could not save user_filters.json:\n{exc}", exc=exc))
            return
        self.created.append(saved)
        for i, (combo, det) in enumerate(zip(self.combos, self.detected)):
            keep = saved["id"] if i == r else combo.currentData()
            self._populate_combo(combo, det, select=keep)
            self._update_info(i)

    def _all_generic(self) -> None:
        for combo, d in zip(self.combos, self.detected):
            if d.pending:
                combo.setCurrentIndex(combo.findData(eq.GENERIC_FILTER_ID))

    def selected_id(self, r: int) -> Optional[str]:
        return self.combos[r].currentData()

    def assignments(self) -> dict:
        """``{raw: id}`` a guardar: los pendientes, los ya confirmados y los que el usuario cambió."""
        out = {}
        for r, d in enumerate(self.detected):
            fid = self.selected_id(r)
            if not fid:
                continue
            if d.pending or d.status == fm.STATUS_CONFIRMED or fid != d.current_id:
                out[d.raw] = fid
        return out

    def summary_html(self) -> str:
        rows = []
        for r, d in enumerate(self.detected):
            fid = self.selected_id(r)
            e = self.db.filter_by_id(fid)
            rows.append(f"{html.escape(d.raw)} → {html.escape(_entry_label(e) if e else tr('genérico', 'generic'))}")
        return "<br>".join(rows)
