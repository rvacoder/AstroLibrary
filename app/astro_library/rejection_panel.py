"""
rejection_panel.py
==================

Panel de rechazo / aprobación (diálogo no modal):

* **Simple**: 5 niveles (Muy permisivo … Muy estricto) con vista previa de cuántas
  tomas rechazaría cada uno.
* **Avanzada**: equipo manual (focal, pixel, apertura, seeing, guiado), tabla de
  umbrales editable **por filtro** (al editar → "Personalizado"), estadística
  robusta de la sesión y contador en vivo por filtro.
* **Datos del equipo**: perfil deducido por filtro (con el origen de cada dato) y
  las tablas ``filters.json`` (+ ``user_filters.json``) / ``cameras.json`` con la fila
  detectada resaltada. Muestra si el perfil del filtro se usa y tiene el botón
  "Revisar / asignar filtros…" (callback ``review_filters`` de la ventana principal).

Nada se aplica a las tomas hasta pulsar **Aplicar** (señal ``applied``).
"""

from __future__ import annotations

import html
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QDoubleSpinBox,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QRadioButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from . import equipment as eq
from . import rejection as rj
from .i18n import tr

ACCENT = "#4c8dff"
WARN = "#ffb347"
MUTED = "#8a909b"
OK = "#5fd08a"
BAD = "#ff6b6b"
HILITE = QColor(45, 74, 128)
EDITED = QColor("#ffd479")

def thresh_cols() -> list[tuple[str, str, str, str]]:
    """Columnas de la tabla de umbrales: (clave, título, formato, ayuda), en el idioma actual."""
    return [
        ("ecc_max", tr("Ecc máx", "Ecc max"), ".2f",
         tr("Excentricidad máxima (capa del equipo, absoluta).", "Maximum eccentricity (equipment layer, absolute).")),
        ("fwhm_max_arcsec", tr("FWHM máx (″)", "FWHM max (″)"), ".2f",
         tr("FWHM máximo en segundos de arco = factor del nivel × FWHM esperado del equipo. "
            "Solo si hay escala (focal y pixel).",
            "Maximum FWHM in arcseconds = level factor × expected equipment FWHM. "
            "Only when there is a scale (focal length and pixel size).")),
        ("fwhm_max_x_median", tr("FWHM máx (×med)", "FWHM max (×med)"), ".2f",
         tr("Sin escala: FWHM máximo como factor sobre la mediana de la sesión.",
            "Without scale: maximum FWHM as a factor of the session median.")),
        ("k_fwhm", "k FWHM", ".2f", tr("Rechaza FWHM > mediana + k·σ (σ = MAD×1.4826).",
                                       "Rejects FWHM > median + k·σ (σ = MAD×1.4826).")),
        ("k_stars", tr("k estrellas", "k stars"), ".2f",
         tr("Rechaza estrellas < mediana − k·σ (nubes, velo, desenfoque).",
            "Rejects stars < median − k·σ (clouds, haze, defocus).")),
        ("k_bg", "k BG Rate", ".2f", tr("Rechaza BG Rate > mediana + k·σ.", "Rejects BG Rate > median + k·σ.")),
        ("bg_max_x_median", tr("BG máx (×med)", "BG max (×med)"), ".2f",
         tr("Tope de BG Rate como factor sobre la mediana (Luna, crepúsculo).",
            "BG Rate cap as a factor of the median (Moon, twilight).")),
        ("k_snr", "k SNR", ".2f",
         tr("Rechaza SNR mediana < mediana de la sesión − k·σ (y por debajo de SNR mín ×med).",
            "Rejects median SNR < session median − k·σ (and below SNR min ×med).")),
        ("snr_min_x_median", tr("SNR mín (×med)", "SNR min (×med)"), ".2f",
         tr("La SNR baja solo rechaza si además es < factor × mediana (nubes, velo; no una caída leve de transparencia).",
            "Low SNR only rejects if it is also < factor × median (clouds, haze; not a slight drop in transparency).")),
        ("k_ecc_std", tr("k desv. redondez", "k roundness std"), ".2f",
         tr("Rechaza desviación estándar de Ecc entre estrellas > mediana + k·σ (formas inconsistentes).",
            "Rejects the standard deviation of Ecc between stars > median + k·σ (inconsistent shapes).")),
        ("k_bg_noise", tr("k ruido fondo", "k bg noise"), ".2f",
         tr("Rechaza ruido del fondo (MAD) > mediana + k·σ.", "Rejects background noise (MAD) > median + k·σ.")),
        ("fwhm_min_x_median", tr("FWHM mín (×med)", "FWHM min (×med)"), ".2f",
         tr("Detección sospechosa: FWHM < factor × mediana (nubes / píxeles calientes).",
            "Suspicious detection: FWHM < factor × median (clouds / hot pixels).")),
    ]


def _fmt(v, f=".2f", dash="—") -> str:
    return dash if v is None else format(v, f)


def _ro_item(text: str, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    if tip:
        it.setToolTip(tip)
    return it


def _table(cols: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(24)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setShowGrid(False)
    t.setWordWrap(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setHighlightSections(False)
    return t


class RejectionPanel(QDialog):
    applied = Signal(object)          # RejectionConfig

    def __init__(self, frames_provider: Callable[[], list], config: rj.RejectionConfig, parent=None,
                 review_filters: Optional[Callable[[], None]] = None,
                 edit_optics: Optional[Callable[[], None]] = None):
        super().__init__(parent)
        self._review_filters = review_filters
        self._edit_optics = edit_optics
        self._modes: dict = {}
        self._notes: dict = {}
        self.setWindowTitle(tr("Panel de rechazo", "Rejection panel"))
        self.setModal(False)
        self.resize(1180, 720)
        self._frames = frames_provider
        self._applied_cfg = config.copy()
        self.cfg = config.copy()
        self._loading = False
        self._profiles: dict = {}
        self._thresholds: dict = {}
        self._filters_order: list[str] = []

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._recompute)

        self.setStyleSheet(
            "QRadioButton::indicator { width: 12px; height: 12px; border-radius: 7px; border: 2px solid #8a909b;"
            " background: #22262e; }"
            f"QRadioButton::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}"
            "QCheckBox::indicator { width: 13px; height: 13px; border-radius: 3px; border: 1px solid #8a909b;"
            " background: #22262e; }"
            f"QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        self.warn_label = QLabel()
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet(f"color:{WARN}; background:#2b2214; border:1px solid #5a4520;"
                                      "border-radius:6px; padding:6px;")
        self.warn_label.hide()
        lay.addWidget(self.warn_label)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_simple(), tr("Simple", "Simple"))
        self.tabs.addTab(self._build_advanced(), tr("Avanzada", "Advanced"))
        self.tabs.addTab(self._build_equipment(), tr("Datos del equipo", "Equipment data"))
        lay.addWidget(self.tabs, 1)

        note = QLabel(tr("Los rechazos son relativos al conjunto: al quitar las peores tomas el umbral se aprieta. "
                         "Repite borrar y analizar hasta que los rechazos sean muy pocos.",
                         "Rejections are relative to the set: removing the worst frames tightens the threshold. "
                         "Repeat deleting and analyzing until there are very few rejections."))
        note.setWordWrap(True)
        note.setObjectName("muted")
        lay.addWidget(note)

        bottom = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.RichText)
        self.btn_apply = QPushButton(tr("Aplicar", "Apply"))
        self.btn_apply.setObjectName("primary")
        self.btn_close = QPushButton(tr("Cerrar", "Close"))
        self.btn_apply.clicked.connect(self._apply)
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.btn_apply)
        bottom.addWidget(self.btn_close)
        lay.addLayout(bottom)

        self.refresh(reset_config=None)

    # ---------------------------------------------------------- Simple #
    def _build_simple(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        intro = QLabel(tr("Elige cuánto filtrar. Los límites se calculan con tu equipo (escala, filtro, cámara) "
                          "y se refinan con la estadística robusta de cada filtro de la sesión. "
                          "Nada cambia hasta pulsar <b>Aplicar</b>.",
                          "Choose how much to filter. Limits are computed from your equipment (scale, filter, "
                          "camera) and refined with the robust statistics of each filter in the session. "
                          "Nothing changes until you press <b>Apply</b>."))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        lay.addWidget(intro)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        self.level_group = QButtonGroup(self)
        self.level_preview: list[QLabel] = []
        self.level_detail: list[QLabel] = []
        help_texts = rj.level_help()
        for i, name in enumerate(rj.level_names()):
            rb = QRadioButton(name)
            f = rb.font()
            f.setBold(True)
            rb.setFont(f)
            self.level_group.addButton(rb, i)
            desc = QLabel(help_texts[i])
            desc.setObjectName("muted")
            desc.setWordWrap(True)
            detail = QLabel()
            detail.setObjectName("muted")
            prev = QLabel("—")
            prev.setMinimumWidth(220)
            prev.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(rb, i * 2, 0)
            grid.addWidget(desc, i * 2, 1)
            grid.addWidget(prev, i * 2, 2)
            grid.addWidget(detail, i * 2 + 1, 1, 1, 2)
            self.level_preview.append(prev)
            self.level_detail.append(detail)
        self.custom_label = QLabel()
        self.custom_label.setStyleSheet(f"color:{EDITED.name()};")
        grid.addWidget(self.custom_label, 10, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        self.level_group.idClicked.connect(self._on_level)
        return w

    # -------------------------------------------------------- Avanzada #
    def _spin(self, lo, hi, dec, step, suffix="", auto=True) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(dec)
        s.setSingleStep(step)
        if suffix:
            s.setSuffix(suffix)
        if auto:
            s.setSpecialValueText(tr("auto (header / tabla)", "auto (header / table)"))
        s.setKeyboardTracking(False)
        s.setMinimumWidth(170)
        return s

    def _build_advanced(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        eqbox = QFrame()
        eqbox.setObjectName("panel")
        form_row = QHBoxLayout(eqbox)
        f1, f2 = QFormLayout(), QFormLayout()
        self.sp_focal = self._spin(0, 20000, 0, 10, " mm")
        self.sp_pixel = self._spin(0, 30, 2, 0.01, " µm")
        self.sp_pixel.setToolTip(tr("Tamaño físico del pixel del sensor SIN binning (se multiplica por XBINNING).",
                                    "Physical pixel size of the sensor WITHOUT binning (multiplied by XBINNING)."))
        self.sp_aperture = self._spin(0, 2000, 0, 5, " mm")
        self.sp_aperture.setToolTip(tr("Opcional: añade el límite de difracción (1.025 λ/D) al FWHM esperado.",
                                       "Optional: adds the diffraction limit (1.025 λ/D) to the expected FWHM."))
        self.sp_seeing = self._spin(0.5, 10, 1, 0.1, " ″", auto=False)
        self.sp_seeing.setToolTip(tr("FWHM del seeing típico de tu sitio a 500 nm. Se escala a la λ de cada filtro (λ^-0.2).",
                                     "Typical seeing FWHM at your site at 500 nm. Scaled to each filter's λ (λ^-0.2)."))
        self.sp_guide = self._spin(0, 5, 2, 0.05, " ″ RMS", auto=False)
        self.sp_guide.setToolTip(tr("Error de guiado / seguimiento típico (RMS total). Suma 2.355×RMS al FWHM esperado.",
                                    "Typical guiding / tracking error (total RMS). Adds 2.355×RMS to the expected FWHM."))
        f1.addRow(tr("Focal", "Focal length"), self.sp_focal)
        f1.addRow(tr("Pixel (sin binning)", "Pixel (no binning)"), self.sp_pixel)
        f1.addRow(tr("Apertura", "Aperture"), self.sp_aperture)
        f2.addRow(tr("Seeing típico (500 nm)", "Typical seeing (500 nm)"), self.sp_seeing)
        f2.addRow(tr("Guiado típico", "Typical guiding"), self.sp_guide)
        self.chk_pier = QCheckBox(tr("Compensar Ecc por lado de la montura (PIERSIDE)",
                                     "Compensate Ecc per mount side (PIERSIDE)"))
        self.chk_pier.setToolTip(tr("Si un lado del meridiano tiene Ecc mediana peor, su límite sube esa diferencia. "
                                    "Útil si sabes que es mecánico y no quieres perder ese lado.",
                                    "If one side of the meridian has a worse median Ecc, its limit is raised by that "
                                    "difference. Useful if you know it is mechanical and do not want to lose that side."))
        f2.addRow("", self.chk_pier)
        form_row.addLayout(f1)
        form_row.addSpacing(24)
        form_row.addLayout(f2)
        form_row.addStretch(1)
        self.btn_reset_level = QPushButton(tr("Restablecer umbrales al nivel", "Reset thresholds to the level"))
        self.btn_reset_level.clicked.connect(self._reset_overrides)
        form_row.addWidget(self.btn_reset_level, 0, Qt.AlignBottom)
        lay.addWidget(eqbox)
        for sp in (self.sp_focal, self.sp_pixel, self.sp_aperture, self.sp_seeing, self.sp_guide):
            sp.valueChanged.connect(self._on_manual_changed)
        self.chk_pier.toggled.connect(self._on_manual_changed)

        split = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(tr("<b>Umbrales por filtro</b> · doble clic para editar (pasa a Personalizado) · "
                        "<span style='color:{c}'>amarillo</span> = editado a mano",
                        "<b>Thresholds per filter</b> · double-click to edit (switches to Custom) · "
                        "<span style='color:{c}'>yellow</span> = edited by hand", c=EDITED.name()))
        tl.addWidget(lbl)
        self._thresh_cols = thresh_cols()
        cols = [tr("Filtro", "Filter"), tr("Tomas", "Frames")] + [c[1] for c in self._thresh_cols] \
            + [tr("Rechazaría", "Would reject")]
        self.t_thr = _table(cols)
        self.t_thr.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.t_thr.setSelectionBehavior(QAbstractItemView.SelectItems)
        for i, c in enumerate(self._thresh_cols):
            self.t_thr.horizontalHeaderItem(i + 2).setToolTip(c[3])
        self.t_thr.itemChanged.connect(self._on_thr_edited)
        tl.addWidget(self.t_thr)
        split.addWidget(top)

        bot = QWidget()
        bl = QVBoxLayout(bot)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(QLabel(tr("<b>Estadística robusta de la sesión</b> (2ª capa, por filtro: mediana ± σ, σ = MAD×1.4826)",
                               "<b>Robust session statistics</b> (2nd layer, per filter: median ± σ, σ = MAD×1.4826)")))
        self.t_stats = _table([tr("Filtro", "Filter"), tr("Analizadas", "Analyzed"), tr("Ecc (mediana)", "Ecc (median)"),
                               tr("Ecc Este / Oeste", "Ecc East / West"), tr("Desv. redondez", "Roundness std"),
                               "FWHM (px)", "FWHM (″)", tr("FWHM esperado (″)", "Expected FWHM (″)"), "SNR",
                               tr("Estrellas", "Stars"), tr("BG Rate / Fondo", "BG Rate / Background"),
                               tr("Ruido fondo (MAD)", "Bg noise (MAD)")])
        self.t_stats.setEditTriggers(QAbstractItemView.NoEditTriggers)
        bl.addWidget(self.t_stats)
        split.addWidget(bot)
        split.setSizes([300, 220])
        lay.addWidget(split, 1)
        return w

    # ------------------------------------------------- Datos del equipo #
    def _build_equipment(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        note = QLabel(tr("Filtro y cámara son parámetros más del cálculo. Prioridad de cada dato: "
                         "<b>manual &gt; header del FITS &gt; tabla &gt; valor por defecto</b>. "
                         "Tablas locales (<code>data/filters.json</code>, <code>data/cameras.json</code>), sin internet. "
                         "Pasa el ratón sobre una fila para ver notas, campos por verificar y fuentes.",
                         "Filter and camera are just more parameters of the calculation. Priority of each value: "
                         "<b>manual &gt; FITS header &gt; table &gt; default value</b>. "
                         "Local tables (<code>data/filters.json</code>, <code>data/cameras.json</code>), no internet. "
                         "Hover over a row to see notes, fields to verify and sources."))
        note.setWordWrap(True)
        note.setObjectName("muted")
        lay.addWidget(note)
        frow = QHBoxLayout()
        self.filter_state = QLabel()
        self.filter_state.setWordWrap(True)
        self.filter_state.setTextFormat(Qt.RichText)
        self.btn_review = QPushButton(tr("Revisar / asignar filtros…", "Review / assign filters…"))
        self.btn_review.setToolTip(tr("Confirmar o cambiar el filtro de cada nombre del header FILTER, "
                                      "crear uno manual u omitirlo (valores genéricos)",
                                      "Confirm or change the filter of each FILTER header name, "
                                      "create a manual one or skip it (generic values)"))
        self.btn_review.clicked.connect(lambda: self._review_filters and self._review_filters())
        self.btn_review.setEnabled(self._review_filters is not None)
        self.btn_optics = QPushButton(tr("Corrector / región central…", "Corrector / central region…"))
        self.btn_optics.setToolTip(tr("Coma de campo: ¿el equipo lleva corrector o reductor? y tamaño de la "
                                      "región central donde se mide la calidad",
                                      "Field coma: does the setup have a corrector or reducer? and size of the "
                                      "central region where quality is measured"))
        self.btn_optics.clicked.connect(lambda: self._edit_optics and self._edit_optics())
        self.btn_optics.setEnabled(self._edit_optics is not None)
        frow.addWidget(self.filter_state, 1)
        frow.addWidget(self.btn_review)
        frow.addWidget(self.btn_optics)
        lay.addLayout(frow)
        split = QSplitter(Qt.Vertical)
        self.eq_browser = QTextBrowser()
        self.eq_browser.setOpenExternalLinks(False)
        split.addWidget(self.eq_browser)
        inner = QTabWidget()
        self.eq_inner_tabs = inner
        self.t_filters = _table(["Id", tr("Nombre", "Name"), tr("Fabricante", "Manufacturer"), tr("Tipo", "Type"),
                                 tr("Canal", "Channel"), tr("Bandas (nm)", "Bands (nm)"), tr("Ancho total", "Total width"),
                                 tr("Verificación", "Verification"), tr("Alias", "Aliases")])
        self.t_cameras = _table(["Id", tr("Fabricante", "Manufacturer"), tr("Modelo", "Model"), "Sensor", "Color",
                                 tr("Pixel (µm)", "Pixel (µm)"), tr("Resolución", "Resolution"),
                                 tr("Ruido lectura (e-)", "Read noise (e-)"), tr("Pozo (e-)", "Full well (e-)"), "Bits",
                                 tr("QE pico", "Peak QE"), tr("Ganancia ref.", "Ref. gain"),
                                 tr("Verificación", "Verification")])
        for t in (self.t_filters, self.t_cameras):
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        db = eq.get_db()
        inner.addTab(self.t_filters, tr("Filtros ({n})", "Filters ({n})", n=len(db.filters)))
        inner.addTab(self.t_cameras, tr("Cámaras ({n})", "Cameras ({n})", n=len(db.cameras)))
        split.addWidget(inner)
        split.setSizes([300, 320])
        lay.addWidget(split, 1)
        return w

    # ------------------------------------------------------------ datos #
    def refresh(self, reset_config: Optional[rj.RejectionConfig] = None) -> None:
        """Recarga todo (tomas nuevas, análisis terminado o config aplicada desde fuera)."""
        if reset_config is not None:
            self._applied_cfg = reset_config.copy()
            self.cfg = reset_config.copy()
        self._loading = True
        try:
            m = self.cfg.manual
            self.sp_focal.setValue(m.get("focal_mm") or 0)
            self.sp_pixel.setValue(m.get("pixel_um") or 0)
            self.sp_aperture.setValue(m.get("aperture_mm") or 0)
            self.sp_seeing.setValue(m.get("seeing_arcsec") or eq.DEFAULT_SEEING_ARCSEC)
            g = m.get("guide_rms_arcsec")
            self.sp_guide.setValue(eq.DEFAULT_GUIDE_RMS_ARCSEC if g is None else g)
            self.chk_pier.setChecked(self.cfg.pierside_ecc)
        finally:
            self._loading = False
        self._recompute()

    def _schedule(self) -> None:
        self._timer.start()

    def _recompute(self) -> None:
        frames = self._frames()
        self._profiles, self._thresholds = rj.resolve(frames, self.cfg)
        self._filters_order = sorted(self._profiles)
        self._modes = rj.field_modes(frames, self._profiles)
        self._notes = {}
        result = rj.evaluate(frames, self._thresholds, self._profiles, self.cfg.pierside_ecc,
                             modes=self._modes, notes=self._notes)
        counts = rj.count_by_filter(frames, result)
        self._fill_simple(frames)
        self._fill_thresholds(frames, counts)
        self._fill_stats(frames)
        self._fill_equipment()
        self._fill_summary(counts)

    # ----------------------------------------------------------- relleno #
    def _fill_simple(self, frames) -> None:
        btn = self.level_group.button(self.cfg.level)
        if btn:
            btn.setChecked(True)
        self.custom_label.setText(
            tr("● Personalizado: hay umbrales editados a mano en Avanzada (base {base}). "
               "Elegir un nivel aquí los descarta.",
               "● Custom: there are thresholds edited by hand in Advanced (base {base}). "
               "Choosing a level here discards them.", base=rj.level_names()[self.cfg.level])
            if self.cfg.custom else "")
        analyzed = [f for f in frames if f.analyzed]
        main_filter = max(self._profiles, key=lambda k: self._profiles[k].n_frames) if self._profiles else None
        for i in range(5):
            if analyzed:
                res = rj.run(frames, self.cfg, level=i, with_overrides=False)
                n_rej = sum(1 for v in res.values() if v)
                pct = 100.0 * n_rej / max(1, len(res))
                self.level_preview[i].setText(tr("rechazaría <b>{r}</b> de {n} ({p:.0f} %)",
                                                 "would reject <b>{r}</b> of {n} ({p:.0f} %)",
                                                 r=n_rej, n=len(res), p=pct))
            else:
                self.level_preview[i].setText("<span style='color:%s'>%s</span>"
                                              % (MUTED, tr("sin análisis", "not analyzed")))
            if main_filter:
                t = rj.level_thresholds(self._profiles[main_filter], i)
                fw = (f"FWHM ≤ {t.fwhm_max_arcsec:.1f}″" if t.fwhm_max_arcsec
                      else tr("FWHM ≤ {k:.2f}×mediana", "FWHM ≤ {k:.2f}×median", k=t.fwhm_max_x_median))
                self.level_detail[i].setText(tr("{f}: Ecc ≤ {e:.2f} · {fw} · {k:g}σ · BG ≤ {bg:g}×mediana",
                                                "{f}: Ecc ≤ {e:.2f} · {fw} · {k:g}σ · BG ≤ {bg:g}×median",
                                                f=main_filter, e=t.ecc_max, fw=fw, k=t.k_fwhm,
                                                bg=t.bg_max_x_median))
            else:
                self.level_detail[i].setText("")

    def _fill_thresholds(self, frames, counts) -> None:
        self._loading = True
        try:
            t = self.t_thr
            t.setRowCount(len(self._filters_order))
            for r, name in enumerate(self._filters_order):
                prof = self._profiles[name]
                th = self._thresholds[name]
                ov = self.cfg.overrides.get(name, {})
                t.setItem(r, 0, _ro_item(name, f"{prof.filter_type_label} · λ {prof.wavelength_nm.value:g} nm"))
                t.setItem(r, 1, _ro_item(str(prof.n_frames)))
                for c, (key, _title, fmt, tip) in enumerate(self._thresh_cols):
                    val = getattr(th, key)
                    it = QTableWidgetItem(_fmt(val, fmt))
                    it.setData(Qt.UserRole, key)
                    it.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
                    editable = True
                    tip_txt = tip
                    if key == "fwhm_max_arcsec":
                        if not prof.has_scale:
                            editable = False
                            tip_txt = tr("Sin escala (falta focal o pixel): se usa FWHM máx (×med). "
                                         "Introduce focal/pixel arriba.",
                                         "No scale (focal length or pixel size missing): FWHM max (×med) is "
                                         "used. Enter focal length/pixel size above.")
                        elif val:
                            tip_txt += tr("\n= {px:.2f} px del sensor · {x:.2f} × FWHM esperado ({e:.2f}″)",
                                          "\n= {px:.2f} sensor px · {x:.2f} × expected FWHM ({e:.2f}″)",
                                          px=val / prof.scale, x=val / prof.expected_fwhm_arcsec,
                                          e=prof.expected_fwhm_arcsec)
                    if key == "fwhm_max_x_median" and prof.has_scale:
                        it.setForeground(QBrush(QColor(MUTED)))
                        tip_txt += tr("\nCon escala se usa FWHM máx (″); este valor queda como respaldo.",
                                      "\nWith a scale FWHM max (″) is used; this value is kept as a fallback.")
                    if key in ov:
                        it.setForeground(QBrush(EDITED))
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                        tip_txt += tr("\nEditado a mano.", "\nEdited by hand.")
                    flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if editable:
                        flags |= Qt.ItemIsEditable
                    it.setFlags(flags)
                    it.setToolTip(tip_txt)
                    t.setItem(r, c + 2, it)
                rej, tot = counts.get(name, (0, 0))
                txt = f"{rej} / {tot} ({100.0 * rej / tot:.0f} %)" if tot else tr("sin análisis", "not analyzed")
                it = _ro_item(txt, tr("Con la configuración actual, antes de aplicarla",
                                      "With the current settings, before applying them"))
                it.setForeground(QBrush(QColor(BAD if rej else OK)) if tot else QBrush(QColor(MUTED)))
                t.setItem(r, len(self._thresh_cols) + 2, it)
        finally:
            self._loading = False

    def _fill_stats(self, frames) -> None:
        groups = rj.group_by_filter(frames)
        t = self.t_stats
        t.setRowCount(len(self._filters_order))

        def ms(s: Optional[rj.Stat], fmt=".2f") -> str:
            return "—" if s is None else f"{format(s.median, fmt)} ± {format(s.sigma, fmt)}"

        for r, name in enumerate(self._filters_order):
            prof = self._profiles[name]
            st = rj.session_stats(groups.get(name, []), prof)
            side = st.ecc_by_side or {}
            sides = " / ".join(f"{side[s].median:.2f} ({side[s].n})" if s in side else "—" for s in ("E", "W"))
            fwhm_arc = (f"{st.fwhm.median * prof.scale:.2f}" if (st.fwhm and prof.scale) else "—")
            cells = [name, f"{st.n_analyzed}" + ("" if st.enough or not st.n_analyzed else tr(" (pocas)", " (few)")),
                     ms(st.ecc), sides, ms(st.ecc_std, ".3f"), ms(st.fwhm), fwhm_arc,
                     f"{prof.expected_fwhm_arcsec:.2f}", ms(st.snr, ".0f"), ms(st.stars, ".0f"),
                     ms(st.bg) + ("" if st.bg_is_rate or not st.bg else " ADU"), ms(st.bg_noise, ".1f")]
            for c, txt in enumerate(cells):
                it = _ro_item(txt)
                if c:
                    it.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
                t.setItem(r, c, it)
            t.item(r, 1).setToolTip(tr("La 2ª capa necesita ≥ {n} tomas analizadas por filtro; con menos solo se "
                                       "aplican los límites del equipo.",
                                       "The 2nd layer needs ≥ {n} analyzed frames per filter; with fewer only the "
                                       "equipment limits apply.", n=rj.MIN_GROUP_SIZE))
            t.item(r, 3).setToolTip(tr("Ecc mediana por PIERSIDE (número de tomas). Una diferencia grande "
                                       "apunta a balance, flexión o guiado distinto a cada lado.",
                                       "Median Ecc per PIERSIDE (number of frames). A large difference "
                                       "points to balance, flexure or different guiding on each side."))
            t.item(r, 7).setToolTip(" + ".join(f"{k} {v:.2f}″" for k, v in prof.fwhm_terms().items())
                                    + tr(" (en cuadratura)", " (in quadrature)"))

    def _fill_equipment(self) -> None:
        db = eq.get_db()
        det_filters = {p.filter_entry.get("id") for p in self._profiles.values() if p.filter_entry}
        det_cams = {p.camera_entry.get("id") for p in self._profiles.values() if p.camera_entry}

        # --- perfil por filtro (HTML) ---
        def row(label, value, origin=""):
            o = f"<span style='color:{MUTED}'> · {html.escape(origin)}</span>" if origin else ""
            return f"<tr><td style='color:{MUTED}; padding-right:14px'>{label}</td><td>{value}{o}</td></tr>"

        fs = eq.get_filter_settings()
        n_user = sum(1 for f in db.filters if f.get("user"))
        self.eq_inner_tabs.setTabText(0, tr("Filtros ({n}, {u} tuyos)", "Filters ({n}, {u} yours)", n=len(db.filters),
                                            u=n_user) if n_user else tr("Filtros ({n})", "Filters ({n})", n=len(db.filters)))
        if fs.use_filter:
            omitted = [n for n, p in self._profiles.items() if not p.filter_used]
            st = tr("<b style='color:{c}'>● Perfil del filtro EN USO</b>: λ, ancho de banda y tipo de cada filtro "
                    "ajustan los límites.",
                    "<b style='color:{c}'>● Filter profile IN USE</b>: λ, bandwidth and type of each filter "
                    "adjust the limits.", c=OK)
            if omitted:
                st += tr(" <span style='color:{c}'>Omitidos (genéricos): {f}.</span>",
                         " <span style='color:{c}'>Skipped (generic): {f}.</span>", c=MUTED,
                         f=html.escape(", ".join(omitted)))
        else:
            st = tr("<b style='color:{c}'>○ Perfil del filtro NO USADO</b>: límites con valores genéricos "
                    "(λ 550 nm, tipo según OSC/mono). Actívalo con la casilla <i>Usar perfil del filtro</i> "
                    "de la barra superior.",
                    "<b style='color:{c}'>○ Filter profile NOT USED</b>: limits with generic values "
                    "(λ 550 nm, type by OSC/mono). Enable it with the <i>Use filter profile</i> checkbox "
                    "in the top bar.", c=WARN)
        self.filter_state.setText(st)

        parts = []
        if db.errors:
            parts.append(f"<p style='color:{BAD}'>" + "<br>".join(map(html.escape, db.errors)) + "</p>")
        if not self._profiles:
            parts.append(f"<p style='color:{MUTED}'>"
                         + tr("Abre una carpeta para ver el equipo detectado.", "Open a folder to see the detected equipment.")
                         + "</p>")
        for name in self._filters_order:
            p = self._profiles[name]
            fe, ce = p.filter_entry or {}, p.camera_entry or {}
            ver_f = eq.verification_labels().get(fe.get("verification"), fe.get("verification") or "")
            ver_c = eq.verification_labels().get(ce.get("verification"), ce.get("verification") or "")
            rows = [
                row("FILTER (header)", html.escape(str(p.filter_raw or "—"))),
                row(tr("Perfil del filtro", "Filter profile"),
                    (f"<span style='color:{OK}'>" + tr("en uso", "in use") + "</span>" if p.filter_used else
                     f"<span style='color:{WARN}'>" + tr("no usado · valores genéricos", "not used · generic values")
                     + "</span>"),
                    p.filter_how if p.filter_skipped else ""),
                row(tr("Filtro en tabla", "Filter in table"), (html.escape(eq.filter_display_name(fe) if fe else tr("no encontrado", "not found")) +
                    (f" <i>[{ver_f}]</i>" if ver_f else "")) if p.filter_used else "—", p.filter_how),
                row(tr("Tipo", "Type"), p.filter_type_label),
                row(tr("λ efectiva", "Effective λ"), f"{p.wavelength_nm.value:g} nm", p.wavelength_nm.origin),
                row(tr("Ancho de banda total", "Total bandwidth"), _fmt(p.bandwidth_nm, "g") + (" nm" if p.bandwidth_nm else ""),
                    "filters.json" if p.bandwidth_nm else tr("no publicado", "not published")),
                row("INSTRUME", html.escape(str(p.instrume or "—"))),
                row(tr("Cámara en tabla", "Camera in table"),
                    html.escape(f"{ce.get('manufacturer', '')} {ce.get('model', tr('no encontrada', 'not found'))}")
                    + (f" <i>[{ver_c}]</i>" if ver_c else ""), p.camera_how),
                row(tr("Sensor / tipo", "Sensor / type"),
                    html.escape(f"{ce.get('sensor') or '—'} · {'OSC (color)' if p.is_osc else 'mono'}"),
                    tr("BAYERPAT del header", "BAYERPAT from the header") if p.is_osc else ""),
                row(tr("Telescopio / Lente", "Telescope / Lens"), html.escape(str(p.telescope or "—"))),
                row(tr("Focal", "Focal length"), _fmt(p.focal_mm.value, ".0f") + (" mm" if p.focal_mm else ""),
                    p.focal_mm.origin or tr("falta", "missing")),
                row(tr("Pixel efectivo", "Effective pixel"), _fmt(p.pixel_um.value, ".2f") + (" µm" if p.pixel_um else ""),
                    p.pixel_um.origin or tr("falta", "missing")),
                row("Binning", str(p.binning), "header"),
                row(tr("Escala", "Scale"), (f"{p.scale:.3f} ″/px" if p.scale else
                                            f"<span style='color:{WARN}'>"
                                            + tr("sin escala: evaluación en píxeles", "no scale: evaluation in pixels")
                                            + "</span>"),
                    tr("206.265 × pixel ÷ focal", "206.265 × pixel ÷ focal length") if p.scale else ""),
                row(tr("Apertura / f", "Aperture / f"), (_fmt(p.aperture_mm.value, ".0f") + " mm" if p.aperture_mm else "—")
                    + (f" · f/{p.f_ratio:.1f}" if p.f_ratio else ""),
                    p.aperture_mm.origin or tr("opcional (Avanzada)", "optional (Advanced)")),
                row(tr("Seeing a λ", "Seeing at λ"), f"{p.seeing_at_lambda:.2f}″",
                    tr("{s:g}″ a 500 nm × (λ/500)^-0.2", "{s:g}″ at 500 nm × (λ/500)^-0.2", s=p.seeing_arcsec)),
                row(tr("Límite de difracción", "Diffraction limit"),
                    (f"{p.diffraction_arcsec:.2f}″" if p.diffraction_arcsec else "—"),
                    "1.025 λ/D" if p.diffraction_arcsec else tr("sin apertura", "no aperture")),
                row(tr("FWHM esperado", "Expected FWHM"), f"<b>{p.expected_fwhm_arcsec:.2f}″</b>"
                    + (f" = {p.expected_fwhm_px:.2f} px" if p.expected_fwhm_px else ""),
                    " + ".join(f"{k} {v:.2f}" for k, v in p.fwhm_terms().items()) + tr(" (cuadratura)", " (quadrature)")
                    + (tr("; elevado al mínimo medible {px:g} px (físico {ph:.2f}″)",
                          "; raised to the measurable minimum {px:g} px (physical {ph:.2f}″)",
                          px=eq.MEASURE_FLOOR_PX, ph=p.physical_fwhm_arcsec)
                       if p.floor_applies else "")),
                row(tr("Muestreo", "Sampling"), html.escape(p.sampling_label),
                    tr("superpíxel 2×2 en OSC", "2×2 superpixel in OSC") if p.is_osc else ""),
                row(tr("GAIN (ajuste)", "GAIN (setting)"), _fmt(p.gain_setting, "g"), "header"),
                row(tr("Ganancia", "Gain"), _fmt(p.e_per_adu.value, ".3f") + (" e-/ADU" if p.e_per_adu else ""),
                    p.e_per_adu.origin or tr("desconocida: SNR solo con ruido de fondo",
                                             "unknown: SNR with background noise only")),
                row(tr("Ruido de lectura", "Read noise"), _fmt(p.read_noise_e.value, ".2f") + (" e-" if p.read_noise_e else "")
                    + (f" = {p.read_noise_adu:.1f} ADU" if p.read_noise_adu else ""),
                    p.read_noise_e.origin or tr("desconocido", "unknown")),
                row(tr("Pozo", "Full well"), _fmt(p.full_well_e.value, ",.0f") + (" e-" if p.full_well_e else ""),
                    p.full_well_e.origin),
            ]
            fm_ = self._modes.get(name)
            if fm_ is not None:
                rows.append(row(tr("Campo", "Field"), html.escape(fm_.diagnosis.describe()),
                                (tr("medido en el {p} % central", "measured in the central {p} %", p=fm_.central_pct)
                                 if fm_.central_pct else tr("imagen completa", "full image"))
                                + {True: tr(" · con corrector", " · with corrector"),
                                   False: tr(" · sin corrector", " · without corrector"), None: ""}[fm_.corrector]))
            warn = "".join(f"<li style='color:{WARN}'>{html.escape(x)}</li>"
                           for x in list(p.warnings) + list(self._notes.get(name, [])))
            pend = (fe.get("pending") or []) + (ce.get("pending") or [])
            pend_html = ("<p style='color:%s'>%s %s</p>" %
                         (MUTED, tr("Por verificar en tablas:", "To verify in tables:"),
                          html.escape("; ".join(pend)))) if pend else ""
            parts.append(f"<h3 style='color:{ACCENT}'>{html.escape(name)} · "
                         + tr("{n} tomas", "{n} frames", n=p.n_frames) + "</h3>"
                         f"<table cellspacing=0 cellpadding=2>{''.join(rows)}</table>"
                         + (f"<ul>{warn}</ul>" if warn else "") + pend_html)
        self.eq_browser.setHtml("".join(parts))

        # --- tablas completas ---
        self._fill_filter_table(db, det_filters)
        self._fill_camera_table(db, det_cams)

    def _hl(self, table: QTableWidget, r: int, on: bool) -> None:
        if not on:
            return
        for c in range(table.columnCount()):
            it = table.item(r, c)
            if it:
                it.setBackground(QBrush(HILITE))
                f = it.font()
                f.setBold(True)
                it.setFont(f)

    @staticmethod
    def _tip(e: dict, extra: str = "") -> str:
        lines = []
        if extra:
            lines.append(extra)
        if e.get("notes"):
            lines.append(e["notes"])
        eff = e.get("effects") or {}
        for k in ("background", "seeing", "stars", "rejection_hint"):
            if eff.get(k):
                lines.append(f"{k}: {eff[k]}")
        if e.get("pending"):
            lines.append(tr("Por verificar: ", "To verify: ") + "; ".join(e["pending"]))
        if e.get("sources"):
            lines.append(tr("Fuentes: ", "Sources: ") + "  ".join(e["sources"]))
        return "\n".join(lines)

    def _fill_filter_table(self, db, detected: set) -> None:
        t = self.t_filters
        rows = sorted(db.filters, key=lambda e: (e.get("id") not in detected, not e.get("generic"), e.get("id", "")))
        t.setRowCount(len(rows))
        for r, e in enumerate(rows):
            bands = []
            for b in e.get("bands", []):
                s = b.get("line", "")
                if b.get("cwl_nm"):
                    s += f" {b['cwl_nm']:g}"
                elif b.get("range_nm"):
                    s += f" {b['range_nm'][0]}–{b['range_nm'][1]}"
                if b.get("fwhm_nm"):
                    s += f"/{b['fwhm_nm']:g}"
                bands.append(s)
            ver = e.get("verification")
            cells = [e.get("id", ""), eq.filter_display_name(e),
                     tr("tuyo (user_filters.json)", "yours (user_filters.json)") if e.get("user")
                     else (e.get("manufacturer") or tr("genérico", "generic")),
                     eq.filter_type_labels().get(e.get("type"), e.get("type") or ""), e.get("channel") or "",
                     ", ".join(bands), _fmt(e.get("total_bandwidth_nm"), "g"),
                     eq.verification_labels().get(ver, ver or ""), ", ".join(e.get("aliases", [])[:6])]
            tip = self._tip(e, tr("★ Detectado en tus tomas", "★ Detected in your frames") if e.get("id") in detected else "")
            for c, txt in enumerate(cells):
                it = _ro_item(str(txt), tip)
                if c == 7 and ver == "por_verificar":
                    it.setForeground(QBrush(QColor(WARN)))
                t.setItem(r, c, it)
            self._hl(t, r, e.get("id") in detected)

    def _fill_camera_table(self, db, detected: set) -> None:
        t = self.t_cameras
        rows = sorted(db.cameras, key=lambda e: (e.get("id") not in detected, e.get("manufacturer", ""), e.get("model", "")))
        t.setRowCount(len(rows))
        for r, e in enumerate(rows):
            rn = e.get("read_noise_e") or {}
            rn_txt = (f"{rn.get('min'):g}–{rn.get('max'):g}" if rn.get("min") is not None and rn.get("max") is not None
                      else _fmt(rn.get("min"), "g"))
            ref = e.get("reference_gain") or {}
            ref_txt = ""
            if ref:
                ref_txt = f"{ref.get('mode') or ''} g{ref.get('gain')}"
                if ref.get("e_per_adu"):
                    ref_txt += f" · {ref['e_per_adu']:g} e-/ADU"
                if ref.get("read_noise_e"):
                    ref_txt += f" · {ref['read_noise_e']:g} e-"
            res = e.get("resolution") or []
            ver = e.get("verification")
            cells = [e.get("id", ""), e.get("manufacturer", ""), e.get("model", ""), e.get("sensor") or "",
                     (e.get("color") or "").upper(), _fmt(e.get("pixel_um"), "g"),
                     f"{res[0]}×{res[1]}" if len(res) == 2 else "—", rn_txt, _fmt(e.get("full_well_e"), ",.0f"),
                     _fmt(e.get("adc_bits"), "d"), _fmt(e.get("peak_qe_pct"), "g"), ref_txt,
                     eq.verification_labels().get(ver, ver or "")]
            tip = self._tip(e, tr("★ Detectada en tus tomas", "★ Detected in your frames") if e.get("id") in detected else "")
            for c, txt in enumerate(cells):
                it = _ro_item(str(txt), tip)
                if c == 12 and ver == "por_verificar":
                    it.setForeground(QBrush(QColor(WARN)))
                t.setItem(r, c, it)
            self._hl(t, r, e.get("id") in detected)

    def _fill_summary(self, counts) -> None:
        rej = sum(v[0] for v in counts.values())
        tot = sum(v[1] for v in counts.values())
        dirty = self.cfg.to_dict() != self._applied_cfg.to_dict()
        per = " · ".join(f"{k}: {v[0]}/{v[1]}" for k, v in sorted(counts.items()))
        txt = f"<b>{html.escape(self.cfg.label)}</b> · "
        txt += (tr("rechazaría <b>{r}</b> de {n} analizadas ({p:.0f} %)", "would reject <b>{r}</b> of {n} analyzed ({p:.0f} %)",
                   r=rej, n=tot, p=100.0 * rej / tot)
                if tot else tr("sin tomas analizadas (ejecuta el Análisis Batch)", "no analyzed frames (run the Batch Analysis)"))
        if per:
            txt += f" <span style='color:{MUTED}'>({html.escape(per)})</span>"
        txt += (f" · <span style='color:{OK}'>" + tr("perfil del filtro: en uso", "filter profile: in use") + "</span>"
                if eq.get_filter_settings().use_filter
                else f" · <span style='color:{MUTED}'>" + tr("perfil del filtro: no usado", "filter profile: not used")
                + "</span>")
        central = sorted(n for n, m in self._modes.items() if m.central_pct)
        if central:
            pct = self._modes[central[0]].central_pct
            txt += (f" · <span style='color:{WARN}'>"
                    + tr("coma/curvatura en {f}: medido en el {p} % central", "coma/curvature in {f}: measured in the central {p} %",
                         f=html.escape(", ".join(central)), p=pct) + "</span>")
        if dirty:
            txt += f" &nbsp; <span style='color:{EDITED.name()}'>" + tr("● cambios sin aplicar", "● unapplied changes") + "</span>"
        self.summary.setText(txt)
        self.btn_apply.setEnabled(dirty or bool(tot))
        warns = sorted({p.scale_warning for p in self._profiles.values() if p.scale_warning})
        if warns:
            self.warn_label.setText("⚠ " + " ".join(f"[{n}] " for n, p in self._profiles.items()
                                                    if not p.has_scale) + warns[0])
            self.warn_label.show()
        else:
            self.warn_label.hide()

    # ---------------------------------------------------------- eventos #
    def _on_level(self, level: int) -> None:
        if self._loading:
            return
        self.cfg.set_level(level)
        self._recompute()

    def _reset_overrides(self) -> None:
        self.cfg.set_level(self.cfg.level)
        self._recompute()

    def _on_manual_changed(self, *_args) -> None:
        if self._loading:
            return
        m = self.cfg.manual
        m["focal_mm"] = self.sp_focal.value() or None
        m["pixel_um"] = self.sp_pixel.value() or None
        m["aperture_mm"] = self.sp_aperture.value() or None
        seeing = self.sp_seeing.value()
        m["seeing_arcsec"] = None if abs(seeing - eq.DEFAULT_SEEING_ARCSEC) < 1e-9 else seeing
        guide = self.sp_guide.value()
        m["guide_rms_arcsec"] = None if abs(guide - eq.DEFAULT_GUIDE_RMS_ARCSEC) < 1e-9 else guide
        self.cfg.pierside_ecc = self.chk_pier.isChecked()
        self._schedule()

    def _on_thr_edited(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        key = item.data(Qt.UserRole)
        if not key:
            return
        name = self._filters_order[item.row()]
        txt = item.text().strip().replace(",", ".").replace("″", "")
        try:
            val = float(txt)
            if val < 0:
                raise ValueError
        except ValueError:
            self._schedule()           # valor no válido: se repinta el anterior
            return
        if key == "ecc_max":
            val = min(val, 1.0)
        self.cfg.set_override(name, key, val)
        self._schedule()

    def _apply(self) -> None:
        self._applied_cfg = self.cfg.copy()
        self.applied.emit(self.cfg.copy())
        self._recompute()
