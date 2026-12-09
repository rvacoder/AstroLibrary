"""
fits_organizer/main.py
======================

Fits Organizer: inspección Blink, análisis en batch, curación y organización
de tomas FITS de astrofotografía (MONO LRGB/SHO y OSC).

Ejecutar (desde la carpeta de la app):
    python -m fits_organizer [carpeta]
"""

from __future__ import annotations

import multiprocessing
from datetime import datetime
import html
import json
import sys
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import (QAbstractTableModel, QEvent, QLocale, QModelIndex, QSortFilterProxyModel, Qt,
                            QRectF, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QAction, QColor, QFontMetrics, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QMainWindow, QMessageBox, QProgressDialog,
                               QMenu, QPushButton, QSizePolicy, QSlider, QSplitter, QStyle, QStyledItemDelegate, QTableView, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from . import RESOURCE_DIR, USER_DIR
from . import analysis_cache as ac
from . import equipment as eq
from . import field_check as fc
from . import file_organizer as fo
from . import import_log as il
from . import filter_match as fm
from . import rejection as rj
from . import stack_detect as sd
from . import i18n
from .i18n import join_and, plural, tr
from .batch_analyzer import apply_metrics
from .fits_processor import MANUAL_FOLDER, MANUAL_USER, FrameInfo, prepare_display_image
from .fits_processor import REASONS_IN_REJECTED as fp_REASONS_IN_REJECTED
from .filter_dialog import FilterConfirmDialog
from .filter_names import refresh_filter_names
from .ignored_dialog import IgnoredFilesDialog
from .import_dialog import ImportDialog
from .importer import human_size
from .library_dialog import LibraryDialog
from .optics_dialog import OpticsDialog, ask_corrector, session_trains, warn_spacing
from .rejection_panel import RejectionPanel
from .workers import AnalysisWorker, DisplayCache, PrefetchSignals, PrefetchTask, TaskWorker

APP_NAME = "Fits Organizer"
ORGANIZE_TEXT = "ORGANIZE FILES"


# Un solo botón de análisis: muestra una u otra etiqueta según el estado de la carpeta (ver _refresh_analysis_button)
def analyze_text() -> str:
    return tr("⚙ Ejecutar Análisis Batch", "⚙ Run Batch Analysis")


def reanalyze_text() -> str:
    return tr("↻ Reanalizar", "↻ Reanalyze")


# Preferencias generales de la app, portables: en la carpeta de la app (no en el registro de Windows). Aquí NO va nada
# de los objetos analizados: el nivel de rechazo, el perfil del filtro, la óptica, los estados y las marcas
# viven en el JSON de sesión de cada Carpeta Raíz (analysis_cache.SESSION_FILENAME).
SETTINGS_PATH = USER_DIR / "fits_organizer_settings.json"
APP_SETTINGS_KEYS = ("last_root", "language", "import_base", "import_action", "import_remember", "import_organize", "last_import_base", "test_mode")   # language: "es" / "en" (sin clave = idioma del sistema)
# Claves de sesión que versiones anteriores guardaban aquí. migrate_app_settings las aparta en
# "legacy_session": solo se usan para dar configuración a un fits_analysis.json antiguo (que se analizó con
# ellas) al migrarlo. Nunca se aplican a una carpeta sin JSON. Se pueden borrar a mano.
LEGACY_SESSION_KEYS = ("rejection", "filter_profile", "optics")
LEGACY_SESSION = "legacy_session"


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def migrate_app_settings() -> None:
    """Saca de las preferencias de la app la configuración de sesión antigua (→ ``legacy_session``)."""
    data = load_settings()
    old = {k: data.pop(k) for k in LEGACY_SESSION_KEYS if k in data}
    if not old:
        return
    data.setdefault(LEGACY_SESSION, old)
    try:
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)
    except OSError:
        pass


def save_settings(**values) -> None:
    data = load_settings()
    data.update(values)
    try:
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)
    except OSError:
        pass   # carpeta de solo lectura: simplemente no se recuerda


def test_mode() -> bool:
    """Modo pruebas (``"test_mode": true`` en ``fits_organizer_settings.json``): muestra «Deimportar»."""
    return load_settings().get("test_mode") is True


def dialog_start_dir(last_root: Optional[str]) -> str:
    """Carpeta inicial del diálogo: la carpeta padre de la última raíz abierta.

    Si ya no existe, sube hasta el ancestro existente más cercano; si no hay
    ninguno, la carpeta de usuario.
    """
    if last_root:
        p = Path(last_root)
        start = p.parent if p.parent != p else p
        for cand in (start, *start.parents):
            try:
                if cand.is_dir():
                    return str(cand)
            except OSError:
                continue
    return str(Path.home())


class ElidedLabel(QLabel):
    """QLabel de texto plano que nunca impone su ancho al layout.

    El texto se recorta con "…" según el espacio disponible y el texto completo
    queda en el tooltip, así cambiar de texto no redimensiona la ventana.
    """

    def __init__(self, text: str = "", parent=None, elide=Qt.ElideMiddle):
        super().__init__(parent)
        self._full = ""
        self._elide = elide
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text or ""
        self.setToolTip(self._full)
        self._refresh()

    def fullText(self) -> str:  # noqa: N802
        return self._full

    def _refresh(self) -> None:
        w = max(self.width() - 4, 10)
        super().setText(QFontMetrics(self.font()).elidedText(self._full, self._elide, w))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def minimumSizeHint(self):  # noqa: N802
        sh = super().minimumSizeHint()
        sh.setWidth(0)
        return sh

pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)

# --------------------------------------------------------------------------- #
# Tema oscuro (modo noche)
# --------------------------------------------------------------------------- #

BG = "#121418"
PANEL = "#1a1d23"
PANEL_2 = "#22262e"
BORDER = "#2e333d"
TEXT = "#d6d9de"
MUTED = "#8a909b"
ACCENT = "#4c8dff"
DANGER = "#c0392b"
# Rechazada automática: fila en rojo oscuro; la celda de la métrica que causó el rechazo va en el rojo
# anterior, más vivo (y en negrita), para ver el motivo de un vistazo (pedido 2026-12-08)
REJECT_ROW = QColor(62, 18, 22)
REJECT_CELL = QColor(92, 28, 32)
OK_TEXT = "#5fd08a"
BAD_TEXT = "#ff6b6b"
FIELD_TEXT = "#f0b85a"          # filtro con coma / curvatura (medido en la región central)
# Marca manual del usuario (✋ override): nombre en cian y fondo propio, para distinguirla de lo automático
MANUAL_TEXT = "#7fd3ff"
MANUAL_OK_ROW = QColor(22, 58, 74)        # ✋ aceptada a mano
MANUAL_BAD_ROW = QColor(84, 24, 60)       # ✋ rechazada a mano (granate, distinto del rojo automático)
MANUAL_ICON = "✋"
# Fila SELECCIONADA: conserva el estado (pedido 2026-12-08: antes todo se seleccionaba en el mismo azul y no se
# distinguía una Rechazada). Versión más viva del color de la fila + franja de estado a la izquierda (verde/roja).
SEL_OK_ROW = QColor("#2d4a80")            # Aceptada automática: el azul de selección de siempre
SEL_REJECT_ROW = QColor(128, 36, 44)      # Rechazada automática: rojo más vivo que REJECT_ROW / REJECT_CELL
SEL_REJECT_CELL = QColor(176, 52, 62)     # celda del motivo de rechazo dentro de la fila seleccionada
SEL_MANUAL_OK_ROW = QColor(26, 104, 120)  # ✋ aceptada a mano (cian más vivo)
SEL_MANUAL_BAD_ROW = QColor(140, 38, 100) # ✋ rechazada a mano (granate más vivo)
SEL_STRIPE_W = 4                          # franja de estado en el borde izquierdo de la fila seleccionada
FOLDER_ICON = "📁"

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 13px; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#sectionTitle {{ color: {TEXT}; font-weight: 600; background: transparent; }}
QLabel#summaryStatus {{ color: {MUTED}; background: transparent; }}
QCheckBox#filterProfile {{ color: {MUTED}; spacing: 6px; }}
QCheckBox#filterProfile:checked {{ color: {TEXT}; }}
QCheckBox#filterProfile::indicator {{ width: 13px; height: 13px; border-radius: 3px; border: 1px solid {MUTED};
                                      background: {PANEL_2}; }}
QCheckBox#filterProfile::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QTableWidget#summary {{ border: 1px solid {BORDER}; border-radius: 6px; }}
QLabel#info {{ font-family: Menlo, Consolas, monospace; padding: 4px 6px; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px;
               padding: 6px 12px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: #2b3140; }}
QPushButton:disabled {{ color: #555b66; border-color: #24282f; }}
QPushButton:checked {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: white; border-color: {ACCENT}; font-weight: 600; }}
QPushButton#primary:disabled {{ background: #2a3550; color: #7f8aa3; }}
QPushButton#toggle {{ font-weight: 600; }}
QPushButton#danger {{ background: #3a1517; color: #ff9b9b; border-color: {DANGER}; font-weight: 600; }}
QPushButton#danger:hover {{ background: {DANGER}; color: white; }}
QPushButton#danger:disabled {{ background: #221416; color: #6b4a4a; border-color: #3a2224; }}
QComboBox, QDoubleSpinBox, QSpinBox {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px;
                             padding: 4px 8px; }}
QTableView {{ background: {PANEL}; alternate-background-color: #1e2128; gridline-color: {BORDER};
              border: none; selection-background-color: #2d4a80; selection-color: white; }}
QHeaderView::section {{ background: {PANEL_2}; color: {MUTED}; border: none;
                        border-bottom: 1px solid {BORDER}; padding: 5px; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 14px; margin: -6px 0; border-radius: 7px; }}
QSplitter::handle {{ background: {BG}; }}
QProgressDialog {{ background: {PANEL}; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 4px; text-align: center; background: {PANEL_2}; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QMenuBar, QMenu {{ background: {PANEL}; }}
QMenu::item:selected {{ background: #2d4a80; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; background: {BG}; }}
QTabBar::tab {{ background: {PANEL_2}; color: {MUTED}; border: 1px solid {BORDER}; padding: 6px 14px;
                border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {PANEL}; color: {TEXT}; border-bottom-color: {PANEL}; }}
QTextBrowser {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
QTableWidget QLineEdit {{ background: {PANEL_2}; border: 1px solid {ACCENT}; }}
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.Base, QColor(PANEL))
    pal.setColor(QPalette.AlternateBase, QColor("#1e2128"))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.Button, QColor(PANEL_2))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.Highlight, QColor("#2d4a80"))
    pal.setColor(QPalette.HighlightedText, QColor("white"))
    pal.setColor(QPalette.ToolTipBase, QColor(PANEL_2))
    pal.setColor(QPalette.ToolTipText, QColor(TEXT))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)


# --------------------------------------------------------------------------- #
# Modelo de tabla
# --------------------------------------------------------------------------- #

# Orden pedido por el usuario (2026-12-07): lo primero el nombre, luego filtro y duración; el resto a la
# derecha (la tabla se desplaza en horizontal). La columna de estado (casilla Aceptada + ✋/📁) es estrecha.
def columns() -> list[str]:
    return ["", tr("Archivo", "File"), tr("Filtro", "Filter"), "Exp (s)", tr("Origen", "Origin"), "FWHM", "Ecc",
            tr("Dobles", "Doubles"), tr("Estrellas", "Stars"), "SNR", "BG Rate", "Temp"]


N_COLUMNS = 12
(COL_USEFUL, COL_NAME, COL_FILTER, COL_EXP, COL_ORIGIN, COL_FWHM, COL_ECC, COL_DOUBLES, COL_STARS, COL_SNR,
 COL_BGRATE, COL_TEMP) = range(12)
# Clave de rejection.reason_metric → columna que se resalta
METRIC_COLUMN = {"fwhm": COL_FWHM, "ecc": COL_ECC, "stars": COL_STARS, "snr": COL_SNR, "bg": COL_BGRATE,
                 "doubles": COL_DOUBLES}
# Botones de estado sobre la lista (terminología oficial desde 2026-12-08: Aceptadas / Rechazadas).
# El número entre paréntesis cuenta las tomas del filtro elegido en el combo (todas si «Todos los Filtros»).
def status_button_labels() -> tuple[str, str, str]:
    return (tr("Todas", "All"), tr("Aceptadas", "Accepted"), tr("Rechazadas", "Rejected"))


def state_word(useful: bool) -> str:
    """«Aceptada» / «Rechazada» (EN: Accepted / Rejected), terminología oficial."""
    return tr("Aceptada", "Accepted") if useful else tr("Rechazada", "Rejected")


def header_tips() -> dict:
    return {
        COL_USEFUL: tr("Aceptada (casilla) · ✋ marca manual tuya (override) · 📁 estado deducido de la carpeta",
                       "Accepted (checkbox) · ✋ your manual mark (override) · 📁 state taken from the folder"),
        COL_EXP: tr("Duración de la toma (EXPTIME), en segundos", "Frame duration (EXPTIME), in seconds"),
        COL_DOUBLES: tr("Estrellas dobles: % de las estrellas brillantes repetidas con el mismo desplazamiento "
                        "(salto del guiado). Desde {p:.0%} se rechaza en todos los niveles.\n"
                        "— = sin medir (métricas de una versión anterior: pulsa «Ejecutar Análisis Batch»)",
                        "Double stars: % of the bright stars repeated with the same offset (guiding jump). "
                        "From {p:.0%} the frame is rejected at every level.\n"
                        "— = not measured (metrics from an earlier version: press “Run Batch Analysis”)",
                        p=rj.DOUBLE_STARS_MIN_FRACTION),
        COL_ORIGIN: tr("Quién decidió el estado: ✋ Manual (tú; se mantiene al reanalizar, cambiar el nivel u "
                       "organizar) · 📁 Carpeta (marca de una versión anterior, guardada en el JSON de sesión) · "
                       "Auto (análisis) · — sin analizar. La subcarpeta donde esté la toma no decide nada.",
                       "Who decided the state: ✋ Manual (you; kept when reanalyzing, changing the level or "
                       "organizing) · 📁 Folder (mark from an earlier version, saved in the session JSON) · "
                       "Auto (analysis) · — not analyzed. The subfolder the frame is in decides nothing."),
    }


def origin_text(f: FrameInfo) -> str:
    """Texto de la columna Origen."""
    if f.manual:
        if f.manual_source == MANUAL_FOLDER:
            return f"{FOLDER_ICON} " + tr("Carpeta", "Folder")
        return f"{MANUAL_ICON} " + tr("Manual", "Manual")
    return tr("Auto", "Auto") if f.analyzed else "—"


def origin_tip(f: FrameInfo) -> str:
    state = state_word(f.useful)
    if f.manual and f.manual_source == MANUAL_FOLDER:
        return tr("{icon} {state} fijada por una versión anterior de la app (guardado en el JSON de sesión; "
                  "Clic derecho → Quitar marca para volver al criterio automático)",
                  "{icon} {state} set by an earlier version of the app (saved in the session JSON; "
                  "Right-click → Clear mark to return to the automatic criterion)", icon=FOLDER_ICON, state=state)
    if f.manual:
        return tr("{icon} {state} manualmente: se mantiene al reanalizar, al cambiar el nivel de rechazo y al organizar",
                  "{icon} {state} manually: kept when reanalyzing, changing the rejection level and organizing",
                  icon=MANUAL_ICON, state=state)
    return tr("{state} según el análisis (criterio automático)", "{state} by the analysis (automatic criterion)",
              state=state) if f.analyzed else tr("Sin analizar", "Not analyzed")
SORT_ROLE = Qt.UserRole + 1
SELECTED_BG_ROLE = Qt.UserRole + 2     # fondo de la celda cuando su fila está seleccionada
STATUS_ROLE = Qt.UserRole + 3          # True = Aceptada (franja verde), False = Rechazada (franja roja)


def _fmt(value, fmt: str) -> str:
    return "—" if value is None else format(value, fmt)


def doubles_frac(f: FrameInfo) -> Optional[float]:
    """Fracción de estrellas dobles medida (``FrameInfo.doubles``), o None si no se midió."""
    d = f.doubles if isinstance(f.doubles, dict) else None
    v = d.get("frac") if d else None
    return float(v) if v is not None else None


def _fmt_pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{100 * value:.0f} %"


def _is_checked(value) -> bool:
    if isinstance(value, Qt.CheckState):
        return value == Qt.CheckState.Checked
    try:
        return int(value) == Qt.CheckState.Checked.value
    except (TypeError, ValueError):
        return bool(value)


class FramesModel(QAbstractTableModel):
    stats_changed = Signal()
    manual_changed = Signal()          # el usuario cambió un estado a mano (→ guardar caché)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frames: list[FrameInfo] = []
        self._row_of: dict[int, int] = {}
        # {filtro: % central} de los filtros con coma: FWHM / Ecc / SNR mostrados = los evaluados
        self.central_pct: dict[str, int] = {}
        self._reject_cols_memo: dict[tuple, set[int]] = {}
        self._bold = None

    def shown(self, f: FrameInfo, key: str):
        """Valor mostrado de una métrica: el del recorte central si el filtro se evalúa ahí."""
        pct = self.central_pct.get(f.filter_name)
        if pct and f.regions:
            v = (f.regions.get(str(pct)) or {}).get(key)
            if v is not None:
                return v
        return getattr(f, key)

    def reject_columns(self, f: FrameInfo) -> set[int]:
        """Columnas de las métricas que causaron el rechazo (memo por lista de motivos)."""
        key = tuple(f.reject_reasons or ())
        cols = self._reject_cols_memo.get(key)
        if cols is None:
            cols = {METRIC_COLUMN[m] for m in rj.reason_metrics(key)}
            self._reject_cols_memo[key] = cols
        return cols

    def _bold_font(self):
        if self._bold is None:
            self._bold = QApplication.font()
            self._bold.setBold(True)
        return self._bold

    # --- API -------------------------------------------------------------- #
    def set_frames(self, frames: list[FrameInfo]) -> None:
        self.beginResetModel()
        self.frames = list(frames)
        self._reindex()
        self.endResetModel()
        self.stats_changed.emit()

    def _reindex(self) -> None:
        self._row_of = {f.uid: i for i, f in enumerate(self.frames)}

    def frame_by_uid(self, uid: int) -> Optional[FrameInfo]:
        row = self._row_of.get(uid)
        return self.frames[row] if row is not None else None

    def row_of(self, uid: int) -> Optional[int]:
        return self._row_of.get(uid)

    def refresh_uid(self, uid: int) -> None:
        row = self._row_of.get(uid)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, N_COLUMNS - 1))

    def refresh_all(self) -> None:
        if self.frames:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.frames) - 1, N_COLUMNS - 1))
        self.stats_changed.emit()

    def remove_uids(self, uids: set[int]) -> None:
        self.beginResetModel()
        self.frames = [f for f in self.frames if f.uid not in uids]
        self._reindex()
        self.endResetModel()
        self.stats_changed.emit()

    def set_useful(self, uid: int, useful: bool, manual: bool = True) -> None:
        """Cambia el estado. ``manual=True`` (casilla, Espacio/X, menú) = override del usuario (✋) siempre,
        aunque la toma tuviera antes una marca de carpeta (📁)."""
        f = self.frame_by_uid(uid)
        if f is None:
            return
        if manual:
            f.set_manual(useful, MANUAL_USER)
        else:
            f.useful = useful
        self.refresh_uid(uid)
        self.stats_changed.emit()
        if manual:
            self.manual_changed.emit()

    # --- Qt --------------------------------------------------------------- #
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.frames)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else N_COLUMNS

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return columns()[section]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole:
            return header_tips().get(section)
        return None

    def flags(self, index):
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == COL_USEFUL:
            base |= Qt.ItemIsUserCheckable
        return base

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        f = self.frames[index.row()]
        col = index.column()

        if role == Qt.CheckStateRole and col == COL_USEFUL:
            return Qt.Checked if f.useful else Qt.Unchecked
        if role == Qt.DisplayRole:
            return {
                COL_USEFUL: (MANUAL_ICON if f.user_manual
                             else FOLDER_ICON if f.manual and f.manual_source == MANUAL_FOLDER else ""),
                COL_NAME: f.name,
                COL_FILTER: f.filter_name + (" ◐" if f.is_osc and f.filter_name != "OSC" else ""),
                COL_EXP: _fmt(f.exptime, "g"),
                COL_ORIGIN: origin_text(f),
                COL_FWHM: _fmt(self.shown(f, "fwhm"), ".2f"),
                COL_ECC: _fmt(self.shown(f, "eccentricity"), ".2f"),
                COL_DOUBLES: _fmt_pct(doubles_frac(f)),
                COL_STARS: _fmt(f.star_count, "d"),
                COL_SNR: _fmt(self.shown(f, "snr"), ".0f"),
                COL_BGRATE: _fmt(f.bg_rate, ".2f") if f.bg_rate is not None else _fmt(f.background, ".0f"),
                COL_TEMP: _fmt(f.temperature, ".1f"),
            }.get(col)
        if role == SORT_ROLE:
            num = {
                COL_USEFUL: (2 if f.useful else 0) + (1 if f.user_manual else 0),
                COL_EXP: f.exptime,
                COL_FWHM: self.shown(f, "fwhm"), COL_ECC: self.shown(f, "eccentricity"),
                COL_DOUBLES: doubles_frac(f),
                COL_STARS: f.star_count, COL_SNR: self.shown(f, "snr"),
                COL_BGRATE: f.bg_rate if f.bg_rate is not None else f.background,
                COL_TEMP: f.temperature,
            }
            if col in num:
                v = num[col]
                return float(v) if v is not None else float("-inf")
            if col == COL_ORIGIN:
                return origin_text(f).lower()
            return (f.filter_name if col == COL_FILTER else f.name).lower()
        if role == Qt.BackgroundRole:
            if not f.useful and col in self.reject_columns(f):
                return REJECT_CELL
            if f.user_manual:
                return MANUAL_OK_ROW if f.useful else MANUAL_BAD_ROW
            if not f.useful:
                return REJECT_ROW
            return None
        if role == SELECTED_BG_ROLE:
            if not f.useful and col in self.reject_columns(f):
                return SEL_REJECT_CELL
            if f.user_manual:
                return SEL_MANUAL_OK_ROW if f.useful else SEL_MANUAL_BAD_ROW
            return SEL_OK_ROW if f.useful else SEL_REJECT_ROW
        if role == STATUS_ROLE:
            return bool(f.useful)
        if role == Qt.FontRole and not f.useful and col in self.reject_columns(f):
            return self._bold_font()
        if role == Qt.ForegroundRole:
            if f.error and col == COL_NAME:
                return QColor("#ffb347")
            if f.user_manual and col in (COL_USEFUL, COL_NAME, COL_ORIGIN):
                return QColor(MANUAL_TEXT)
            return None
        if role == Qt.TextAlignmentRole and (col >= COL_FWHM or col == COL_EXP):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            tips = [str(f.path)]
            if col in (COL_USEFUL, COL_ORIGIN) or f.manual:
                tips.append(origin_tip(f))
            if f.reject_reasons:
                label = tr("Motivos del análisis (ignorados por la marca manual)",
                           "Analysis reasons (ignored because of the manual mark)") if f.user_manual and f.useful \
                    else tr("Motivos", "Reasons")
                tips.append(f"{label}: " + rj.reasons_text(f.reject_reasons))
            if f.error:
                tips.append(i18n.error_text(f.error))
            if f.filter_raw and f.filter_raw.strip() != f.filter_name:
                tips.append(tr("FILTER en el header: «{raw}» → filtro {f}", "FILTER in the header: “{raw}” → filter {f}",
                               raw=f.filter_raw.strip(), f=f.filter_name))
            if f.exptime:
                tips.append(f"EXPTIME: {f.exptime:g} s")
            if col == COL_BGRATE and f.bg_rate is None:
                tips.append(tr("Sin EXPTIME: se muestra el fondo en ADU", "No EXPTIME: the background is shown in ADU"))
            if f.analyzed:
                extra = []
                if f.ecc_std is not None:
                    extra.append(tr("desv. redondez {v:.3f}", "roundness std {v:.3f}", v=f.ecc_std))
                if f.bg_noise is not None:
                    extra.append(tr("ruido fondo {v:.1f} ADU", "bg noise {v:.1f} ADU", v=f.bg_noise))
                if f.background is not None:
                    extra.append(tr("fondo {v:.0f} ADU", "background {v:.0f} ADU", v=f.background))
                if f.pierside:
                    extra.append("PIERSIDE " + (tr("Este", "East") if f.pierside == "E" else tr("Oeste", "West")))
                if extra:
                    tips.append(" · ".join(extra))
                pct = self.central_pct.get(f.filter_name)
                if pct:
                    tips.append(tr("Coma de campo: FWHM, Ecc y SNR mostrados = {pct} % central "
                                   "(imagen completa: FWHM {fw} px · Ecc {e})",
                                   "Field coma: FWHM, Ecc and SNR shown = central {pct} % "
                                   "(full image: FWHM {fw} px · Ecc {e})",
                                   pct=pct, fw=_fmt(f.fwhm, ".2f"), e=_fmt(f.eccentricity, ".2f")))
                z = f.zones or {}
                if z.get("ecc_center") is not None and z.get("ecc_edge") is not None:
                    zt = tr("Campo: Ecc centro {c:.2f} → borde {e:.2f}", "Field: Ecc center {c:.2f} → edge {e:.2f}",
                            c=z["ecc_center"], e=z["ecc_edge"])
                    if z.get("fwhm_center") and z.get("fwhm_edge"):
                        zt += tr(" · FWHM borde/centro ×{r:.2f}", " · FWHM edge/center ×{r:.2f}",
                                 r=z["fwhm_edge"] / z["fwhm_center"])
                    if z.get("coherence") is not None:
                        zt += tr(" · coherencia {c:.2f}", " · coherence {c:.2f}", c=z["coherence"])
                    tips.append(zt)
                d = f.doubles if isinstance(f.doubles, dict) else None
                if d and d.get("frac") is not None and d["frac"] >= rj.DOUBLE_STARS_MIN_FRACTION:
                    dt = tr("Estrellas dobles: {p:.0f} % repetidas", "Double stars: {p:.0f} % repeated", p=100 * d["frac"])
                    if d.get("dx") is not None and d.get("dy") is not None:
                        dt += tr(" con desplazamiento ({dx:+.1f}, {dy:+.1f}) px", " with offset ({dx:+.1f}, {dy:+.1f}) px",
                                 dx=d["dx"], dy=d["dy"])
                    if d.get("flux_ratio") is not None:
                        dt += tr(" · copia al {p:.0f} % del brillo", " · copy at {p:.0f} % of the brightness",
                                 p=100 * d["flux_ratio"])
                    tips.append(dt + tr(" (salto del guiado durante la exposición)", " (guiding jump during the exposure)"))
            if col == COL_FWHM:
                tips.append(tr("FWHM en píxeles del sensor (″ en el Panel de rechazo)",
                               "FWHM in sensor pixels (″ in the Rejection panel)"))
            if col == COL_DOUBLES:
                tips.append(header_tips()[COL_DOUBLES])
            return "\n".join(tips)
        return None

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if index.isValid() and index.column() == COL_USEFUL and role == Qt.CheckStateRole:
            self.set_useful(self.frames[index.row()].uid, _is_checked(value), manual=True)
            return True
        return False


class FramesProxy(QSortFilterProxyModel):
    STATUS_ALL, STATUS_USEFUL, STATUS_REJECTED = range(3)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = self.STATUS_ALL
        self.filter_name: Optional[str] = None
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def _refilter(self) -> None:
        if hasattr(self, "beginFilterChange"):          # Qt >= 6.9
            self.beginFilterChange()
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def set_status(self, status: int) -> None:
        self.status = status
        self._refilter()

    def set_filter_name(self, name: Optional[str]) -> None:
        self.filter_name = name
        self._refilter()

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        f = self.sourceModel().frames[row]
        if self.status == self.STATUS_USEFUL and not f.useful:
            return False
        if self.status == self.STATUS_REJECTED and f.useful:
            return False
        if self.filter_name and f.filter_name != self.filter_name:
            return False
        return True


# Teclas de Papelera: Supr en Windows/Linux; en macOS la tecla "delete" es Backspace (⌫) y fn+⌫ = Delete.
TRASH_KEYS = (Qt.Key_Delete, Qt.Key_Backspace)
def trash_key_label() -> str:
    """Nombre de la tecla de Papelera en los textos de ayuda (Supr / Del en Windows y Linux, ⌫ en macOS)."""
    return "⌫" if sys.platform == "darwin" else tr("Supr", "Del")


class StatusSelectionDelegate(QStyledItemDelegate):
    """Pinta la fila seleccionada con el color de su estado en vez del azul único de la selección.

    Usa ``SELECTED_BG_ROLE`` del modelo (Aceptada azul, Rechazada rojo vivo, celda del motivo más viva aún, ✋ cian /
    granate) y quita ``State_Selected`` para que el estilo no lo tape con el azul. En la primera columna visible
    dibuja una franja verde (Aceptada) o roja (Rechazada) de ``SEL_STRIPE_W`` px. Sin cambios de tamaño ni de layout.
    """

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        if option.state & QStyle.State_Selected:
            sel = index.data(SELECTED_BG_ROLE)
            if sel is not None:
                option.backgroundBrush = sel
                option.state &= ~QStyle.State_Selected
                fg = index.data(Qt.ForegroundRole)
                option.palette.setColor(QPalette.Text, fg if fg is not None else QColor("white"))

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        if not option.state & QStyle.State_Selected:
            return
        view = self.parent()
        if view is not None and view.horizontalHeader().visualIndex(index.column()) != 0:
            return
        useful = index.data(STATUS_ROLE)
        if useful is None:
            return
        r = option.rect
        painter.fillRect(r.x(), r.y(), SEL_STRIPE_W, r.height(), QColor(OK_TEXT if useful else BAD_TEXT))


class FramesTable(QTableView):
    """Tabla que gestiona ella misma los atajos cuando tiene el foco.

    Así Espacio/X no llegan al delegado del checkbox (evita doble cambio) y
    ←/→ navegan por las tomas en lugar de por las columnas.
    """

    toggle_requested = Signal()
    step_requested = Signal(int)
    NAME_MIN_W = 160            # el nombre nunca baja de aquí (con elipsis en medio)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fitting = False
        self._name_content_w: Optional[int] = None
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # Nunca impone su ancho al panel (el panel izquierdo mide 2/5 de la ventana)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumWidth(0)
        self.setItemDelegate(StatusSelectionDelegate(self))

    def setup_columns(self) -> None:
        """Archivo (ancho = el del nombre más largo, sin hueco) y el resto a la derecha.

        La columna Archivo mide lo que el nombre más largo de la sesión (más el margen de la celda); así
        Origen, FWHM, Ecc… quedan pegadas y entran en la vista si caben. Con nombres muy largos no pasa del
        ancho visible menos Estado + Filtro + Exp (elipsis en medio): la tabla nunca ensancha la ventana.
        Lo que no quepa se recorre con la barra horizontal.
        """
        hh = self.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setMinimumSectionSize(24)
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(COL_NAME, QHeaderView.Interactive)
        hh.setHighlightSections(False)
        hh.sectionResized.connect(self._on_section_resized)

    def setModel(self, model) -> None:  # noqa: N802
        super().setModel(model)
        self._name_content_w = None
        if model is not None:
            for sig in (model.modelReset, model.rowsInserted, model.rowsRemoved, model.layoutChanged):
                sig.connect(self._names_changed)

    def _names_changed(self, *_args) -> None:
        self._name_content_w = None
        self.fit_name_column()

    def _on_section_resized(self, index: int, _old: int, _new: int) -> None:
        if index in (COL_USEFUL, COL_FILTER, COL_EXP):
            self.fit_name_column()

    def name_content_width(self) -> int:
        """Ancho que necesita el nombre más largo de todas las tomas cargadas (no solo las filtradas,
        para que la columna no salte al cambiar de filtro) o la cabecera «Archivo»."""
        if self._name_content_w is None:
            model = self.model()
            src = model.sourceModel() if isinstance(model, QSortFilterProxyModel) else model
            frames = getattr(src, "frames", None) or []
            fm_ = QFontMetrics(self.font())
            text_w = max((fm_.horizontalAdvance(f.name) for f in frames), default=0)
            pad = 2 * (self.style().pixelMetric(QStyle.PM_FocusFrameHMargin, None, self) + 1) + 12
            head = self.horizontalHeader().sectionSizeFromContents(COL_NAME).width()
            self._name_content_w = max(text_w + pad, head)
        return self._name_content_w

    def fit_name_column(self) -> None:
        if self._fitting or self.model() is None:
            return
        self._fitting = True
        try:
            hh = self.horizontalHeader()
            other = sum(hh.sectionSize(c) for c in (COL_USEFUL, COL_FILTER, COL_EXP))
            avail = self.viewport().width() - other
            # nunca más ancho que el nombre más largo; si hay poco sitio, no baja de NAME_MIN_W (elipsis)
            w = min(self.name_content_width(), max(self.NAME_MIN_W, avail))
            if hh.sectionSize(COL_NAME) != w:
                hh.resizeSection(COL_NAME, w)
        finally:
            self._fitting = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_name_column()

    def viewportEvent(self, event) -> bool:  # noqa: N802
        # El viewport también cambia sin que cambie la tabla (aparece/desaparece la barra vertical)
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Resize:
            self.fit_name_column()
        return handled
    play_requested = Signal()
    reset_view_requested = Signal()
    trash_requested = Signal()

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if key in TRASH_KEYS:
            # Supr (Windows/Linux), Delete/⌫ o ⌘⌫ (macOS): diálogo de Papelera con confirmación
            self.trash_requested.emit()
            return
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return super().keyPressEvent(event)
        if key in (Qt.Key_Space, Qt.Key_X):
            self.toggle_requested.emit()
        elif key == Qt.Key_Right:
            self.step_requested.emit(1)
        elif key == Qt.Key_Left:
            self.step_requested.emit(-1)
        elif key == Qt.Key_P:
            self.play_requested.emit()
        elif key == Qt.Key_F:
            self.reset_view_requested.emit()
        else:
            super().keyPressEvent(event)


# --------------------------------------------------------------------------- #
# Resumen por filtro (debajo de la lista de tomas)
# --------------------------------------------------------------------------- #

def summary_columns() -> list[str]:
    return [tr("Filtro", "Filter"), tr("Total", "Total"), tr("Aceptadas", "Accepted"), tr("Rechazadas", "Rejected"),
            tr("% rechazo", "% rejected"), f"{MANUAL_ICON} " + tr("Manual", "Manual")]
SUMMARY_MAX_VISIBLE_ROWS = 6        # filas visibles (cabecera aparte); con más, barra de scroll
SUMMARY_ROW_H = 22


def summarize_by_filter(frames: list[FrameInfo]) -> list[dict]:
    """Agrupa por filtro: total, aceptadas, rechazadas, analizadas, manuales, errores.

    Orden: más tomas primero y luego por nombre (igual que el antiguo resumen de la barra superior).
    """
    per: dict[str, dict] = {}
    for f in frames:
        c = per.setdefault(f.filter_name, dict(name=f.filter_name, total=0, ok=0, bad=0,
                                               analyzed=0, manual=0, user_ok=0, user_bad=0, folder=0,
                                               errors=0, raws={}))
        raw = (f.filter_raw or "").strip()
        if raw:
            c["raws"][raw] = c["raws"].get(raw, 0) + 1
        c["total"] += 1
        c["ok" if f.useful else "bad"] += 1
        c["analyzed"] += bool(f.analyzed)
        c["manual"] += bool(f.manual)
        if f.user_manual:
            c["user_ok" if f.useful else "user_bad"] += 1
        elif f.manual:
            c["folder"] += 1
        c["errors"] += bool(f.error)
    return sorted(per.values(), key=lambda c: (-c["total"], c["name"]))


class SummaryTable(QTableWidget):
    """Tabla de solo lectura con aceptadas / rechazadas por filtro y fila TOTAL.

    - Nunca impone su ancho al panel (SizePolicy Ignored, columnas Stretch).
    - Altura fija según el número de filtros (máx. SUMMARY_MAX_VISIBLE_ROWS filas visibles):
      solo cambia al cargar/limpiar, no al seleccionar tomas.
    - Sin foco de teclado: los atajos (Espacio, ←/→, P, F) siguen yendo a la lista.
    - Clic en una fila → `filter_clicked(nombre)`; en TOTAL → `filter_clicked(None)`.
    """

    filter_clicked = Signal(object)

    def __init__(self, parent=None):
        cols = summary_columns()
        super().__init__(0, len(cols), parent)
        self._names: list[Optional[str]] = []
        self._selected: Optional[str] = None
        self.setObjectName("summary")
        self.setHorizontalHeaderLabels(cols)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.setAlternatingRowColors(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(SUMMARY_ROW_H)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Stretch)
        hh.setHighlightSections(False)
        hh.setSectionsClickable(False)
        hh.setMinimumSectionSize(30)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.cellClicked.connect(self._on_click)
        self._rows_for_height = -1
        self.set_rows([])

    def minimumSizeHint(self):  # noqa: N802
        sh = super().minimumSizeHint()
        sh.setWidth(0)
        return sh

    def _fit_height(self, n_rows: int) -> None:
        visible = max(1, min(n_rows, SUMMARY_MAX_VISIBLE_ROWS))
        if visible == self._rows_for_height:
            return
        self._rows_for_height = visible
        header_h = self.horizontalHeader().sizeHint().height()
        self.setFixedHeight(header_h + visible * SUMMARY_ROW_H + 2 * self.frameWidth() + 2)

    @staticmethod
    def _item(text: str, align=Qt.AlignRight | Qt.AlignVCenter, color: Optional[str] = None,
              bold: bool = False, tip: str = "") -> QTableWidgetItem:
        it = QTableWidgetItem(text)
        it.setTextAlignment(align)
        if color:
            it.setForeground(QColor(color))
        if bold:
            font = it.font()
            font.setBold(True)
            it.setFont(font)
        if tip:
            it.setToolTip(tip)
        return it

    def set_rows(self, rows: list[dict], field_modes: Optional[dict] = None) -> None:
        """``field_modes`` ({filtro: FieldMode}): filtros con coma medidos en el centro se
        marcan con el nombre en ámbar y el diagnóstico en el tooltip (sin cambiar anchos)."""
        field_modes = field_modes or {}
        total = dict(name=None, total=sum(r["total"] for r in rows), ok=sum(r["ok"] for r in rows),
                     bad=sum(r["bad"] for r in rows), analyzed=sum(r["analyzed"] for r in rows),
                     manual=sum(r["manual"] for r in rows), errors=sum(r["errors"] for r in rows),
                     user_ok=sum(r["user_ok"] for r in rows), user_bad=sum(r["user_bad"] for r in rows),
                     folder=sum(r["folder"] for r in rows))
        all_rows = list(rows) + [total]
        self.setUpdatesEnabled(False)
        self.blockSignals(True)
        self.setRowCount(len(all_rows))
        self._names = []
        for i, r in enumerate(all_rows):
            is_total = r["name"] is None
            name = "TOTAL" if is_total else r["name"]
            pct = f"{100.0 * r['bad'] / r['total']:.0f} %" if r["total"] else "—"
            tip_parts = [tr("{name}: {ok} aceptadas, {bad} rechazadas de {n}", "{name}: {ok} accepted, {bad} rejected of {n}",
                            name=name, ok=r["ok"], bad=r["bad"], n=r["total"]),
                         tr("Analizadas: {a}/{n}", "Analyzed: {a}/{n}", a=r["analyzed"], n=r["total"])]
            raws = r.get("raws") or {}
            if raws and (len(raws) > 1 or next(iter(raws)) != name):
                tip_parts.append(tr("FILTER en los headers (unificados): ", "FILTER in the headers (merged): ") + ", ".join(
                    f"«{k}» ×{v}" for k, v in sorted(raws.items(), key=lambda kv: (-kv[1], kv[0]))))
            if r["user_ok"] or r["user_bad"]:
                tip_parts.append(tr("{icon} Manuales tuyas: {ok} aceptadas y {bad} rechazadas "
                                    "(incluidas en Aceptadas / Rechazadas)",
                                    "{icon} Your manual marks: {ok} accepted and {bad} rejected "
                                    "(included in Accepted / Rejected)",
                                    icon=MANUAL_ICON, ok=r["user_ok"], bad=r["user_bad"]))
            if r["folder"]:
                tip_parts.append(tr("{icon} Estado por carpeta (rejected/ u organized/): {n}",
                                    "{icon} State from folder (rejected/ or organized/): {n}", icon=FOLDER_ICON, n=r["folder"]))
            if r["errors"]:
                tip_parts.append(tr("Con errores de lectura/análisis: {n}", "With read/analysis errors: {n}", n=r["errors"]))
            fmode = field_modes.get(r["name"]) if not is_total else None
            if fmode is not None and fmode.diagnosis.status != "sin_datos":
                tip_parts.append(fmode.diagnosis.describe())
                tip_parts.extend(fmode.notes)
            tip_parts.append(tr("Clic: mostrar solo este filtro en la lista", "Click: show only this filter in the list")
                             if not is_total else tr("Clic: mostrar todos los filtros", "Click: show all filters"))
            tip = "\n".join(tip_parts)
            name_color = FIELD_TEXT if fmode is not None and (fmode.central_pct or fmode.diagnosis.status == "guiado") else None
            self.setItem(i, 0, self._item(name, Qt.AlignLeft | Qt.AlignVCenter, color=name_color, bold=is_total, tip=tip))
            self.setItem(i, 1, self._item(str(r["total"]), bold=is_total, tip=tip))
            self.setItem(i, 2, self._item(str(r["ok"]), color=OK_TEXT if r["ok"] else MUTED,
                                          bold=is_total, tip=tip))
            self.setItem(i, 3, self._item(str(r["bad"]), color=BAD_TEXT if r["bad"] else MUTED,
                                          bold=is_total, tip=tip))
            self.setItem(i, 4, self._item(pct, color=MUTED if not r["bad"] else None,
                                          bold=is_total, tip=tip))
            n_user = r["user_ok"] + r["user_bad"]
            man = (f"{r['user_ok']} ✓ · {r['user_bad']} ✗" if n_user else "—")
            self.setItem(i, 5, self._item(man, color=MANUAL_TEXT if n_user else MUTED, bold=is_total, tip=tip))
            self._names.append(r["name"])
        self.blockSignals(False)
        self._fit_height(len(all_rows))
        self._sync_selection()
        self.setUpdatesEnabled(True)

    def set_selected_filter(self, name: Optional[str]) -> None:
        """Resalta la fila del filtro activo en el ComboBox (TOTAL = todos)."""
        self._selected = name
        self._sync_selection()

    def _sync_selection(self) -> None:
        self.blockSignals(True)
        self.clearSelection()
        if self._selected in self._names:
            self.selectRow(self._names.index(self._selected))
        self.blockSignals(False)

    def _on_click(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._names):
            self.filter_clicked.emit(self._names[row])


# --------------------------------------------------------------------------- #
# Visor Blink
# --------------------------------------------------------------------------- #

class BlinkViewer(QFrame):
    metric_fn = None        # (frame, clave) → valor mostrado; None = atributo de la toma
    prev_requested = Signal()
    next_requested = Signal()
    stretch_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self._shape = None

        self.view = pg.ImageView()
        self.view.ui.roiBtn.hide()
        self.view.ui.menuBtn.hide()
        self.view.ui.histogram.hide()
        self.view.getView().setBackgroundColor(BG)
        self.view.getView().setMenuEnabled(False)
        # Límites de zoom/paneo: zoom out hasta el encuadre completo, zoom in hasta
        # ver el 10 % de la imagen (MAX_ZOOM_FRACTION).
        self._fit_rect: Optional[QRectF] = None
        self._fitted = True   # True mientras el usuario no haga zoom/paneo tras un reset
        self.view.getView().sigResized.connect(self._on_view_resized)
        self.view.getView().sigRangeChangedManually.connect(self._on_user_zoom)

        # Línea de información: su ancho NO depende del texto (nombres largos
        # se recortan); si dependiera, cambiar de toma ensancharía la ventana
        # y movería el splitter y la imagen.
        self.info = QLabel(tr("Abre una Carpeta Raíz para empezar", "Open a Root Folder to start"))
        self.info.setObjectName("info")
        self.info.setTextFormat(Qt.RichText)
        self.info.setWordWrap(False)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.info.setMinimumWidth(0)
        self._info_frame: Optional[tuple] = None

        self.btn_prev = QPushButton(tr("⏮ Anterior", "⏮ Previous"))
        self.btn_play = QPushButton("▶ Play")
        self.btn_play.setCheckable(True)
        self.btn_next = QPushButton(tr("Siguiente ⏭", "Next ⏭"))
        for b in (self.btn_prev, self.btn_play, self.btn_next):
            b.setFocusPolicy(Qt.NoFocus)

        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(1, 20)            # x 0.1 s
        self.speed.setValue(5)
        self.speed.setFixedWidth(160)
        self.speed.setFocusPolicy(Qt.NoFocus)
        self.speed_label = QLabel()
        self.speed_label.setObjectName("muted")
        self.speed_label.setFixedWidth(52)

        self.btn_reset = QPushButton("⤢ Reset View")
        self.btn_reset.setToolTip(tr("Mostrar la imagen completa (F)", "Show the full image (F)"))
        self.btn_reset.setFocusPolicy(Qt.NoFocus)
        self.btn_reset.setEnabled(False)

        self.stf = QCheckBox("Auto-Stretch (STF)")
        self.stf.setChecked(True)
        self.stf.setFocusPolicy(Qt.NoFocus)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.next_requested)

        controls = QHBoxLayout()
        controls.addWidget(self.btn_prev)
        controls.addWidget(self.btn_play)
        controls.addWidget(self.btn_next)
        controls.addSpacing(16)
        lbl = QLabel(tr("Velocidad", "Speed"))
        lbl.setObjectName("muted")
        controls.addWidget(lbl)
        controls.addWidget(self.speed)
        controls.addWidget(self.speed_label)
        controls.addStretch(1)
        controls.addWidget(self.btn_reset)
        controls.addSpacing(8)
        controls.addWidget(self.stf)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.info)
        lay.addLayout(controls)

        self.btn_prev.clicked.connect(self.prev_requested)
        self.btn_next.clicked.connect(self.next_requested)
        self.btn_play.toggled.connect(self._on_play)
        self.speed.valueChanged.connect(self._on_speed)
        self.stf.toggled.connect(self.stretch_toggled)
        self.btn_reset.clicked.connect(self.reset_view)
        self._on_speed(self.speed.value())

    # --- reproducción ----------------------------------------------------- #
    def _on_speed(self, v: int) -> None:
        self.speed_label.setText(f"{v / 10:.1f} s")
        self.timer.setInterval(v * 100)

    def _on_play(self, playing: bool) -> None:
        self.btn_play.setText("⏸ Pause" if playing else "▶ Play")
        if playing:
            self.timer.start()
        else:
            self.timer.stop()

    def toggle_play(self) -> None:
        self.btn_play.toggle()

    def stop(self) -> None:
        if self.btn_play.isChecked():
            self.btn_play.setChecked(False)

    # --- imagen ----------------------------------------------------------- #
    def show_image(self, img: np.ndarray) -> None:
        shape = img.shape[:2]
        first = shape != self._shape
        axes = {"t": None, "x": 1, "y": 0, "c": 2 if img.ndim == 3 else None}
        self.view.setImage(img, autoRange=False, autoLevels=False, levels=(0, 255),
                           autoHistogramRange=False, axes=axes)
        self._shape = shape
        self.btn_reset.setEnabled(True)
        if first:
            self.reset_view()

    def clear(self, message: str = "") -> None:
        self.view.clear()
        self._shape = None
        self._fit_rect = None
        self.view.getView().setLimits(xMin=None, xMax=None, yMin=None, yMax=None,
                                      maxXRange=None, maxYRange=None,
                                      minXRange=None, minYRange=None)
        self.btn_reset.setEnabled(False)
        self._info_frame = None
        self.info.setToolTip("")
        self.info.setText(html.escape(message))

    # --- zoom / encuadre -------------------------------------------------- #
    FIT_PADDING = 0.02
    # Zoom in máximo: en el eje que llena el visor se ve el 10 % de la imagen
    # (10 % del ancho o del alto, no del área); en el otro eje, algo más.
    MAX_ZOOM_FRACTION = 0.10

    def _compute_fit_rect(self) -> Optional[QRectF]:
        """Rectángulo (coords de imagen) que muestra la imagen completa ajustada al visor.

        Tiene la misma proporción que el visor, así que es justo lo que se ve
        en el estado inicial; es también el zoom out máximo y el área de paneo.
        """
        if self._shape is None:
            return None
        vb = self.view.getView()
        vw, vh = vb.width(), vb.height()
        if vw < 2 or vh < 2:
            return None
        h, w = self._shape
        pad = 1.0 + 2 * self.FIT_PADDING
        fw, fh = w * pad, h * pad
        ratio = vw / vh
        if fw / fh > ratio:
            fh = fw / ratio
        else:
            fw = fh * ratio
        return QRectF(w / 2 - fw / 2, h / 2 - fh / 2, fw, fh)

    def _apply_limits(self) -> None:
        rect = self._compute_fit_rect()
        self._fit_rect = rect
        if rect is None:
            return
        # Rango mínimo con la misma proporción que el visor (no pelea con el
        # aspecto bloqueado): el encuadre completo escalado de modo que el eje
        # que limita muestre MAX_ZOOM_FRACTION de la imagen (sin el margen).
        k = self.MAX_ZOOM_FRACTION / (1.0 + 2 * self.FIT_PADDING)
        self.view.getView().setLimits(
            xMin=rect.left(), xMax=rect.right(), yMin=rect.top(), yMax=rect.bottom(),
            maxXRange=rect.width(), maxYRange=rect.height(),
            minXRange=rect.width() * k, minYRange=rect.height() * k)

    def _on_user_zoom(self, *_args) -> None:
        self._fitted = False

    def reset_view(self) -> None:
        """Vuelve al encuadre inicial: imagen completa ajustada al visor."""
        self._fitted = True
        self._apply_limits()
        if self._fit_rect is not None:
            self.view.getView().setRange(rect=self._fit_rect, padding=0)

    def _on_view_resized(self, *_args) -> None:
        if self._shape is None:
            return
        self._apply_limits()
        if self._fitted and self._fit_rect is not None:
            self.view.getView().setRange(rect=self._fit_rect, padding=0)

    def set_info(self, f: FrameInfo, index: int, total: int) -> None:
        self._info_frame = (f, index, total)
        self.info.setToolTip(f.name)
        self._render_info()

    def _render_info(self) -> None:
        if self._info_frame is None:
            return
        f, index, total = self._info_frame
        status_txt = state_word(f.useful).upper() + (f" {MANUAL_ICON} " + tr("manual", "manual") if f.user_manual else "")
        status = (f'<span style="color:{OK_TEXT}">{status_txt}</span>' if f.useful
                  else f'<span style="color:{BAD_TEXT}">{status_txt}</span>')
        bg = (f"BG {_fmt(f.bg_rate, '.2f')} ADU/s" if f.bg_rate is not None
              else f"BG {_fmt(f.background, '.0f')}")
        val = self.metric_fn or getattr          # FramesModel.shown: valores del centro con coma
        rest = [f"{f.filter_name}", f"FWHM {_fmt(val(f, 'fwhm'), '.2f')}", f"Ecc {_fmt(val(f, 'eccentricity'), '.2f')}",
                f"★ {_fmt(f.star_count, 'd')}", bg]
        sep = "  |  "
        # Espacio que queda para el nombre (medido en negrita, el caso más ancho).
        bold = self.info.font()
        bold.setBold(True)
        fm = QFontMetrics(bold)
        fixed = sep.join([f"{index}/{total}", "", *rest, status_txt])
        avail = self.info.width() - fm.horizontalAdvance(fixed) - 12
        name = fm.elidedText(f.name, Qt.ElideMiddle, max(avail, 40))
        parts = [f"<b>{index}/{total}</b>", html.escape(name), f"<b>{html.escape(f.filter_name)}</b>",
                 *map(html.escape, rest[1:]), status]
        self.info.setText(" &nbsp;|&nbsp; ".join(parts))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._render_info()


# --------------------------------------------------------------------------- #
# Ventana principal
# --------------------------------------------------------------------------- #

def _load_verb(msg: str) -> str:
    """Verbo del título al cargar la carpeta: la carga tiene dos fases con su propio "X de Y"
    (leer headers y, si hace falta, comprobar el hash rápido contra el caché)."""
    if msg.startswith(tr("Comprobando", "Checking")):
        return tr("Comprobando", "Checking")
    if msg.startswith(tr("Recuperando", "Restoring")):
        return tr("Recuperando caché", "Restoring cache")
    return tr("Leyendo", "Reading")


def clear_manual_text() -> str:
    return tr("Quitar marca manual (volver al criterio automático)", "Remove manual mark (back to automatic criterion)")


def trash_key_text() -> str:
    """Botón por defecto del diálogo de Supr."""
    return tr("Enviar a Papelera", "Move to Trash")


LEFT_RATIO = 2 / 5          # lista de tomas : visor = 2 : 3 (petición del usuario, 2026-12-07)
LEFT_MIN_W = 360


class RatioSplitter(QSplitter):
    """QSplitter horizontal de dos paneles que conserva la proporción del primero.

    Al redimensionar / maximizar / restaurar reparte el ancho según ``ratio`` (los stretch factors de Qt
    solo reparten el *extra*, no conservan una proporción). Si el usuario arrastra el divisor, la nueva
    proporción se mantiene en la sesión; ``reset_ratio()`` vuelve al valor por defecto.
    """

    def __init__(self, ratio: float, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.default_ratio = ratio
        self.ratio = ratio
        self.setStretchFactor(0, 2)
        self.setStretchFactor(1, 3)
        self.splitterMoved.connect(self._on_moved)

    def _available(self) -> int:
        return max(0, self.width() - self.handleWidth() * max(0, self.count() - 1))

    def apply_ratio(self) -> None:
        total = self._available()
        if self.count() != 2 or total <= 0:
            return
        left = int(round(total * self.ratio))
        self.setSizes([left, total - left])

    def reset_ratio(self) -> None:
        self.ratio = self.default_ratio
        self.apply_ratio()

    def _on_moved(self, _pos: int, _index: int) -> None:
        total = self._available()
        if total > 0:
            self.ratio = min(0.85, max(0.15, self.sizes()[0] / total))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.apply_ratio()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.apply_ratio()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self._set_normal_geometry()

        self.root: Optional[Path] = None
        self.mode = fo.MODE_NONE
        self._worker = None
        self._busy = False
        self._current_uid: Optional[int] = None
        self._pending_path = None             # toma a seleccionar tras recargar (cambio de idioma)
        self._chain: Optional[dict] = None    # ORGANIZAR tras importar: cola de objetos {queue, cur, stage, done, skipped}
        migrate_app_settings()
        # Configuración de la sesión (del JSON de la Carpeta Raíz; por defecto hasta abrir una):
        # nivel de rechazo + Avanzada, perfil del filtro (opcional) + asignaciones FILTER → filtro,
        # coma de campo («¿corrector/reductor?» por tren óptico + región central)
        self.rej_config = rj.RejectionConfig()
        eq.set_filter_settings(eq.FilterSettings())
        fc.set_optics_settings(fc.OpticsSettings())
        self._field_modes: dict = {}          # {filtro: field_check.FieldMode} del último etiquetado
        self._field_notes: dict = {}
        self._asked_trains: set = set()       # trenes preguntados en esta sesión ("más tarde")
        self._asking = False
        self.reject_panel: Optional[RejectionPanel] = None
        # Sesión de la carpeta abierta (fits_organizer_session.json en la raíz): única fuente de verdad
        self.acache: Optional[ac.AnalysisCache] = None
        self._cache_info = ""                 # "420 de 425 tomas desde el caché" (línea del resumen)
        # Archivos que no son tomas (apilados, masters, no FITS…): solo para listarlos, nunca se tocan
        self._ignored: list = []
        self._an_stats: Optional[dict] = None  # datos del análisis en curso (caché / reanálisis)
        self._an_gains: dict = {}
        self._all_analyzed = False             # True → el botón de análisis es «Reanalizar»
        self._load_changes = ""                # «3 tomas nuevas y 1 modificada» detectadas al abrir
        self._cache_warned: Optional[str] = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)     # agrupa clics seguidos de Aceptada / Rechazada
        self._save_timer.timeout.connect(self._save_cache)

        self.cache = DisplayCache()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.prefetch_signals = PrefetchSignals()

        self.model = FramesModel(self)
        self.proxy = FramesProxy(self)
        self.proxy.setSourceModel(self.model)

        self._summary_timer = QTimer(self)
        self._summary_timer.setSingleShot(True)
        self._summary_timer.setInterval(150)
        self._summary_timer.timeout.connect(self._update_counters)

        self._build_ui()
        self._build_menu()
        self._build_shortcuts()
        self._connect()
        self._update_buttons()
        self._update_counters()

    # ------------------------------------------------------------------ UI #
    _library_base = ""       # última carpeta base vista en la Biblioteca (mientras la app esté abierta)

    def _build_ui(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        # Barra superior
        top = QHBoxLayout()
        self.btn_open = QPushButton("📂 " + tr("Abrir carpeta", "Open Folder"))
        self.btn_open.setObjectName("primary")
        self.btn_import = QPushButton("📥 " + tr("Importar", "Import"))
        self.btn_import.setObjectName("primary")
        self.btn_import.setToolTip(tr("Trae las tomas nuevas (USB del ASIAIR / Stellavita, otro USB o una carpeta) a la carpeta base",
                                      "Brings the new frames (ASIAIR / Stellavita USB, any other USB or a folder) into the base folder"))
        self.btn_library = QPushButton("📚 " + tr("Biblioteca", "Library"))
        self.btn_library.setToolTip(tr("Tus objetos de la carpeta base: tomas, integración, noches y calibración (solo lectura)",
                                       "Your objects in the base folder: frames, integration, nights and calibration (read only)"))
        self.btn_clear = QPushButton("🧹 Clear")
        self.btn_clear.setObjectName("danger")
        self.btn_clear.setToolTip(tr("Limpia la sesión actual (no borra archivos del disco)",
                                        "Clears the current session (does not delete files from disk)"))
        self.root_label = ElidedLabel(tr("Ninguna carpeta abierta", "No folder open"))
        self.root_label.setObjectName("muted")
        self.root_label.setMinimumWidth(120)

        self.btn_reject = QPushButton()
        self.btn_reject.setObjectName("toggle")
        self.btn_reject.setToolTip(tr("Panel de rechazo: nivel Simple (5 niveles), umbrales por filtro "
                                      "(Avanzada) y datos del equipo",
                                      "Rejection panel: Simple level (5 levels), per-filter thresholds "
                                      "(Advanced) and equipment data"))
        self._update_reject_button()
        # Va donde estaba el resumen "Ha: X/Y | OSC: X/Y" (quitado): análisis con perfil del filtro, opcional
        self.chk_filter = QCheckBox(tr("Usar perfil del filtro", "Use filter profile"))
        self.chk_filter.setObjectName("filterProfile")
        self.chk_filter.setToolTip(tr(
            "Desactivado (por defecto): los límites del equipo usan valores genéricos (λ 550 nm, tipo según OSC/mono).\n"
            "Activado: usa la longitud de onda, el ancho de banda y el tipo de cada filtro (fondo esperado).\n"
            "Antes de analizar se pide confirmar los nombres de FILTER que no se reconozcan.",
            "Off (default): the equipment limits use generic values (λ 550 nm, type from OSC/mono).\n"
            "On: uses each filter's wavelength, bandwidth and type (expected background).\n"
            "Before analyzing, you are asked to confirm FILTER names that are not recognized."))
        self.chk_filter.setChecked(eq.get_filter_settings().use_filter)
        # Botón único: «Ejecutar Análisis Batch» mientras falten tomas por medir, «Reanalizar» cuando todas
        # están en el caché. Ancho fijo al de la etiqueta más larga: cambiar de texto no mueve la barra.
        self.btn_analyze = QPushButton(analyze_text())
        self.btn_analyze.setObjectName("primary")
        self.btn_analyze.ensurePolished()
        w = 0
        for text in (analyze_text(), reanalyze_text()):
            self.btn_analyze.setText(text)
            w = max(w, self.btn_analyze.sizeHint().width())
        self.btn_analyze.setText(analyze_text())
        self.btn_analyze.setMinimumWidth(w)

        # Selector de idioma centrado: los dos lados tienen el mismo ancho (política Ignored + stretch igual)
        self.lang_combo = QComboBox()
        self.lang_combo.setObjectName("language")
        for code, name in i18n.LANGUAGES.items():
            self.lang_combo.addItem(name, code)
        self.lang_combo.setCurrentIndex(max(self.lang_combo.findData(i18n.language()), 0))
        self.lang_combo.setToolTip(tr("Idioma de la interfaz", "Interface language"))
        self.lang_combo.setFocusPolicy(Qt.NoFocus)
        self.lang_combo.activated.connect(self._on_language_chosen)

        left_box, right_box = QWidget(), QWidget()
        left_top = QHBoxLayout(left_box)
        left_top.setContentsMargins(0, 0, 0, 0)
        left_top.addWidget(self.btn_import)
        left_top.addWidget(self.btn_open)
        left_top.addWidget(self.btn_library)
        left_top.addWidget(self.btn_clear)
        left_top.addWidget(self.root_label, 1)
        right_top = QHBoxLayout(right_box)
        right_top.setContentsMargins(0, 0, 0, 0)
        right_top.addStretch(1)
        right_top.addWidget(self.chk_filter)
        right_top.addSpacing(8)
        right_top.addWidget(self.btn_reject)
        right_top.addWidget(self.btn_analyze)
        # Mismo stretch y política Ignored: con sitio, los dos lados miden igual (selector en el centro);
        # sin sitio, cada lado conserva su mínimo y el selector se desplaza un poco.
        self._top_sides = (left_box, right_box)
        for box in self._top_sides:
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._fit_top_sides()
        top.addWidget(left_box, 1)
        top.addSpacing(6)
        top.addWidget(self.lang_combo)
        top.addSpacing(6)
        top.addWidget(right_box, 1)
        outer.addLayout(top)

        # Panel izquierdo: filtros + tabla
        left = QFrame()
        left.setObjectName("panel")
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(8, 8, 8, 8)

        filt = QHBoxLayout()
        self.status_group = QButtonGroup(self)
        self.status_group.setExclusive(True)
        for i, text in enumerate(status_button_labels()):
            b = QPushButton(f"{text} (0)")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            if i == 0:
                b.setChecked(True)
            self.status_group.addButton(b, i)
            filt.addWidget(b)
        filt.addStretch(1)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem(tr("Todos los Filtros", "All Filters"), None)
        self.filter_combo.setMinimumWidth(160)
        self.filter_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter_combo.setMinimumContentsLength(14)
        filt.addWidget(self.filter_combo)
        left_lay.addLayout(filt)

        self.table = FramesTable()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_NAME, Qt.AscendingOrder)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setup_columns()
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_context_menu)
        left_lay.addWidget(self.table, 1)

        # Resumen del análisis por filtro (sustituye al antiguo "FILTRO: aceptadas/total" de la barra superior)
        sum_head = QHBoxLayout()
        sum_head.setContentsMargins(0, 4, 0, 0)
        sum_title = QLabel(tr("Resumen del análisis por filtro", "Analysis summary by filter"))
        sum_title.setObjectName("sectionTitle")
        self.summary_status = ElidedLabel("", elide=Qt.ElideLeft)
        self.summary_status.setObjectName("summaryStatus")
        self.summary_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sum_head.addWidget(sum_title)
        sum_head.addWidget(self.summary_status, 1)
        left_lay.addLayout(sum_head)
        self.summary = SummaryTable()
        left_lay.addWidget(self.summary)

        hint = ElidedLabel(tr("Espacio / X: alternar Aceptada/Rechazada · ←/→: anterior/siguiente · P: Play/Pause · "
                              "F: Reset View · {key}: Papelera",
                              "Space / X: toggle Accepted/Rejected · ←/→: previous/next · P: Play/Pause · "
                              "F: Reset View · {key}: Trash", key=trash_key_label()),
                           elide=Qt.ElideRight)
        hint.setObjectName("muted")
        left_lay.addWidget(hint)

        # Panel derecho: visor + acciones
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        self.viewer = BlinkViewer()
        self.viewer.metric_fn = self.model.shown
        right_lay.addWidget(self.viewer, 1)

        actions = QFrame()
        actions.setObjectName("panel")
        act_lay = QHBoxLayout(actions)
        act_lay.setContentsMargins(8, 8, 8, 8)
        self.btn_organize = QPushButton(ORGANIZE_TEXT)
        self.btn_organize.setObjectName("primary")
        self.btn_toggle = QPushButton("SEND TO SINGLE FOLDER")
        self.btn_toggle.setObjectName("toggle")
        self.btn_trash = QPushButton("🗑 " + tr("Enviar Rechazadas a la Papelera", "Send Rejected to Trash"))
        self.btn_trash.setObjectName("danger")
        # Solo en modo pruebas: deshacer la última importación (import_log.py)
        self.btn_undo_import = QPushButton("↩ " + tr("Deimportar", "Undo import"))
        self.btn_undo_import.setToolTip(tr("Modo pruebas: deshace la última importación y deja las carpetas como antes",
                                           "Test mode: undoes the last import and leaves the folders as they were"))
        self.btn_undo_import.setFocusPolicy(Qt.NoFocus)
        for b in (self.btn_organize, self.btn_toggle, self.btn_trash, self.btn_open, self.btn_import, self.btn_clear,
                  self.btn_library,
                  self.btn_analyze, self.btn_reject, self.chk_filter):
            b.setFocusPolicy(Qt.NoFocus)
        act_lay.addWidget(self.btn_organize)
        act_lay.addWidget(self.btn_toggle)
        act_lay.addStretch(1)
        act_lay.addWidget(self.btn_trash)
        act_lay.addWidget(self.btn_undo_import)
        self.btn_undo_import.setVisible(test_mode())
        right_lay.addWidget(actions)

        # Proporción pedida por el usuario: lista 2/5 · visor 3/5 (se mantiene al redimensionar / maximizar;
        # arrastrar el divisor cambia la proporción durante la sesión, Ver → Restablecer la vuelve a 2/5)
        left.setMinimumWidth(LEFT_MIN_W)
        left.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        splitter = RatioSplitter(LEFT_RATIO)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setChildrenCollapsible(False)
        self.splitter = splitter
        outer.addWidget(splitter, 1)

        self.setCentralWidget(central)
        self.statusBar().showMessage(tr("Listo", "Ready"))
        # «Archivos ignorados» en la barra de estado (derecha): no ocupa sitio en el panel izquierdo
        self.btn_ignored = QToolButton()
        self.btn_ignored.setAutoRaise(True)
        self.btn_ignored.setFocusPolicy(Qt.NoFocus)
        self.btn_ignored.clicked.connect(self.show_ignored)
        self.btn_ignored.setVisible(False)
        self.statusBar().addPermanentWidget(self.btn_ignored)

    def _fit_top_sides(self) -> None:
        """Mínimo de cada lado de la barra superior = lo que necesitan sus botones (cambia con el nivel)."""
        for box in getattr(self, "_top_sides", ()):
            box.setMinimumWidth(box.layout().minimumSize().width())

    # ------------------------------------------------------------ idioma #
    def _on_language_chosen(self, _index: int) -> None:
        """Cambio de idioma en caliente: guarda la elección y reconstruye la ventana con la misma carpeta."""
        code = self.lang_combo.currentData()
        if code == i18n.language():
            return
        if self._busy or self._asking:
            self.lang_combo.setCurrentIndex(max(self.lang_combo.findData(i18n.language()), 0))
            QMessageBox.information(self, APP_NAME, tr(
                "Hay una operación en curso. Cambia el idioma cuando termine.",
                "An operation is in progress. Change the language when it finishes."))
            return
        save_settings(language=code)
        switch_language(self, code)

    def _set_normal_geometry(self) -> None:
        """Tamaño «normal» (al des-maximizar): 1500×900 o el 90 % de la pantalla si es menor, centrado.

        La ventana se abre maximizada (``main`` → ``showMaximized``); esto es solo el tamaño al que
        vuelve con el botón de restaurar.
        """
        w, h = 1500, 900
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(w, int(avail.width() * 0.9))
            h = min(h, int(avail.height() * 0.9))
            self.resize(w, h)
            self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)
        else:
            self.resize(w, h)

    def _build_menu(self) -> None:
        m_file = self.menuBar().addMenu(tr("&Archivo", "&File"))
        act_open = QAction(tr("Abrir carpeta…", "Open Folder…"), self)
        act_open.setShortcut(QKeySequence.Open)
        act_open.triggered.connect(self.open_folder)
        m_file.addAction(act_open)
        act_import = QAction(tr("Importar tomas…", "Import frames…"), self)
        act_import.setShortcut(QKeySequence("Ctrl+I"))
        act_import.triggered.connect(self.open_import)
        m_file.addAction(act_import)
        act_reload = QAction(tr("Recargar carpeta", "Reload folder"), self)
        # F5 explícito: QKeySequence.Refresh en macOS es ⌘R y chocaría con «Panel de rechazo» (Ctrl+R = ⌘R)
        act_reload.setShortcut(QKeySequence(Qt.Key_F5))
        act_reload.triggered.connect(self.reload_folder)
        m_file.addAction(act_reload)
        self.act_clear = QAction(tr("Clear (limpiar sesión)…", "Clear (clear session)…"), self)
        self.act_clear.triggered.connect(self.clear_session)
        m_file.addAction(self.act_clear)
        self.act_ignored = QAction(tr("Archivos ignorados (apilados, no FITS)…", "Ignored files (stacks, non-FITS)…"), self)
        self.act_ignored.triggered.connect(self.show_ignored)
        m_file.addAction(self.act_ignored)
        m_file.addSeparator()
        act_quit = QAction(tr("Salir", "Quit"), self)
        act_quit.setShortcut(QKeySequence.Quit)
        act_quit.setMenuRole(QAction.QuitRole)     # macOS: va al menú de la app (⌘Q)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

        m_edit = self.menuBar().addMenu(tr("&Edición", "&Edit"))
        act_panel = QAction(tr("Panel de rechazo…", "Rejection panel…"), self)
        act_panel.setShortcut(QKeySequence("Ctrl+R"))
        act_panel.triggered.connect(self.open_rejection_panel)
        m_edit.addAction(act_panel)
        self.act_review_filters = QAction(tr("Revisar filtros detectados…", "Review detected filters…"), self)
        self.act_review_filters.triggered.connect(self.review_filters)
        m_edit.addAction(self.act_review_filters)
        self.act_optics = QAction(tr("Corrector / región central (coma de campo)…", "Corrector / central region (field coma)…"), self)
        self.act_optics.triggered.connect(self.edit_optics)
        m_edit.addAction(self.act_optics)
        # Misma acción que el botón de análisis de la barra superior (texto sincronizado)
        self.act_analyze = QAction(tr("Ejecutar análisis batch", "Run batch analysis"), self)
        self.act_analyze.triggered.connect(self.analyze_clicked)
        m_edit.addAction(self.act_analyze)
        self.act_ignore_cur = QAction(tr("Ignorar la toma seleccionada (no es una toma: apilado, master…)…",
                                       "Ignore the selected frame (not a sub: stack, master…)…"), self)
        self.act_ignore_cur.triggered.connect(self.ignore_current)
        m_edit.addAction(self.act_ignore_cur)
        m_edit.addSeparator()
        # Overrides manuales de la toma seleccionada (también en el clic derecho de la lista)
        self.act_accept_manual = QAction(f"{MANUAL_ICON} " + tr("Aceptar manualmente la toma seleccionada",
                                                             "Manually accept the selected frame"), self)
        self.act_accept_manual.setShortcut(QKeySequence("Ctrl+Shift+A"))
        self.act_accept_manual.triggered.connect(lambda: self.set_current_manual(True))
        m_edit.addAction(self.act_accept_manual)
        self.act_reject_manual = QAction(f"{MANUAL_ICON} " + tr("Rechazar manualmente la toma seleccionada",
                                                             "Manually reject the selected frame"), self)
        self.act_reject_manual.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.act_reject_manual.triggered.connect(lambda: self.set_current_manual(False))
        m_edit.addAction(self.act_reject_manual)
        self.act_clear_manual = QAction(clear_manual_text(), self)
        self.act_clear_manual.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.act_clear_manual.triggered.connect(self.clear_current_manual)
        m_edit.addAction(self.act_clear_manual)
        act_reset = QAction(tr("Restablecer todas las marcas manuales (volver a etiquetado automático)…",
                                 "Reset all manual marks (back to automatic labeling)…"), self)
        act_reset.triggered.connect(self.reset_manual)
        m_edit.addAction(act_reset)

        m_view = self.menuBar().addMenu(tr("&Ver", "&View"))
        act_ratio = QAction(tr("Restablecer proporción lista 2/5 · visor 3/5", "Reset proportion list 2/5 · viewer 3/5"), self)
        act_ratio.triggered.connect(lambda: self.splitter.reset_ratio())
        m_view.addAction(act_ratio)
        self._fix_menu_roles()

    def _fix_menu_roles(self) -> None:
        """macOS mueve al menú de la app las acciones cuyo texto *empieza* por quit/exit/about/config/
        setting/setup/options/preference (heurística en inglés de Qt). «Quitar marca manual» acabaría
        como «Quit»: todas sin rol salvo Salir (QuitRole). En Windows/Linux no cambia nada."""
        for menu_act in self.menuBar().actions():
            menu = menu_act.menu()
            for act in (menu.actions() if menu is not None else ()):
                if act.menuRole() != QAction.QuitRole:
                    act.setMenuRole(QAction.NoRole)

    def _build_shortcuts(self) -> None:
        for key in (Qt.Key_Space, Qt.Key_X):
            QShortcut(QKeySequence(key), self, activated=self.toggle_current_useful)
        QShortcut(QKeySequence(Qt.Key_Right), self, activated=self.next_frame)
        QShortcut(QKeySequence(Qt.Key_Left), self, activated=self.prev_frame)
        QShortcut(QKeySequence(Qt.Key_P), self, activated=self.viewer.toggle_play)
        QShortcut(QKeySequence(Qt.Key_F), self, activated=self.viewer.reset_view)
        # Papelera desde cualquier widget de la ventana (lista, tabla resumen, visor):
        # Supr / Delete, ⌫ (Backspace, la tecla "delete" del Mac) y Ctrl+⌫ (⌘⌫ en macOS, como el Finder)
        for seq in (QKeySequence(Qt.Key_Delete), QKeySequence(Qt.Key_Backspace), QKeySequence("Ctrl+Backspace")):
            QShortcut(seq, self, activated=self.trash_from_key)

    def _connect(self) -> None:
        self.btn_open.clicked.connect(self.open_folder)
        self.btn_import.clicked.connect(self.open_import)
        self.btn_library.clicked.connect(self.open_library)
        self.btn_clear.clicked.connect(self.clear_session)
        self.btn_analyze.clicked.connect(self.analyze_clicked)
        self.model.manual_changed.connect(self._schedule_cache_save)
        self.btn_organize.clicked.connect(self.process_and_organize)
        self.btn_toggle.clicked.connect(self.toggle_layout)
        self.btn_trash.clicked.connect(self.trash_rejected)
        self.btn_undo_import.clicked.connect(self.undo_last_import)
        self.status_group.idClicked.connect(self.proxy.set_status)
        self.filter_combo.currentIndexChanged.connect(
            lambda _i: self.proxy.set_filter_name(self.filter_combo.currentData()))
        self.filter_combo.currentIndexChanged.connect(lambda _i: self._update_status_counts())
        self.btn_reject.clicked.connect(self.open_rejection_panel)
        self.chk_filter.toggled.connect(self._on_filter_profile_toggled)
        self.model.stats_changed.connect(self._update_counters)
        # dataChanged también llega por cada toma analizada: se agrupa con un temporizador corto
        self.model.dataChanged.connect(lambda *_a: self._summary_timer.start())
        self.summary.filter_clicked.connect(self._on_summary_filter_clicked)
        self.filter_combo.currentIndexChanged.connect(
            lambda _i: self.summary.set_selected_filter(self.filter_combo.currentData()))
        self.model.stats_changed.connect(self._update_buttons)
        self.model.dataChanged.connect(self._on_model_data_changed)
        self.table.selectionModel().currentRowChanged.connect(self._on_current_row)
        self.table.toggle_requested.connect(self.toggle_current_useful)
        self.table.step_requested.connect(self._step)
        self.table.play_requested.connect(self.viewer.toggle_play)
        self.table.reset_view_requested.connect(self.viewer.reset_view)
        self.table.trash_requested.connect(self.trash_from_key)
        self.viewer.next_requested.connect(self.next_frame)
        self.viewer.prev_requested.connect(self.prev_frame)
        self.viewer.stretch_toggled.connect(lambda _on: self._show_current())

    # ------------------------------------------------------------ estado #
    def _update_counters(self) -> None:
        """Rellena la tabla resumen por filtro (aceptadas / rechazadas) y su línea de estado."""
        self._summary_timer.stop()
        frames = self.model.frames
        self._update_status_counts()
        self.summary.set_rows(summarize_by_filter(frames), self._field_modes)
        if not frames:
            self.summary_status.setText(tr("Sin tomas cargadas", "No frames loaded"))
            return
        analyzed = sum(1 for f in frames if f.analyzed)
        if analyzed == 0:
            text = tr("Sin analizar · {n} tomas", "Not analyzed · {n} frames", n=len(frames))
        elif analyzed < len(frames):
            text = tr("{a}/{n} analizadas", "{a}/{n} analyzed", a=analyzed, n=len(frames))
        else:
            text = tr("{a} analizadas · nivel {lvl}", "{a} analyzed · level {lvl}",
                      a=analyzed, lvl=self.rej_config.label)
            if eq.get_filter_settings().use_filter:
                text += " · " + tr("con perfil del filtro", "with filter profile")
        field_txt = self._field_short() if analyzed else ""
        if field_txt:
            text += f" · {field_txt}"
        if self._cache_info:
            text += f" · {self._cache_info}"
        self.summary_status.setText(text)

    def _update_status_counts(self) -> None:
        """«Todas (X)», «Aceptadas (X)», «Rechazadas (X)» con las tomas del filtro elegido en el combo."""
        name = self.filter_combo.currentData()
        frames = [f for f in self.model.frames if not name or f.filter_name == name]
        n_ok = sum(1 for f in frames if f.useful)
        for i, n in enumerate((len(frames), n_ok, len(frames) - n_ok)):
            self.status_group.button(i).setText(f"{status_button_labels()[i]} ({n})")

    def _on_summary_filter_clicked(self, name: Optional[str]) -> None:
        idx = self.filter_combo.findData(name) if name else 0
        if idx >= 0:
            self.filter_combo.setCurrentIndex(idx)

    def _update_filter_combo(self) -> None:
        current = self.filter_combo.currentData()
        names = sorted({f.filter_name for f in self.model.frames})
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem(tr("Todos los Filtros", "All Filters"), None)
        for n in names:
            self.filter_combo.addItem(n, n)
        idx = self.filter_combo.findData(current) if current else 0
        self.filter_combo.setCurrentIndex(max(idx, 0))
        self.filter_combo.blockSignals(False)
        self.proxy.set_filter_name(self.filter_combo.currentData())
        self.summary.set_selected_filter(self.filter_combo.currentData())
        self._update_status_counts()

    def _update_buttons(self) -> None:
        has = bool(self.model.frames)
        idle = not self._busy
        self.btn_open.setEnabled(idle)
        self.btn_import.setEnabled(idle)
        self.btn_library.setEnabled(idle)
        self.btn_undo_import.setEnabled(idle)
        can_clear = idle and (has or self.root is not None)
        self.btn_clear.setEnabled(can_clear)
        if hasattr(self, "act_clear"):
            self.act_clear.setEnabled(can_clear)
        self.btn_analyze.setEnabled(idle and has)
        if hasattr(self, "act_analyze"):
            self.act_analyze.setEnabled(idle and has)
        self.chk_filter.setEnabled(idle)
        if hasattr(self, "act_review_filters"):
            self.act_review_filters.setEnabled(idle and has)
        self.btn_organize.setEnabled(idle and has and self.root is not None)
        self.btn_toggle.setText("REORGANIZE" if self.mode == fo.MODE_ALL else "SEND TO SINGLE FOLDER")
        self.btn_toggle.setEnabled(idle and self.mode != fo.MODE_NONE)
        self.btn_toggle.setToolTip(
            tr("Devuelve las aceptadas de all/ a organized/<FILTRO>/",
               "Moves the accepted frames from all/ back to organized/<FILTER>/") if self.mode == fo.MODE_ALL
            else tr("Mueve todas las aceptadas de organized/<FILTRO>/ a una sola carpeta all/",
                    "Moves all accepted frames from organized/<FILTER>/ to a single folder all/"))
        n_bad = sum(1 for f in self.model.frames if not f.useful)
        self.btn_trash.setEnabled(idle and n_bad > 0)
        self.btn_trash.setText("🗑 " + tr("Enviar Rechazadas a la Papelera ({n})", "Send Rejected to Trash ({n})",
                                          n=n_bad))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_buttons()

    # ------------------------------------------------------- utilidades #
    @staticmethod
    def _progress_title(verb: str, done: int, total: int) -> str:
        """Título del diálogo de progreso: "Analizando 37 de 425 · Fits Organizer".
        Sin total conocido (fase indeterminada) queda "Analizando… · Fits Organizer"."""
        if total > 0:
            return tr("{verb} {d} de {t}", "{verb} {d} of {t}", verb=verb, d=min(done, total), t=total) \
                + f" · {APP_NAME}"
        return f"{verb}… · {APP_NAME}"

    def _run_task(self, worker, title: str, on_result, cancel_text: Optional[str] = None,
                  verb: "str | Callable[[str], str] | None" = None, note: str = "") -> None:
        """Lanza un worker con un QProgressDialog modal.

        ``verb`` va en el título con el avance "X de Y" (X = hechas, Y = total del worker). Puede ser una
        función ``mensaje -> verbo`` si el worker tiene varias fases (p. ej. Leyendo / Comprobando al cargar).
        ``note`` es una línea fija que se añade bajo el mensaje de cada avance (p. ej. "420 desde caché").
        """
        self.viewer.stop()
        self.pool.waitForDone()           # no mover archivos mientras se leen
        if cancel_text is None:
            cancel_text = tr("Cancelar", "Cancel")
        if verb is None:
            verb = tr("Procesando", "Processing")
        verb_of = verb if callable(verb) else (lambda _m, v=verb: v)
        label0 = f"{title}\n{note}" if note else title
        dlg = QProgressDialog(label0, cancel_text, 0, 0, self)
        dlg.setWindowTitle(self._progress_title(verb_of(title), 0, 0))
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(460)

        def on_progress(done: int, total: int, msg: str) -> None:
            # Título y texto antes de setValue: en un diálogo modal setValue procesa eventos y puede
            # entrar aquí con el avance siguiente; así el último título puesto es siempre el más reciente.
            dlg.setLabelText(f"{msg}\n{note}" if note else msg)
            dlg.setWindowTitle(self._progress_title(verb_of(msg), done, total))
            dlg.setMaximum(max(total, 1))
            dlg.setValue(min(done, max(total, 1)))

        worker.progress.connect(on_progress)
        dlg.canceled.connect(worker.cancel)
        if hasattr(worker, "result"):
            worker.result.connect(on_result)
        worker.error.connect(self._show_error)
        worker.finished.connect(dlg.close)
        worker.finished.connect(lambda: self._set_busy(False))
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._set_busy(True)
        dlg.show()
        worker.start()

    def _show_error(self, text: str) -> None:
        self._chain = None                # un error corta ORGANIZAR tras importar
        QMessageBox.critical(self, APP_NAME, tr("Se produjo un error:", "An error occurred:") + f"\n\n{text[-2000:]}")

    def _frames_in_view_order(self) -> list[FrameInfo]:
        out = []
        for r in range(self.proxy.rowCount()):
            src = self.proxy.mapToSource(self.proxy.index(r, 0))
            out.append(self.model.frames[src.row()])
        return out

    def _current_frame(self) -> Optional[FrameInfo]:
        return self.model.frame_by_uid(self._current_uid) if self._current_uid is not None else None

    def _select_uid(self, uid: Optional[int]) -> None:
        row = self.model.row_of(uid) if uid is not None else None
        if row is None:
            if self.proxy.rowCount():
                idx = self.proxy.index(0, COL_NAME)
            else:
                self._current_uid = None
                self.viewer.clear(tr("No hay tomas que mostrar con los filtros actuales",
                                     "No frames to show with the current filters"))
                return
        else:
            idx = self.proxy.mapFromSource(self.model.index(row, COL_NAME))
            if not idx.isValid():
                idx = self.proxy.index(0, COL_NAME) if self.proxy.rowCount() else QModelIndex()
        if idx.isValid():
            self.table.setCurrentIndex(idx)
            self.table.scrollTo(idx)

    # ----------------------------------------------------------- abrir #
    def open_folder(self) -> None:
        last = str(self.root) if self.root else load_settings().get("last_root")
        start = dialog_start_dir(last)
        folder = QFileDialog.getExistingDirectory(self, tr("Selecciona la Carpeta Raíz", "Select the Root Folder"), start)
        if folder:
            self._load_root(Path(folder))

    def open_library(self) -> None:
        """Biblioteca (solo lectura): empieza en la última carpeta base vista (o la de Importar). Si el usuario elige
        «Analizar en el visor», el objeto se abre como Carpeta Raíz."""
        self._flush_cache_save()          # para que las cifras del objeto abierto estén al día
        base = self._library_base or load_settings().get("import_base") or ""
        dlg = LibraryDialog(self, base)
        dlg.exec()
        if dlg.base is not None:
            self._library_base = str(dlg.base)       # solo en memoria: la Biblioteca no escribe nada
        if dlg.open_path is not None:
            self._load_root(dlg.open_path)
        dlg.deleteLater()

    def open_import(self) -> None:
        """Importar: primero se elige la carpeta base (el selector abre en la última usada; cancelar no hace nada) y
        después se abre el diálogo; al terminar se analizan los objetos que se marquen."""
        base = self._ask_import_base()
        if base is None:
            return
        save_settings(import_base=str(base))
        dlg = ImportDialog(self, load_settings(), save_settings, str(base))
        dlg.exec()
        if dlg.analyze_paths:
            self._start_import_chain(dlg.analyze_paths, dlg.analyze_organize)

    def _ask_import_base(self) -> Optional[Path]:
        """Selector de la carpeta base, abierto en la última usada. ``None`` si el usuario cancela."""
        settings = load_settings()
        start = Path(settings.get("import_base")
                     or dialog_start_dir(str(self.root) if self.root else settings.get("last_root")))
        while not start.is_dir() and start != start.parent:
            start = start.parent
        folder = QFileDialog.getExistingDirectory(
            self, tr("Carpeta base donde importar (donde viven tus objetos)",
                     "Base folder to import into (where your objects live)"), str(start))
        return Path(folder) if folder else None

    # --------------------------------- tras importar: analizar (y organizar) por objeto #
    def _start_import_chain(self, paths: list, organize: bool = True) -> None:
        """Para cada objeto elegido: abrir → analizar solo las tomas nuevas (conserva el análisis previo) y, con
        ``organize``, ORGANIZE FILES con el nivel de rechazo del objeto. Usa los mismos diálogos de progreso (cancelables) y de confirmación de
        filtros / óptica que el uso manual, una vez por objeto; nada se supone."""
        self._chain = {"queue": [Path(p) for p in paths], "cur": None, "stage": None, "done": [], "skipped": [],
                       "total": len(paths), "organize": organize}
        self._chain_next()

    def _chain_next(self) -> None:
        ch = self._chain
        if ch is None:
            return
        if not ch["queue"]:
            self._chain_finish()
            return
        ch["cur"] = ch["queue"].pop(0)
        ch["stage"] = "load"
        self._chain_when_idle(lambda: self._load_root(ch["cur"]))

    def _chain_when_idle(self, fn: Callable, tries: int = 0) -> None:
        """Ejecuta ``fn`` cuando no hay ninguna tarea en curso (el hilo anterior termina un instante después de su señal)."""
        if self._chain is None:
            return
        if self._busy and tries < 400:
            QTimer.singleShot(50, lambda: self._chain_when_idle(fn, tries + 1))
            return
        fn()

    def _chain_skip(self, why: str) -> None:
        ch = self._chain
        if ch is not None and ch["cur"] is not None:
            ch["skipped"].append((ch["cur"].name, why))
        self._chain_next()

    def _chain_abort(self) -> None:
        ch, self._chain = self._chain, None
        if ch is not None:
            self.statusBar().showMessage(tr("Proceso tras importar interrumpido; quedan sin procesar: {n}",
                                            "Processing after import stopped; left unprocessed: {n}",
                                            n=len(ch["queue"]) + 1))

    def _chain_loaded(self, uids: set) -> None:
        """Objeto abierto: analiza las tomas sin medir (nuevas o cambiadas) y sigue con ORGANIZE."""
        ch = self._chain
        if ch is None or ch["cur"] != self.root:
            return
        frames = self.model.frames
        if not frames:
            self._chain_skip(tr("sin tomas FITS", "no FITS frames"))
            return
        scope = {f.uid for f in frames if self._analyzable(f) and (not f.analyzed or f.uid in uids)}
        ch["stage"] = "analyze"
        if scope:
            self.run_analysis(only_uids=scope)
            if ch["stage"] == "analyze" and not self._busy:
                self._chain_skip(tr("filtros sin confirmar", "filters not confirmed"))    # el usuario canceló el diálogo
        else:
            self._chain_after_analysis(True)

    def _chain_after_analysis(self, completed: bool) -> None:
        ch = self._chain
        if ch is None or ch["stage"] != "analyze":
            return
        if not completed:
            self._chain_abort()
            return
        ch["stage"] = "organize"

        def go() -> None:
            self._maybe_ask_corrector()         # coma sin respuesta: se pregunta antes de decidir qué se rechaza
            if ch["organize"]:
                self._chain_organize()
            else:
                self._chain_organized()         # solo analizar: siguiente objeto sin mover nada

        self._chain_when_idle(go)

    def _chain_organize(self) -> None:
        ch = self._chain
        if ch is None or ch["stage"] != "organize":
            return
        self._move(fo.MODE_ORGANIZED, tr("Organizando tomas…", "Organizing frames…"), previews=True,
                   then=self._chain_organized)

    def _chain_organized(self) -> None:
        ch = self._chain
        if ch is None:
            return
        ch["done"].append(ch["cur"].name)
        self._chain_next()

    def _chain_finish(self) -> None:
        ch, self._chain = self._chain, None
        if ch is None:
            return
        msg = tr("Tras importar: {n} de {t} objetos analizados y organizados",
                 "After import: {n} of {t} objects analyzed and organized", n=len(ch["done"]), t=ch["total"]) \
            if ch["organize"] else \
            tr("Tras importar: {n} de {t} objetos analizados", "After import: {n} of {t} objects analyzed",
               n=len(ch["done"]), t=ch["total"])
        if ch["skipped"]:
            msg += " · " + tr("sin procesar: {l}", "not processed: {l}",
                              l=", ".join(f"{n} ({w})" for n, w in ch["skipped"]))
        self.statusBar().showMessage(msg)
        self._update_counters()

    # ------------------------------------------- deimportar (modo pruebas) #
    def undo_last_import(self) -> None:
        """Deshace la última importación de la carpeta base, con resumen y confirmación (Cancelar por defecto)."""
        if self._busy or self._asking:
            return
        title = tr("Deimportar", "Undo import")
        settings = load_settings()
        base = settings.get("last_import_base") or settings.get("import_base")
        record = il.last_import(base) if base else None
        if record is None:
            QMessageBox.information(self, title, tr("No hay ninguna importación que deshacer en la carpeta base.",
                                                    "There is no import to undo in the base folder."))
            return
        plan = il.plan_undo(record)
        if plan.blockers:
            QMessageBox.warning(self, title, "\n\n".join(plan.blockers))
            return
        what = tr("Se devolverán {n} archivos a su ruta original en el origen y se quitarán de la carpeta base.",
                  "{n} files will be returned to their original path on the source and removed from the base folder.",
                  n=plan.files) if plan.move else \
            tr("Se borrarán de la carpeta base las {n} copias que creó la importación (el origen no se toca).",
               "The {n} copies created by the import will be deleted from the base folder (the source is not touched).",
               n=plan.files)
        info = [what,
                tr("Importación: {d} · {a}", "Import: {d} · {a}", d=plan.started.replace("T", " "),
                   a=tr("mover", "move") if plan.move else tr("copiar", "copy")),
                tr("Objetos: {o}", "Objects: {o}", o=", ".join(plan.objects) or "—"),
                tr("Origen: {s}", "Source: {s}", s=", ".join(plan.sources)),
                tr("Carpeta base: {b}", "Base folder: {b}", b=plan.base),
                tr("Tamaño: {s}", "Size: {s}", s=human_size(plan.total_bytes)),
                tr("También se quita lo que ORGANIZAR y el análisis hayan generado de esas tomas.",
                   "What ORGANIZE and the analysis generated for those frames is removed too.")]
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
        self._run_undo(record, plan)

    def _run_undo(self, record: Path, plan: "il.UndoPlan") -> None:
        # Si la carpeta abierta es una de las afectadas, se olvida antes: un guardado pendiente reescribiría su JSON
        reopen = None
        root = self.root
        if root is not None and (root == plan.base or any(root == d or d in root.parents for d in plan.object_dirs)):
            self._forget_session()
            reopen = root
        worker = TaskWorker(il.undo_import, record, parent=self)

        def done(rep: "il.UndoReport") -> None:
            self.statusBar().showMessage(" · ".join(rep.lines()))
            text = "\n".join(rep.lines())
            if rep.errors:
                QMessageBox.warning(self, tr("Deimportar", "Undo import"), text + "\n\n" + "\n".join(rep.errors[:20]))
            else:
                QMessageBox.information(self, tr("Deimportar", "Undo import"), text)
            if reopen is not None and reopen.is_dir() and fo.find_fits_files(reopen):
                self._chain_when_free(lambda: self._load_root(reopen))

        self._run_task(worker, tr("Deshaciendo la importación…", "Undoing the import…"), done,
                       verb=tr("Deshaciendo", "Undoing"))

    def _chain_when_free(self, fn: Callable, tries: int = 0) -> None:
        if self._busy and tries < 400:
            QTimer.singleShot(50, lambda: self._chain_when_free(fn, tries + 1))
            return
        fn()

    def reload_folder(self) -> None:
        if self.root:
            self._load_root(self.root)

    def _load_root(self, root: Path) -> None:
        self._flush_cache_save()          # cambios pendientes de la carpeta anterior
        self.root = root
        save_settings(last_root=str(root))
        self.cache.invalidate()
        worker = TaskWorker(ac.load_project_cached, root, parent=self)
        self._run_task(worker, tr("Buscando archivos FITS…", "Looking for FITS files…"), self._on_loaded,
                       verb=_load_verb)

    def _on_loaded(self, result) -> None:
        # result = (frames, AnalysisCache, LoadReport) de ac.load_project_cached; también admite una lista
        if isinstance(result, tuple):
            frames, cache, report = result
        else:
            frames = result
            cache = ac.AnalysisCache(self.root)
            cache.read()
            report = cache.match_and_restore(frames)
        self.acache = cache
        self._cache_warned = None
        legacy_used = self._apply_session(cache, frames)
        self._ignored = list(getattr(report, "ignored", []) or [])
        self._update_ignored_button()
        self._cache_info = report.counter_text() if report.with_metrics else ""
        # Carpeta ya analizada (hay métricas en el caché) y con cambios de archivos desde entonces
        analyzed_before = report.with_metrics > 0
        self._load_changes = report.changes_text() if analyzed_before else ""
        if any(f.analyzed for f in frames):
            self._apply_rejection()       # los umbrales actuales se aplican encima del caché
        self.model.set_frames(frames)
        self.root_label.setText(str(self.root))
        self.root_label.setToolTip(str(self.root))
        self._update_filter_combo()
        self._update_buttons()
        errors = sum(1 for f in frames if f.error)
        msg = tr("{n} tomas cargadas", "{n} frames loaded", n=len(frames))
        if errors:
            msg += " · " + tr("{n} con errores de lectura (en naranja)", "{n} with read errors (in orange)", n=errors)
        if report.migrated_from:
            msg += " · " + tr("sesión antigua {old} migrada a {new}", "old session {old} migrated to {new}",
                              old=report.migrated_from, new=ac.SESSION_FILENAME)
            if legacy_used:
                msg += " " + tr("(con tu configuración anterior)", "(with your previous settings)")
        if report.with_metrics:
            msg += f" · {report.counter_text()}"
            if report.moved:
                msg += " " + tr("({n} movidas o renombradas)", "({n} moved or renamed)", n=report.moved)
        if report.modified and not analyzed_before:
            msg += " · " + tr("{n} cambiadas en disco (se reanalizarán)", "{n} changed on disk (will be reanalyzed)",
                              n=report.modified)
        auto_uids = {f.uid for f in frames if f.uid in report.changed_uids and self._analyzable(f)} \
            if analyzed_before else set()
        stale = self._stale_dirs_text()
        if stale:
            msg += f" · {stale}"
        misplaced = getattr(report, "misplaced", None) or {}
        if misplaced:
            n_acc = sum(1 for v in misplaced.values() if v == "accepted")
            n_rej = len(misplaced) - n_acc
            parts = []
            if n_acc:
                parts.append(plural(n_acc, "{n} aceptada en rejected/", "{n} aceptadas en rejected/",
                                    "{n} accepted in rejected/", "{n} accepted in rejected/"))
            if n_rej:
                parts.append(plural(n_rej, "{n} rechazada en organized/ o all/", "{n} rechazadas en organized/ o all/",
                                    "{n} rejected in organized/ or all/", "{n} rejected in organized/ or all/"))
            msg += (" · " + join_and(parts)
                    + tr(": manda {f}; ORGANIZE FILES las pondrá en su sitio",
                         ": {f} rules; ORGANIZE FILES will put them in place", f=ac.SESSION_FILENAME))
        ign = self._ignored_text()
        if ign:
            msg += f" · {ign}"
        if self._load_changes:
            msg = (tr("Cambios desde el último análisis: {c}", "Changes since the last analysis: {c}",
                      c=self._load_changes)
                   + (" · " + tr("se analizan solo esas", "only those are analyzed") if auto_uids else "")
                   + f" · {msg}")
        self.statusBar().showMessage(msg)
        self._update_counters()
        self._refresh_panel()
        if report.corrupt:
            QMessageBox.warning(
                self, APP_NAME,
                tr("No se pudo leer la sesión de la carpeta ({f}):\n{err}\n\n"
                   "Se ignora y habrá que analizar de nuevo. El archivo no se borra: al guardar la sesión nueva "
                   "se conserva renombrado como <nombre>.corrupt-<fecha>.json.",
                   "The folder's session could not be read ({f}):\n{err}\n\n"
                   "It is ignored and the folder will have to be analyzed again. The file is not deleted: when "
                   "the new session is saved it is kept renamed as <name>.corrupt-<date>.json.",
                   f=ac.SESSION_FILENAME, err=report.corrupt))
        elif report.outdated:
            old = ", ".join(f"v{v}" if v is not None else tr("sin versión", "no version") for v in sorted(
                report.versions, key=lambda v: (v is None, v if v is not None else 0)))
            QMessageBox.information(
                self, APP_NAME,
                tr("{n} tomas tienen métricas guardadas con otra versión del algoritmo de medición "
                   "({old}; la actual es v{cur}).\n\n"
                   "Se muestran tal cual. Pulsa «{btn}» para volver a medir solo esas tomas.",
                   "{n} frames have metrics saved with another version of the measuring algorithm "
                   "({old}; the current one is v{cur}).\n\n"
                   "They are shown as they are. Press «{btn}» to measure only those frames again.",
                   n=report.outdated, old=old, cur=ac.ANALYSIS_VERSION, btn=analyze_text()))
        if getattr(report, "purged_ignored", 0):
            self._save_cache()            # quitar ya del JSON las entradas de archivos que ahora se ignoran
        elif (report.moved or report.missing or report.migrated_from or cache.legacy
              or (report.modified and report.file_found)):
            self._schedule_cache_save()   # al día (o al formato nuevo, con bloque «session»)
        self._refresh_analysis_button()
        QTimer.singleShot(0, self._maybe_ask_corrector)
        chain_here = self._chain is not None and self._chain["stage"] == "load" and self._chain["cur"] == self.root
        if chain_here:
            # ORGANIZAR tras importar: la cadena decide qué se analiza (nuevas o sin medir) y luego organiza
            QTimer.singleShot(0, lambda u=set(auto_uids): self._chain_when_idle(lambda: self._chain_loaded(u)))
        elif auto_uids:
            # Política: con caché previo, las tomas nuevas o modificadas se miden solas al abrir (solo esas;
            # el resto sale del JSON). Version/e-/ADU distintas NO se disparan solas: quedan para el botón.
            QTimer.singleShot(0, lambda u=auto_uids, r=self.root: self._auto_analyze_changes(u, r))
        self._current_uid = None
        pending, self._pending_path = self._pending_path, None
        if frames:
            self._select_uid(next((f.uid for f in frames if pending is not None and f.path == pending), None))
        else:
            self.viewer.clear(tr("No se encontraron archivos .fits/.fit en la carpeta",
                                 "No .fits/.fit files were found in the folder"))

    # ------------------------------------------------- sesión del objeto #
    def _session_dict(self) -> dict:
        """Configuración de la sesión que se guarda en el bloque ``session`` del JSON de la carpeta."""
        return {"rejection": self.rej_config.to_dict(),
                "filter_profile": eq.get_filter_settings().to_dict(),
                "optics": fc.get_optics_settings().to_dict(),
                "layout": self.mode}

    def _set_session_config(self, session: Optional[dict]) -> None:
        """Pone en la app la configuración de una sesión (None → valores por defecto)."""
        session = session or {}
        # Primero el filtro: las claves por filtro del rechazo se migran con los nombres canónicos
        eq.set_filter_settings(eq.FilterSettings.from_dict(session.get("filter_profile")))
        fc.set_optics_settings(fc.OpticsSettings.from_dict(session.get("optics")))
        self.rej_config = rj.RejectionConfig.from_dict(session.get("rejection"))
        layout = session.get("layout")
        self.mode = layout if layout in (fo.MODE_ORGANIZED, fo.MODE_ALL) else fo.MODE_NONE
        self._asked_trains = set()
        self.chk_filter.blockSignals(True)
        self.chk_filter.setChecked(eq.get_filter_settings().use_filter)
        self.chk_filter.blockSignals(False)
        self._update_reject_button()
        if self.reject_panel is not None:
            self.reject_panel.refresh(reset_config=self.rej_config)

    def _apply_session(self, cache: "ac.AnalysisCache", frames: list) -> bool:
        """Configuración de la carpeta recién abierta: SOLO la de su JSON (sin JSON: por defecto).

        Un JSON antiguo (``fits_analysis.json``, sin bloque ``session``) toma la configuración que la app
        guardaba antes en sus preferencias (``legacy_session``) y la disposición de dónde están sus tomas:
        es la configuración con la que se analizó. Devuelve True si se usó ``legacy_session``.
        """
        session = dict(cache.session or {})
        legacy_used = False
        if cache.legacy and cache.entries:
            old = load_settings().get(LEGACY_SESSION)
            if isinstance(old, dict):
                for k in LEGACY_SESSION_KEYS:
                    if k not in session and k in old:
                        session[k] = old[k]
                        legacy_used = True
            if "layout" not in session:
                session["layout"] = fo.detect_mode(self.root, frames)
        self._set_session_config(session)
        refresh_filter_names(frames)      # las asignaciones FILTER → filtro de esta sesión
        return legacy_used

    def _session_changed(self) -> None:
        """La configuración de la sesión cambió: al JSON de la carpeta (sin carpeta abierta, solo en memoria)."""
        self._schedule_cache_save()

    # ------------------------------------------------- archivos ignorados #
    def _ignored_list(self) -> list:
        """Ignorados de verdad (sin los FITS que el usuario fuerza como toma)."""
        return [it for it in self._ignored if it.override != sd.OVERRIDE_FRAME]

    def _ignored_text(self) -> str:
        """«Ignorados: 6 apilados y 1 no FITS (no se tocan)» + aviso de masters de calibración."""
        items = self._ignored_list()
        if not items:
            return ""
        n_prev = self._previews_to_move()
        txt = tr("Ignorados: {s} (no se analizan", "Ignored: {s} (not analyzed", s=sd.summary_text(items))
        txt += (tr("; solo los previews se mueven: {n} irán a {d}/ con {btn})",
                   "; only previews are moved: {n} will go to {d}/ with {btn})",
                   n=n_prev, d=fo.PREVIEWS_DIR, btn=ORGANIZE_TEXT) if n_prev
                else tr(" ni se mueven)", " nor moved)"))
        n_master = sum(1 for it in items if it.kind == sd.KIND_MASTER)
        if n_master:
            txt += " · ⚠ " + plural(n_master, "{n} master de calibración en la carpeta",
                                    "{n} masters de calibración en la carpeta",
                                    "{n} calibration master in the folder", "{n} calibration masters in the folder")
        return txt

    def _previews_to_move(self) -> int:
        return sum(1 for it in self._ignored if getattr(it, "to_move", False))

    def _update_ignored_button(self) -> None:
        items = self._ignored_list()
        n_forced = len(self._ignored) - len(items)
        self.btn_ignored.setVisible(bool(self._ignored))
        self.btn_ignored.setText("🚫 " + tr("Ignorados: {n}", "Ignored: {n}", n=len(items)))
        tip = (sd.summary_text(items) or tr("Ningún archivo ignorado", "No ignored files"))
        if n_forced:
            tip += "\n" + plural(n_forced, "{n} tratado como toma a mano", "{n} tratados como toma a mano",
                                 "{n} treated as a frame by hand", "{n} treated as frames by hand")
        n_prev = self._previews_to_move()
        if n_prev:
            tip += "\n" + plural(n_prev, "{n} preview se moverá a {d}/ con {btn}", "{n} previews se moverán a {d}/ con {btn}",
                                 "{n} preview will be moved to {d}/ with {btn}",
                                 "{n} previews will be moved to {d}/ with {btn}", d=fo.PREVIEWS_DIR, btn=ORGANIZE_TEXT)
        self.btn_ignored.setToolTip(tip + "\n" + tr("Clic: ver la lista, el motivo y cambiar la decisión",
                                                    "Click: see the list, the reason and change the decision"))

    def show_ignored(self) -> None:
        """Diálogo con la lista de ignorados; al guardar, recuerda las decisiones y recarga."""
        if self.root is None:
            self.statusBar().showMessage(tr("Abre una Carpeta Raíz para ver sus archivos ignorados",
                                           "Open a Root Folder to see its ignored files"))
            return
        if self._busy:
            return
        dlg = IgnoredFilesDialog(self._ignored, self)
        if dlg.exec() != IgnoredFilesDialog.Accepted:
            return
        changes = dlg.overrides()
        if changes:
            self._set_ignore_overrides(changes)

    def ignore_current(self) -> None:
        """Edición → Ignorar la toma seleccionada: la saca de la sesión sin tocar el archivo."""
        if self._busy or self.root is None:
            return
        cur = self._current_frame()
        if cur is None:
            self.statusBar().showMessage(tr("No hay toma seleccionada", "No frame selected"))
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(APP_NAME)
        box.setText(tr("¿Ignorar este archivo? No es una toma de captura (apilado, master, procesado…).",
                       "Ignore this file? It is not a capture frame (stack, master, processed…)."))
        box.setInformativeText(f"{cur.name}\n\n" + tr(
            "No se mueve ni se borra: sale de la lista, del análisis y de los conteos, y se recuerda en esta "
            "carpeta. Se puede deshacer en Archivo → Archivos ignorados….",
            "It is not moved or deleted: it leaves the list, the analysis and the counts, and is remembered "
            "in this folder. It can be undone in File → Ignored files…."))
        ok = box.addButton(tr("Ignorar", "Ignore"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is ok:
            self._set_ignore_overrides({fo.rel_path(cur.path, self.root): sd.OVERRIDE_IGNORE})

    def _set_ignore_overrides(self, changes: dict) -> None:
        """Guarda ``{rel_path: "frame"|"ignore"|None}`` en el caché de la carpeta y la recarga."""
        if self.acache is None:
            self.acache = ac.AnalysisCache(self.root)
            self.acache.read()
        for rel, action in changes.items():
            if action is None:
                self.acache.overrides.pop(rel, None)
                continue
            p = self.root / rel
            try:
                size = p.stat().st_size
            except OSError:
                size = None
            self.acache.overrides[rel] = {"action": action, "name": p.name, "size": size,
                                          "at": datetime.now().isoformat(timespec="seconds")}
        self._save_cache()
        if self.acache is not None and self.acache.last_error:
            QMessageBox.warning(self, APP_NAME, tr(
                "No se pudo guardar la decisión en {f}:\n{err}\n\n"
                "La carpeta no admite escritura: la decisión no se aplica.",
                "The decision could not be saved in {f}:\n{err}\n\n"
                "The folder is not writable: the decision is not applied.",
                f=ac.SESSION_FILENAME, err=self.acache.last_error))
            return
        self.reload_folder()

    # ----------------------------------------------------------- clear #
    def clear_session(self) -> None:
        """Deja la app como recién abierta. No toca ningún archivo del disco."""
        if self._busy:
            QMessageBox.information(self, APP_NAME,
                                    tr("Hay una operación en curso. Cancélala o espera a que termine antes de limpiar.",
                                       "An operation is in progress. Cancel it or wait for it to finish before clearing."))
            return
        if not self.model.frames and self.root is None:
            return
        n = len(self.model.frames)
        n_manual = sum(1 for f in self.model.frames if f.manual)
        n_analyzed = sum(1 for f in self.model.frames if f.analyzed)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(APP_NAME)
        box.setText(tr("¿Limpiar la sesión actual?", "Clear the current session?"))
        parts = [plural(n, "la toma cargada", "las {n} tomas cargadas", "the loaded frame", "the {n} loaded frames")]
        if n_analyzed:
            parts.append(tr("las métricas del análisis ({n} tomas analizadas)",
                            "the analysis metrics ({n} analyzed frames)", n=n_analyzed))
        if n_manual:
            parts.append(plural(n_manual, "{n} marca manual", "{n} marcas manuales", "{n} manual mark",
                                "{n} manual marks"))
        box.setInformativeText(
            tr("Se quitarán de la app {what}.", "The app will drop {what}.", what=join_and(parts))
            + "\n\n" + tr("Los archivos en el disco NO se borran ni se mueven, y el análisis, las marcas y la "
                           "configuración siguen guardados en {f}: al volver a abrir la carpeta se recuperan.",
                           "Files on disk are NOT deleted or moved, and the analysis, marks and settings "
                           "remain saved in {f}: reopening the folder restores them.", f=ac.SESSION_FILENAME))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        yes = box.button(QMessageBox.Yes)
        yes.setText(tr("Sí, limpiar", "Yes, clear"))
        box.button(QMessageBox.No).setText(tr("Cancelar", "Cancel"))
        box.exec()
        if box.clickedButton() is not yes:
            return

        self._forget_session()
        self.statusBar().showMessage(tr("Sesión limpiada · los archivos en disco no se modificaron",
                                          "Session cleared · files on disk were not modified"))

    def _forget_session(self) -> None:
        """Guarda lo pendiente y deja la app sin ninguna carpeta abierta."""
        self.viewer.stop()
        self.pool.waitForDone()           # que ningún prefetch escriba en la caché tras limpiarla
        self._flush_cache_save()          # el caché en disco queda al día antes de olvidar la sesión
        self.acache = None
        self._cache_info = ""
        self._ignored = []
        self._update_ignored_button()
        self._load_changes = ""
        self._field_modes, self._field_notes = {}, {}
        self.model.central_pct = {}
        self.cache.invalidate()
        self.root = None
        self._set_session_config(None)    # configuración por defecto: nada de la carpeta queda en memoria
        self._current_uid = None
        self._worker = None
        self.model.set_frames([])
        self.status_group.button(0).setChecked(True)
        self.proxy.set_status(0)
        self.filter_combo.setCurrentIndex(0)
        self._update_filter_combo()
        self.root_label.setText(tr("Ninguna carpeta abierta", "No folder open"))
        self.root_label.setToolTip("")
        self.viewer.clear(tr("Abre una Carpeta Raíz para empezar", "Open a Root Folder to start"))
        self._update_counters()
        self._update_buttons()
        self._refresh_analysis_button()
        self._refresh_panel()

    # ---------------------------------------------------------- visor #
    def _on_current_row(self, current: QModelIndex, _prev: QModelIndex) -> None:
        if not current.isValid():
            return
        src = self.proxy.mapToSource(current)
        self._current_uid = self.model.frames[src.row()].uid
        self._show_current()

    def _show_current(self) -> None:
        f = self._current_frame()
        if f is None:
            return
        stretch = self.viewer.stf.isChecked()
        key = (f.uid, stretch)
        img = self.cache.get(key)
        if img is None:
            try:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                img = prepare_display_image(f, stretch)
                self.cache.put(key, img)
            except Exception as exc:  # noqa: BLE001
                self.viewer.clear(f"<span style='color:{BAD_TEXT}'>"
                                  + tr("No se pudo leer {name}: {err}", "Could not read {name}: {err}",
                                       name=f.name, err=exc) + "</span>")
                return
            finally:
                QApplication.restoreOverrideCursor()
        self.viewer.show_image(img)
        order = self._frames_in_view_order()
        pos = next((i for i, x in enumerate(order) if x.uid == f.uid), 0)
        self.viewer.set_info(f, pos + 1, len(order))
        self._prefetch_around(order, pos, stretch)

    def _prefetch_around(self, order: list[FrameInfo], pos: int, stretch: bool) -> None:
        if self._busy or not order:
            return
        for step in (1, 2, -1):
            f = order[(pos + step) % len(order)]
            key = (f.uid, stretch)
            if self.cache.mark_loading(key):
                self.pool.start(PrefetchTask(f, stretch, self.cache))

    def _step(self, delta: int) -> None:
        n = self.proxy.rowCount()
        if n == 0:
            return
        cur = self.table.currentIndex()
        row = (cur.row() + delta) % n if cur.isValid() else 0
        cur = self.table.currentIndex()
        col = cur.column() if cur.isValid() else COL_NAME
        self.table.setCurrentIndex(self.proxy.index(row, col))
        self.table.scrollTo(self.proxy.index(row, col))

    def next_frame(self) -> None:
        self._step(1)

    def prev_frame(self) -> None:
        self._step(-1)

    def toggle_current_useful(self) -> None:
        """Espacio / X / casilla: alterna Aceptada y deja siempre la marca manual del usuario (✋)."""
        f = self._current_frame()
        if f is None or self._busy:
            return
        self.model.set_useful(f.uid, not f.useful, manual=True)
        self._manual_status(f)

    def set_current_manual(self, useful: bool) -> None:
        """Edición / clic derecho → Aceptar / Rechazar manualmente (override ✋ persistente)."""
        f = self._current_frame()
        if f is None or self._busy:
            return
        self.model.set_useful(f.uid, useful, manual=True)
        self._manual_status(f)

    def _manual_status(self, f: FrameInfo) -> None:
        msg = f"{MANUAL_ICON} {f.name}: " + (
            tr("aceptada manualmente", "manually accepted") if f.useful
            else tr("rechazada manualmente", "manually rejected")) + " " + tr(
            "(se mantiene al reanalizar, cambiar el nivel y organizar)",
            "(kept when reanalyzing, changing the level and organizing)")
        if self.root is not None:
            loc = fo.location_of(f.path, self.root)
            if f.useful and loc == fo.LOC_REJECTED:
                msg += " · " + tr("está en rejected/: ORGANIZE FILES la moverá a organized/",
                                  "it is in rejected/: ORGANIZE FILES will move it to organized/")
            elif not f.useful and loc in (fo.LOC_ORGANIZED, fo.LOC_ALL):
                msg += " · " + tr("está en {loc}/: ORGANIZE FILES la moverá a rejected/",
                                  "it is in {loc}/: ORGANIZE FILES will move it to rejected/", loc=loc)
        self.statusBar().showMessage(msg)

    def clear_current_manual(self) -> None:
        """Quita la marca (✋ o 📁) de la toma seleccionada: su estado vuelve a decidirlo el análisis."""
        f = self._current_frame()
        if f is None or self._busy or not f.manual:
            if f is not None and not f.manual:
                self.statusBar().showMessage(tr("{name} no tiene marca manual", "{name} has no manual mark",
                                                   name=f.name))
            return
        self._clear_manual([f])
        self.statusBar().showMessage(
            tr("{name}: marca manual quitada → {state} según {by}", "{name}: manual mark removed → {state} by {by}",
               name=f.name, state=state_word(f.useful),
               by=tr("el análisis", "the analysis") if f.analyzed
               else tr("el criterio automático (sin analizar)", "the automatic criterion (not analyzed)")))

    def _clear_manual(self, frames: list[FrameInfo]) -> None:
        for f in frames:
            f.clear_manual()
            if not f.analyzed:
                # Sin métricas no hay motivos de rechazo: Aceptada, salvo FITS ilegible / error de análisis
                f.reject_reasons = [r for r in f.reject_reasons if r not in fp_REASONS_IN_REJECTED]
                f.useful = not f.error
        if any(f.analyzed for f in self.model.frames):
            self._apply_rejection()
        self.model.refresh_all()
        self._on_model_data_changed()
        self._update_counters()
        self._schedule_cache_save()

    def _table_context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if idx.isValid():
            self.table.setCurrentIndex(idx)
        f = self._current_frame()
        if f is None:
            return
        menu = QMenu(self)
        head = menu.addAction(f"{f.name} · {origin_text(f)} · {state_word(f.useful)}")
        head.setEnabled(False)
        menu.addSeparator()
        a_ok = menu.addAction(f"{MANUAL_ICON} " + tr("Aceptar manualmente", "Accept manually"))
        a_ok.setEnabled(not self._busy and not (f.user_manual and f.useful))
        a_ok.triggered.connect(lambda: self.set_current_manual(True))
        a_bad = menu.addAction(f"{MANUAL_ICON} " + tr("Rechazar manualmente", "Reject manually"))
        a_bad.setEnabled(not self._busy and not (f.user_manual and not f.useful))
        a_bad.triggered.connect(lambda: self.set_current_manual(False))
        a_clr = menu.addAction(clear_manual_text())
        a_clr.setEnabled(not self._busy and f.manual)
        a_clr.triggered.connect(self.clear_current_manual)
        menu.addSeparator()
        a_show = menu.addAction(fo.reveal_label())
        a_show.setToolTip(tr("Abre la carpeta de la toma con el archivo seleccionado",
                              "Opens the frame's folder with the file selected"))
        a_show.triggered.connect(lambda _=False, p=f.path: self.reveal_frame(p))
        a_name = menu.addAction(tr("Copiar nombre", "Copy name"))
        a_name.triggered.connect(lambda _=False, t=f.name: self._copy_text(t, tr("Nombre copiado", "Name copied")))
        a_path = menu.addAction(tr("Copiar ruta completa", "Copy full path"))
        a_path.triggered.connect(lambda _=False, t=fo.full_path_text(f.path):
                                 self._copy_text(t, tr("Ruta copiada", "Path copied")))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _copy_text(self, text: str, what: str) -> None:
        QApplication.clipboard().setText(text)
        self.statusBar().showMessage(f"{what}: {text}", 5000)

    def reveal_frame(self, path) -> None:
        """Abre el Explorador / Finder con la toma seleccionada (solo lectura: no toca el archivo)."""
        err = fo.reveal_in_file_manager(path)
        if err:
            QMessageBox.warning(self, APP_NAME, err)
        else:
            self.statusBar().showMessage(f"{fo.reveal_label()}: {Path(path).name}", 5000)

    def _on_model_data_changed(self, *_args) -> None:
        f = self._current_frame()
        if f is not None:
            order = self._frames_in_view_order()
            pos = next((i for i, x in enumerate(order) if x.uid == f.uid), None)
            if pos is not None:
                self.viewer.set_info(f, pos + 1, len(order))

    # -------------------------------------------------------- análisis #
    @staticmethod
    def _analyzable(f: FrameInfo) -> bool:
        """Las tomas cuyo header no se pudo leer no se pueden analizar."""
        return not (f.error or "").startswith(i18n.ERR_HEADER)

    def _analysis_plan(self, frames: list[FrameInfo], force: bool = False):
        """(need, why, gains): qué tomas de ``frames`` hay que medir y por qué. Sin ``force`` reutiliza el
        caché (solo las nuevas, las cambiadas en disco y las de otra versión del algoritmo o e-/ADU)."""
        # e-/ADU por filtro (EGAIN o cameras.json) para la SNR con ruido de Poisson
        profiles, _ = rj.resolve(frames, self.rej_config) if frames else ({}, None)
        gains = {k: p.e_per_adu.value for k, p in profiles.items() if p.e_per_adu.value}
        need: list[FrameInfo] = []
        why: dict[str, int] = {}
        for f in frames:
            reason = "forzado" if force else ac.reusable(f, gains.get(f.filter_name))
            if reason is None:
                continue
            why[reason] = why.get(reason, 0) + 1
            need.append(f)
        return need, why, gains

    def _refresh_analysis_button(self) -> None:
        """Etiqueta del botón único de análisis (y de su acción en Edición).

        - Sin tomas o con alguna por medir (carpeta nueva, tomas nuevas / modificadas, otra versión del
          algoritmo): «Ejecutar Análisis Batch» → mide solo lo que falta.
        - Todas medidas y sin cambios: «Reanalizar» → ignora el caché y mide todo de nuevo.
        Las tomas que dieron error de análisis con la versión actual no impiden «Reanalizar».
        """
        targets = [f for f in self.model.frames if self._analyzable(f)]
        pending = 0
        if targets:
            need, _why, _g = self._analysis_plan(targets)
            pending = sum(1 for f in need
                          if not (f.error and (f.cache_meta or {}).get("version") == ac.ANALYSIS_VERSION
                                  and ac.file_unchanged(f)))
        self._all_analyzed = bool(targets) and pending == 0
        if self._all_analyzed:
            self.btn_analyze.setText(reanalyze_text())
            self.btn_analyze.setToolTip(tr("Todas las tomas ya están analizadas ({f}).\n"
                                           "Reanalizar ignora el caché y vuelve a medir todas las tomas\n"
                                           "(las marcas manuales se conservan)",
                                           "All frames are already analyzed ({f}).\n"
                                           "Reanalyze ignores the cache and measures all frames again\n"
                                           "(manual marks are kept)", f=ac.SESSION_FILENAME))
            self.act_analyze.setText(tr("Reanalizar todo (ignorar caché)…", "Reanalyze all (ignore cache)…"))
        else:
            self.btn_analyze.setText(analyze_text())
            if targets and pending < len(targets):
                tip = tr("Faltan {p} de {n} tomas por analizar: se miden solo esas.\n"
                         "Las demás se recuperan del caché {f}.",
                         "{p} of {n} frames still to analyze: only those are measured.\n"
                         "The rest are restored from the cache {f}.", p=pending, n=len(targets), f=ac.SESSION_FILENAME)
            else:
                tip = tr("Analiza las tomas (FWHM, excentricidad, fondo, estrellas).\n"
                         "El resultado se guarda en {f} dentro de la carpeta.",
                         "Analyzes the frames (FWHM, eccentricity, background, stars).\n"
                         "The result is saved in {f} inside the folder.", f=ac.SESSION_FILENAME)
            self.btn_analyze.setToolTip(tip)
            self.act_analyze.setText(tr("Ejecutar análisis batch", "Run batch analysis")
                                     + (" " + tr("({n} pendientes)", "({n} pending)", n=pending)
                                        if targets and pending < len(targets) else ""))

    def analyze_clicked(self) -> None:
        """Botón único / Edición: «Reanalizar» si todo está medido, si no «Ejecutar Análisis Batch»."""
        if self._busy:
            return
        self._refresh_analysis_button()   # por si algo cambió en disco desde la última comprobación
        if self._all_analyzed:
            self.reanalyze_all()
        else:
            self.run_analysis()

    def _auto_analyze_changes(self, uids: set, root: Optional[Path]) -> None:
        """Al abrir una carpeta ya analizada: mide solo las tomas nuevas o modificadas."""
        if self._busy or root is None or root != self.root:
            return
        self.run_analysis(only_uids=uids, changes=self._load_changes)

    def run_analysis(self, force: bool = False, only_uids: Optional[set] = None, changes: str = "") -> None:
        """Analiza las tomas. Sin ``force`` reutiliza el caché: solo mide las nuevas, las cambiadas en
        disco y las de otra versión del algoritmo (o con otra e-/ADU para la SNR).
        ``only_uids`` limita la corrida a esas tomas (cambios detectados al abrir); ``changes`` es el texto
        del aviso («3 tomas nuevas y 1 modificada») para el diálogo y la barra de estado."""
        if self._busy:
            return
        targets = [f for f in self.model.frames if self._analyzable(f)]
        if not targets:
            return
        scope = [f for f in targets if f.uid in only_uids] if only_uids is not None else targets
        if not scope:
            return
        # Perfil del filtro activado: confirmar los nombres de FILTER no reconocidos antes de seguir
        if eq.get_filter_settings().use_filter and not self.confirm_filters(scope):
            self.statusBar().showMessage(tr("Análisis cancelado: filtros sin confirmar",
                                           "Analysis canceled: filters not confirmed"))
            self._refresh_analysis_button()
            return
        need, why, gains = self._analysis_plan(scope, force)
        if only_uids is not None:
            # «desde el caché» = todas las de la carpeta que no hay que medir, no solo las del alcance
            rest_need, _w, _g = self._analysis_plan([f for f in targets if f.uid not in only_uids])
            cached = len(targets) - len(need) - len(rest_need)
        else:
            cached = len(targets) - len(need)
        for f in need:
            f.error = None
        self._an_gains = gains
        self._an_stats = {"total": len(targets), "cached": cached, "why": why, "force": force,
                          "changes": changes}
        if not need:
            self._on_analysis_finished(True)
            return
        worker = AnalysisWorker(need, parent=self, e_per_adu=gains)
        worker.frame_done.connect(self._on_frame_analyzed)
        worker.finished_ok.connect(self._on_analysis_finished)
        # Y del título = tomas que de verdad se miden en esta corrida; las del caché van en una línea aparte
        title = tr("Analizando tomas (FWHM, excentricidad, fondo, estrellas)…",
                   "Analyzing frames (FWHM, eccentricity, background, stars)…")
        notes = []
        if changes:
            notes.append(tr("Cambios desde el último análisis: {c}", "Changes since the last analysis: {c}", c=changes))
        if cached:
            notes.append(tr("{n} desde caché (no se vuelven a medir)", "{n} from cache (not measured again)", n=cached))
        self._run_task(worker, title, None, verb=tr("Analizando", "Analyzing"), note="\n".join(notes))

    def reanalyze_all(self) -> None:
        """Reanalizar: ignora el caché y vuelve a medir todas las tomas (las marcas manuales se respetan)."""
        if self._busy or not self.model.frames:
            return
        n = sum(1 for f in self.model.frames if self._analyzable(f))
        r = QMessageBox.question(
            self, APP_NAME,
            tr("Todas las tomas ya están analizadas.\n\n"
               "Se ignorará el caché ({f}) y se volverán a medir las {n} tomas.\n"
               "Las marcas manuales se conservan. ¿Continuar?",
               "All frames are already analyzed.\n\n"
               "The cache ({f}) will be ignored and the {n} frames will be measured again.\n"
               "Manual marks are kept. Continue?", f=ac.SESSION_FILENAME, n=n))
        if r == QMessageBox.Yes:
            self.run_analysis(force=True)

    def _on_frame_analyzed(self, uid: int, metrics) -> None:
        f = self.model.frame_by_uid(uid)
        if f is not None:
            apply_metrics(f, metrics)
            ac.mark_analyzed(f, metrics, self._an_gains.get(f.filter_name))
            self.model.refresh_uid(uid)

    def _on_analysis_finished(self, completed: bool) -> None:
        rejected = self._apply_rejection()
        self.model.refresh_all()
        analyzed = sum(1 for f in self.model.frames if f.analyzed)
        errors = sum(1 for f in self.model.frames if f.error)
        st = self._an_stats or {}
        if st:
            if st["cached"]:
                self._cache_info = tr("{c} de {t} tomas desde el caché", "{c} of {t} frames from the cache",
                                      c=st["cached"], t=st["total"])
            else:
                self._cache_info = tr("medidas de nuevo (sin caché)", "measured again (no cache)") if st["force"] else ""
        msg = (tr("Análisis completado", "Analysis completed") if completed
               else tr("Análisis cancelado", "Analysis canceled")) + ": " + tr(
            "{a} tomas analizadas, {r} rechazadas", "{a} frames analyzed, {r} rejected", a=analyzed, r=rejected)
        if st.get("changes"):
            msg = tr("Cambios desde el último análisis: {c}", "Changes since the last analysis: {c}",
                     c=st["changes"]) + f" · {msg}"
        if st:
            if self._cache_info:
                msg += f" · {self._cache_info}"
            if st["force"]:
                msg += " (" + tr("Reanalizar", "Reanalyze") + ")"
            why = st.get("why", {})
            # i18n: off  (claves internas de ac.reusable)
            n_ver, n_mod, n_gain = why.get("versión"), why.get("modificado"), why.get("ganancia")
            # i18n: on
            if n_ver:
                msg += " · " + tr("{n} reanalizadas por cambio de versión del algoritmo (v{v})",
                                  "{n} reanalyzed due to an algorithm version change (v{v})",
                                  n=n_ver, v=ac.ANALYSIS_VERSION)
            if n_mod:
                msg += " · " + tr("{n} reanalizadas porque cambiaron en disco", "{n} reanalyzed because they changed on disk",
                                  n=n_mod)
            if n_gain:
                msg += " · " + tr("{n} reanalizadas por cambio de e-/ADU (SNR)", "{n} reanalyzed due to an e-/ADU change (SNR)",
                                  n=n_gain)
        if errors:
            msg += ", " + tr("{n} con errores", "{n} with errors", n=errors)
        manual = sum(1 for f in self.model.frames if f.manual)
        if manual:
            msg += " · " + tr("{n} con estado manual respetado", "{n} with manual state kept", n=manual)
        self._an_stats = None
        self._save_cache()
        self._update_counters()
        self._refresh_analysis_button()
        self.statusBar().showMessage(msg)
        self._on_model_data_changed()
        self._refresh_panel()
        if self._chain is not None and self._chain["stage"] == "analyze":
            self._chain_after_analysis(completed)       # la cadena pregunta por la óptica y organiza
        else:
            QTimer.singleShot(0, self._maybe_ask_corrector)

    # ------------------------------------------------------- rechazo #
    def _apply_rejection(self) -> int:
        modes, notes = {}, {}
        result = rj.run(self.model.frames, self.rej_config, modes_out=modes, notes=notes)
        self._field_modes, self._field_notes = modes, notes
        self.model.central_pct = {n: m.central_pct for n, m in modes.items() if m.central_pct}
        return rj.apply_labels(self.model.frames, result)

    # ------------------------------------------------ coma de campo #
    def _field_short(self) -> str:
        """Texto discreto para la línea del resumen: «coma H, O → centro 50 %»."""
        central = [n for n, m in sorted(self._field_modes.items()) if m.central_pct]
        if central:
            pct = self._field_modes[central[0]].central_pct
            kinds = {fc.status_short(self._field_modes[n].diagnosis.status) for n in central}
            return tr("{k} {f} → centro {p} %", "{k} {f} → center {p} %",
                      k="/".join(sorted(kinds)), f=", ".join(central), p=pct)
        guided = [n for n, m in sorted(self._field_modes.items()) if m.diagnosis.status == "guiado"]
        return tr("elongación en una dirección: {f}", "elongation in one direction: {f}",
                  f=", ".join(guided)) if guided else ""

    def _maybe_ask_corrector(self) -> None:
        """Pregunta «¿corrector/reductor?» solo si hay coma y el tren óptico no tiene respuesta."""
        if self._asking or self._busy:
            return
        pending: dict = {}
        for name, m in sorted(self._field_modes.items()):
            if m.needs_question and m.train_key not in self._asked_trains:
                pending.setdefault(m.train_key, (m, []))[1].append(name)
        if not pending:
            return
        self._asking = True
        changed = False
        try:
            optics = fc.get_optics_settings()
            for key, (mode, names) in pending.items():
                ans = ask_corrector(self, mode, names)
                self._asked_trains.add(key)
                if ans is None:
                    continue
                optics.set_corrector(key, ans, mode.train_label)
                changed = True
                if ans:
                    warn_spacing(self, mode)
        finally:
            self._asking = False
        if changed:
            self._session_changed()
            self.relabel()
            self._refresh_panel()

    def edit_optics(self) -> None:
        """Edición → Corrector / región central…: revisar y cambiar las respuestas guardadas."""
        dlg = OpticsDialog(fc.get_optics_settings(), session_trains(self._field_modes), self)
        if dlg.exec() != OpticsDialog.Accepted:
            return
        fc.set_optics_settings(dlg.result_settings())
        self._session_changed()
        self.relabel()
        self._update_counters()
        self._refresh_panel()

    # ------------------------------------------------- perfil del filtro #
    def _save_filter_settings(self) -> None:
        self._session_changed()

    def confirm_filters(self, frames: Optional[list] = None, review: bool = False) -> bool:
        """Diálogo de confirmación de filtros.

        ``review=False``: solo si hay nombres sin confirmar (si no, devuelve True sin molestar).
        Devuelve False si el usuario cancela.
        """
        frames = self.model.frames if frames is None else frames
        fs = eq.get_filter_settings()
        detected = fm.detect_filters(frames, fs)
        if not detected:
            return True
        if not review and not fm.pending(detected):
            return True
        dlg = FilterConfirmDialog(detected, mode="review" if review else "confirm",
                                  use_filter=fs.use_filter, parent=self)
        accepted = bool(dlg.exec())
        if dlg.created:
            self._refresh_panel()            # filtros nuevos en user_filters.json
        if not accepted:
            return False
        for raw, fid in dlg.assignments().items():
            fs.assign(raw, fid)
        self._save_filter_settings()
        self._refresh_filter_names()
        return True

    def _refresh_filter_names(self) -> None:
        """Tras confirmar/crear filtros: recalcula el nombre canónico de cada toma
        (p. ej. «Filtro3» asignado a Ha → Ha) y refresca combo, resumen y caché."""
        changed = refresh_filter_names(self.model.frames)
        if not changed:
            return
        self.model.refresh_all()
        self._update_filter_combo()
        self._update_counters()
        self._schedule_cache_save()
        txt = ", ".join(f"{a} → {b}" for a, b in sorted(changed.items()))
        stale = self._stale_dirs_text()
        self.statusBar().showMessage(tr("Filtros unificados: {t}", "Filters unified: {t}", t=txt)
                                     + (f" · {stale}" if stale else ""))

    def _stale_dirs_text(self) -> str:
        """Aviso de carpetas organized/<nombre antiguo>/ que no coinciden con el nombre canónico."""
        if self.root is None:
            return ""
        stale = fo.stale_filter_dirs(self.root, self.model.frames)
        if not stale:
            return ""
        pairs = ", ".join(f"organized/{a} → {b}" for a, b in sorted(stale.items()))
        btn = "REORGANIZE" if self.mode == fo.MODE_ALL else "ORGANIZE FILES"
        return tr("carpetas con nombre de filtro antiguo: {p} (pulsa {b} para unificarlas)",
                  "folders with an old filter name: {p} (press {b} to unify them)", p=pairs, b=btn)

    def review_filters(self) -> None:
        """Edición → Revisar filtros detectados… (también desde Datos del equipo)."""
        if self._busy:
            return
        if not self.model.frames:
            QMessageBox.information(self, APP_NAME, tr("Abre una Carpeta Raíz para ver sus filtros.",
                                                       "Open a Root Folder to see its filters."))
            return
        if self.confirm_filters(review=True):
            self.relabel()
            self._refresh_panel()

    def _on_filter_profile_toggled(self, on: bool) -> None:
        fs = eq.get_filter_settings()
        fs.use_filter = bool(on)
        analyzed = any(f.analyzed for f in self.model.frames)
        if on and analyzed and not self.confirm_filters():
            fs.use_filter = False
            self.chk_filter.blockSignals(True)
            self.chk_filter.setChecked(False)
            self.chk_filter.blockSignals(False)
            self.statusBar().showMessage(tr("Perfil del filtro no activado (confirmación cancelada)",
                                           "Filter profile not enabled (confirmation canceled)"))
            return
        self._save_filter_settings()
        self.relabel()
        self._refresh_panel()
        self._update_counters()
        self._refresh_analysis_button()
        if not analyzed:
            self.statusBar().showMessage(
                tr("Perfil del filtro activado: se pedirá confirmar los filtros al analizar",
                   "Filter profile enabled: you will be asked to confirm the filters when analyzing") if on
                else tr("Perfil del filtro desactivado: límites con valores genéricos",
                        "Filter profile disabled: limits with generic values"))

    def _update_reject_button(self) -> None:
        self.btn_reject.setText("🎚 " + tr("Rechazo: {l}", "Rejection: {l}", l=self.rej_config.label))
        self._fit_top_sides()

    def open_rejection_panel(self) -> None:
        if self.reject_panel is None:
            self.reject_panel = RejectionPanel(lambda: self.model.frames, self.rej_config, self,
                                               review_filters=self.review_filters,
                                               edit_optics=self.edit_optics)
            self.reject_panel.applied.connect(self._on_rejection_applied)
        else:
            self.reject_panel.refresh(reset_config=self.rej_config)
        self.reject_panel.show()
        self.reject_panel.raise_()
        self.reject_panel.activateWindow()

    def _refresh_panel(self) -> None:
        if self.reject_panel is not None and self.reject_panel.isVisible():
            self.reject_panel.refresh()

    def _on_rejection_applied(self, cfg) -> None:
        self.rej_config = cfg.copy()
        self._session_changed()
        self._update_reject_button()
        self.relabel()
        self._refresh_analysis_button()   # la e-/ADU del equipo puede haber cambiado

    def relabel(self) -> None:
        if any(f.analyzed for f in self.model.frames):
            rejected = self._apply_rejection()
            self.model.refresh_all()
            self._on_model_data_changed()
            prof = " · " + (tr("con perfil del filtro", "with filter profile") if eq.get_filter_settings().use_filter
                            else tr("sin perfil del filtro", "without filter profile"))
            field_txt = self._field_short()
            self.statusBar().showMessage(tr("Re-etiquetado con nivel {l}{p}: {r} rechazadas",
                                            "Relabeled with level {l}{p}: {r} rejected",
                                            l=self.rej_config.label, p=prof, r=rejected)
                                         + (f" · {field_txt}" if field_txt else ""))
            self._update_counters()
            self._schedule_cache_save()   # estados nuevos; las métricas del caché no se tocan

    def reset_manual(self) -> None:
        """Quita todas las marcas (✋ tuyas y 📁 de carpeta), con confirmación: Cancelar por defecto."""
        marked = [f for f in self.model.frames if f.manual]
        if not marked:
            self.statusBar().showMessage(tr("No hay marcas manuales", "There are no manual marks"))
            return
        n_user = sum(1 for f in marked if f.user_manual)
        box = QMessageBox(QMessageBox.Question, APP_NAME,
                          tr("Se quitarán {n} marcas: {u} {mi} manuales tuyas y {d} {fi} de carpeta.\n\n"
                             "Su estado volverá a decidirlo el análisis con el nivel actual. ¿Continuar?",
                             "{n} marks will be removed: {u} {mi} manual marks of yours and {d} {fi} folder marks.\n\n"
                             "Their state will again be decided by the analysis at the current level. Continue?",
                             n=len(marked), u=n_user, mi=MANUAL_ICON, d=len(marked) - n_user, fi=FOLDER_ICON),
                          parent=self)
        ok = box.addButton(tr("Quitar marcas", "Remove marks"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        self._clear_manual(marked)
        self.statusBar().showMessage(tr("Marcas manuales restablecidas ({n})", "Manual marks reset ({n})",
                                        n=len(marked)))

    # ------------------------------------------------------ organización #
    def process_and_organize(self) -> None:
        if not self.root:
            return
        frames = self.model.frames
        n_ok = sum(1 for f in frames if f.useful)
        n_back = sum(1 for f in frames if f.useful and fo.location_of(f.path, self.root) == fo.LOC_REJECTED)
        n_out = sum(1 for f in frames if not f.useful
                    and fo.location_of(f.path, self.root) in (fo.LOC_ORGANIZED, fo.LOC_ALL))
        n_prev = self._previews_to_move()
        if not any(f.analyzed for f in frames):
            r = QMessageBox.question(self, f"{APP_NAME} · {ORGANIZE_TEXT}",
                                     tr("Todavía no se ha ejecutado el análisis batch.\n"
                                        "¿Organizar igualmente con el estado actual?",
                                        "The batch analysis has not been run yet.\n"
                                        "Organize anyway with the current state?"))
            if r != QMessageBox.Yes:
                return
        r = QMessageBox.question(
            self, f"{APP_NAME} · {ORGANIZE_TEXT}",
            tr("Se moverán {ok} tomas aceptadas a organized/<FILTRO>/ y {bad} rechazadas a rejected/ "
               "dentro de:\n\n{root}\n\n",
               "{ok} accepted frames will be moved to organized/<FILTER>/ and {bad} rejected to rejected/ "
               "inside:\n\n{root}\n\n", ok=n_ok, bad=len(frames) - n_ok, root=self.root)
            + (tr("{n} de las aceptadas están ahora en rejected/: salen de ahí.\n",
                  "{n} of the accepted are now in rejected/: they leave it.\n", n=n_back)
               if n_back else "")
            + (tr("{n} rechazadas salen de organized/ / all/ hacia rejected/.\n",
                  "{n} rejected leave organized/ / all/ for rejected/.\n", n=n_out)
               if n_out else "")
            + (plural(n_prev, "{n} vista previa (JPG/PNG de las tomas) irá a {d}/.\n",
                      "{n} vistas previas (JPG/PNG de las tomas) irán a {d}/.\n",
                      "{n} preview (JPG/PNG of the frames) will go to {d}/.\n",
                      "{n} previews (JPG/PNG of the frames) will go to {d}/.\n", d=fo.PREVIEWS_DIR) if n_prev else "")
            + ("\n" if n_back or n_out or n_prev else "") + tr("¿Continuar?", "Continue?"))
        if r != QMessageBox.Yes:
            return
        self._move(fo.MODE_ORGANIZED, tr("Organizando tomas…", "Organizing frames…"), previews=True)

    def toggle_layout(self) -> None:
        target = fo.MODE_ORGANIZED if self.mode == fo.MODE_ALL else fo.MODE_ALL
        title = tr("Reorganizando por filtro…", "Reorganizing by filter…") if target == fo.MODE_ORGANIZED \
            else tr("Enviando a carpeta única all/…", "Sending to single folder all/…")
        self._move(target, title)

    def _move(self, mode: str, title: str, previews: bool = False, then: Optional[Callable] = None) -> None:
        """ORGANIZE FILES (``previews=True``: también las vistas previas a previews/), SEND TO SINGLE FOLDER y
        REORGANIZE (estos dos no tocan previews/)."""
        uid = self._current_uid
        if previews:
            worker = TaskWorker(fo.organize_with_previews, self.model.frames, self.root, self._ignored,
                                parent=self)
        else:
            worker = TaskWorker(fo.apply_layout, self.model.frames, self.root, mode, parent=self)

        def done(res: fo.OperationResult) -> None:
            self.mode = mode              # disposición elegida: se guarda en el JSON (session.layout)
            self._save_cache()            # rutas nuevas (mtime y tamaño no cambian al mover)
            self._update_ignored_button()  # previews movidas (ya en previews/)
            self.model.refresh_all()
            self._update_buttons()
            self._refresh_analysis_button()
            self.statusBar().showMessage(res.summary())
            if res.errors:
                QMessageBox.warning(self, APP_NAME, tr("Algunos archivos no se pudieron mover:",
                                                       "Some files could not be moved:") + "\n\n"
                                    + "\n".join(res.errors[:30]))
            self._select_uid(uid)
            if then is not None:
                self._chain_when_idle(then)

        self._run_task(worker, title, done, verb=tr("Moviendo", "Moving"))

    def trash_rejected(self) -> None:
        """Botón «Enviar Rechazadas a la Papelera»."""
        bad = [f for f in self.model.frames if not f.useful]
        if not bad or self._busy:
            return
        r = QMessageBox.warning(
            self, APP_NAME,
            tr("Se enviarán {n} tomas rechazadas a la Papelera del sistema y se quitarán de la sesión.\n\n"
               "Podrás recuperarlas desde la Papelera. ¿Continuar?",
               "{n} rejected frames will be sent to the system Trash and removed from the session.\n\n"
               "You can recover them from the Trash. Continue?", n=len(bad)),
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if r != QMessageBox.Yes:
            return
        self._trash(bad)

    def trash_from_key(self) -> None:
        """Tecla Supr / Delete (⌫ en macOS) en cualquier parte de la ventana.

        Siempre pregunta, nombrando el archivo de la **toma seleccionada**. Botones: «Enviar a Papelera»
        (por defecto: basta Enter) y Cancelar (Esc). Las Rechazadas en bloque solo desde su botón.
        """
        if self._busy or not self.model.frames or self._asking:
            return
        cur = self._current_frame()
        if cur is None:
            self.statusBar().showMessage(trash_key_label() + ": " + tr(
                "no hay toma seleccionada que enviar a la Papelera", "no selected frame to send to the Trash"))
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(tr("Enviar a la Papelera", "Send to Trash") + f" · {APP_NAME}")
        box.setText(tr("¿Enviar la toma seleccionada a la Papelera del sistema?",
                       "Send the selected frame to the system Trash?"))
        box.setInformativeText(f"{cur.name}" + ("" if cur.useful else f"  [{state_word(False)}]")
                               + "\n\n" + tr("Se quita de la sesión y se puede recuperar desde la Papelera.",
                                              "It is removed from the session and can be recovered from the Trash."))
        b_cur = box.addButton(trash_key_text(), QMessageBox.DestructiveRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(b_cur)            # Enter = enviar (pedido del usuario)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is b_cur:
            self._trash([cur])

    def _trash(self, frames: list[FrameInfo]) -> None:
        """Envía ``frames`` a la Papelera (ya confirmado) y los quita de la sesión."""
        if not frames:
            return
        order = self._frames_in_view_order()
        uids = {f.uid for f in frames}
        # tras la Papelera, seleccionar la siguiente toma que quede (o la anterior)
        next_uid = self._current_uid if self._current_uid not in uids else None
        if next_uid is None and self._current_uid in uids:
            pos = next((i for i, f in enumerate(order) if f.uid == self._current_uid), None)
            if pos is not None:
                rest = [f for f in order[pos + 1:] if f.uid not in uids] or \
                       [f for f in reversed(order[:pos]) if f.uid not in uids]
                next_uid = rest[0].uid if rest else None
        worker = TaskWorker(fo.trash_frames, frames, parent=self)

        def done(res: fo.OperationResult) -> None:
            removed = set(res.removed_uids)
            for uid in removed:
                self.cache.invalidate(uid)
            keep_uid = next_uid if next_uid not in removed else None
            self.model.remove_uids(removed)
            self._save_cache()            # las enviadas a la Papelera salen del caché
            self._refresh_panel()
            self._update_filter_combo()
            if not any(f.useful for f in self.model.frames):
                self.mode = fo.MODE_NONE  # no queda ninguna aceptada que llevar de organized/ a all/
            self._update_buttons()
            self._refresh_analysis_button()
            self.statusBar().showMessage(tr("{n} tomas enviadas a la Papelera", "{n} frames sent to the Trash",
                                            n=len(removed)))
            if res.errors:
                QMessageBox.warning(self, APP_NAME, tr("Errores al enviar a la Papelera:", "Errors sending to Trash:")
                                    + "\n\n"
                                    + "\n".join(res.errors[:30]))
            self._select_uid(keep_uid)

        self._run_task(worker, tr("Enviando a la Papelera…", "Sending to Trash…"), done,
                       verb=tr("Enviando a la Papelera", "Sending to Trash"))

    # ------------------------------------------------------------- caché #
    def _schedule_cache_save(self) -> None:
        if self.acache is not None:
            self._save_timer.start()

    def _flush_cache_save(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_cache()

    def _save_cache(self) -> None:
        """Guarda el JSON de sesión de la carpeta (atómico). Si falla, avisa una vez en la barra de estado."""
        self._save_timer.stop()
        if self.acache is None or self.root is None or self.acache.root != self.root:
            return
        self.acache.session = self._session_dict()
        if self.acache.save(self.model.frames):
            self._cache_warned = None
            return
        err = self.acache.last_error or tr("error desconocido", "unknown error")
        if self._cache_warned != err:
            self._cache_warned = err
            self.statusBar().showMessage("⚠ " + tr("No se pudo guardar {f}: {err} (el análisis sigue en memoria)",
                                                   "Could not save {f}: {err} (the analysis stays in memory)",
                                                   f=ac.SESSION_FILENAME, err=err), 15000)

    @staticmethod
    def _safe_running(worker) -> bool:
        try:
            return worker.isRunning()
        except RuntimeError:
            return False

    # ------------------------------------------------------------- cierre #
    def closeEvent(self, event) -> None:  # noqa: N802
        self.viewer.stop()
        if not (self._worker is not None and self._safe_running(self._worker)):
            self._flush_cache_save()
        if self._worker is not None:
            try:
                if self._worker.isRunning():
                    self._worker.cancel()
                    self._worker.wait(5000)
            except RuntimeError:
                pass   # el QThread ya fue destruido
        self.pool.waitForDone(3000)
        super().closeEvent(event)


ASSETS_DIR = RESOURCE_DIR / "assets"
APP_USER_MODEL_ID = "Vandrac.FitsOrganizer"     # agrupa la ventana en la barra de tareas de Windows


def app_icon() -> QIcon:
    """Icono de la app: .ico multitamaño en Windows, PNG 512 px en el resto. Vacío si falta."""
    names = ("fits_organizer.ico", "fits_organizer.png") if sys.platform == "win32" \
        else ("fits_organizer.png", "fits_organizer.ico")
    for name in names:
        path = ASSETS_DIR / name
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def _set_windows_app_id() -> None:
    """Sin esto, al lanzar con pythonw la barra de tareas muestra el icono de Python, no el de la app."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass   # no es crítico: solo cambia la agrupación / icono en la barra de tareas


_WINDOWS: list = []     # ventana principal viva (se sustituye al cambiar de idioma)


def switch_language(old: "MainWindow", code: str) -> "MainWindow":
    """Pone el idioma ``code`` y sustituye ``old`` por una ventana nueva con la misma Carpeta Raíz.

    Todos los textos se crean al construir la ventana, así que reconstruirla es la forma segura de
    traducirlo todo. Antes se guarda el JSON de sesión (única fuente de la carpeta) y la ventana nueva
    lo vuelve a leer: no se pierde nada ni se toca ningún archivo de tomas.
    """
    old._flush_cache_save()
    if old.reject_panel is not None:
        old.reject_panel.close()
    root = old.root
    cur = old._current_frame()
    maximized = old.isMaximized()
    geom = old.geometry()
    i18n.set_language(code)
    new = MainWindow()
    if maximized:
        new.showMaximized()
    else:
        new.setGeometry(geom)
        new.show()
    _WINDOWS[:] = [new]
    old.close()
    old.deleteLater()
    if root is not None:
        new._pending_path = cur.path if cur is not None else None
        new._load_root(root)
    return new


def initial_language(settings: dict, system_name: str) -> str:
    """Idioma al arrancar: el guardado en las preferencias o, si no hay, el del sistema (es/en; otro → en)."""
    saved = settings.get("language")
    if saved in i18n.LANGUAGES:
        return saved
    return i18n.language_for_system(system_name)


def main() -> int:
    multiprocessing.freeze_support()          # necesario si se empaqueta (PyInstaller)
    _set_windows_app_id()                     # antes de crear ventanas
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())             # ventana principal, diálogos y barra de tareas / Dock
    apply_dark_theme(app)
    i18n.set_language(initial_language(load_settings(), QLocale.system().name()))
    win = MainWindow()
    _WINDOWS[:] = [win]
    win.showMaximized()                       # abre maximizada; «restaurar» vuelve a _set_normal_geometry
    if len(sys.argv) > 1 and Path(sys.argv[1]).is_dir():
        QTimer.singleShot(0, lambda: _WINDOWS[0]._load_root(Path(sys.argv[1])))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
