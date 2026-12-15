"""
library_window.py
=================

**Pantalla principal**: la Biblioteca, en tres paneles: árbol de directorios (cámara / año / sesión / objeto /
filtro) · archivos de la carpeta elegida · vista previa de la imagen (plegable).
* Como en un explorador: **Supr** o clic derecho envían archivos y carpetas a la **Papelera** (``library_delete.py``,
  siempre con confirmación) y «Abrir ubicación» los muestra en el Explorador / Finder.

* Aquí vive la **organización de archivos**: Importar, PREPARE FOR STACKING / RESTORE FROM ALL y ORGANIZE FILES (este
  en Configuración → Mantenimiento). Actúa sobre la carpeta elegida **hacia abajo**; siempre con resumen y confirmación
  antes de mover (``library_ops.py``, sin Qt); devolver de ``all/`` no la pide.
* **Analizar Lights** abre el Analizador (``main.MainWindow``: visor Blink y análisis) con **un** objeto como Carpeta
  Raíz, modal y al 80 % del tamaño de esta ventana; al cerrarlo se actualizan las cifras de ese objeto.
* Flats, darkflats y la calibración se ven (árbol, listado y vista previa) y no se organizan ni analizan.

La librería elegida se recuerda en ``astro_library_settings.json`` (``library_base``).
"""

from __future__ import annotations

import html
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QRunnable, QStandardPaths, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QImageReader, QKeySequence, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog,
                               QPushButton, QSplitter, QStyle,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import aliases as al
from . import analysis_cache as ac
from . import catalog as cat
from . import catalog_backup as bk
from . import disk_names as dn
from . import session_rename as sr
from . import file_organizer as fo
from . import i18n
from . import library as lib
from . import library_delete as ld
from . import library_ops as ops
from . import reanalysis as ra
from . import main as M
from .about_dialog import AboutDialog
from .drive_watch import DriveWatcher
from . import window_state as ws
from . import object_summary as osum
from . import repair
from . import stack_detect as sd
from . import structure as st
from . import themes
from .i18n import plural, tr
from .import_dialog import ImportDialog
from .importer import human_size, is_fits_name
from .library_preview import PICTURE_SUFFIXES, PreviewPanel
from .workers import TaskWorker

PATH_ROLE = Qt.UserRole                  # árbol y listado: ruta de la carpeta o del archivo
KIND_ROLE = Qt.UserRole + 1              # árbol: library.NODE_*
OBJ_ROLE = Qt.UserRole + 2               # árbol: carpeta del objeto al que pertenece (None: agrupa o calibración)
SORT_ROLE = Qt.UserRole + 3
IGNORED_ROLE = Qt.UserRole + 4           # listado: tipo de ignorado, en la columna Filtro
ROW_ROLE = Qt.UserRole + 5               # listado: (objeto, estado, marca manual)
LIVE_DELAY = 300
DROP_COLOR = "#2f5d9e"                # sesión sobre la que se va a soltar
COL_NAME, COL_FRAMES = 0, 1
FILE_NAME, FILE_FILTER, FILE_EXP, FILE_SIZE, FILE_RES, FILE_DATE = range(6)
HEADER_BATCH = 50                        # encabezados leídos entre dos refrescos del listado
LEFT_WIDTH = 585                         # ancho inicial del árbol de carpetas, si el usuario no lo ha cambiado
SUMMARY_HEIGHT = 280                     # alto inicial del resumen del objeto
SUMMARY_DIR = "summary_export_dir"       # última carpeta donde se exportó un resumen
CENTER_MIN = 320                         # ancho mínimo del listado al ajustarlo a sus columnas
PREVIEW_MIN = 300                        # lo que se reserva a la vista previa si las columnas no caben
# Carpetas especiales del árbol: (color en tema oscuro, color en tema claro, negrita, cursiva)
FOLDER_STYLES = {
    "flats": ("#7cc4ff", "#1668b8", True, False),       # azul claro
    "stacked": ("#a0a8ff", "#4b52c4", True, True),      # entre morado claro y azul
    "processed": ("#c9a6ff", "#8250c8", True, True),    # morado claro
    "procesados": ("#c9a6ff", "#8250c8", True, True),   # i18n: ok
    "rejected": (M.BAD_TEXT, M.BAD_TEXT, True, True),   # el rojo de «Rechazada» del Analizador
}
PROCESSED_NAMES = ("processed", "procesados")           # i18n: ok


def repair_text() -> str:
    return tr("Reescanear y organizar", "Rescan and organize")


def prepare_text() -> str:
    return tr("PREPARAR PARA APILAR", "PREPARE FOR STACKING")


def restore_text() -> str:
    return tr("RESTAURAR DESDE ALL", "RESTORE FROM ALL")


def stacking_note() -> str:
    """Por qué existe «Preparar para apilar»."""
    return tr("Astro Pixel Processor (APP), DeepSkyStacker (DSS) y Siril, al importar desde su interfaz, no buscan "
              "en subcarpetas. Por eso mover los Lights a la carpeta all/ facilita importarlos y apilarlos sin ir "
              "filtro por filtro. PixInsight (WeightedBatchPreprocessing) sí escanea subcarpetas y no lo necesita.",
              "Astro Pixel Processor (APP), DeepSkyStacker (DSS) and Siril do not scan subfolders when you import "
              "from their interface. Moving your Lights to the all/ folder therefore makes it easy to import and "
              "stack them without going filter by filter. PixInsight (WeightedBatchPreprocessing) does scan "
              "subfolders and does not need it.")


def set_colors(colors: dict) -> None:
    """Colores del árbol y del listado según el tema (``themes.colors``). ``rejected`` queda siempre en rojo."""
    global DROP_COLOR
    DROP_COLOR = colors["drop"]
    for name, key in (("flats", "flats"), ("stacked", "stacked"), ("processed", "processed"),
                      ("procesados", "processed")):         # i18n: ok
        dark, light, bold, italic = _STANDARD_STYLES[name]
        value = colors[key]
        if value != themes.THEMES[themes.DEFAULT][key]:
            dark = light = value
        FOLDER_STYLES[name] = (dark, light, bold, italic)


_STANDARD_STYLES = dict(FOLDER_STYLES)
ORGANIZE, TOGGLE = "organize", "toggle"
SUMMARY_MAX_OBJECTS = 8                  # más objetos: el detalle va en «Mostrar detalles»
ANALYZER_SCALE = 0.8                     # tamaño del Analizador respecto a la pantalla principal
GROUP_NODES = (lib.NODE_CAMERA, lib.NODE_YEAR, lib.NODE_SESSION)
OPEN_NODES = (*GROUP_NODES, lib.NODE_OBJECT)


def analyzer_title() -> str:
    return tr("Analizador", "Analyzer")


def _state_text(state: str, kind: str = "") -> str:
    if state == lib.ST_IGNORED:
        return tr("{kind}: no cuenta como toma", "{kind}: not counted as a frame",
                  kind=sd.kind_labels().get(kind, kind))
    return {lib.ACCEPTED: tr("Aceptada", "Accepted"), lib.REJECTED: tr("Rechazada", "Rejected"),
            lib.UNANALYZED: tr("Sin analizar", "Not analyzed"),
            lib.ST_CALIB: tr("Calibración", "Calibration")}.get(state, "")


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


class _HeaderSignals(QObject):
    done = Signal(int, list, bool)            # petición, [(ruta, clave, FrameColumns)], era el último lote


class _ReadHeaders(QRunnable):
    """Lee en un hilo los encabezados de las filas del listado; deja de leer si ya se pidió otra carpeta."""

    def __init__(self, ticket: int, rows: list, signals: _HeaderSignals, current):
        super().__init__()
        self._ticket, self._rows, self._signals, self._current = ticket, rows, signals, current

    def run(self) -> None:
        batch: list = []
        for n, (path, key, settings) in enumerate(self._rows, 1):
            if self._current() != self._ticket:
                return
            batch.append((path, key, _read_columns(Path(path), settings)))
            if len(batch) >= HEADER_BATCH or n == len(self._rows):
                try:
                    self._signals.done.emit(self._ticket, batch, n == len(self._rows))
                except RuntimeError:              # la ventana ya se cerró
                    return
                batch = []


def _read_columns(path: Path, settings) -> "lib.FrameColumns":
    try:
        if is_fits_name(path.name):
            return lib.frame_columns(path, settings)
        if path.suffix.lower() in PICTURE_SUFFIXES:
            size = QImageReader(str(path)).size()
            return lib.FrameColumns(width=max(size.width(), 0), height=max(size.height(), 0))
    except Exception:  # noqa: BLE001 - un archivo dañado solo se queda sin datos
        pass
    return lib.FrameColumns()


def _file_group(row: "lib.FileRow", base: Path) -> int:
    """Grupo del listado según la carpeta: processed, stacked, lights (``light/``, ``all/``, sueltas) y rejected."""
    parts = [p.lower() for p in row.path.relative_to(row.obj or base).parts[:-1]]
    if any(p in PROCESSED_NAMES for p in parts):
        return 0
    if st.STACKED_DIR in parts:
        return 1
    return 3 if fo.REJECTED_DIR in parts else 2


class _FileItem(QTreeWidgetItem):
    """Fila del listado. El orden de los grupos es fijo (``place`` = objeto, grupo, nombre) y el encabezado no lo
    rompe: «Archivo» deja ese orden; las demás columnas ordenan **dentro** de cada grupo, por su valor."""

    place: tuple = (0, 0, "")

    def __lt__(self, other) -> bool:
        tree = self.treeWidget()
        col = tree.sortColumn()
        down = tree.header().sortIndicatorOrder() == Qt.DescendingOrder
        if col != FILE_NAME and self.place[:2] == other.place[:2]:
            a, b = self.data(col, SORT_ROLE), other.data(col, SORT_ROLE)
            if a is None or b is None:
                a, b = self.text(col).lower(), other.text(col).lower()
            if a != b:
                return a < b
        # Qt invierte la comparación al ordenar en descendente: así los grupos no se mueven
        return self.place > other.place if down else self.place < other.place


class LibraryWindow(QMainWindow):
    scan_done = Signal()                             # el árbol ya tiene el resultado de un escaneo (o su error)

    def __init__(self, base: Optional[str] = None, remembered: Optional[tuple] = None):
        super().__init__()
        self.setWindowTitle(M.APP_NAME)
        self.resize(1280, 760)
        settings = M.load_settings()
        set_colors(themes.colors(settings))
        if base is None:
            base = settings.get("library_base") or settings.get("import_base") or ""
        # Sin tocar el disco: si hay una lectura guardada de esa librería se muestra ya (la verificación va después,
        # en segundo plano); si no hay, solo entonces se comprueba que la carpeta exista.
        self._snapshot: Optional[lib.LibraryScan] = lib.load_snapshot(Path(base)) if base else None
        self.base: Optional[Path] = Path(base) if base and (self._snapshot is not None or Path(base).is_dir()) \
            else None
        self.scan: Optional[lib.LibraryScan] = None
        self._offline = False                            # la carpeta base no se pudo leer (disco desconectado)
        self.review: Optional["M.MainWindow"] = None     # ventana de revisión abierta
        self._offer_names = False                        # Actualizar pedido por el usuario: ofrecer nombres de catálogo
        self._aliases: Optional["al.Book"] = None        # alias de la librería que se muestra
        self._renamed: dict = {}                         # carpeta anterior → nueva, para conservar la selección
        self.offer_restore = True                        # preguntar una vez si hay tomas en all/
        self._backup_pending = False                     # tras importar, organizar o borrar
        self.drives_used: set = set()                    # unidades leídas en Importar (``drive_watch``)
        self._reveal: list = []                          # importado que se pidió ver al terminar de leerlo
        self._items: dict = {}                           # carpeta → fila del árbol
        self._before_search: Optional[dict] = None       # carpetas abiertas antes de empezar a buscar
        self._remembered: tuple = remembered or (set(), {})   # selección y carpetas abiertas al volver a escanear
        self.preview_open = bool(settings.get("library_preview", True))
        self._layout = ws.load(settings)                 # ventana y paneles como los dejó el usuario
        self._shown = False                              # sin haberse mostrado no hay nada que guardar
        self._layout_timer = QTimer(self)                # al soltar un divisor
        self._layout_timer.setSingleShot(True)
        self._layout_timer.setInterval(600)
        self._layout_timer.timeout.connect(self._save_layout)
        ws.apply_geometry(self, self._layout)
        self._worker: Optional[TaskWorker] = None        # escaneo (en la barra inferior)
        self._task: Optional[TaskWorker] = None          # mover / borrar (diálogo modal)
        self._columns: dict = {}                         # (ruta, fecha, tamaño) → FrameColumns
        self._rows: dict = {}                            # ruta → fila del listado
        self._header_ticket = 0
        self.reading_headers = False
        self._header_signals = _HeaderSignals()
        self._header_signals.done.connect(self._on_headers)
        self._header_pool = QThreadPool(self)
        self._header_pool.setMaxThreadCount(1)
        self._splitter_moved = False                     # si lo mueve el usuario, no se reajusta
        self._live_worker: Optional[TaskWorker] = None   # refresco del objeto abierto en el Analizador
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(LIVE_DELAY)
        self._live_timer.timeout.connect(self._live_refresh)
        self._live_path: Optional[Path] = None
        self._build_ui()
        self._build_menu()
        self._update_buttons()
        self.start_scan()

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
        self.btn_rescan = QPushButton("⟳ " + tr("Actualizar", "Refresh"))
        self.btn_rescan.setToolTip(tr("Revisa en segundo plano qué cambió en el disco (rápido: solo lee lo nuevo o modificado)",
                                      "Checks in the background what changed on disk (fast: only reads what is new or modified)"))
        self.btn_verify = QPushButton("✔ " + tr("Verificar biblioteca", "Verify library"))
        self.btn_verify.setToolTip(tr("Lee de nuevo todas las tomas de la librería (completo; puede tardar)",
                                      "Reads every frame of the library again (complete; may take a while)"))
        self.base_label = M.ElidedLabel("")
        self.base_label.setObjectName("muted")
        self.base_label.setMinimumWidth(120)
        for w in (self.btn_import, self.btn_rescan, self.btn_verify):
            head.addWidget(w)
        head.addWidget(self.base_label, 1)
        self.btn_settings = QPushButton("⚙")
        self.btn_settings.setObjectName("gear")
        self.btn_settings.setToolTip(tr("Configuración (Ctrl+,)", "Settings (Ctrl+,)"))
        self.btn_settings.setAccessibleName(tr("Configuración", "Settings"))
        self.btn_about = QPushButton("ⓘ")
        self.btn_about.setObjectName("gear")
        self.btn_about.setToolTip(tr("Acerca de Astro Library", "About Astro Library"))
        self.btn_about.setAccessibleName(tr("Acerca de", "About"))
        self.btn_about.clicked.connect(lambda _=False: self.show_about())
        head.addWidget(self.btn_about)
        head.addWidget(self.btn_settings)        # el engrane sigue arriba a la derecha
        lay.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels([tr("Carpeta", "Folder"), tr("Tomas", "Frames")])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setExpandsOnDoubleClick(False)
        self._drop_item: Optional[QTreeWidgetItem] = None
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_FRAMES, QHeaderView.ResizeToContents)

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_head = QHBoxLayout()
        self.btn_expand = QPushButton(tr("Expandir todo", "Expand all"))
        self.btn_collapse = QPushButton(tr("Contraer todo", "Collapse all"))
        left_head.addWidget(self.btn_expand)
        left_head.addWidget(self.btn_collapse)
        left_head.addStretch(1)
        left_lay.addLayout(left_head)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("Buscar objeto… (M41, NGC 7000)", "Search object… (M41, NGC 7000)"))
        left_lay.addWidget(self.search)
        left_lay.addWidget(self.tree, 1)
        # Arrastrar desde el Explorador / Finder a cualquier punto del panel importa; sobre una sesión (o lo que tenga
        # dentro), a esa sesión. Cada control acepta por sí mismo: si no, el buscador se quedaría con la ruta como texto
        self._drop_widgets = [left, *left.findChildren(QWidget)]
        for widget in self._drop_widgets:
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)

        center = QWidget()
        center_lay = QVBoxLayout(center)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_head = QHBoxLayout()
        self.summary_label = M.ElidedLabel("", elide=Qt.ElideRight)
        self.summary_label.setObjectName("muted")
        self.btn_preview = QPushButton()
        self.btn_preview.setCheckable(True)
        self.btn_preview.setChecked(self.preview_open)
        self.btn_preview.setToolTip(tr("Mostrar u ocultar el panel de vista previa", "Show or hide the preview panel"))
        center_head.addWidget(self.summary_label, 1)
        center_head.addWidget(self.btn_preview)
        center_lay.addLayout(center_head)
        self.files = QTreeWidget()
        self.files.setColumnCount(6)
        self.files.setHeaderLabels([tr("Archivo", "File"), tr("Filtro", "Filter"), tr("Duración", "Exposure"),
                                    tr("Tamaño", "Size"), tr("Resolución", "Resolution"), tr("Fecha", "Date")])
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setAlternatingRowColors(True)
        self.files.setSortingEnabled(True)
        self.files.sortByColumn(FILE_NAME, Qt.AscendingOrder)
        columns = self.files.header()
        # «Archivo» no ordena (orden fijo por grupos): sin flecha en esa columna
        columns.setSortIndicatorShown(False)
        columns.sortIndicatorChanged.connect(lambda col, _o: columns.setSortIndicatorShown(col != FILE_NAME))
        columns.setStretchLastSection(False)
        # Nunca ResizeToContents: recalcularía los anchos con cada celda que llega (minutos con miles de archivos)
        columns.setSectionResizeMode(QHeaderView.Interactive)
        center_lay.addWidget(self.files, 1)
        hint_lay = QVBoxLayout(self.files.viewport())    # texto en el listado cuando no hay nada que listar
        self.files_hint = QLabel(tr("Selecciona un objeto para ver sus archivos", "Select an object to see its files"))
        self.files_hint.setObjectName("muted")
        self.files_hint.setAlignment(Qt.AlignCenter)
        self.files_hint.setWordWrap(True)
        self.files_hint.setStyleSheet("background: transparent;")
        self.files_hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        hint_lay.addWidget(self.files_hint)
        self.read_progress = QProgressBar()
        self.read_progress.setFormat(tr("Leyendo propiedades de las imágenes… %v de %m",
                                        "Reading image properties… %v of %m"))
        self.read_progress.setAlignment(Qt.AlignCenter)
        self.read_progress.setVisible(False)
        center_lay.addWidget(self.read_progress)
        self.center_splitter = QSplitter(Qt.Vertical)    # listado arriba, resumen del objeto abajo
        self.center_splitter.addWidget(center)
        self.center_splitter.addWidget(self._build_summary_panel())
        self.center_splitter.setChildrenCollapsible(False)
        self.center_splitter.setStretchFactor(0, 1)
        self.center_splitter.setStretchFactor(1, 0)
        self.center_splitter.setSizes([440, self._layout.get("summary", SUMMARY_HEIGHT)])
        self.center_splitter.splitterMoved.connect(self._on_summary_moved)
        center = self.center_splitter

        self.preview = PreviewPanel()
        self.preview.setVisible(self.preview_open)
        self.splitter = QSplitter(Qt.Horizontal)
        for widget in (left, center, self.preview):
            self.splitter.addWidget(widget)
        self.splitter.setChildrenCollapsible(False)
        self._set_stretch()
        self.splitter.setSizes([self._layout.get("tree", LEFT_WIDTH), self._layout.get("center", 560), 330])
        if "tree" in self._layout:
            self._splitter_moved = True                  # los anchos son los del usuario: no se reajustan
        lay.addWidget(self.splitter, 1)
        self._update_preview_button()

        self.damaged_note = QLabel()                     # aviso de FITS dañados: al hacer clic, lleva a ellos
        self.damaged_note.setWordWrap(True)
        self.damaged_note.setTextFormat(Qt.RichText)
        self.damaged_note.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        self.damaged_note.linkActivated.connect(lambda _href: self.show_next_damaged())
        self.damaged_note.setVisible(False)
        lay.addWidget(self.damaged_note)

        self.notes = QLabel()
        self.notes.setObjectName("muted")
        self.notes.setWordWrap(True)
        lay.addWidget(self.notes)

        scan_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress_label = M.ElidedLabel("")
        self.progress_label.setObjectName("muted")
        scan_row.addWidget(self.progress, 1)
        scan_row.addWidget(self.progress_label, 1)
        lay.addLayout(scan_row)

        foot = QHBoxLayout()
        self.btn_toggle = QPushButton(prepare_text())
        self._toggle_restores = False                    # el botón ahora devuelve desde all/
        self.btn_toggle.setObjectName("toggle")
        self.selection_label = M.ElidedLabel("")
        self.selection_label.setObjectName("muted")
        self.selection_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.btn_review = QPushButton("🔍 " + tr("Analizar Lights", "Analyze Lights"))
        self.btn_review.setObjectName("primary")
        self.btn_review.setToolTip(tr("Abre el Analizador (visor Blink y análisis) con el objeto seleccionado (uno solo)",
                                      "Opens the Analyzer (Blink viewer and analysis) with the selected object (only one)"))
        foot.addWidget(self.btn_toggle)
        foot.addWidget(self.selection_label, 1)
        foot.addWidget(self.btn_review)
        lay.addLayout(foot)
        self.setCentralWidget(central)
        self.statusBar().showMessage(tr("Listo", "Ready"))

        self.btn_import.clicked.connect(self.open_import)
        self.btn_rescan.clicked.connect(lambda _=False: self.quick_refresh())
        self.btn_verify.clicked.connect(lambda _=False: self.rescan())
        self.btn_settings.clicked.connect(lambda _=False: self.open_settings())
        self.btn_toggle.clicked.connect(lambda: self.start_action(TOGGLE))
        self.btn_review.clicked.connect(self.review_selected)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self.tree.itemDoubleClicked.connect(self._on_tree_double_click)
        self.files.currentItemChanged.connect(lambda *_a: self._show_preview())
        self.btn_preview.toggled.connect(self._toggle_preview)
        self.search.textChanged.connect(self._on_search)
        find = QAction(self)
        find.setShortcut(QKeySequence.Find)
        find.triggered.connect(lambda: (self.search.setFocus(), self.search.selectAll()))
        self.addAction(find)
        clear = QAction(self.search)
        clear.setShortcut(QKeySequence(Qt.Key_Escape))
        clear.setShortcutContext(Qt.WidgetShortcut)
        clear.triggered.connect(self.search.clear)
        self.search.addAction(clear)
        self.btn_expand.clicked.connect(self.tree.expandAll)
        self.btn_collapse.clicked.connect(self.tree.collapseAll)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        keys = [QKeySequence(Qt.Key_Delete)]
        if sys.platform == "darwin":                     # en Mac, Retroceso y ⌘⌫ como en el Finder
            keys += [QKeySequence(Qt.Key_Backspace), QKeySequence("Ctrl+Backspace")]
        for view in (self.tree, self.files):
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self._context_menu(v, pos))
            act = QAction(view)
            act.setShortcuts(keys)
            act.setShortcutContext(Qt.WidgetShortcut)
            act.triggered.connect(lambda _=False, v=view: self.delete_selected(v))
            view.addAction(act)
        rename = QAction(self.tree)
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        rename.setShortcutContext(Qt.WidgetShortcut)
        rename.triggered.connect(lambda _=False: self.rename_object(self.single_object()))
        self.tree.addAction(rename)
        for w in (self.progress, self.progress_label):
            w.setVisible(False)

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu(tr("&Archivo", "&File"))
        for text, key, fn in ((tr("Seleccionar librería…", "Select library…"), QKeySequence.Open, self.choose_base),
                              (tr("Restaurar desde respaldo…", "Restore from backup…"), QKeySequence(),
                               self.restore_backup),
                              (tr("Importar tomas…", "Import frames…"), QKeySequence("Ctrl+I"), self.open_import),
                              (tr("Actualizar", "Refresh"), QKeySequence(Qt.Key_F5), self.quick_refresh),
                              (tr("Verificar biblioteca", "Verify library"), QKeySequence("Ctrl+Shift+F5"),
                               self.rescan)):
            act = QAction(text, self)
            act.setShortcut(key)
            act.triggered.connect(lambda _=False, f=fn: f())
            act.setMenuRole(QAction.NoRole)
            menu.addAction(act)
        act_config = QAction(tr("Configuración…", "Settings…"), self)
        act_config.setShortcut(QKeySequence("Ctrl+,"))
        act_config.setMenuRole(QAction.NoRole)
        act_config.triggered.connect(lambda _=False: self.open_settings())
        menu.addAction(act_config)
        menu.addSeparator()
        act_quit = QAction(tr("Salir", "Quit"), self)
        act_quit.setShortcut(QKeySequence.Quit)
        act_quit.setMenuRole(QAction.QuitRole)           # macOS: va al menú de la app (⌘Q)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_quit)
        help_menu = self.menuBar().addMenu(tr("A&yuda", "&Help"))
        act_about = QAction(tr("Acerca de Astro Library…", "About Astro Library…"), self)
        act_about.setMenuRole(QAction.AboutRole)         # macOS: va al menú de la app
        act_about.triggered.connect(lambda _=False: self.show_about())
        help_menu.addAction(act_about)

    def show_about(self) -> None:
        AboutDialog(self).exec()

    # ------------------------------------------------------------- estado #
    def _busy(self) -> bool:
        return self._worker is not None or self._task is not None or self.review is not None

    def _objects(self) -> dict:
        return {str(o.path): o for o in (self.scan.objects if self.scan else [])}

    def item_for(self, path) -> Optional[QTreeWidgetItem]:
        """Fila del árbol de una carpeta."""
        return self._items.get(str(path))

    def selected_scopes(self) -> dict:
        """``{objeto: [carpetas elegidas dentro]}`` de la selección; lista vacía = el objeto entero.
        Cámara, año y sesión valen por todos sus objetos; flats y calibración no cuentan."""
        objects = self._objects()
        chosen: dict = {}
        whole: set = set()
        for item in self.tree.selectedItems():
            path = item.data(COL_NAME, PATH_ROLE)
            owner = item.data(COL_NAME, OBJ_ROLE)
            if owner in objects:
                scope = chosen.setdefault(owner, [])
                if path == owner:
                    whole.add(owner)
                else:
                    scope.append(path)
            elif item.data(COL_NAME, KIND_ROLE) in GROUP_NODES:
                for key, obj in objects.items():
                    if Path(path) in obj.path.parents and not self._hidden(key):
                        chosen.setdefault(key, [])
                        whole.add(key)
        return {key: ([] if key in whole else chosen[key]) for key in objects if key in chosen}

    def _hidden(self, path: str) -> bool:
        """¿La búsqueda ha ocultado esa fila?"""
        item = self._items.get(path)
        return item is not None and item.isHidden()

    # ------------------------------------------------------------ búsqueda #
    def _apply_search(self) -> None:
        """Deja visibles los objetos cuyo nombre contiene lo escrito (con sus subcarpetas y las carpetas de encima)."""
        key = lib.search_key(self.search.text())

        def visit(item: QTreeWidgetItem, inside: bool) -> bool:
            match = inside
            if not match and item.data(COL_NAME, KIND_ROLE) == lib.NODE_OBJECT:
                name = Path(item.data(COL_NAME, PATH_ROLE)).name
                match = key in lib.search_key(name) or (self._aliases is not None and key in lib.search_key(
                    self._aliases.id_of(Path(item.data(COL_NAME, PATH_ROLE)))))
            below = [visit(item.child(i), match) for i in range(item.childCount())]
            visible = not key or match or any(below)
            item.setHidden(not visible)
            if key and any(below) and not match:
                item.setExpanded(True)
            if not visible:
                item.setSelected(False)                  # nada se organiza ni se borra sin verse
            return visible

        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            visit(root.child(i), False)

    def _on_search(self, text: str) -> None:
        if lib.search_key(text):
            if self._before_search is None:
                self._before_search = self._tree_state()[1]
        elif self._before_search is not None:
            for path, item in self._items.items():
                item.setExpanded(self._before_search.get(path, item.isExpanded()))
            self._before_search = None
        self.tree.blockSignals(True)
        self._apply_search()
        self.tree.blockSignals(False)
        self._on_tree_selection()

    def selected_paths(self) -> list[str]:
        """Carpetas de los objetos a los que afecta la selección."""
        return list(self.selected_scopes())

    def single_object(self) -> Optional[str]:
        """El objeto elegido si todo lo seleccionado es ese objeto o sus subcarpetas."""
        owners = {item.data(COL_NAME, OBJ_ROLE) for item in self.tree.selectedItems()}
        owner = next(iter(owners)) if len(owners) == 1 else None
        return owner if owner in self._objects() else None

    def _update_buttons(self) -> None:
        idle = not self._busy()
        scopes = self.selected_scopes()
        single = self.single_object()
        self.btn_import.setEnabled(idle)
        self.btn_rescan.setEnabled(idle and self.base is not None)
        self.btn_verify.setEnabled(idle and self.base is not None)
        self.btn_settings.setEnabled(idle)
        self.btn_review.setEnabled(idle and single is not None)
        prepared = False
        if single is not None:
            obj, scope = self._objects()[single], scopes.get(single)
            prepared = fo.prepared_in(obj.path, scope) if scope else obj.prepared
        self._toggle_restores = prepared
        self.btn_toggle.setText(restore_text() if prepared else prepare_text())
        self.btn_toggle.setEnabled(idle and single is not None)
        if single is None:
            tip = tr("Elige un objeto o una de sus carpetas", "Select one object or one of its folders")
        elif prepared:
            tip = tr("Devuelve las tomas de all/ a light/<FILTRO>/", "Moves the frames in all/ back to light/<FILTER>/")
        else:
            tip = tr("Para apilar: mueve las aceptadas de light/<FILTRO>/ a all/, de forma temporal",
                     "For stacking: temporarily moves the accepted frames from light/<FILTER>/ to all/")
        self.btn_toggle.setToolTip(tip)
        kinds = {item.data(COL_NAME, KIND_ROLE) for item in self.tree.selectedItems()}
        if single is not None:
            self.selection_label.setText(self._objects()[single].name)
        elif len(scopes) > 1:
            self.selection_label.setText(tr("{n} objetos (analizar y preparar: solo uno)",
                                            "{n} objects (analyze and prepare: only one)", n=len(scopes)))
        elif kinds & {lib.NODE_FLATS, lib.NODE_CALIB}:
            self.selection_label.setText(tr("Flats y calibración: solo lectura, no se analizan",
                                            "Flats and calibration: read only, they are not analyzed"))
        else:
            self.selection_label.setText(tr("Selecciona una carpeta", "Select a folder"))

    # ----------------------------------------------- listado y vista previa #
    def _remember_view(self) -> None:
        """Guarda la carpeta que se está viendo: al volver a abrir la app, el árbol se despliega hasta ella."""
        chosen = self.tree.selectedItems()
        if not chosen:
            return
        current = self.tree.currentItem()
        path = (current if current in chosen else chosen[0]).data(COL_NAME, PATH_ROLE)
        if path != M.load_settings().get("library_last_viewed"):
            M.save_settings(library_last_viewed=path)

    def _on_tree_selection(self) -> None:
        self._remember_view()
        self._update_buttons()
        self._fill_files(first=True)

    def _on_tree_double_click(self, item: QTreeWidgetItem, _col: int) -> None:
        """Solo despliega o pliega: el Analizador se abre con su botón."""
        item.setExpanded(not item.isExpanded())

    def _count_text(self, shown: int) -> str:
        """Encima del listado, solo cuántos archivos se están viendo; el resto está en el resumen del objeto."""
        return plural(shown, "{n} archivo", "{n} archivos", "{n} file", "{n} files")

    def _set_stretch(self) -> None:
        """El espacio sobrante es de la vista previa; plegada, del listado."""
        for index, stretch in enumerate((0, 0, 1) if self.preview_open else (0, 1, 0)):
            self.splitter.setStretchFactor(index, stretch)

    def _on_splitter_moved(self, *_args) -> None:
        self._splitter_moved = True
        self._layout_timer.start()

    # ------------------------------------------------------- resumen del objeto #
    def _build_summary_panel(self) -> QWidget:
        self._summary_ticket = 0
        self._summary_worker: Optional[TaskWorker] = None
        self._summary_next: Optional[str] = None         # pedido mientras el hilo aún medía otro
        self._summary_name = ""
        self._summary_moved = False
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setStyleSheet("QLabel { background: transparent; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 6, 8, 8)
        head = QHBoxLayout()
        title = QLabel(tr("Resumen del objeto", "Object summary"))
        title.setStyleSheet("font-weight: 600;")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_copy_summary = QPushButton(tr("Copiar", "Copy"))
        self.btn_copy_summary.setToolTip(tr("Copia el resumen como texto", "Copies the summary as text"))
        self.btn_copy_summary.clicked.connect(self.copy_summary)
        head.addWidget(self.btn_copy_summary)
        self.btn_export_summary = QPushButton(tr("Exportar a TXT…", "Export to TXT…"))
        self.btn_export_summary.clicked.connect(self.export_summary)
        head.addWidget(self.btn_export_summary)
        lay.addLayout(head)
        self.summary_view = QPlainTextEdit()
        self.summary_view.setReadOnly(True)
        self.summary_view.setPlaceholderText(tr("Elige un objeto para ver su resumen",
                                                "Select an object to see its summary"))
        self.summary_view.setMinimumHeight(60)
        lay.addWidget(self.summary_view, 1)
        self.btn_copy_summary.setEnabled(False)
        self.btn_export_summary.setEnabled(False)
        return panel

    def _show_summary(self, text: str, name: str = "") -> None:
        self._summary_name = name
        if text != self.summary_view.toPlainText():      # sin saltar al principio si no cambió
            self.summary_view.setPlainText(text)
        self.btn_copy_summary.setEnabled(bool(text))
        self.btn_export_summary.setEnabled(bool(text))

    def _summary_owner(self) -> Optional[str]:
        """El objeto de lo seleccionado en el árbol, si es uno solo."""
        owners = {item.data(COL_NAME, OBJ_ROLE) for item in self.tree.selectedItems()}
        owner = owners.pop() if len(owners) == 1 else None
        return owner if owner in self._objects() else None

    def _update_summary(self) -> None:
        self._summary_ticket += 1
        owner = self._summary_owner()
        if owner is None:
            self._summary_next = None
            self._show_summary("")
            return
        if self._objects()[owner].name != self._summary_name:
            self._show_summary("")                       # no dejar a la vista el de otro objeto
        if self._summary_worker is not None:
            self._summary_next = owner
            return
        obj, ticket = self._objects()[owner], self._summary_ticket
        book = self._aliases
        ident = book.id_of(obj.path) if book is not None else obj.name
        others = tuple(o for o in self._objects().values()
                       if o is not obj and book is not None and book.id_of(o.path).casefold() == ident.casefold())

        def work(progress, cancelled):
            return osum.build_text(obj, osum.measure(obj, cancelled), ident, others)

        def ready(text: str) -> None:
            if ticket == self._summary_ticket:
                self._show_summary(text, obj.name)

        def finished() -> None:
            self._summary_worker.deleteLater()
            self._summary_worker = None
            if self._summary_next is not None:
                self._summary_next = None
                self._update_summary()

        self._summary_worker = TaskWorker(work, parent=self)
        self._summary_worker.result.connect(ready)
        self._summary_worker.finished.connect(finished)
        self._summary_worker.start()

    def _stop_summary(self) -> None:
        """Deja de recorrer carpetas (se van a mover o se cierra la app)."""
        self._summary_ticket += 1
        self._summary_next = None
        if self._summary_worker is not None:
            self._summary_worker.cancel()
            self._summary_worker.wait()

    def copy_summary(self) -> None:
        text = self.summary_view.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage(tr("Resumen copiado", "Summary copied"), 5000)

    def export_summary(self) -> None:
        text = self.summary_view.toPlainText()
        if not text:
            return
        folder = M.load_settings().get(SUMMARY_DIR) or ""
        if not os.path.isdir(folder):
            folder = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        path = self._ask_export_path(str(Path(folder) / osum.file_name(self._summary_name)))
        if not path:
            return
        try:
            Path(path).write_text(text + ("" if text.endswith("\n") else "\n"), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, M.APP_NAME, tr("No se pudo guardar:", "Could not save:") + f"\n{exc}")
            return
        M.save_settings(**{SUMMARY_DIR: str(Path(path).parent)})
        self.statusBar().showMessage(tr("Resumen guardado en {p}", "Summary saved to {p}", p=path), 8000)

    def _ask_export_path(self, suggested: str) -> str:
        return QFileDialog.getSaveFileName(self, tr("Exportar resumen", "Export summary"), suggested,
                                           tr("Texto (*.txt)", "Text (*.txt)"))[0]

    def _on_summary_moved(self, *_args) -> None:
        self._summary_moved = True
        self._layout_timer.start()

    # --------------------------------------------------- ventana y paneles #
    def _restore_panels(self) -> None:
        """Los anchos guardados, recortados a lo que cabe en la ventana de ahora."""
        height = sum(self.center_splitter.sizes())
        if "summary" in self._layout and height > 0:
            panel = min(self._layout["summary"], max(height - 160, 0))
            self.center_splitter.setSizes([height - panel, panel])
        total = sum(self.splitter.sizes())
        if "tree" not in self._layout or total <= 0:
            return
        reserved = PREVIEW_MIN if self.preview_open else 0
        tree = max(min(self._layout["tree"], total - CENTER_MIN - reserved), 0)
        if not self.preview_open:
            self.splitter.setSizes([tree, total - tree, 0])
            return
        center = max(min(self._layout.get("center", 560), total - tree - PREVIEW_MIN), CENTER_MIN)
        self.splitter.setSizes([tree, center, max(total - tree - center, 0)])

    def _save_layout(self) -> None:
        if not self._shown:
            return
        data = dict(self._layout, **ws.current(self))
        if self._splitter_moved:
            sizes = self.splitter.sizes()
            data["tree"] = sizes[0]
            if self.preview_open:                        # plegada, el listado ocupa también su hueco
                data["center"] = sizes[1]
        if self._summary_moved:
            data["summary"] = self.center_splitter.sizes()[1]
        self._layout = data
        M.save_settings(**{ws.SETTING: data})

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._shown:
            self._shown = True
            QTimer.singleShot(0, self._restore_panels)

    def _fit_files(self) -> None:
        """Da al listado el ancho de sus columnas y el resto a la vista previa."""
        if self._splitter_moved or not self.preview_open or not self.files.topLevelItemCount():
            return
        sizes = self.splitter.sizes()
        total = sum(sizes)
        if total <= 0:
            return
        header = self.files.header()
        need = sum(header.sectionSize(i) for i in range(header.count())) + 2 * self.files.frameWidth() \
            + self.files.verticalScrollBar().sizeHint().width()
        center = max(min(need, total - sizes[0] - PREVIEW_MIN), CENTER_MIN)
        self.splitter.setSizes([sizes[0], center, max(total - sizes[0] - center, 0)])

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_files)

    @staticmethod
    def _lists_files(item: QTreeWidgetItem) -> bool:
        """¿Se listan sus archivos? Solo de un objeto para abajo (y de Flats o una carpeta final): una cámara, un año o
        una sesión juntarían miles que no hacen falta."""
        kind = item.data(COL_NAME, KIND_ROLE)
        return bool(item.data(COL_NAME, OBJ_ROLE)) or kind == lib.NODE_FLATS \
            or (kind in (lib.NODE_CALIB, lib.NODE_FOLDER) and not item.childCount())

    def _fill_files(self, first: bool = False) -> None:
        """Llena el listado y deja un archivo elegido, para que se vea al momento. Con ``first`` (clic en el árbol) es
        el primero; si no (al releer las carpetas), el que ya estaba elegido, si sigue ahí."""
        folders = [item.data(COL_NAME, PATH_ROLE) for item in self.tree.selectedItems() if self._lists_files(item)]
        self.files_hint.setVisible(not folders)
        current = self.files.currentItem()
        keep = current.data(FILE_NAME, PATH_ROLE) if current and not first else None
        ignored = dict(self.scan.ignored_kinds) if self.scan else {}
        for obj in self._objects().values():
            ignored.update(obj.ignored_kinds)
        damaged = self._damaged_files()
        rows = lib.list_files(folders, self.base, list(self._objects()), ignored=ignored)             if folders and self.base else []
        hidden = [Path(p) for p in self._objects() if self._hidden(p)]       # lo que la búsqueda no muestra
        if hidden:
            rows = [r for r in rows if not any(h in r.path.parents for h in hidden)]
        self._header_ticket += 1
        self.files.blockSignals(True)
        self.files.setSortingEnabled(False)
        self.files.clear()
        self._rows = {}
        chosen = None
        pending = []
        blocks: dict = {}                            # cada objeto, junto y en el orden en que se recorre
        for row in rows:
            item = _FileItem([row.path.name, "", "", human_size(row.size), "",
                              datetime.fromtimestamp(row.mtime).strftime("%Y-%m-%d %H:%M")])
            block = blocks.setdefault(row.obj or row.path.parent, len(blocks))
            item.place = (block, _file_group(row, self.base), row.path.name.lower())
            item.setData(FILE_NAME, PATH_ROLE, str(row.path))
            item.setData(FILE_EXP, SORT_ROLE, -1.0)
            item.setData(FILE_SIZE, SORT_ROLE, row.size)
            item.setData(FILE_RES, SORT_ROLE, -1)
            item.setData(FILE_DATE, SORT_ROLE, row.mtime)
            tip = [str(row.path), _state_text(row.state, row.kind)]
            item.setToolTip(FILE_NAME, "\n".join(t for t in tip if t))
            for col in (FILE_EXP, FILE_SIZE, FILE_RES):
                item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            item.setData(FILE_NAME, ROW_ROLE, (str(row.obj) if row.obj else None, row.state, row.manual))
            processed = any(p.lower() in PROCESSED_NAMES for p in row.path.relative_to(self.base).parts[:-1])
            if row.state == lib.ST_IGNORED:
                self._mark_ignored(item, row.kind, "processed" if processed else "stacked")
            if processed:
                item.setForeground(FILE_NAME, self._folder_brush("processed"))
            elif row.state == lib.REJECTED:
                item.setForeground(FILE_NAME, QBrush(QColor(M.BAD_TEXT)))
            if str(row.path) in damaged:
                self._mark_damaged(item, damaged[str(row.path)])
            self.files.addTopLevelItem(item)
            self._rows[str(row.path)] = item
            key = (str(row.path), row.mtime, row.size)
            if key in self._columns:
                self._set_columns(item, self._columns[key])
            else:
                pending.append((str(row.path), key, row.settings))
            if str(row.path) == keep:
                chosen = item
        self.files.setSortingEnabled(True)
        self._auto_path = None                       # elegido por la app, no por la persona
        if chosen is None and self.files.topLevelItemCount():
            chosen = self.files.topLevelItem(0)
            self._auto_path = chosen.data(FILE_NAME, PATH_ROLE)
        if chosen is not None:
            self.files.setCurrentItem(chosen)
        self.files.blockSignals(False)
        self.summary_label.setText(self._count_text(len(rows)))
        self._update_summary()
        self._show_preview()
        self._size_columns()
        self.reading_headers = bool(pending)
        self.read_progress.setRange(0, max(len(pending), 1))
        self.read_progress.setValue(0)
        self.read_progress.setVisible(self.reading_headers)
        if pending:
            self._header_pool.start(_ReadHeaders(self._header_ticket, pending, self._header_signals,
                                                 lambda: self._header_ticket))
        self._fit_files()

    def _size_columns(self) -> None:
        """Anchos según el contenido, una vez (al llenar el listado y al terminar de leer)."""
        for col in range(self.files.columnCount()):
            self.files.resizeColumnToContents(col)

    def _folder_brush(self, name: str) -> QBrush:
        dark = self.files.palette().color(QPalette.Base).lightness() < 128
        return QBrush(QColor(FOLDER_STYLES[name][0 if dark else 1]))

    def _mark_ignored(self, item: QTreeWidgetItem, kind: str, style: str = "stacked") -> None:
        """Apilados, masters y procesados: tipo en la columna Filtro y la fila en color y cursiva."""
        label = sd.kind_labels().get(kind, kind).split(" (")[0]
        item.setData(FILE_FILTER, IGNORED_ROLE, label)
        item.setText(FILE_FILTER, label)
        brush = self._folder_brush(style)
        for col in range(self.files.columnCount()):
            item.setForeground(col, brush)
            font = item.font(col)
            font.setItalic(True)
            item.setFont(col, font)

    # ------------------------------------------------------- FITS dañados #
    def _damaged_files(self) -> dict:
        """``{ruta: motivo}`` de los FITS dañados o ilegibles, en el orden de los objetos del árbol."""
        return {path: why for obj in self._objects().values() for path, why in obj.unreadable_reasons.items()}

    def _mark_damaged(self, item: QTreeWidgetItem, why: str) -> None:
        """Icono de aviso, «Dañado» en la columna Filtro, la fila en rojo y el motivo al pasar el ratón."""
        label = tr("Dañado", "Damaged")
        item.setData(FILE_FILTER, IGNORED_ROLE, label)    # se conserva al leer los encabezados
        item.setText(FILE_FILTER, label)
        item.setIcon(FILE_NAME, self.style().standardIcon(QStyle.SP_MessageBoxWarning))
        tip = item.toolTip(FILE_NAME) + "\n⚠ " + why
        brush = QBrush(QColor(M.BAD_TEXT))
        for col in range(self.files.columnCount()):
            item.setForeground(col, brush)
            item.setToolTip(col, tip)

    def _show_damaged_note(self) -> None:
        damaged = list(self._damaged_files())
        self.damaged_note.setVisible(bool(damaged))
        if not damaged:
            self.damaged_note.setText("")
            return
        text = "⚠ " + plural(len(damaged), "{n} archivo dañado o ilegible", "{n} archivos dañados o ilegibles",
                             "{n} damaged or unreadable file", "{n} damaged or unreadable files")
        text += ": " + ", ".join(Path(p).name for p in damaged[:3]) + ("…" if len(damaged) > 3 else "")
        text += " · " + (tr("clic para verlo", "click to see it") if len(damaged) == 1
                         else tr("clic para recorrerlos", "click to go through them"))
        self.damaged_note.setText(f'<a href="damaged" style="color:{M.BAD_TEXT}">{html.escape(text)}</a>')
        self.damaged_note.setToolTip("\n".join(damaged[:30]))

    def show_next_damaged(self) -> None:
        """El primer FITS dañado; si el que está elegido ya es uno, el siguiente."""
        damaged = list(self._damaged_files())
        if not damaged:
            return
        current = self.files.currentItem()
        chosen = current.data(FILE_NAME, PATH_ROLE) if current is not None else None
        self.show_damaged(damaged[(damaged.index(chosen) + 1) % len(damaged) if chosen in damaged else 0])

    def show_damaged(self, path: str) -> None:
        """Despliega el árbol hasta la carpeta de ``path`` y lo deja elegido en el listado (para verlo o borrarlo)."""
        node = next((self._items[str(p)] for p in Path(path).parents
                     if str(p) in self._items and self._lists_files(self._items[str(p)])), None)
        if node is None:
            return
        if node.isHidden():
            self.search.clear()                          # la búsqueda lo tenía oculto
        self.tree.blockSignals(True)
        self.tree.clearSelection()
        self.tree.setCurrentItem(node)
        node.setSelected(True)
        parent = node.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        self.tree.scrollToItem(node)
        self.tree.blockSignals(False)
        self._on_tree_selection()
        row = self._rows.get(path)
        if row is None:
            return
        self._auto_path = None
        self.files.clearSelection()
        self.files.setCurrentItem(row)
        self.files.scrollToItem(row)
        self.files.setFocus()                            # Supr lo envía a la Papelera
        self.statusBar().showMessage(f"{Path(path).name}: {self._damaged_files().get(path, '')}")

    @staticmethod
    def _set_columns(item: QTreeWidgetItem, data: "lib.FrameColumns") -> None:
        label = item.data(FILE_FILTER, IGNORED_ROLE)
        item.setText(FILE_FILTER, " · ".join(t for t in (label, data.filter) if t))
        if data.exptime is not None:
            item.setText(FILE_EXP, f"{data.exptime:g} s")
            item.setData(FILE_EXP, SORT_ROLE, data.exptime)
        if data.width and data.height:
            item.setText(FILE_RES, f"{data.width} × {data.height}")
            item.setData(FILE_RES, SORT_ROLE, data.width * data.height)

    def _on_headers(self, ticket: int, batch: list, last: bool) -> None:
        if ticket != self._header_ticket:
            return
        # reordenar solo si se ordena por una columna que está llegando
        resort = self.files.sortColumn() in (FILE_FILTER, FILE_EXP, FILE_RES)
        if resort:
            self.files.setSortingEnabled(False)
        for path, key, data in batch:
            self._columns[key] = data
            if path in self._rows:
                self._set_columns(self._rows[path], data)
        if resort:
            self.files.setSortingEnabled(True)
            # ordenado por un dato que acaba de llegar: lo que eligió la app sigue siendo la primera fila
            current = self.files.currentItem()
            if current is not None and current.data(FILE_NAME, PATH_ROLE) == self._auto_path \
                    and len(self.files.selectedItems()) == 1:
                self.files.setCurrentItem(self.files.topLevelItem(0))
                self._auto_path = self.files.currentItem().data(FILE_NAME, PATH_ROLE)
        self.read_progress.setValue(self.read_progress.value() + len(batch))
        if last:
            self.reading_headers = False
            self.read_progress.setVisible(False)
            self._size_columns()
            self._fit_files()

    def _release_files(self) -> None:
        """Que no quede ningún archivo abierto (antes de moverlo o borrarlo, y al cerrar)."""
        self._stop_summary()
        self._header_ticket += 1
        self.reading_headers = False
        self.read_progress.setVisible(False)
        self._header_pool.clear()
        self._header_pool.waitForDone(10000)
        self.preview.release()

    def _show_preview(self) -> None:
        item = self.files.currentItem()
        path = Path(item.data(FILE_NAME, PATH_ROLE)) if item is not None and self.preview_open else None
        if path != self.preview.path:
            self.preview.show_file(path)

    def _update_preview_button(self) -> None:
        self.btn_preview.setText(tr("Vista previa", "Preview") + ("  ▸" if self.preview_open else "  ◂"))

    def _toggle_preview(self, on: bool) -> None:
        self.preview_open = on
        self.preview.setVisible(on)
        self._update_preview_button()
        M.save_settings(library_preview=on)
        self._set_stretch()
        self._show_preview()
        QTimer.singleShot(0, self._fit_files)

    # -------------------------------------------------------------- escaneo #
    def choose_base(self) -> None:
        if self._busy():
            return
        settings = M.load_settings()
        start = st.folder_dialog_start(self.base or settings.get("library_base") or settings.get("import_base"))
        folder = QFileDialog.getExistingDirectory(
            self, tr("Seleccionar librería (carpeta raíz)", "Select library (root folder)"), start)
        if folder:
            self.set_base(Path(folder))

    def set_base(self, base: Path) -> None:
        self.base = Path(base)
        M.save_settings(library_base=str(self.base))
        self._snapshot = None
        self.start_scan()

    def _reset_view(self) -> None:
        """Vacía el árbol y el listado al cambiar de librería."""
        if self._items:
            self._remembered = self._tree_state()
        self.scan = None
        self._offline = False
        self.tree.clear()
        self._items = {}
        self._release_files()
        self._fill_files()
        self.notes.setText("")
        self.damaged_note.setVisible(False)

    def start_scan(self) -> None:
        """Al abrir o cambiar de librería: si hay una lectura guardada se muestra al instante, sin tocar el disco, y la
        verificación sigue en segundo plano; si no, se lee entera (la primera vez)."""
        if self._busy():
            return
        snapshot = self._snapshot if self._snapshot is not None and self._snapshot.base == self.base else \
            (lib.load_snapshot(self.base) if self.base is not None else None)
        self._snapshot = None
        if snapshot is None:
            self.rescan()
            return
        if self.scan is None or self.scan.base != self.base:
            self._reset_view()
        self.base_label.setText(str(self.base))
        self.scan = snapshot
        self._remember_columns(snapshot.objects)
        self._fill(snapshot)
        self._verify()

    def quick_refresh(self) -> None:
        """«Actualizar» (F5): revisa en segundo plano qué cambió y lee solo lo nuevo o modificado."""
        if self._busy():
            return
        self._offer_names = True
        if self.scan is None or self.scan.base != self.base:
            self.start_scan()
            return
        self._verify()

    def _verify(self) -> None:
        self._start_scan(TaskWorker(lib.verify_scan, self.scan, parent=self), self._on_verified)

    def rescan(self) -> None:
        """Lee la librería entera (completo). Si es la que ya se muestra, el árbol sigue visible hasta tener el resultado."""
        if self._busy():
            return
        self._offer_names = True
        if self.scan is None or self.scan.base != self.base:
            self._reset_view()
        self._offline = False
        if self.base is None:
            self.base_label.setText("")
            self.notes.setText(tr("Elige tu librería en Archivo → Seleccionar librería… (Ctrl+O).",
                                  "Choose your library in File → Select library… (Ctrl+O)."))
            self._update_buttons()
            return
        self.base_label.setText(str(self.base))
        self._english_names()
        done = sr.resume(self.base)                  # un renombrado de sesiones que quedó a medias
        if done:
            self._after_session_rename(done)
        self._start_scan(TaskWorker(lib.scan_library, self.base, parent=self), self._on_scan)

    # ------------------------------------------- nombres de las sesiones #
    def offer_session_rename(self) -> None:
        """Al abrir: si hay sesiones con el año en el nombre, ofrece quitarlo (una vez por arranque)."""
        if self._busy() or QApplication.activeModalWidget() is not None:
            QTimer.singleShot(500, self.offer_session_rename)
            return
        self.rename_sessions(asked=False)

    def rename_sessions(self, asked: bool = True) -> None:
        """``Session_2024-01-04_…`` → ``Session_0104_…`` (el año ya está en la carpeta), con la lista delante y confirmación. ``asked``: lo pidió
        el usuario (si no hay nada que hacer, se dice)."""
        if self.base is None or self._busy():
            return
        job = sr.plan(self.base)
        if not job.renames:
            if asked:
                QMessageBox.information(self, M.APP_NAME, tr(
                    "No hay sesiones que renombrar: ya usan el formato corto.",
                    "No sessions to rename: they already use the short format.") + self._skipped_text(job))
            return
        if self.session_rename_dialog(job).exec() != QDialog.Accepted:
            return
        self._release_files()                        # la vista previa suelta sus archivos
        result = sr.execute(job)
        if result.renamed:
            self._after_session_rename(result.renamed)
        if result.error:
            QMessageBox.warning(self, M.APP_NAME, (tr(
                "No se pudieron renombrar las sesiones; no se ha cambiado nada. Cierra los programas que estén usando "
                "esas carpetas e inténtalo de nuevo.", "The sessions could not be renamed; nothing has changed. Close "
                "the programs using those folders and try again.") if not result.renamed else tr(
                "Algunas carpetas se quedaron con el nombre nuevo.", "Some folders kept the new name."))
                + "\n\n" + result.error)
        else:
            self.statusBar().showMessage(plural(
                len(result.renamed), "{n} sesión renombrada.", "{n} sesiones renombradas.",
                "{n} session renamed.", "{n} sessions renamed."))
        self.rescan()

    @staticmethod
    def _suffixed_text(job) -> str:
        if not job.suffixed:
            return ""
        return "\n\n" + tr("Dos sesiones quedarían con el mismo nombre; a estas se les añade un número:",
                            "Two sessions would end up with the same name; these get a number:") \
            + "\n" + "\n".join(f"· {old.parent.parent.name} / {old.parent.name}: {old.name} → {new.name}"
                                 for old, new in job.suffixed[:8])

    @staticmethod
    def _skipped_text(job) -> str:
        if not job.skipped:
            return ""
        return "\n\n" + tr("No se tocan (el año de su nombre no es el de su carpeta):",
                            "Left alone (the year in their name is not their folder's):") \
            + "\n" + "\n".join(f"· {p.parent.parent.name} / {p.name}" for p in job.skipped[:8])

    def session_rename_dialog(self, job) -> QDialog:
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Acortar los nombres de sesión", "Shorten the session names"))
        dlg.resize(720, 420)
        lay = QVBoxLayout(dlg)
        note = QLabel(tr("Las sesiones pasan a llevar solo mes y día: el año ya está en su carpeta. Solo cambia el "
                         "nombre de estas carpetas; antes se respalda el catálogo.", "Sessions will carry only month "
                         "and day: the year is already in their folder. Only the name of these folders changes; the "
                         "catalog is backed up first.") + self._suffixed_text(job) + self._skipped_text(job))
        note.setWordWrap(True)
        lay.addWidget(note)
        table = QTreeWidget()
        table.setHeaderLabels([tr("Cámara / año", "Camera / year"), tr("Nombre actual", "Current name"),
                               tr("Nombre nuevo", "New name")])
        table.setRootIsDecorated(False)
        for old, new in job.renames:
            QTreeWidgetItem(table, [f"{old.parent.parent.name} / {old.parent.name}", old.name, new.name])
        for column in range(3):
            table.resizeColumnToContents(column)
        lay.addWidget(table, 1)
        buttons = QDialogButtonBox()
        buttons.addButton(plural(len(job.renames), "Renombrar {n} carpeta", "Renombrar {n} carpetas",
                                 "Rename {n} folder", "Rename {n} folders"), QDialogButtonBox.AcceptRole)
        later = buttons.addButton(tr("Ahora no", "Not now"), QDialogButtonBox.RejectRole)
        later.setDefault(True)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        return dlg

    def _after_session_rename(self, pairs: list) -> None:
        """Las rutas que la app recuerda (ajustes y árbol) pasan a los nombres nuevos."""
        M.save_settings(**sr.remap(M.load_settings(), pairs))
        self._renamed.update({str(old): str(new) for old, new in pairs})

    def _english_names(self) -> bool:
        """Renombra lo que versiones anteriores escribieron en español (``disk_names``) antes de leer la librería.
        Devuelve si cambió algo en el disco."""
        report = dn.migrate_library(self.base)
        if report.renamed:
            self.statusBar().showMessage(tr("Carpetas renombradas a inglés: {n}", "Folders renamed to English: {n}",
                                            n=", ".join(f"{a} → {b}" for a, b in report.renamed[:6])))
        lines = []
        if report.failed:
            lines.append(tr("No se pudo renombrar (cierra otros programas que la usen y pulsa Actualizar):",
                            "Could not rename (close other programs using it and press Refresh):"))
            lines += [f"· {path}: {why}" for path, why in report.failed[:8]]
        if report.kept_both:
            lines.append(tr("Ya existían con el nombre nuevo; se conservaron los dos:",
                            "They already existed under the new name; both were kept:"))
            lines += [f"· {path}" for path in report.kept_both[:8]]
        if lines:
            text = "\n".join(lines)
            QTimer.singleShot(0, lambda: QMessageBox.warning(self, M.APP_NAME, text))
        return bool(report.renamed)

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
        for w in (self.progress, self.progress_label):
            w.setVisible(True)
        self._update_buttons()
        worker.start()

    def _finish_scan(self) -> None:
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
        for w in (self.progress, self.progress_label):
            w.setVisible(False)
        self._update_buttons()

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress_label.setText(text)

    def _on_scan_error(self, text: str) -> None:
        self._finish_scan()
        self.notes.setText(tr("No se pudo escanear la carpeta: {e}", "Could not scan the folder: {e}",
                              e=text.strip().splitlines()[-1]))
        self.scan_done.emit()

    def _remember_columns(self, objects: list) -> None:
        """Lo que el escaneo (en su hilo) ya leyó de cada toma no se vuelve a leer al elegir su carpeta."""
        for obj in objects:
            if obj is not None:
                self._columns.update(obj.columns)

    def update_imported(self, paths: list) -> None:
        """Tras importar: lee solo los objetos de ``paths`` y los añade al árbol, que no se vacía."""
        if self._busy():
            return
        if self.scan is None or self.scan.base != self.base:
            self.rescan()
            return
        self._start_scan(TaskWorker(lib.update_scan, self.scan, paths, parent=self), self._on_scan)

    def _on_scan(self, scan: lib.LibraryScan) -> None:
        if scan.cancelled:                            # solo al cerrar la app: nada que pintar
            self._finish_scan()
            return
        self.scan = scan
        self._remember_columns(scan.objects)
        self._finish_scan()
        self._fill(scan)
        self._show_imported()
        self._after_scan()
        self._maybe_offer_names()
        if self.offer_restore:
            self.offer_restore = False
            QTimer.singleShot(0, self._offer_restore)
        self.scan_done.emit()

    def _offline_text(self) -> str:
        return tr("La librería no está disponible (¿disco desconectado?): se muestra lo último que se leyó. "
                  "Conéctala y pulsa Actualizar.",
                  "The library is not available (disk unplugged?): showing what was read last time. "
                  "Connect it and press Refresh.")

    def _on_verified(self, scan: lib.LibraryScan) -> None:
        """Resultado de la verificación en segundo plano: solo se repinta si algo cambió."""
        if scan.cancelled:
            self._finish_scan()
            return
        if scan.offline:                              # disco ausente: se queda lo último leído, sin más
            self._finish_scan()
            self._offline = True
            self.notes.setText(self._offline_text())
            self.notes.setVisible(True)
            self.scan_done.emit()
            return
        was_offline, self._offline = self._offline, False
        self._finish_scan()
        migrated = self._english_names()              # el disco está disponible: nombres antiguos en español
        resumed = sr.resume(self.base)
        if resumed:
            self._after_session_rename(resumed)
        if migrated or resumed:                       # cambiaron carpetas: lectura completa
            self.scan = scan
            self.rescan()
            return
        if scan.changed or scan.tree_changed or was_offline or self.scan is None:
            self._on_scan(scan)
            self.statusBar().showMessage(plural(
                scan.changed, "Verificada: {n} objeto actualizado", "Verificada: {n} objetos actualizados",
                "Verified: {n} object updated", "Verified: {n} objects updated"))
            return
        self.scan = scan
        self._after_scan()
        self._maybe_offer_names()
        self.statusBar().showMessage(tr("Verificada: sin cambios", "Verified: no changes"))
        if self.offer_restore:
            self.offer_restore = False
            QTimer.singleShot(0, self._offer_restore)
        self.scan_done.emit()

    def _on_refreshed(self, results: list) -> None:
        self._finish_scan()
        self._apply_refresh(results)

    def _apply_refresh(self, results: list) -> None:
        if self.scan is None:
            return
        updated = dict(results)
        self._remember_columns(list(updated.values()))
        self.scan.objects = [obj for obj in (updated.get(o.path, o) for o in self.scan.objects) if obj is not None]
        self.scan.tree = None                         # el árbol guardado ya no vale: se arma al pintar
        self._fill(self.scan)
        self._after_scan()

    # ----------------------------------------------------------------- árbol #
    def _tree_state(self) -> tuple:
        """``(carpetas seleccionadas, {carpeta: abierta})``."""
        selected = {item.data(COL_NAME, PATH_ROLE) for item in self.tree.selectedItems()}
        return selected, {path: item.isExpanded() for path, item in self._items.items()}

    def _add_node(self, parent: QTreeWidgetItem, node: lib.Node, expanded: dict, objects: dict) -> None:
        name = "📷 " + node.name if node.kind == lib.NODE_CAMERA else node.name
        tip = [str(node.path)]
        obj = objects.get(str(node.path)) if node.kind == lib.NODE_OBJECT else None
        if obj is not None:
            ident = self._aliases.id_of(node.path)
            if ident in self._aliases.names:
                tip.append(tr("ID del objeto: {i}", "Object ID: {i}", i=ident))
            if obj.prepared:
                name += "  ⚠ all/"
                tip.append(tr("tomas en all/ (preparado para apilar)", "frames in all/ (prepared for stacking)"))
            if ra.is_pending(obj.reanalysis):
                name += "  ⟳ " + tr("re-analizar", "re-analyze")
                tip.append(ra.recommended_text())
            if not obj.has_session:
                tip.append(tr("sin sesión de análisis", "no analysis session"))
            if obj.session_error:
                tip.append(tr("JSON de sesión ilegible", "unreadable session JSON"))
            if obj.calibration_inside:
                tip.append(plural(obj.calibration_inside, "{n} toma de calibración dentro (no cuenta)",
                                  "{n} tomas de calibración dentro (no cuentan)",
                                  "{n} calibration frame inside (not counted)",
                                  "{n} calibration frames inside (not counted)"))
            if obj.ignored:
                tip.append(plural(obj.ignored, "{n} FITS ignorado", "{n} FITS ignorados",
                                  "{n} FITS ignored", "{n} FITS ignored"))
        if node.readonly:
            tip.append(tr("solo lectura: no se organiza ni se analiza", "read only: not organized or analyzed"))
        count = node.files if node.shown is None else node.shown
        item = QTreeWidgetItem(parent, [name, str(count) if count else ""])
        item.setData(COL_NAME, PATH_ROLE, str(node.path))
        item.setData(COL_NAME, KIND_ROLE, node.kind)
        item.setData(COL_NAME, OBJ_ROLE, str(node.obj) if node.obj else None)
        item.setTextAlignment(COL_FRAMES, Qt.AlignRight | Qt.AlignVCenter)
        item.setToolTip(COL_NAME, "\n".join(tip))
        style = None if node.kind in OPEN_NODES else FOLDER_STYLES.get(node.path.name.lower())
        if style:
            dark = self.tree.palette().color(QPalette.Base).lightness() < 128
            item.setForeground(COL_NAME, QBrush(QColor(style[0] if dark else style[1])))
        if node.kind == lib.NODE_OBJECT or style:
            font = item.font(COL_NAME)
            font.setBold(node.kind == lib.NODE_OBJECT or style[2])
            font.setItalic(bool(style) and style[3])
            item.setFont(COL_NAME, font)
        self._items[str(node.path)] = item
        for child in node.children:
            self._add_node(item, child, expanded, objects)
        item.setExpanded(expanded.get(str(node.path), False))            # contraído salvo lo que ya se abrió

    def object_items(self) -> list:
        """Filas de objeto del árbol."""
        return [self._items[p] for p in self._objects() if p in self._items]

    def _fill(self, scan: lib.LibraryScan) -> None:
        selected, expanded = self._tree_state() if self._items else self._remembered
        opening = not (self._items or selected or expanded)            # primera vez que se llena
        if self._renamed:
            def now(path: str) -> str:
                for old, new in self._renamed.items():
                    if path == old or path.startswith(old + os.sep):
                        return new + path[len(old):]
                return path

            selected = {now(p) for p in selected}
            expanded = {now(p): v for p, v in expanded.items()}
            self._renamed = {}
        self._aliases = al.load(scan.base)
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        objects = self._objects()
        for node in (scan.tree if scan.tree is not None else lib.build_tree(scan)):
            self._add_node(self.tree.invisibleRootItem(), node, expanded, objects)
        last = M.load_settings().get("library_last_viewed") if opening else None
        if last in self._items:                          # si ya no existe, todo queda contraído
            item = self._items[last]
            item.setSelected(True)
            while item is not None:
                item.setExpanded(True)
                item = item.parent()
            self.tree.scrollToItem(self._items[last])
        for path in selected:
            # si la carpeta ya no está (quedó vacía al mover), se queda en la de encima
            while path not in self._items and Path(path) != scan.base and str(Path(path).parent) != path:
                path = str(Path(path).parent)
            if path in self._items:
                self._items[path].setSelected(True)
        # Con un solo objeto queda seleccionado
        if not self.tree.selectedItems() and len(scan.objects) == 1 and self.object_items():
            self.object_items()[0].setSelected(True)
        if lib.search_key(self.search.text()):
            self._apply_search()
        self.tree.blockSignals(False)

        notes = []
        if not scan.objects:
            notes.append(tr("La librería está vacía: usa «Importar».", "The library is empty: use “Import”.")
                         if not scan.other_folders else
                         tr("No hay objetos con tomas en esta carpeta.", "There are no objects with frames in this folder."))
        if scan.loose_files:
            notes.append(plural(scan.loose_files, "{n} FITS suelto en la raíz (no se lista)",
                                "{n} FITS sueltos en la raíz (no se listan)",
                                "{n} loose FITS in the root (not listed)",
                                "{n} loose FITS in the root (not listed)"))
        for name, text in scan.errors:
            notes.append(tr("No se pudo leer {name}: {e}", "Could not read {name}: {e}", name=name, e=text))
        if self._offline:
            notes.insert(0, self._offline_text())
        self.notes.setText("  ·  ".join(notes))
        self.notes.setVisible(bool(notes))
        self._show_damaged_note()
        self._update_buttons()
        self._fill_files()

    # ------------------------------------------------------------- revisar #
    def review_selected(self) -> None:
        path = self.single_object()
        if path is not None and not self._busy():
            self.open_review(Path(path))

    def _new_review(self, on_closed: Callable) -> "M.MainWindow":
        win = M.MainWindow(self)                      # modal: la pantalla principal queda bloqueada
        win.setWindowModality(Qt.ApplicationModal)
        win.setWindowTitle(analyzer_title())
        win.closed.connect(on_closed)
        self.review = win
        self._update_buttons()
        size = self.size() * ANALYZER_SCALE
        win.resize(size)
        center = self.frameGeometry().center()
        win.move(center.x() - size.width() // 2, center.y() - size.height() // 2)
        win.show()
        return win

    def _review_gone(self) -> None:
        win, self.review = self.review, None
        if win is not None:
            win.deleteLater()

    def open_review(self, path: Path) -> None:
        """Ventana de revisión (Blink y análisis) con ``path`` como Carpeta Raíz; al cerrarla se refresca el objeto.
        Si quedaron tomas en ``all/``, antes vuelven a su filtro."""
        path = Path(path)
        self._release_files()
        restored = None
        if fo.is_prepared(path):
            restored = ops.restore_objects([path])

        def closed() -> None:
            self._stop_live()
            self._review_gone()
            self.activateWindow()
            QTimer.singleShot(0, lambda: self.refresh_objects([path]))

        win = self._new_review(closed)
        self._live_path = path
        win.files_changed.connect(self._live_timer.start)
        win.files_moving.connect(self._stop_live)
        win._load_root(path)
        if restored is not None:
            self.statusBar().showMessage(tr("{n} tomas devueltas de all/ a light/", "{n} frames moved back from all/ to light/",
                                            n=restored.moved))
            if restored.errors:
                QMessageBox.warning(self, M.APP_NAME, "\n".join(restored.errors[:30]))

    def _live_refresh(self) -> None:
        """Con el Analizador abierto: vuelve a leer solo su objeto, cuando no esté moviendo ni analizando."""
        if self.review is None or self.scan is None or self._live_path is None:
            return
        if self.review._busy or self._worker is not None or self._live_worker is not None:
            self._live_timer.start()
            return
        worker = TaskWorker(_scan_objects, [self._live_path], parent=self)
        self._live_worker = worker

        def done(results: list, w=worker) -> None:
            if self._live_worker is not w:                # se paró porque iban a moverse archivos
                return
            w.wait()
            w.deleteLater()
            self._live_worker = None
            self._apply_refresh(results)

        worker.result.connect(done)
        worker.start()

    def _stop_live(self) -> None:
        """Para el refresco y suelta los archivos: el Analizador va a moverlos (o se está cerrando)."""
        self._live_timer.stop()
        worker, self._live_worker = self._live_worker, None
        if worker is not None:
            worker.cancel()
            worker.wait()
            worker.deleteLater()
        self._release_files()

    # ------------------------------------------- arrastrar sobre el árbol #
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj not in getattr(self, "_drop_widgets", ()):
            return super().eventFilter(obj, event)
        kind = event.type()
        if kind == QEvent.DragLeave:
            self._highlight_drop(None)
            return super().eventFilter(obj, event)
        if kind not in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return super().eventFilter(obj, event)
        paths = self._dropped_paths(event)
        if not paths:                                   # texto u otra cosa: cada control hace lo suyo
            return super().eventFilter(obj, event)
        # solo las filas del árbol señalan un destino concreto
        pos = event.position().toPoint() if obj is self.tree.viewport() else None
        accepts, session = self._drop_target(pos)
        self._highlight_drop(None if kind == QEvent.Drop else session)
        if not accepts:
            event.setDropAction(Qt.IgnoreAction)
            if kind == QEvent.DragEnter:
                event.accept()                          # para seguir recibiendo el movimiento
            else:
                event.ignore()
            return True
        event.setDropAction(Qt.CopyAction)              # nunca «mover»: el origen no se toca
        event.accept()
        if kind == QEvent.Drop:
            # después de soltar: el Explorador queda esperando mientras no se devuelva el control
            QTimer.singleShot(0, lambda: self.open_import(session, paths))
        return True

    @staticmethod
    def _dropped_paths(event) -> list:
        data = event.mimeData()
        return [u.toLocalFile() for u in data.urls() if u.isLocalFile()] if data.hasUrls() else []

    def _drop_target(self, pos) -> tuple:
        """``(se puede soltar, sesión)`` en ``pos`` del árbol (``None``: fuera de sus filas). La sesión es la de la
        fila o la que la contiene; sin ella se importa como en el diálogo de Importar."""
        if self._busy():
            return False, None
        item = self.tree.itemAt(pos) if pos is not None else None
        if item is None or self.base is None:
            return True, None
        path = item.data(COL_NAME, PATH_ROLE)
        if self._prepared_owner(path) is not None:      # en all/: no se suelta nada
            return False, None
        return True, cat.session_folder(self.base, path)

    def _highlight_drop(self, session: Optional[Path]) -> None:
        item = self.item_for(session) if session is not None else None
        if item is self._drop_item:
            return
        for target, brush in ((self._drop_item, QBrush()), (item, QBrush(QColor(DROP_COLOR)))):
            if target is not None:
                try:
                    for col in range(self.tree.columnCount()):
                        target.setBackground(col, brush)
                except RuntimeError:                  # el árbol se volvió a llenar
                    pass
        self._drop_item = item

    # ------------------------------------------------------------ importar #
    def open_import(self, session: Optional[Path] = None, dropped: Optional[list] = None,
                    drive: Optional[Path] = None) -> None:
        """Importar a la librería elegida (si no hay ninguna, primero se elige). Con ``session``, todo va a esa
        carpeta de sesión. ``dropped``: lo arrastrado sobre el árbol, que se lee nada más abrir."""
        if self._busy():
            return
        if self.base is None:
            self.choose_base()
            if self.base is None:
                return
            if self._busy():                      # primero termina de leerse la librería recién elegida
                QTimer.singleShot(100, lambda: self.open_import(session, dropped, drive))
                return
        settings = dict(M.load_settings(), library_base=str(self.base))
        dlg = ImportDialog(self, settings, M.save_settings, str(self.base), session=session, drive=drive)
        if dropped:
            dlg.import_dropped(dropped)
        dlg.exec()
        if dlg.source_drive is not None:
            self.drives_used.add(dlg.source_drive)
        self._backup_pending = True
        report = dlg.report
        self._reveal = []
        if dlg.ran and report is not None and dlg.plan_base == self.base:
            session, files = self._imported_session(report.new_paths + report.skipped_paths)
            if session is not None and self._ask_see_imported(session):
                self._reveal = files
        if dlg.ran and report is None:                      # falló a medias: no se sabe qué quedó
            self.rescan()
        elif dlg.ran and dlg.plan_base == self.base and (report.new_paths or report.removed_paths):
            self.update_imported(report.new_paths + report.removed_paths)
        elif self.scan is None:
            self.rescan()
        if self._worker is None:                            # nada que leer: la copia del catálogo, ya
            self._show_imported()
            self._backup_catalog()
        if dropped and session is not None and report is not None and not report.errors and not report.cancelled:
            self.statusBar().showMessage(tr("Importado en {s}: {t}", "Imported into {s}: {t}",
                                            s=st.session_title(session),
                                            t=" · ".join(report.lines()[:3])), 15000)

    # ------------------------------------------------------- ver lo importado #
    def _imported_session(self, paths: list) -> tuple:
        """``(sesión, sus archivos entre ``paths``)``; con varias, la de fecha más reciente. ``(None, [])`` si nada fue
        a una sesión (solo calibración maestra)."""
        sessions: dict = {}
        for path in paths:
            folder = cat.session_folder(self.base, path)
            if folder is not None:
                sessions.setdefault(folder, []).append(Path(path))
        if not sessions:
            return None, []

        def when(folder: Path) -> tuple:
            date = st.parse_session_name(folder.name, folder.parent.name)[0]
            return date, folder.name.casefold(), folder.parent.parent.name.casefold()

        last = max(sessions, key=when)
        return last, sessions[last]

    def _ask_see_imported(self, session: Path) -> bool:
        return QMessageBox.question(
            self, M.APP_NAME, tr("¿Quieres ver lo importado en {s}?", "Do you want to see what was imported into {s}?",
                                 s=st.session_title(session)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes

    def _show_imported(self) -> None:
        """Elige en el árbol los objetos (o Flats) de la sesión que recibieron archivos, desplegando hasta ellos: así
        se listan sus archivos (una sesión entera no se lista)."""
        paths, self._reveal = self._reveal, []
        nodes: dict = {}
        for path in paths:
            for folder in path.parents:
                item = self._items.get(str(folder))
                if item is not None and item.data(COL_NAME, KIND_ROLE) in (lib.NODE_OBJECT, lib.NODE_FLATS):
                    nodes[str(folder)] = item
                    break
        if not nodes:
            return
        if any(node.isHidden() for node in nodes.values()):
            self.search.clear()                          # la búsqueda los tenía ocultos
        self.tree.blockSignals(True)
        self.tree.clearSelection()
        first = next(iter(nodes.values()))
        self.tree.setCurrentItem(first)
        for node in nodes.values():
            node.setSelected(True)
            parent = node.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
        self.tree.scrollToItem(first)
        self.tree.blockSignals(False)
        self._on_tree_selection()

    # ---------------------------------------------------------------- all/ #
    def _offer_restore(self) -> None:
        """Al abrir: si quedaron objetos en ``all/`` (preparados para apilar o un cierre a medias) ofrece devolverlos."""
        prepared = [o for o in (self.scan.objects if self.scan else []) if o.prepared]
        if not prepared or self._busy():
            return
        box = QMessageBox(QMessageBox.Warning, M.APP_NAME,
                          tr("Hay tomas en all/", "There are frames in all/"), parent=self)
        box.setInformativeText(
            tr("Estos objetos están preparados para apilar (sus tomas están en all/):\n{l}\n\n"
               "¿Devolverlas a light/<FILTRO>/? Si aún estás apilando en APP, déjalas.",
               "These objects are prepared for stacking (their frames are in all/):\n{l}\n\n"
               "Move them back to light/<FILTER>/? If you are still stacking in APP, leave them.",
               l="\n".join(f"· {o.name}  ({st.with_year(o.session, o.year) or o.path.name})" for o in prepared[:12])))
        restore = box.addButton(tr("Devolver a su filtro", "Move back to filters"), QMessageBox.AcceptRole)
        leave = box.addButton(tr("Dejar en all/", "Leave in all/"), QMessageBox.RejectRole)
        box.setDefaultButton(restore)
        box.setEscapeButton(leave)
        box.exec()
        if box.clickedButton() is restore:
            self._restore([str(o.path) for o in prepared])

    def _restore(self, paths: list, scopes: Optional[dict] = None) -> None:
        verb = tr("Moviendo", "Moving")
        self._run_task(TaskWorker(ops.restore_objects, paths, scopes, parent=self), f"{verb}…", verb,
                       lambda rep, _c: self._on_action_done(rep, paths))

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
        self._release_files()                        # que no quede ningún archivo abierto al moverlo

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
        """ORGANIZE FILES / PREPARE FOR STACKING sobre la carpeta elegida hacia abajo: primero se leen los objetos (sin
        mover nada), se muestra el resumen y solo al confirmar se mueve."""
        scopes = self.selected_scopes()
        paths = list(scopes)
        if self._busy() or not paths:
            return
        mode = fo.MODE_ORGANIZED
        if kind == TOGGLE:
            if self._toggle_restores:
                self._restore(paths, scopes)
                return
            mode = fo.MODE_ALL
        legacy = M.load_settings().get(M.LEGACY_SESSION)

        def loaded(states: list, cancelled: bool) -> None:
            if not cancelled:
                self._confirm(kind, mode, states)

        self._run_task(TaskWorker(ops.load_objects, paths, legacy, scopes, parent=self),
                       tr("Leyendo los objetos…", "Reading the objects…"), tr("Leyendo", "Reading"), loaded)

    def _plan_text(self, kind: str, mode: str, state: ops.ObjectState, plan: ops.ObjectPlan) -> str:
        """Resumen de un objeto para el diálogo de confirmación."""
        if state.error:
            return f"{state.name}: ⚠ {state.error}"
        parts = []
        if mode == fo.MODE_ALL:
            parts.append(tr("{n} aceptadas → all/", "{n} accepted → all/", n=plan.accepted_moves))
        else:
            detail = ", ".join(f"{name} {n}" for name, n in plan.filters.items())
            parts.append(tr("{n} aceptadas → light/<FILTRO>/", "{n} accepted → light/<FILTER>/",
                            n=plan.accepted_moves) + (f" ({detail})" if detail else ""))
        parts.append(tr("{n} rechazadas → rejected/", "{n} rejected → rejected/", n=plan.rejected_moves))
        if plan.in_place:
            parts.append(tr("{n} ya en su sitio", "{n} already in place", n=plan.in_place))
        title = state.name
        if state.scope:
            title += " (" + ", ".join(Path(p).relative_to(state.root).as_posix() for p in state.scope) + ")"
        text = f"{title} · " + tr("nivel {l}", "level {l}", l=state.level) + "\n   " + " · ".join(parts)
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
        name = M.ORGANIZE_TEXT if kind == ORGANIZE else self.btn_toggle.text()
        title = f"{M.APP_NAME} · {name}"
        if not usable:
            QMessageBox.information(self, title, "\n\n".join(texts) or tr("No hay nada que hacer.",
                                                                          "There is nothing to do."))
            return
        question = tr("¿Mover {n} archivos de {o} objetos?", "Move {n} files of {o} objects?",
                      n=sum(p.moves for p in usable), o=len(usable))
        footer = tr("Solo se mueven archivos dentro de la carpeta de cada objeto; nunca se sobrescribe ni se borra.",
                    "Files are only moved inside each object's folder; nothing is overwritten or deleted.")
        box = QMessageBox(QMessageBox.Question, title, question, parent=self)
        shown = texts[:SUMMARY_MAX_OBJECTS]
        if len(texts) > len(shown):
            shown.append(tr("… y {n} objetos más (ver detalles)", "… and {n} more objects (see details)",
                            n=len(texts) - len(shown)))
            box.setDetailedText("\n\n".join(texts))
        if kind == TOGGLE:
            shown = [stacking_note()] + shown
        box.setInformativeText("\n\n".join(shown + [footer]))
        ok = box.addButton(tr("Mover", "Move"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        verb = tr("Moviendo", "Moving")
        paths = [str(s.root) for s in states]
        self._run_task(TaskWorker(ops.move_objects, states, mode, previews, parent=self), f"{verb}…", verb,
                       lambda rep, _c: self._on_action_done(rep, paths))

    def _on_action_done(self, rep: ops.RunReport, paths: list) -> None:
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
        self._backup_pending = True
        self.refresh_objects(paths)

    # ------------------------------------------------ reescanear y organizar #
    def repair_object(self, path: str) -> None:
        """Relee todo el objeto, enseña lo que está fuera de lugar y, si se confirma, lo mueve (``repair``)."""
        if self._busy() or path not in self._objects():
            return
        legacy = M.load_settings().get(M.LEGACY_SESSION)
        self._run_task(TaskWorker(repair.plan_repair, Path(path), self.base, legacy, parent=self),
                       tr("Leyendo el objeto…", "Reading the object…"), tr("Leyendo", "Reading"),
                       lambda plan, cancelled: None if cancelled else self._confirm_repair(plan))

    def _confirm_repair(self, plan: "repair.RepairPlan") -> None:
        title = f"{M.APP_NAME} · {repair_text()}"
        name = plan.state.name
        if plan.error:
            QMessageBox.warning(self, title, f"{name}: {plan.error}")
            return
        if plan.foreign:
            self._warn_foreign(title, plan)
        left = ""
        if plan.calibration_left:
            left = tr("{n} archivos de calibración no se mueven.", "{n} calibration files are left where they are.",
                      n=plan.calibration_left)
        if not plan.moves:
            QMessageBox.information(self, title, tr("{o}: todo está en su sitio.", "{o}: everything is in place.",
                                                    o=name) + (f"\n\n{left}" if left else ""))
            self.refresh_objects([str(plan.root)])      # lo que se ve queda al día
            return
        counts = plan.counts()
        labels = ((repair.GROUP_LIGHT, tr("aceptadas → su carpeta de filtro", "accepted → their filter folder")),
                  (repair.GROUP_REJECTED, tr("rechazadas → rejected/", "rejected → rejected/")),
                  (repair.GROUP_STACK, tr("apilados → stacked/", "stacks → stacked/")),
                  (repair.GROUP_PROCESSED, tr("procesadas → processed/", "processed images → processed/")),
                  (repair.GROUP_CALIB, tr("calibración → su carpeta", "calibration → its folder")),
                  (repair.GROUP_PREVIEW, tr("vistas previas → previews/", "previews → previews/")))
        if plan.mode == fo.MODE_ALL:
            labels = ((repair.GROUP_LIGHT, tr("aceptadas → all/", "accepted → all/")), *labels[1:])
        lines = [f"{counts[key]} {text}" for key, text in labels if counts[key]]
        footer = tr("Nunca se sobrescribe ni se borra: si un nombre ya existe, se le añade un número.",
                    "Nothing is overwritten or deleted: if a name already exists, a number is added.")
        box = QMessageBox(QMessageBox.Question, title,
                          tr("{o}: {n} archivos fuera de lugar. ¿Moverlos?",
                             "{o}: {n} files out of place. Move them?", o=name, n=len(plan.moves)), parent=self)
        box.setInformativeText("\n".join(lines) + (f"\n\n{left}" if left else "") + f"\n\n{footer}")
        box.setDetailedText("\n".join(f"{self._relative(m.source)}  →  {self._relative(m.folder)}/"
                                       for m in plan.moves))
        ok = box.addButton(tr("Mover", "Move"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        verb = tr("Moviendo", "Moving")
        self._run_task(TaskWorker(repair.run_repair, plan, parent=self), f"{verb}…", verb,
                       lambda rep, _c: self._on_repair_done(rep, plan))

    def _relative(self, path: Path) -> str:
        try:
            return Path(path).relative_to(self.base).as_posix()
        except ValueError:
            return str(path)

    def _warn_foreign(self, title: str, plan: "repair.RepairPlan") -> None:
        """Tomas que según su encabezado son de otro objeto: no se mueven; se ofrece abrir su carpeta."""
        n = len(plan.foreign)
        box = QMessageBox(QMessageBox.Warning, title,
                          tr("{n} tomas parecen ser de otro objeto y no se van a mover.",
                             "{n} frames seem to belong to another object and will not be moved.", n=n), parent=self)
        lines = [f"{self._relative(path)}  (OBJECT: {obj})" for path, obj in plan.foreign]
        shown = lines[:SUMMARY_MAX_OBJECTS]
        if n > len(shown):
            shown.append(tr("… y {n} más (ver detalles)", "… and {n} more (see details)", n=n - len(shown)))
            box.setDetailedText("\n".join(lines))
        box.setInformativeText("\n".join(shown))
        show = box.addButton(tr("Abrir carpeta", "Open folder"), QMessageBox.ActionRole)
        keep = box.addButton(tr("Continuar", "Continue"), QMessageBox.AcceptRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        if box.clickedButton() is show:
            self.open_location(plan.foreign[0][0])

    def _on_repair_done(self, rep: ops.RunReport, plan: "repair.RepairPlan") -> None:
        msg = tr("{n} archivos movidos", "{n} files moved", n=rep.moved)
        if rep.cancelled:
            msg += " · " + tr("cancelado", "cancelled")
        self.statusBar().showMessage(msg)
        if rep.errors:
            QMessageBox.warning(self, M.APP_NAME, tr("Algunos archivos no se pudieron procesar:",
                                                     "Some files could not be processed:")
                                + "\n\n" + "\n".join(rep.errors[:30]))
        self._backup_pending = True
        # solo este objeto (y la calibración, si algo salió de él hacia allí)
        self.update_imported([str(p) for p in rep.paths] + [str(plan.root)])

    # ------------------------------------------------- respaldos del catálogo #
    def _backup_catalog(self) -> None:
        """Copia ``library.db`` si cambió y pasó una hora desde la última (ver ``catalog_backup``)."""
        self._backup_pending = False
        if self.base is not None:
            bk.backup(self.base)

    def _after_scan(self) -> None:
        """Avisa si hubo que recuperar el catálogo y hace la copia pendiente."""
        found, bk.notices[:] = list(bk.notices), []
        for code, name in found:
            text = tr("El catálogo (library.db) faltaba o estaba dañado: se restauró la copia {n}.",
                      "The catalog (library.db) was missing or damaged: the copy {n} was restored.", n=name) \
                if code == bk.RESTORED else \
                tr("El catálogo (library.db) faltaba o estaba dañado y no hay copias válidas: se reconstruyó "
                   "reescaneando la librería. Revisa los nombres de telescopios / lentes y reductores.",
                   "The catalog (library.db) was missing or damaged and there are no valid copies: it was rebuilt "
                   "by rescanning the library. Check the telescope / lens and reducer names.")
            QTimer.singleShot(0, lambda t=text: QMessageBox.warning(self, M.APP_NAME, t))
        if self._backup_pending:
            self._backup_catalog()

    @staticmethod
    def backup_label(item: "bk.Backup") -> str:
        place = tr("junto a la app", "next to the app") if item.mirror else tr("en la librería", "in the library")
        return f"{item.when:%Y-%m-%d  %H:%M}  —  {place}"

    def restore_backup(self) -> None:
        """Elegir una copia del catálogo y ponerla, con confirmación (Cancelar por defecto)."""
        if self._busy() or self.base is None:
            return
        title = tr("Restaurar desde respaldo", "Restore from backup")
        found = bk.list_backups(self.base)
        if not found:
            QMessageBox.information(self, title, tr("Todavía no hay copias del catálogo de esta librería.",
                                                    "There are no copies of this library's catalog yet."))
            return
        item = self._choose_backup(title, found)
        if item is None or not self._confirm_restore(title, item):
            return
        try:
            bk.restore(self.base, item.path)
        except (OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, title, tr("No se pudo restaurar: {e}", "Could not restore: {e}", e=exc))
            return
        self.statusBar().showMessage(tr("Catálogo restaurado", "Catalog restored"))
        self.rescan()

    def _choose_backup(self, title: str, found: list) -> Optional["bk.Backup"]:
        labels = [self.backup_label(b) for b in found]
        choice, ok = QInputDialog.getItem(self, title, tr("Copia que se restaurará:", "Copy to restore:"),
                                          labels, 0, False)
        return found[labels.index(choice)] if ok else None

    def _confirm_restore(self, title: str, item: "bk.Backup") -> bool:
        box = QMessageBox(QMessageBox.Warning, title,
                          tr("¿Restaurar el catálogo?", "Restore the catalog?"), parent=self)
        box.setInformativeText(self.backup_label(item) + "\n\n" + tr(
            "Vuelven los equipos (telescopios / lentes y reductores) de esa copia. Las tomas y los análisis no se tocan. "
            "El catálogo actual se guarda aparte en _catalog/.",
            "The equipment (telescopes / lenses and reducers) of that copy comes back. Frames and analyses are not touched. "
            "The current catalog is kept aside in _catalog/."))
        ok = box.addButton(tr("Restaurar", "Restore"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    # ---------------------------------------------- Papelera y ubicación #
    def _context_menu(self, view: QTreeWidget, pos) -> None:
        item = view.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            view.clearSelection()
            view.setCurrentItem(item)
        menu = self.context_menu_for(view, item)
        menu.exec(view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def context_menu_for(self, view: QTreeWidget, item: QTreeWidgetItem) -> QMenu:
        path = item.data(0, PATH_ROLE)
        menu = QMenu(self)
        is_object = view is self.tree and item.data(COL_NAME, KIND_ROLE) == lib.NODE_OBJECT
        target = item.data(COL_NAME, OBJ_ROLE)
        if is_object and target in self._objects() and self._prepared_owner(path) is None:
            review_act = menu.addAction(tr("Analizar Lights", "Analyze Lights"))
            review_act.setEnabled(not self._busy() and self.single_object() == target)
            review_act.triggered.connect(lambda _=False: self.review_selected())
        open_act = menu.addAction(tr("Abrir ubicación", "Open location"))
        open_act.triggered.connect(lambda _=False: self.open_location(path))
        owner = self._prepared_owner(path)
        if owner is not None:                       # en all/: nada que tocar hasta devolver las tomas
            self._add_restore_action(menu, owner)
            return menu
        session = cat.session_folder(self.base, path) if self.base is not None else None
        if session is not None:
            import_act = menu.addAction(tr("Importar a esta sesión…", "Import into this session…"))
            import_act.setToolTip(st.session_title(session))
            import_act.setEnabled(not self._busy())
            import_act.triggered.connect(lambda _=False, s=session: self.open_import(s))
        if view is self.tree and item.data(COL_NAME, KIND_ROLE) == lib.NODE_OBJECT and Path(path) != self.base:
            alias_act = menu.addAction(tr("Cambiar nombre (alias)…", "Rename (alias)…"))
            alias_act.setShortcut(QKeySequence(Qt.Key_F2))        # solo para mostrar la tecla
            alias_act.setEnabled(not self._busy())
            alias_act.triggered.connect(lambda _=False, p=path: self.rename_object(p))
        owner = item.data(COL_NAME, OBJ_ROLE)
        if view is self.tree and owner in self._objects():
            repair_act = menu.addAction(repair_text() + "…")
            repair_act.setToolTip(tr("Vuelve a leer todo el objeto y lleva a su sitio los archivos movidos a mano",
                                     "Reads the whole object again and puts back the files moved by hand"))
            repair_act.setEnabled(not self._busy())
            repair_act.triggered.connect(lambda _=False, p=owner: self.repair_object(p))
        if view is self.files:
            self._add_file_actions(menu)
        delete_act = menu.addAction(tr("Enviar a la Papelera…", "Move to Trash…"))
        delete_act.setShortcut(QKeySequence(Qt.Key_Delete))        # solo para mostrar la tecla
        delete_act.setEnabled(not self._busy())
        delete_act.triggered.connect(lambda _=False: self.delete_selected(view))
        return menu

    # ------------------------------------------------- devolver desde all/ #
    def _prepared_owner(self, path) -> Optional[str]:
        """Objeto preparado para apilar (tomas en ``all/``) al que pertenece ``path``; ``None`` si no lo hay."""
        if path is None:
            return None
        path = Path(path)
        return next((key for key, obj in self._objects().items()
                     if obj.prepared and (Path(key) == path or Path(key) in path.parents)), None)

    def _blocked_by_all(self, paths: list) -> bool:
        """Avisa y devuelve ``True`` si algo de ``paths`` es de un objeto en ``all/`` (atajos de teclado y demás)."""
        owner = next((o for o in map(self._prepared_owner, paths) if o is not None), None)
        if owner is None:
            return False
        QMessageBox.information(self, M.APP_NAME, tr(
            "{n} está en all/ (preparado para apilar). Usa «Restaurar desde ALL» antes de cambiar nada.",
            "{n} is in all/ (prepared for stacking). Use “Restore from ALL” before changing anything.",
            n=self._objects()[owner].name))
        return True

    def _add_restore_action(self, menu: QMenu, owner: str) -> None:
        act = menu.addAction(tr("Restaurar desde ALL", "Restore from ALL") + "…")
        act.setToolTip(tr("Devuelve las tomas de all/ a light/<FILTRO>/", "Moves the frames in all/ back to light/<FILTER>/"))
        act.setEnabled(not self._busy())
        act.triggered.connect(lambda _=False, p=owner: self.restore_from_all(p))

    def restore_from_all(self, owner: str) -> None:
        if self._busy() or owner not in self._objects() or not self._confirm_restore(self._objects()[owner]):
            return
        self._restore([owner])

    def _confirm_restore(self, obj) -> bool:
        box = QMessageBox(QMessageBox.Question, tr("Restaurar desde ALL", "Restore from ALL"),
                          tr("¿Devolver de all/ las tomas de {n}?", "Move the frames of {n} back from all/?", n=obj.name),
                          parent=self)
        box.setInformativeText(tr("Vuelven a light/<FILTRO>/. No se sobrescribe nada: si ya hay un archivo con el mismo "
                                  "nombre, se le añade un número.\n\n{p}",
                                  "They go back to light/<FILTER>/. Nothing is overwritten: if a file with the same name "
                                  "exists, a number is added.\n\n{p}", p=str(obj.path)))
        yes = box.addButton(tr("Restaurar", "Restore"), QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() is yes

    # ------------------------------------ marcas y copiar (como en el Analizador) #
    def _selected_frames(self) -> list:
        """``[(objeto, ruta, marca manual)]`` de las tomas seleccionadas en el listado."""
        out = []
        for item in self.files.selectedItems():
            obj, state, manual = item.data(FILE_NAME, ROW_ROLE) or (None, "", False)
            if obj and state in (lib.ACCEPTED, lib.REJECTED, lib.UNANALYZED):
                out.append((obj, item.data(FILE_NAME, PATH_ROLE), manual))
        return out

    def _add_file_actions(self, menu: QMenu) -> None:
        """Las del menú del Analizador; «Mostrar en el Explorador» ya es «Abrir ubicación»."""
        frames = self._selected_frames()
        menu.addSeparator()
        for text, useful in ((f"{M.MANUAL_ICON} " + tr("Aceptar manualmente", "Accept manually"), True),
                             (f"{M.MANUAL_ICON} " + tr("Rechazar manualmente", "Reject manually"), False),
                             (M.clear_manual_text(), None)):
            act = menu.addAction(text)
            act.setEnabled(not self._busy() and bool(frames)
                           and (useful is not None or any(m for _o, _p, m in frames)))
            act.triggered.connect(lambda _=False, u=useful: self.mark_selected(u))
        menu.addSeparator()
        items = self.files.selectedItems()
        names = "\n".join(i.text(FILE_NAME) for i in items)
        paths = "\n".join(fo.full_path_text(i.data(FILE_NAME, PATH_ROLE)) for i in items)
        for text, value, what in ((tr("Copiar nombre", "Copy name"), names, tr("Nombre copiado", "Name copied")),
                                  (tr("Copiar ruta completa", "Copy full path"), paths,
                                   tr("Ruta copiada", "Path copied"))):
            act = menu.addAction(text)
            act.triggered.connect(lambda _=False, v=value, w=what: self._copy_text(v, w))
        menu.addSeparator()

    def _copy_text(self, text: str, what: str) -> None:
        QApplication.clipboard().setText(text)
        self.statusBar().showMessage(f"{what}: {text}", 5000)

    def mark_selected(self, useful: Optional[bool]) -> None:
        """Marca manual (o quitarla) en las tomas seleccionadas y las coloca al momento (``ops.mark_frames``)."""
        if self._busy():
            return
        by_obj: dict = {}
        for obj, path, _manual in self._selected_frames():
            by_obj.setdefault(obj, []).append(path)
        if not by_obj or self._blocked_by_all(list(by_obj)):
            return
        legacy = M.load_settings().get(M.LEGACY_SESSION)

        def work(progress=None, cancelled=lambda: False) -> "ops.RunReport":
            total = ops.RunReport()
            for obj, paths in by_obj.items():
                if cancelled():
                    break
                rep = ops.mark_frames(Path(obj), paths, useful, legacy, progress or ops._noop, cancelled)
                total.marked += rep.marked
                total.moved += rep.moved
                total.errors += rep.errors
            return total

        def done(rep: "ops.RunReport", _cancelled: bool) -> None:
            what = tr("sin marca manual", "without manual mark") if useful is None else \
                tr("aceptadas manualmente", "manually accepted") if useful else \
                tr("rechazadas manualmente", "manually rejected")
            self.statusBar().showMessage(f"{M.MANUAL_ICON} {rep.marked} " + tr("tomas", "frames") + f" {what} · "
                                         + tr("{n} movidas", "{n} moved", n=rep.moved))
            if rep.errors:
                QMessageBox.warning(self, M.APP_NAME, "\n".join(rep.errors[:30]))
            self.refresh_objects(list(by_obj))

        self._run_task(TaskWorker(work, parent=self), tr("Marcando y moviendo…", "Marking and moving…"),
                       tr("Moviendo", "Moving"), done)

    # -------------------------------------------------------- alias de objeto #
    def rename_object(self, path) -> None:
        """Pone un alias al objeto: renombra su carpeta en todas las sesiones, con confirmación (``aliases.py``)."""
        if self._busy() or self.base is None or path is None or Path(path) == self.base \
                or self._blocked_by_all([path]):
            return
        folder = Path(path)
        title = tr("Cambiar nombre (alias)", "Rename (alias)")
        ident = al.load(self.base).id_of(folder)
        name = self._ask_alias(title, ident, folder.name)
        if name is None or name.strip() == folder.name:
            return
        plan = al.plan_rename(self.base, folder, name)
        if not plan.ok:
            QMessageBox.warning(self, title, "\n".join(plan.errors))
            return
        if not plan.renames or not self._confirm_rename(title, plan):
            return
        self._stop_live()                           # nada abierto dentro de las carpetas que se renombran
        self._release_files()
        errors = al.apply_rename(plan)
        if errors:
            QMessageBox.warning(self, title, "\n".join(errors))
            self._fill_files()
            return
        self.statusBar().showMessage(tr("{i} ahora se llama «{n}»", "{i} is now called “{n}”",
                                        i=plan.object_id, n=plan.name))
        self._backup_pending = True
        self._show_renamed(plan.renames)

    def _maybe_offer_names(self) -> None:
        """Tras Actualizar / Verificar: ofrece poner el nombre de catálogo a las carpetas de objeto (una vez)."""
        if self._offer_names:
            self._offer_names = False
            QTimer.singleShot(0, self.offer_catalog_names)

    def offer_catalog_names(self) -> None:
        """``M33`` → ``M33 [Galaxia del Triángulo]`` con la lista delante y confirmación (``aliases.plan_catalog_names``)."""
        if self.base is None or self._busy() or QApplication.activeModalWidget() is not None:
            return
        plans, _skipped = al.plan_catalog_names(self.base)
        plans = [p for p in plans if not any(self._prepared_owner(old) is not None for old, _new in p.renames)]
        if not plans:
            return
        title = tr("Nombres de los objetos", "Object names")
        renames = [r for plan in plans for r in plan.renames]
        box = QMessageBox(QMessageBox.Question, title,
                          plural(len(plans), "¿Poner el nombre a {n} objeto?", "¿Poner el nombre a {n} objetos?",
                                 "Add the name to {n} object?", "Add the name to {n} objects?"), parent=self)
        lines = [f"· {old.relative_to(self.base).as_posix()} → {new.name}" for old, new in renames]
        box.setDetailedText("\n".join(lines))
        shown = [f"· {p.object_id} → {p.name}" for p in plans[:SUMMARY_MAX_OBJECTS]]
        if len(plans) > SUMMARY_MAX_OBJECTS:
            shown.append(tr("… y {n} más", "… and {n} more", n=len(plans) - SUMMARY_MAX_OBJECTS))
        shown.append("")
        shown.append(plural(len(renames), "Se renombra {n} carpeta.", "Se renombran {n} carpetas.",
                            "{n} folder will be renamed.", "{n} folders will be renamed."))
        shown.append(tr("Se desactiva en Configuración → Librería.", "Turn it off in Settings → Library."))
        box.setInformativeText("\n".join(shown))
        ok = box.addButton(tr("Renombrar", "Rename"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Ahora no", "Not now"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        self._stop_live()
        self._release_files()
        done: list = []
        errors: list = []
        for plan in plans:
            failed = al.apply_rename(plan)
            if failed:
                errors += failed
            else:
                done += plan.renames
        if errors:
            QMessageBox.warning(self, title, "\n".join(errors[:8]))
        if done:
            self._backup_pending = True
            self._show_renamed(done)
        else:
            self._fill_files()

    def _show_renamed(self, renames: list) -> None:
        """Tras renombrar objetos: rutas nuevas en ajustes, árbol y listado, sin volver a leer la librería."""
        self._after_session_rename(renames)
        if self.scan is None or self.scan.base != self.base:
            self.rescan()
            return
        self._columns = lib.renamed_columns(self._columns, renames)
        self.scan = lib.rename_scan(self.scan, renames)
        self._fill(self.scan)
        self._after_scan()

    def _ask_alias(self, title: str, ident: str, current: str) -> Optional[str]:
        label = tr("Nombre de la carpeta del objeto {i} (escribe {i} para volver al original):",
                   "Folder name for object {i} (type {i} to go back to the original):", i=ident)
        text, ok = QInputDialog.getText(self, title, label, QLineEdit.Normal, current)
        return text if ok else None

    def _confirm_rename(self, title: str, plan: "al.RenamePlan") -> bool:
        box = QMessageBox(QMessageBox.Question, title,
                          plural(len(plan.renames), "¿Renombrar {n} carpeta?", "¿Renombrar {n} carpetas?",
                                 "Rename {n} folder?", "Rename {n} folders?"), parent=self)
        lines = [f"· {old.relative_to(plan.base).as_posix()} → {new.name}" for old, new in plan.renames]
        if len(lines) > SUMMARY_MAX_OBJECTS:
            box.setDetailedText("\n".join(lines))
            lines = lines[:SUMMARY_MAX_OBJECTS] + [tr("… y {n} más", "… and {n} more",
                                                      n=len(lines) - SUMMARY_MAX_OBJECTS)]
        lines.append("")
        lines.append(tr("El alias se recuerda: las próximas tomas de {i} irán a «{n}».",
                        "The alias is remembered: new frames of {i} will go to “{n}”.",
                        i=plan.object_id, n=plan.name))
        box.setInformativeText("\n".join(lines))
        ok = box.addButton(tr("Renombrar", "Rename"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def open_location(self, path) -> None:
        """Explorador / Finder con el archivo o carpeta seleccionado (Linux: abre la carpeta)."""
        error = fo.reveal_in_file_manager(path)
        if error:
            QMessageBox.warning(self, M.APP_NAME, error)

    def delete_selected(self, view: QTreeWidget) -> None:
        """Envía a la Papelera lo seleccionado en ``view``, siempre con confirmación."""
        if self._busy() or self.base is None:
            return
        chosen = [item.data(0, PATH_ROLE) for item in view.selectedItems()]
        if not chosen or self._blocked_by_all(chosen):
            return
        title = tr("Enviar a la Papelera", "Move to Trash")
        plan = ld.plan_delete(chosen, self.base)
        if not plan.targets:
            QMessageBox.information(self, title, tr("La carpeta de la librería no se puede borrar desde la app.",
                                                    "The library folder cannot be deleted from the app."))
            return
        if self._confirm_delete(title, plan):
            verb = tr("Borrando", "Deleting")
            self._run_task(TaskWorker(ld.delete, plan, parent=self), f"{verb}…", verb, self._on_deleted)

    def delete_text(self, plan: "ld.DeletePlan") -> str:
        names = [p.name + ("/" if p.is_dir() else "") for p in plan.targets]
        if len(names) > SUMMARY_MAX_OBJECTS:
            names = names[:SUMMARY_MAX_OBJECTS] + [tr("… y {n} más", "… and {n} more",
                                                      n=len(names) - SUMMARY_MAX_OBJECTS)]
        info = ["\n".join(f"· {n}" for n in names),
                plural(plan.files, "{n} archivo", "{n} archivos", "{n} file", "{n} files")
                + " · " + human_size(plan.bytes)]
        if plan.objects:
            info.append("⚠ " + tr("Incluye objetos con su análisis y sus marcas: {o}",
                                   "Includes objects with their analysis and marks: {o}",
                                   o=", ".join(plan.objects[:8])))
        if plan.calibration:
            info.append("⚠ " + tr("Incluye calibración (flats, darks o bias).",
                                   "Includes calibration (flats, darks or bias)."))
        info.append(tr("Va a la Papelera del sistema y se puede recuperar desde allí. Si la unidad no tiene Papelera, "
                       "no se borra nada.", "It goes to the system Trash and can be recovered from there. If the drive "
                       "has no Trash, nothing is deleted."))
        return "\n\n".join(info)

    def _confirm_delete(self, title: str, plan: "ld.DeletePlan") -> bool:
        box = QMessageBox(QMessageBox.Warning, title, tr("¿Enviar a la Papelera?", "Move to Trash?"), parent=self)
        box.setInformativeText(self.delete_text(plan))
        ok = box.addButton(title, QMessageBox.DestructiveRole)
        cancel = box.addButton(tr("Cancelar", "Cancel"), QMessageBox.RejectRole)
        # Enter confirma solo para archivos sueltos (como en el Analizador); con carpetas hay que elegirlo
        enter = M.load_settings().get("delete_enter_confirms", True)
        box.setDefaultButton(cancel if not enter or any(p.is_dir() for p in plan.targets) else ok)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def _on_deleted(self, rep: "ld.DeleteReport", cancelled: bool) -> None:
        msg = tr("{n} elementos enviados a la Papelera", "{n} items moved to Trash", n=len(rep.deleted))
        if cancelled:
            msg += " · " + tr("cancelado", "cancelled")
        self.statusBar().showMessage(msg)
        if rep.errors:
            QMessageBox.warning(self, M.APP_NAME, tr("Algunos archivos no se pudieron procesar:",
                                                     "Some files could not be processed:")
                                + "\n\n" + "\n".join(rep.errors[:30]))
        self._backup_pending = True
        self._show_deleted(rep)
        if rep.reanalyze:
            QTimer.singleShot(0, lambda: self._ask_after_delete(dict(rep.reanalyze)))

    def _ask_after_delete(self, marked: dict, tries: int = 0) -> None:
        """Aviso tras borrar rechazadas desde la Biblioteca. «Analizar de nuevo» abre el Analizador del objeto."""
        if self._busy():
            if tries < 600:
                QTimer.singleShot(100, lambda: self._ask_after_delete(marked, tries + 1))
            return
        if M.ask_reanalyze(self, sum(n for n, _record in marked.values())):
            root = next(iter(marked))                     # con varios objetos, los demás quedan marcados
            self.open_review(Path(root))
            if self.review is not None:
                self.review.analyze_after_load = True

    def _show_deleted(self, rep: "ld.DeleteReport") -> None:
        """Quita lo borrado del árbol y del listado sin volver a leer la librería. Solo se relee un objeto si se
        borró su JSON de sesión o falló a medias el borrado de una de sus carpetas."""
        if self.scan is None or self.scan.base != self.base:
            self.rescan()
            return
        self.scan = lib.delete_from_scan(self.scan, rep.deleted)
        records = {os.path.normcase(str(root)): record for root, (_n, record) in rep.reanalyze.items()}
        for obj in self.scan.objects:
            obj.reanalysis = records.get(os.path.normcase(os.path.abspath(obj.path)), obj.reanalysis)
        unsure = [p for p in rep.deleted if p.name in (ac.SESSION_FILENAME, ac.LEGACY_FILENAME)]
        unsure += [p for p in rep.failed if p.is_dir()]
        reread = [str(o.path) for o in self.scan.objects
                  if any(p.is_relative_to(o.path) or o.path.is_relative_to(p) for p in unsure)]
        self._fill(self.scan)
        self._after_scan()
        if reread:
            self.refresh_objects(reread)

    # ------------------------------------------------------ configuración #
    def open_settings(self, section: int = 0) -> None:
        if self._busy():
            return
        dlg = self._settings_dialog(section)
        dlg.exec()
        if dlg.language:                          # se reconstruye la ventana y se vuelve a Apariencia
            new = switch_language(self, dlg.language)
            QTimer.singleShot(0, lambda: new.open_settings(dlg.pages.currentIndex()))

    def _settings_dialog(self, section: int = 0) -> "SettingsDialog":
        from .settings_dialog import SettingsDialog         # aquí: settings_dialog importa este módulo
        dlg = SettingsDialog(self)
        dlg.sections.setCurrentRow(section)
        return dlg

    def organize_selected(self) -> None:
        """ORGANIZE FILES sobre lo seleccionado en el árbol (con resumen y confirmación)."""
        self.start_action(ORGANIZE)

    def apply_colors(self) -> None:
        """Vuelve a pintar con el tema elegido, sin leer nada del disco."""
        colors = themes.colors(M.load_settings())
        M.apply_theme(QApplication.instance(), colors)
        set_colors(colors)
        if self.scan is not None:
            self._fill(self.scan)

    # ------------------------------------------------------------ idioma #
    # ------------------------------------------------------------- cierre #
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._task is not None:                       # moviendo archivos: no cerrar a medias
            event.ignore()
            return
        if self._worker is not None:
            self._worker.cancel()
            self._finish_scan()
        self._stop_live()
        self._stop_summary()
        self._backup_catalog()
        self._layout_timer.stop()
        self._save_layout()
        super().closeEvent(event)


_WINDOWS: list = []     # ventana principal viva (se sustituye al cambiar de idioma)


def watch_drives() -> DriveWatcher:
    """Al conectar una memoria USB con tomas, abre Importar en la ventana principal (``drive_watch``)."""
    app = QApplication.instance()
    watcher = DriveWatcher(lambda: _WINDOWS[0] if _WINDOWS else None, parent=app)
    app.aboutToQuit.connect(watcher.stop)
    watcher.start()
    return watcher


def switch_language(old: LibraryWindow, code: str) -> LibraryWindow:
    """Pone el idioma ``code`` y sustituye ``old`` por una ventana nueva con la misma carpeta base."""
    base = str(old.base) if old.base else ""
    old._save_layout()                                   # la ventana nueva se abre igual que esta
    i18n.set_language(code)
    new = LibraryWindow(base, remembered=old._tree_state())      # el árbol sigue como estaba
    new.offer_restore = old.offer_restore
    ws.show(new, new._layout)
    _WINDOWS[:] = [new]
    old.close()
    old.deleteLater()
    return new


def show_library(root_arg: Optional[Path] = None, splash: Optional["Splash"] = None) -> LibraryWindow:
    """Abre la pantalla principal. Con ``root_arg`` (carpeta en la línea de órdenes) abre además su revisión.
    Con ``splash``, la ventana no se muestra hasta tener la librería leída; mientras, el avance va en el splash."""
    if splash is None:
        win = LibraryWindow()
        _WINDOWS[:] = [win]
        _open_window(win, root_arg)
        return win

    app = QApplication.instance()
    app.setQuitOnLastWindowClosed(False)          # un aviso cerrado antes de mostrar la ventana no cierra la app
    made: list = []
    if not splash.run("window", lambda: made.append(LibraryWindow())):
        splash.finish()
        app.setQuitOnLastWindowClosed(True)
        raise RuntimeError(splash.detail.text())
    win = made[0]
    _WINDOWS[:] = [win]

    def reveal() -> None:
        win.scan_done.disconnect(reveal)
        splash.skip.clicked.disconnect(reveal)
        splash.done("scan", win.scan is not None or win.base is None)
        _open_window(win, root_arg)
        splash.finish()
        app.setQuitOnLastWindowClosed(True)

    win.scan_done.connect(reveal)
    splash.skip.clicked.connect(reveal)           # abrir ya; la lectura sigue en la pantalla principal
    splash.begin("scan")
    if win._worker is None or win.scan is not None:   # nada que leer, o ya hay lo último leído: abrir ya
        reveal()
    else:
        win._worker.progress.connect(splash.progress)
        splash.offer_skip()
    return win


def _open_window(win: LibraryWindow, root_arg: Optional[Path]) -> None:
    ws.show(win, win._layout)
    if root_arg is not None:
        def review() -> None:
            current = _WINDOWS[0]
            if current._worker is not None:              # primero termina el escaneo inicial
                QTimer.singleShot(100, review)
                return
            current.open_review(root_arg)

        QTimer.singleShot(0, review)
