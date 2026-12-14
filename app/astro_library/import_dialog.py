"""
import_dialog.py
================

Diálogo «Importar»: trae las tomas nuevas (USB del ASIAIR / Stellavita o cualquier carpeta) a la librería.

Pasos: 1) elegir origen (modo Automático = unidades detectadas, modo Manual = arrastrar o elegir carpeta) y qué
importar y copiar / mover → 2) último paso obligatorio: por cada cámara, **una sesión existente** de ese año o
**crear una nueva** (ahí se elige el telescopio / lente y el nombre), bajo un resumen de una línea →
3) progreso (hilo aparte, cancelable) → 4) informe. No analiza nada: eso se hace en la Biblioteca, un objeto cada vez.
El trabajo lo hace ``importer.py`` (sin Qt).
"""

from __future__ import annotations

import dataclasses
import html
import threading
import time
import traceback
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QScrollArea, QStackedWidget, QTextBrowser,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import error_log
from . import importer as im
from . import sessions as ss
from .catalog import Catalog, find_sessions, read_session
from .equipment import telescope_catalog
from .i18n import plural, tr
from .structure import folder_dialog_start

PAGE_SELECT, PAGE_SUMMARY, PAGE_PROGRESS, PAGE_REPORT = range(4)
KEY_ROLE = Qt.UserRole
NOOBJ_KEY = (im.KIND_LIGHT, None)       # grupo de lights sin objeto deducible: el usuario escribe el nombre
_NEEDS_OBJECT = (im.KIND_LIGHT, *im.RESULT_KINDS)
_SESSION_KINDS = (im.KIND_LIGHT, im.KIND_FLAT, im.KIND_DARKFLAT)    # los que deciden las sesiones (una por cámara)
_MIXED_COLOR = "#e8a33d"


def _camera_text(group: im.Group) -> str:
    """``ASI2600MM``; con varias, todas con su nº de archivos. ``—``: apilados y procesadas."""
    cameras = sorted(group.cameras.items())
    if not cameras:
        return "—"
    return cameras[0][0] if len(cameras) == 1 else ", ".join(f"{c} ×{n}" for c, n in cameras)


def _camera_tip(group: im.Group) -> str:
    """De dónde sale cada cámara: INSTRUME y BAYERPAT del encabezado."""
    none = tr("(no viene)", "(missing)")
    return "\n".join(f"{camera}:  INSTRUME = {instrume or none},  BAYERPAT = {bayer or none}  ×{n}"
                     for (camera, instrume, bayer), n in sorted(group.headers.items()))


def _kind_text(kind: str) -> str:
    return {im.KIND_STACKED: tr("Apilado", "Stack"), im.KIND_PROCESSED: tr("Procesada", "Processed")}.get(kind, kind)


class _Stopped(Exception):
    """El usuario canceló el análisis de los archivos."""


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
        # colores del tema (paleta de la app)
        self.setStyleSheet("#dropZone { border: 2px dashed palette(highlight); border-radius: 10px; "
                           "background: palette(base); }"
                           "#dropZone[hover=true] { background: palette(button); }"
                           "#dropZone:disabled { border-color: palette(button); }")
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
        self.set_texts(tr("Arrastra aquí las carpetas, los FITS o las imágenes", "Drop folders, FITS files or images here"),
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


class EquipmentDialog(QDialog):
    """Nuevo telescopio / lente (del catálogo «Marca – Modelo» o escrito a mano, con su focal) o nuevo reductor
    (nombre y factor, solo desde Configuración). ``value``: la focal que traen las tomas (FOCALLEN) o el factor que se deduce de ella."""

    def __init__(self, parent, reducer: bool, value: float = 0.0):
        super().__init__(parent)
        self.setWindowTitle(tr("Nuevo reductor / corrector", "New reducer / flattener") if reducer
                            else tr("Nuevo telescopio / lente", "New telescope / lens"))
        lay = QFormLayout(self)
        self._detected = 0.0 if reducer else float(value or 0)
        self.catalog = None
        self.value = QDoubleSpinBox()
        self._picked = False                       # la focal puesta viene del catálogo
        if reducer:
            self.name = QLineEdit()
            self.name.setPlaceholderText("0.8x")
            self.value.setRange(0.2, 5.0)
            self.value.setDecimals(3)
            self.value.setSingleStep(0.01)
            self.value.setValue(value or 0.8)
        else:
            # 0 = vacío: sin FOCALLEN ni dato del catálogo, la focal la escribe el usuario
            self.value.setRange(0, 20000)
            self.value.setSpecialValueText(tr("(escríbela)", "(type it)"))
            self.value.setDecimals(0)
            self.value.setSuffix(" mm")
            self.value.setValue(self._detected)
            self.catalog = QComboBox()
            self.catalog.setEditable(True)
            self.catalog.setInsertPolicy(QComboBox.NoInsert)
            self.catalog.addItem("", None)
            for label, focal in telescope_catalog():
                self.catalog.addItem(label, focal)
            self.catalog.setMinimumWidth(320)
            completer = self.catalog.completer()
            completer.setCompletionMode(QCompleter.PopupCompletion)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            self.name = self.catalog.lineEdit()      # se busca y se escribe en el mismo control
            self.name.setPlaceholderText(tr("Busca por marca o modelo, o escríbelo",
                                            "Search by brand or model, or type it"))
            self.name.textChanged.connect(self._from_catalog)
            lay.addRow(tr("Telescopio / Lente", "Telescope / Lens"), self.catalog)
        if reducer:
            lay.addRow(tr("Nombre", "Name"), self.name)
        lay.addRow(tr("Factor", "Factor") if reducer else tr("Focal nativa", "Native focal length"), self.value)
        if self._detected:
            hint = QLabel(tr("Las tomas indican {f:g} mm (FOCALLEN). Confirma la focal nativa del telescopio / lente.",
                             "The frames say {f:g} mm (FOCALLEN). Confirm the native focal length of the telescope / lens.",
                             f=self._detected))
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            lay.addRow(hint)
        buttons = QDialogButtonBox()
        self.btn_ok = buttons.addButton(tr("Guardar", "Save"), QDialogButtonBox.AcceptRole)
        buttons.addButton(tr("Cancelar", "Cancel"), QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(self._update_ok)
        self.value.valueChanged.connect(self._update_ok)
        self._update_ok()
        lay.addRow(buttons)

    def _from_catalog(self, text: str) -> None:
        """Al coincidir con un modelo del catálogo (elegido o escrito) se precarga su focal."""
        index = self.catalog.findText(text.strip(), Qt.MatchFixedString)
        if index > 0:
            self.value.setValue(self.catalog.itemData(index) or self._detected)
        elif self._picked:                         # ya no es ese modelo: su focal no vale
            self.value.setValue(self._detected)
        self._picked = index > 0

    def _update_ok(self, *_args) -> None:
        self.btn_ok.setEnabled(bool(self.name.text().strip()) and self.value.value() > 0)


class ImportDialog(QDialog):
    def __init__(self, parent, settings: dict, save_settings: Callable, start_dir: str = "",
                 drives_provider: Optional[Callable] = None, session: Optional[Path] = None,
                 drive: Optional[Path] = None):
        super().__init__(parent)
        self._preselect = Path(drive) if drive else None      # la unidad recién conectada
        self.session = Path(session) if session else None      # «Importar a esta sesión»
        self._target = None                                    # catalog.Session leída del disco
        self.setWindowTitle(tr("Importar tomas", "Import frames") if self.session is None else
                            tr("Importar a la sesión {s}", "Import into session {s}",
                               s=im.st.session_title(self.session)))
        self.resize(1020, 760)
        self.setSizeGripEnabled(True)
        self._save = save_settings
        # el selector de origen abre en la última carpeta elegida como origen; sin ella, en la librería
        self._start_dir = settings.get("import_source") or start_dir
        self._drives = drives_provider or im.detect_drives
        self._worker: Optional[_Worker] = None
        self._scan: Optional[im.ScanResult] = None
        self._source: Optional[im.SourceInfo] = None
        self._plan: Optional[im.ImportPlan] = None
        self._report: Optional[im.ImportReport] = None
        self._items: list = []                      # tomas elegidas (para rehacer el plan al confirmar equipo/sesión)
        self._trains: dict = {}                     # TrainGroup.key → (tubo, reductor)
        self._choices: dict = {}                    # sid de sesión → ruta o NEW
        self._sessions: Optional[list] = None       # sesiones que ya hay en la librería (se leen una vez)
        self._ran = False                           # se llegó a ejecutar
        self._noobj: dict = {}                      # (tipo, None) → nombre escrito para los que no tienen objeto
        self._names: dict = {}                      # sid → nombre escrito para la sesión nueva
        self._rebuild = True                        # al replanificar, ¿rehacer los controles?
        self._expanded: set = set()                 # cámaras con «Ver todas» abierto
        self._typing = QTimer(self)                  # se replanifica al dejar de escribir
        self._typing.setSingleShot(True)
        self._typing.setInterval(400)
        self._typing.timeout.connect(lambda: self._replan(rebuild=False))
        self._preparing = False                     # soltado sobre una sesión: leyendo, antes de confirmar
        self._dropped = False
        self._stop = False                          # el usuario canceló mientras se preparaba
        self.base = Path(settings["library_base"]) if settings.get("library_base") else None
        self._remembered = settings.get("import_action") in (im.ACTION_COPY, im.ACTION_MOVE) \
            and bool(settings.get("import_remember"))
        self._action = settings.get("import_action") if self._remembered else im.ACTION_COPY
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

    def _session_text(self) -> str:
        """``Cámara / año / Session_…``"""
        return " / ".join(self.session.parts[-3:])

    # --------------------------------------------------------- sesiones #
    def _load_equipment(self) -> None:
        """Nombres y focales de los tubos y reductores del catálogo, para rotular las sesiones."""
        catalog = Catalog(self.base) if self.base is not None and self.base.is_dir() else None
        self._telescopes = {t.slug: t for t in catalog.telescopes()} if catalog else {}
        self._reducers = {r.slug: r for r in catalog.reducers()} if catalog else {}

    def _equipment_text(self, camera: str, telescope: str, reducer: Optional[str],
                        focal: Optional[float] = None) -> str:
        """``cámara · telescopio · reductor · focal``; lo que no esté en el catálogo, como en la carpeta."""
        tel, red = self._telescopes.get(telescope), self._reducers.get(reducer)
        if not focal and tel is not None and tel.focal_mm and (not reducer or red is not None):
            focal = tel.focal_mm * (red.factor if red else 1.0)
        parts = [camera, tel.name if tel else telescope, red.name if red else reducer,
                 f"{focal:.0f} mm" if focal else ""]
        return " · ".join(p for p in parts if p)

    def _session_label(self, s) -> str:
        """El nombre de la sesión (lo elige el usuario) y, para reconocerla, su telescopio, sus noches y objetos."""
        night = s.date if s.last_night in ("", s.date) else f"{s.date} … {s.last_night}"
        names = sorted(s.objects, key=str.lower)
        objects = ", ".join(names[:3]) + (f", +{len(names) - 3}" if len(names) > 3 else "")
        equipment = self._equipment_text("", s.telescope, s.reducer, s.focal)
        return im.st.with_year(s.name, s.year) + "  —  " + " · ".join(p for p in (equipment, night, objects) if p)

    @staticmethod
    def _widen_popup(combo: QComboBox) -> None:
        """La lista desplegada, tan ancha como su texto más largo: el equipo no se corta."""
        if combo.count():
            combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 30)

    def _set_title(self) -> None:
        self.setWindowTitle(tr("Importar tomas", "Import frames") if self.session is None else
                            tr("Importar a la sesión {s}", "Import into session {s}",
                               s=im.st.session_title(self.session)))

    def _build_tips_box(self) -> QWidget:
        box = QFrame()
        box.setObjectName("panel")
        lay = QVBoxLayout(box)
        title = QLabel("💡 " + tr("Para una buena importación", "For a clean import"))
        title.setStyleSheet("font-weight: 600; background: transparent;")
        lay.addWidget(title)
        tips = (tr("Importa por tandas: una noche o una sesión cada vez, no todo tu archivo de golpe.",
                   "Import in batches: one night or one session at a time, not your whole archive at once."),
                tr("No mezcles tomas ni objetos de cámaras distintas en la misma importación.",
                   "Do not mix frames or objects from different cameras in the same import."),
                tr("Revisa el resumen antes de continuar: equipo, sesión y carpetas de destino.",
                   "Check the summary before going on: equipment, session and destination folders."),
                tr("La app intenta resolver los conflictos, pero tus datos son importantes: es mejor mantener "
                   "el orden desde la importación.",
                   "The app tries to solve conflicts, but your data matters: it is better to keep things tidy "
                   "from the import on."))
        text = QLabel("\n".join("•  " + t for t in tips))
        text.setObjectName("muted")
        text.setStyleSheet("background: transparent;")
        text.setWordWrap(True)
        lay.addWidget(text)
        lay.addStretch(1)
        self.tips_label = text
        return box

    def _selected_items(self) -> list:
        """Las tomas marcadas; las que no traían objeto, con el nombre escrito."""
        keys = self.selected_keys()
        items = []
        for i in (self._scan.items if self._scan else []):
            if i.kind in _NEEDS_OBJECT and i.obj is None and (i.kind, None) in keys:
                items.append(dataclasses.replace(i, obj=self._noobj[(i.kind, None)]))
            elif im.group_key(i) in keys:
                items.append(i)
        return items

    def _camera_conflict(self) -> str:
        """Error si lo marcado no puede ir a la sesión elegida (otra cámara), con la importación sugerida."""
        if self.session is None or self.base is None or self._scan is None:
            return ""
        camera = self.session.relative_to(self.base).parts[0]
        items = self._selected_items()
        other = im.foreign_cameras(items, camera)
        if not other:
            return ""
        tied = [i for i in items if i.kind in (im.KIND_LIGHT, im.KIND_FLAT, im.KIND_DARKFLAT)]
        cameras = Counter(i.camera if i.instrume else camera for i in tied)
        lines = ["⛔ " + tr("La sesión elegida es de la cámara {c} y hay archivos de otra cámara ({o}). Usa la "
                            "importación sugerida o desmárcalos.",
                            "The chosen session belongs to camera {c} and some files come from another camera ({o}). "
                            "Use the suggested import or uncheck them.", c=camera, o=", ".join(sorted(other)))]
        lines.append(tr("Importación sugerida (cada cámara a su sesión):", "Suggested import (each camera to its session):"))
        lines += [f"    {name} ({count})" for name, count in sorted(cameras.items())]
        return "\n".join(lines)

    def use_suggestion(self) -> None:
        self.session, self._target = None, None
        self._set_title()
        self._update_next()
        self.go_summary()

    def _build_select(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self._build_tips_box())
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
        self.tree.setHeaderLabels([tr("Qué importar", "What to import"), tr("Cámara", "Camera"), tr("Archivos", "Files"),
                                   tr("Tamaño", "Size"), tr("Noches", "Nights"), tr("Detalle", "Details")])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(True)
        for column, width in enumerate((210, 260, 65, 80, 170)):
            self.tree.setColumnWidth(column, width)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tree.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.tree, 1)

        self.camera_label = QLabel()                    # aviso discreto: más de una cámara en lo marcado
        self.camera_label.setWordWrap(True)
        self.camera_label.setStyleSheet(f"color: {_MIXED_COLOR};")
        self.camera_label.setVisible(False)
        lay.addWidget(self.camera_label)

        self.conflict_box = QFrame()
        self.conflict_box.setObjectName("panel")
        cl = QHBoxLayout(self.conflict_box)
        self.conflict_label = QLabel()
        self.conflict_label.setWordWrap(True)
        self.conflict_label.setStyleSheet("color: #ff6b6b; background: transparent;")
        self.btn_suggest = QPushButton(tr("Usar importación sugerida", "Use the suggested import"))
        self.btn_suggest.clicked.connect(self.use_suggestion)
        cl.addWidget(self.conflict_label, 1)
        cl.addWidget(self.btn_suggest, 0, Qt.AlignBottom)
        self.conflict_box.setVisible(False)
        lay.addWidget(self.conflict_box)

        # Zona inferior: qué hacer con los archivos (la librería ya está elegida)
        box = QFrame()
        box.setObjectName("panel")
        bl = QVBoxLayout(box)
        r2 = QHBoxLayout()
        self.rb_copy = QRadioButton(tr("COPIAR ARCHIVOS", "COPY FILES"))
        self.rb_move = QRadioButton(tr("MOVER ARCHIVOS", "MOVE FILES"))
        (self.rb_move if self._action == im.ACTION_MOVE else self.rb_copy).setChecked(True)
        self.chk_remember = QCheckBox(tr("Recordar mi elección", "Remember my choice"))
        self.chk_remember.setChecked(self._remembered)
        r2.addWidget(self.rb_copy)
        r2.addWidget(self.rb_move)
        r2.addStretch(1)
        r2.addWidget(self.chk_remember)
        bl.addLayout(r2)
        # se guarda al momento: aunque la importación se cancele, la próxima vez empieza igual
        self.rb_move.toggled.connect(self._remember_choice)
        self.chk_remember.toggled.connect(self._remember_choice)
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
        # todo se desplaza junto: con la ventana pequeña no se tapa nada
        self.summary_scroll = QScrollArea()
        self.summary_scroll.setWidgetResizable(True)
        self.summary_scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)
        head = QHBoxLayout()
        self.summary_label = self._rich_label()
        self.btn_detail = QPushButton()
        self.btn_detail.setCheckable(True)
        self.btn_detail.toggled.connect(self._show_detail)
        head.addWidget(self.summary_label, 1)
        head.addWidget(self.btn_detail, 0, Qt.AlignTop)
        body.addLayout(head)
        self.detail_label = self._rich_label()
        body.addWidget(self.detail_label)
        self.confirm_box = QWidget()
        self.confirm_lay = QVBoxLayout(self.confirm_box)
        self.confirm_lay.setContentsMargins(0, 0, 0, 0)
        self.train_combos: dict = {}                # cámara → combo de telescopio / lente de su sesión nueva
        self.session_boxes: dict = {}               # cámara → controles de su sesión
        body.addWidget(self.confirm_box)
        self.notes_label = self._rich_label()
        body.addWidget(self.notes_label)
        body.addStretch(1)
        self.summary_scroll.setWidget(content)
        lay.addWidget(self.summary_scroll, 1)
        self._show_detail(False)
        # soltado sobre una sesión: copiar o mover se elige aquí
        self.drop_action = QWidget()
        al = QHBoxLayout(self.drop_action)
        al.setContentsMargins(0, 0, 0, 0)
        al.addWidget(QLabel(tr("¿Qué hago con los archivos?", "What should I do with the files?")))
        self.rb_go_copy = QRadioButton(tr("COPIAR ARCHIVOS", "COPY FILES"))
        self.rb_go_move = QRadioButton(tr("MOVER ARCHIVOS", "MOVE FILES"))
        self.rb_go_move.toggled.connect(self._pick_drop_action)
        al.addWidget(self.rb_go_copy)
        al.addWidget(self.rb_go_move)
        al.addStretch(1)
        self.drop_action.setVisible(False)
        lay.addWidget(self.drop_action)
        row = QHBoxLayout()
        b_back = QPushButton(tr("← Volver", "← Back"))
        b_back.clicked.connect(self._back_to_select)
        self.btn_go = QPushButton()
        self.btn_go.setObjectName("primary")
        self.btn_go.clicked.connect(self.start_import)
        row.addWidget(b_back)
        row.addStretch(1)
        b_cancel = QPushButton(tr("Cancelar", "Cancel"))
        b_cancel.clicked.connect(self.reject)
        row.addWidget(b_cancel)
        row.addWidget(self.btn_go)
        lay.addLayout(row)
        return page

    @staticmethod
    def _rich_label() -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        return label

    def _show_detail(self, on: bool) -> None:
        self.detail_label.setVisible(on)
        self.btn_detail.setText(("▾ " if on else "▸ ") + tr("Ver detalle", "Show details"))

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
        self.prog_stats.setStyleSheet("font-weight: 700;")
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
        row = QHBoxLayout()
        self.btn_close = QPushButton(tr("Cerrar", "Close"))
        self.btn_close.setObjectName("primary")
        self.btn_close.clicked.connect(self.accept)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        return page

    # ------------------------------------------- soltado en el árbol #
    def import_dropped(self, paths: list) -> None:
        """Lo arrastrado sobre una sesión (``session``): se lee y se pasa a la pantalla de confirmación, donde se
        elige copiar o mover y se ven sesión, objetos, cámara, filtros y avisos. Nada se toca sin confirmar.
        Sin sesión (soltado fuera de ellas) es lo mismo que soltarlo en la zona del modo Manual."""
        if self.session is None:
            self.load_paths(paths)
            return
        self._preparing = self._dropped = True
        self.prog_title.setText(tr("Revisando lo que se importará a la sesión {s}…",
                                   "Checking what will be imported into session {s}…", s=im.st.session_title(self.session)))
        self.prog_file.setText("")
        self.prog_stats.setText("")
        self.prog_bar.setRange(0, 0)
        self.pages.setCurrentIndex(PAGE_PROGRESS)
        self.resize(620, 240)
        self.load_paths(paths)

    def _need_user(self, page: int) -> None:
        self._preparing = False
        self.prog_bar.setRange(0, 1000)
        self.resize(1020, 760)
        self.pages.setCurrentIndex(page)

    def _drop_after_scan(self) -> None:
        if self._stop:
            self.reject()
        elif not self._scan.items or not self.selected_keys():       # nada que confirmar: hay que mirar el origen
            self._need_user(PAGE_SELECT)
        else:
            self.go_summary()

    def _pick_drop_action(self, move: bool) -> None:
        (self.rb_move if move else self.rb_copy).setChecked(True)
        self._replan()

    def _unnamed(self) -> int:
        """Archivos sin objeto a los que no se les ha escrito uno: no se importarán."""
        return sum(1 for i in (self._scan.items if self._scan else [])
                   if i.kind in _NEEDS_OBJECT and i.obj is None and not self._noobj.get((i.kind, None)))

    # -------------------------------------------------------- origen #
    def _on_mode(self, idx: int) -> None:
        if idx == self.mode_stack.currentIndex():    # ya se está en ese modo: no se borra lo leído
            return
        self.mode_stack.setCurrentIndex(idx)
        self._clear_scan()
        if idx == 0:
            if not self.btn_refresh.isEnabled():     # leer lo soltado interrumpió la búsqueda de unidades
                self.btn_scan_cancel.setVisible(False)
                self.refresh_sources()
            self._on_source_picked(self.source_list.currentRow())

    def _set_reading(self, on: bool) -> None:
        """Mientras se leen archivos solo se puede cancelar: cambiar de modo o de origen a media lectura mezclaba
        los dos flujos o perdía lo leído."""
        tip = tr("Se están leyendo los archivos: espera o pulsa Cancelar.",
                 "The files are being read: wait or press Cancel.") if on else ""
        for button in (self.btn_auto, self.btn_manual):
            button.setEnabled(not on)
            button.setToolTip(tip)
        self.mode_stack.setEnabled(not on)
        # en negritas y con el color del texto normal, para que se note que está trabajando
        self.scan_label.setStyleSheet("font-weight: 700; color: palette(window-text);" if on else "")
        self.btn_scan_cancel.setEnabled(True)
        self.btn_scan_cancel.setVisible(on)

    def _back_to_select(self) -> None:
        """«← Volver»: si el resumen se estaba recalculando, ese plan ya no vale."""
        self._typing.stop()
        self._drop_worker()
        self.pages.setCurrentIndex(PAGE_SELECT)
        self._update_next()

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
        elif self.btn_auto.isChecked():
            new = next((i for i, (src, _l) in enumerate(found) if Path(src.drive) == self._preselect), None)
            if new is not None or len(found) == 1:
                self.source_list.setCurrentRow(new or 0)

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
                                                  folder_dialog_start(self._start_dir))
        if folder:
            self._start_dir = folder
            self._save(import_source=folder)
            self.load_paths([folder])

    def _start_scan(self, fn: Callable, src: Optional[im.SourceInfo]) -> None:
        self.tree.clear()
        self._scan = None
        self._source = src
        self._noobj = {}
        self._names, self._choices = {}, {}
        self._expanded = set()
        self.scan_label.setText(tr("Buscando archivos FITS…", "Looking for FITS files…"))
        self._set_reading(True)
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
        self._set_reading(False)
        self._scan = result
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = im.summarize(result.items)
        titles = {im.KIND_LIGHT: "Lights", im.KIND_DARK: "Darks", im.KIND_FLAT: "Flats",
                  im.KIND_DARKFLAT: "DarkFlats", im.KIND_BIAS: "Bias",
                  im.KIND_STACKED: tr("Apilados (a stacked/)", "Stacks (to stacked/)"),
                  im.KIND_PROCESSED: tr("Procesadas (a processed/)", "Processed (to processed/)")}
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
            nights = ", ".join(g.nights)
            if g.kind in im.RESULT_KINDS:          # no traen fecha de toma ni filtro fiables
                types = Counter(i.path.suffix[1:].upper() for i in result.items if im.group_key(i) == g.key)
                nights, detail = "—", ", ".join(f"{k} ×{v}" for k, v in sorted(types.items()))
            row = QTreeWidgetItem(parent, [title, _camera_text(g), str(g.files), im.human_size(g.bytes), nights, detail])
            row.setData(0, KEY_ROLE, g.key)
            row.setToolTip(1, _camera_tip(g))
            row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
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
        if self._preparing:
            self._drop_after_scan()

    @property
    def _noobj_name(self) -> Optional[str]:
        return self._noobj.get(NOOBJ_KEY)

    @staticmethod
    def _noobj_text() -> str:
        return tr("Sin objeto", "No object")

    def _on_item_changed(self, item: QTreeWidgetItem, col: int) -> None:
        """Sin objeto: normaliza el nombre escrito (``IC 342`` → ``IC342``); sin nombre válido no se importan."""
        key = item.data(0, KEY_ROLE)
        if col == 0 and key and key[1] is None and key[0] in _NEEDS_OBJECT:
            text = item.text(0).strip()
            name = None if text in ("", self._noobj_text()) else im.normalize_object(text)
            self.tree.blockSignals(True)
            self._noobj[key] = name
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
        parts = [plural(len(r.items), "{n} archivo reconocido", "{n} archivos reconocidos",
                        "{n} file recognized", "{n} files recognized")]
        if r.unreadable or r.unclassified or r.unsafe or r.xisf:
            parts.append(plural(len(r.unreadable) + len(r.unclassified) + len(r.unsafe) + len(r.xisf), "{n} omitido", "{n} omitidos",
                                "{n} skipped", "{n} skipped"))
        if r.previews:
            parts.append(plural(len(r.previews), "{n} vista previa (no se importa)", "{n} vistas previas (no se importan)",
                                "{n} preview (not imported)", "{n} previews (not imported)"))
        if self._source is not None:
            bad = im.creator_mismatch(self._source, r.creators)
            if bad:
                parts.append("⚠ " + tr("CREATOR = {c} no coincide con {s}", "CREATOR = {c} does not match {s}",
                                       c=bad, s=self._source.name))
        if not r.items:
            parts = [tr("No se encontraron archivos que importar en ese origen.", "No files to import were found there.")]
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
                        and (key[1] is not None or key[0] not in _NEEDS_OBJECT or self._noobj.get(key)):
                    keys.add(key)
        return keys

    def _show_cameras(self) -> None:
        """Avisa y resalta si lo marcado que va a una sesión (lights, flats, darkflats) es de varias cámaras: cada una
        lleva su sesión. Con una sesión ya elegida no hace falta: lo dice el aviso de otra cámara."""
        items = [i for i in self._selected_items() if i.kind in _SESSION_KINDS] if self.session is None else []
        cameras = Counter(i.camera for i in items)
        mixed = len(cameras) > 1
        text = ""
        if mixed:
            names = ", ".join(f"{c} ({n})" for c, n in sorted(cameras.items()))
            text = "⚠ " + tr("Hay {k} cámaras en lo marcado: {names}. Cada cámara va a su propia sesión.",
                             "The checked files come from {k} cameras: {names}. Each camera gets its own session.",
                             k=len(cameras), names=names)
            blank = sum(1 for i in items if not i.instrume)
            if blank:
                text += " " + plural(blank, "{n} archivo no trae INSTRUME en el encabezado.",
                                     "{n} archivos no traen INSTRUME en el encabezado.",
                                     "{n} file has no INSTRUME in its header.", "{n} files have no INSTRUME in their header.")
            text += " " + tr("Deja el cursor sobre la columna Cámara para ver el dato del encabezado.",
                             "Hover the Camera column to see the header value.")
        self.camera_label.setText(text)
        self.camera_label.setVisible(mixed)
        self.tree.blockSignals(True)                    # cambiar el color también emite itemChanged
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                row = parent.child(j)
                on = mixed and row.data(0, KEY_ROLE)[0] in _SESSION_KINDS
                row.setData(1, Qt.ForegroundRole, QBrush(QColor(_MIXED_COLOR)) if on else None)
        self.tree.blockSignals(False)

    def _update_next(self) -> None:
        self._show_cameras()
        ok = bool(self._scan and self._scan.items and self.selected_keys() and self.base and self._worker is None)
        conflict = self._camera_conflict()
        self.conflict_label.setText(conflict)
        self.conflict_box.setVisible(bool(conflict))
        self.btn_next.setEnabled(ok and not conflict)

    def set_base(self, path: Path) -> None:
        self.base = Path(path)
        self._save(library_base=str(self.base))
        self._update_next()

    def action(self) -> str:
        return im.ACTION_MOVE if self.rb_move.isChecked() else im.ACTION_COPY

    def _remember_choice(self, *_args) -> None:
        """Copiar / mover solo se recuerda si el usuario lo marca. Lo elegido al soltar sobre una sesión no cambia
        el valor por defecto."""
        if self._dropped:
            return
        remember = self.chk_remember.isChecked()
        self._save(import_remember=remember, import_action=(self.action() if remember else None))

    # ------------------------------------------------------- resumen #
    def go_summary(self) -> None:
        if not (self._scan and self.base):
            return
        if self._camera_conflict() and not self._dropped:    # al soltar, el bloqueo se ve en la confirmación
            return
        self._items = self._selected_items()
        self._sessions = None
        self.btn_next.setEnabled(False)
        self.scan_label.setText("")
        if not self._preparing:                  # al soltar ya se está en la pantalla de progreso
            self._stop = False
            self.prog_title.setText(tr("Analizando los archivos…", "Analyzing the files…"))
        self.prog_file.setText(tr("Revisando la librería. Con muchas tomas puede tardar.",
                                  "Checking the library. With many frames this can take a while."))
        self.prog_stats.setText("")
        self.prog_bar.setRange(0, 0)
        self.btn_cancel_run.setEnabled(True)
        self.pages.setCurrentIndex(PAGE_PROGRESS)
        self._replan()

    def _replan(self, rebuild: bool = True) -> None:
        """(Re)hace el plan con el equipo y las sesiones confirmados hasta ahora. ``rebuild``: rehacer los controles
        (al escribir un nombre no, para no quitar el cursor)."""
        self._typing.stop()
        self._rebuild = rebuild
        items, scan, src, base = self._items, self._scan, self._source, self.base
        move = self.action() == im.ACTION_MOVE
        trains, choices, known = dict(self._trains), dict(self._choices), self._sessions
        session, target = self.session, self._target
        names = dict(self._names)

        def work(progress, cancelled):
            last = [0.0, ""]
            read = [0]

            def step(phase: str, done: int, total: int) -> None:
                if cancelled():
                    raise _Stopped()
                now = time.monotonic()
                if phase != last[1] or done == total or now - last[0] >= 0.1:     # sin inundar de señales
                    last[0], last[1] = now, phase
                    progress((phase, done, total))

            def on_file() -> None:
                read[0] += 1
                step("library", read[0], 0)

            try:
                if session is not None:
                    return im.build_plan(items, base, move, scan=scan, source=src,
                                         target=target or read_session(session, on_file), progress=step)
                cameras = None if any(i.kind in im.RESULT_KINDS for i in items) else {i.camera for i in items}
                sessions = known if known is not None else find_sessions(base, cameras, on_file, **im.session_limits(items))
                return im.build_plan(items, base, move, scan=scan, source=src, trains=trains, choices=choices,
                                     sessions=sessions, names=names, progress=step)
            except _Stopped:
                return None

        self.btn_go.setEnabled(False)
        self._run(work, self._plan_ready, on_progress=self._on_plan_progress)

    def _on_plan_progress(self, p: tuple) -> None:
        """Avance del análisis (solo se ve en la pantalla de progreso; al replanificar desde el resumen no)."""
        if self.pages.currentIndex() != PAGE_PROGRESS or self._stop:
            return
        phase, done, total = p
        if phase == "library":
            self.prog_bar.setRange(0, 0)
            self.prog_file.setText(tr("Leyendo las sesiones de la librería…", "Reading the sessions in the library…"))
            self.prog_stats.setText(plural(done, "{n} toma leída", "{n} tomas leídas", "{n} frame read", "{n} frames read"))
            return
        self.prog_bar.setRange(0, total)
        self.prog_bar.setValue(done)
        self.prog_file.setText(tr("Comparando con la librería…", "Comparing with the library…") if phase == "compare"
                               else tr("Preparando las carpetas de destino…", "Preparing the destination folders…"))
        self.prog_stats.setText(tr("{d} de {t} archivos", "{d} of {t} files", d=done, t=total))

    def _plan_ready(self, plan: Optional[im.ImportPlan]) -> None:
        analyzing = self.pages.currentIndex() == PAGE_PROGRESS
        if plan is None or analyzing and self._stop:          # cancelado: se vuelve a la selección
            if self._preparing:
                self.reject()
                return
            self.prog_bar.setRange(0, 1000)
            self.pages.setCurrentIndex(PAGE_SELECT)
            self._describe_scan(self._scan)
            self._update_next()
            return
        self._plan = plan
        self._sessions = plan.sessions
        if self.session is not None and plan.sessions:
            self._target = plan.sessions[0]
        self._describe_scan(self._scan)
        self._update_next()
        if self._rebuild or set(self.session_boxes) != {s.sid for s in plan.segments}:
            scroll = self.summary_scroll.verticalScrollBar().value()
            self._fill_confirm(plan)
            QTimer.singleShot(0, lambda: self.summary_scroll.verticalScrollBar().setValue(scroll))
        else:
            for seg in plan.segments:
                self._show_name(self.session_boxes[seg.sid], seg)
        pending = self._pending(plan)
        self.summary_label.setText(self._summary_html(plan, pending))
        self.detail_label.setText(self._detail_html(plan, pending))
        self.notes_label.setText(self._notes_html(plan, pending))
        if plan.move:
            self.btn_go.setText(tr("Mover {n} archivos (borra del origen)", "Move {n} files (deletes from the source)",
                                   n=len(pending) + len(plan.skipped)))
        else:
            self.btn_go.setText(tr("Copiar {n} archivos", "Copy {n} files", n=len(pending)))
        self.btn_go.setEnabled(plan.ok and (bool(plan.to_write) or plan.move and bool(plan.skipped)))
        self.drop_action.setVisible(self._dropped)
        if self._dropped:
            for radio, on in ((self.rb_go_copy, not plan.move), (self.rb_go_move, plan.move)):
                radio.blockSignals(True)
                radio.setChecked(on)
                radio.blockSignals(False)
        if self._preparing:
            self._need_user(PAGE_SUMMARY)
        elif analyzing:
            self.prog_bar.setRange(0, 1000)
            self.pages.setCurrentIndex(PAGE_SUMMARY)

    # ------------------------------------- confirmar equipo y sesión #
    def _fill_confirm(self, plan: im.ImportPlan) -> None:
        while self.confirm_lay.count():
            w = self.confirm_lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self.train_combos, self.session_boxes = {}, {}
        self.confirm_box.setVisible(bool(plan.segments))
        if not plan.segments:
            return
        telescopes = Catalog(plan.base).telescopes()
        self._load_equipment()                       # puede haber tubos recién añadidos
        for seg in plan.segments:
            self.confirm_lay.addWidget(self._session_box(plan, seg, telescopes))

    def _session_box(self, plan: im.ImportPlan, seg, telescopes: list) -> QWidget:
        """Una cámara: las sesiones que ya tiene ese año (las 3 más recientes y «Ver todas») o crear una nueva, que es
        donde se eligen el telescopio / lente y el nombre."""
        box = QFrame()
        box.setObjectName("panel")
        box.setStyleSheet("QLabel, QRadioButton, QWidget#plain { background: transparent; } "
                          "QLineEdit { border: 1px solid palette(mid); border-radius: 4px; padding: 2px 6px; }")
        lay = QVBoxLayout(box)
        lay.setSpacing(5)
        title = QLabel(tr("Sesión de {c} · {y}", "{c} session · {y}", c=seg.camera, y=seg.year))
        title.setStyleSheet("font-weight: 600;")
        lay.addWidget(title)
        ui = SimpleNamespace(recent=[], others=[], btn_all=None, more=None)
        group = QButtonGroup(box)
        mine = im.sessions_for(plan, seg)

        def radio(s, layout) -> QRadioButton:
            button = QRadioButton(f"{s.camera} - {s.year} - {s.name}".replace("&", "&&"))
            button.setToolTip(self._session_label(s))
            group.addButton(button)
            layout.addWidget(button)
            return button

        if not mine:
            none = QLabel(tr("No hay sesiones de {c} en {y}: se creará una.",
                             "There are no {c} sessions in {y}: one will be created.", c=seg.camera, y=seg.year))
            none.setObjectName("muted")
            lay.addWidget(none)
        ui.recent = [(radio(s, lay), s.path) for s in mine[:3]]
        if len(mine) > 3:
            ui.more = QWidget()
            ui.more.setObjectName("plain")
            rest = QVBoxLayout(ui.more)
            rest.setContentsMargins(0, 0, 0, 0)
            rest.setSpacing(5)
            ui.others = [(radio(s, rest), s.path) for s in mine[3:]]
            ui.btn_all = QPushButton()
            ui.btn_all.setCheckable(True)
            ui.btn_all.toggled.connect(lambda on, c=seg.camera: self._show_all(c, on))
            lay.addWidget(ui.more)
            lay.addWidget(ui.btn_all, 0, Qt.AlignLeft)
        ui.rb_new = QRadioButton(tr("Crear nueva sesión", "Create a new session"))
        group.addButton(ui.rb_new)
        lay.addWidget(ui.rb_new)

        ui.new_panel = QWidget()
        ui.new_panel.setObjectName("plain")
        form = QFormLayout(ui.new_panel)
        form.setContentsMargins(24, 0, 0, 0)
        mine_trains = [g for g in plan.trains if g.camera == seg.camera]
        ui.tel = QComboBox()
        ui.tel.addItem(tr("Elige el telescopio / lente…", "Choose the telescope / lens…"), None)
        for t in telescopes:
            ui.tel.addItem(t.name, t.slug)           # sin su focal: la de la etiqueta es la de los archivos
        ui.tel.addItem(tr("Nuevo telescopio / lente…", "New telescope / lens…"), "+")
        if seg.telescope:
            ui.tel.setCurrentIndex(max(ui.tel.findData(seg.telescope), 0))
        ui.tel.activated.connect(lambda _i, c=seg.camera: self._on_equipment(c))
        focals = ", ".join(f"{g.focal} mm" for g in mine_trains if g.focal)
        form.addRow(tr("Telescopio / lente", "Telescope / lens") + (f" ({focals})" if focals else ""), ui.tel)
        row = QHBoxLayout()
        ui.prefix = QLabel()
        ui.name_edit = QLineEdit(seg.suffix)
        ui.name_edit.setPlaceholderText(tr("el nombre que quieras (por defecto, el telescopio abreviado)",
                                           "any name you like (the telescope, shortened, by default)"))
        row.addWidget(ui.prefix)
        row.addWidget(ui.name_edit, 1)
        form.addRow(tr("Nombre", "Name"), row)
        ui.result = QLabel()
        ui.result.setObjectName("muted")
        form.addRow("", ui.result)
        lay.addWidget(ui.new_panel)
        self._show_name(ui, seg)

        if seg.new:
            ui.rb_new.setChecked(True)
        elif seg.path is not None:
            for button, path in ui.recent + ui.others:
                if path == seg.path:
                    button.setChecked(True)
                    if (button, path) in ui.others:
                        self._expanded.add(seg.camera)
        ui.new_panel.setVisible(ui.rb_new.isChecked())
        group.buttonClicked.connect(lambda _b, sid=seg.sid: self._on_session(sid))
        ui.name_edit.textChanged.connect(lambda text, sid=seg.sid: self._on_name(sid, text))
        self.session_boxes[seg.sid] = ui
        self.train_combos[seg.camera] = ui.tel
        if ui.btn_all is not None:
            ui.btn_all.setChecked(seg.camera in self._expanded)
            self._show_all(seg.camera, ui.btn_all.isChecked())
        return box

    def _show_name(self, ui, seg) -> None:
        ui.prefix.setText(im.st.session_prefix(seg.first))
        name = im.st.session_name(seg.first, seg.suffix) if seg.suffix else "—"
        ui.result.setText(f"{seg.camera} - {seg.year} - {name}")

    def _show_all(self, camera: str, on: bool) -> None:
        ui = self.session_boxes[camera]
        (self._expanded.add if on else self._expanded.discard)(camera)
        ui.more.setVisible(on)
        n = len(ui.recent) + len(ui.others)
        ui.btn_all.setText(tr("▾ Ver solo las recientes", "▾ Show recent only") if on else
                           tr("▸ Ver todas ({n})", "▸ Show all ({n})", n=n))

    def _on_equipment(self, camera: str) -> None:
        tel = self.train_combos[camera]
        if tel.currentData() == "+":
            self._new_equipment(camera)
            return
        self._set_telescope(camera, tel.currentData())

    def _set_telescope(self, camera: str, slug: Optional[str]) -> None:
        for g in self._plan.trains:
            if g.camera == camera:
                if slug is None:
                    self._trains.pop(g.key, None)
                else:
                    self._trains[g.key] = (slug, None)
        self._choices[camera] = ss.NEW
        self._replan()

    def _new_equipment(self, camera: str) -> None:
        focal = next((g.focal for g in self._plan.trains if g.camera == camera and g.focal), 0)
        dlg = self.equipment_dialog(False, float(focal))
        if not dlg.exec():
            self._fill_confirm(self._plan)
            return
        try:
            new = Catalog(self.base).add_telescope(dlg.name.text(), dlg.value.value())
        except ValueError:
            QMessageBox.warning(self, tr("Importar", "Import"),
                                tr("Ese nombre no es válido.", "That name is not valid."))
            self._fill_confirm(self._plan)
            return
        self._set_telescope(camera, new)

    def equipment_dialog(self, reducer: bool, value: float) -> EquipmentDialog:
        return EquipmentDialog(self, reducer, value)

    def _on_session(self, sid: str) -> None:
        ui = self.session_boxes[sid]
        if ui.rb_new.isChecked():
            self._choices[sid] = ss.NEW
        else:
            self._choices[sid] = next((str(p) for r, p in ui.recent + ui.others if r.isChecked()), None)
        self._replan()

    def _on_name(self, sid: str, text: str) -> None:
        self._names[sid] = text
        self._choices[sid] = ss.NEW
        self.session_boxes[sid].rb_new.setChecked(True)
        self.btn_go.setEnabled(False)               # hasta comprobar el nombre
        self._typing.start()

    def _destinations(self, plan: im.ImportPlan) -> list:
        """[(carpeta relativa, tipo, archivos, bytes)] de lo que se importará."""
        rows: dict = {}
        for e in plan.entries:
            folder = e.dest.parent.relative_to(plan.base).as_posix() + "/"
            row = rows.setdefault(folder, [folder, e.item.kind, 0, 0])
            row[2] += 1
            row[3] += e.item.size
        return [rows[k] for k in sorted(rows)]

    def _pending(self, plan: im.ImportPlan) -> list:
        """Lo elegido que no está ya en la librería (se sepa o no todavía a qué sesión va)."""
        there = {id(entry.item) for entry in plan.skipped}
        return [i for i in self._items if id(i) not in there]

    def _summary_html(self, plan: im.ImportPlan, pending: list) -> str:
        """Una línea: qué entra."""
        e = html.escape
        lights = [i for i in pending if i.kind == im.KIND_LIGHT]
        results = sum(1 for i in pending if i.kind in im.RESULT_KINDS)
        calib = len(pending) - len(lights) - results
        parts = []
        if lights:
            parts.append(f"{len(lights)} lights")
        if calib:
            parts.append(tr("{n} de calibración", "{n} calibration", n=calib))
        if results:
            parts.append(tr("{n} apilados / procesadas", "{n} stacks / processed", n=results))
        names = sorted({i.obj for i in pending if i.obj and i.kind in (im.KIND_LIGHT, *im.RESULT_KINDS)}, key=str.lower)
        if names:
            shown = ", ".join(names[:6]) + (f", +{len(names) - 6}" if len(names) > 6 else "")
            parts.insert(0, shown)
        text = " · ".join(parts) + " — " + im.human_size(sum(i.size for i in pending)) if parts \
            else tr("nada nuevo", "nothing new")
        h = ["<b>" + e(tr("Lo que se va a importar:", "What will be imported:")) + "</b> " + e(text)]
        if plan.skipped:
            h.append(e(tr("Ya están en la librería y no se repiten: {n}.",
                          "Already in the library, not repeated: {n}.", n=len(plan.skipped))))
        if self.session is not None:
            h.append("<b>" + e(tr("Sesión de destino:", "Destination session:")) + "</b> " + e(self._session_text()))
        return "<br>".join(h)

    def _table(self, headers: list, rows: list, right: int) -> str:
        """``right``: a partir de qué columna se alinea a la derecha."""
        e = html.escape
        color = self.palette().color(QPalette.Button).name()           # del tema elegido
        h = [f"<table cellpadding='4' cellspacing='0' width='100%'><tr style='background:{color}'>"]
        h += [f"<th align='{'right' if k >= right else 'left'}'>{e(t)}</th>" for k, t in enumerate(headers)]
        h.append("</tr>")
        for row in rows:
            h.append("<tr>" + "".join(f"<td align='{'right' if k >= right else 'left'}'>{e(str(c))}</td>"
                                      for k, c in enumerate(row)) + "</tr>")
        h.append("</table>")
        return "".join(h)

    def _detail_html(self, plan: im.ImportPlan, pending: list) -> str:
        """Una fila por objeto con números y, debajo, las carpetas de destino."""
        e = html.escape
        h = []
        if self._dropped:
            h.append("<p>" + e(tr("Cada toma va al objeto que indica su archivo, no a la carpeta donde la soltaste.",
                                  "Each frame goes to the target its file says, not to the folder you dropped it on.")) + "</p>")
        counts: dict = {}
        calib = 0
        for it in pending:
            if it.kind == im.KIND_LIGHT:
                counts.setdefault(it.obj, [0, 0])[0] += 1
            elif it.kind in im.RESULT_KINDS:
                counts.setdefault(it.obj, [0, 0])[1] += 1
            else:
                calib += 1
        rows = [(name, lights or "—", "—", other or "—") for name, (lights, other) in sorted(counts.items())]
        if calib:
            rows.append((tr("Flats, darks y bias", "Flats, darks and bias"), "—", calib, "—"))
        if rows:
            h.append(self._table([tr("Objeto", "Target"), "Lights", tr("Calibración", "Calibration"),
                                  tr("Apilados / procesadas", "Stacks / processed")], rows, 1))
        h.append("<p><b>" + e(tr("Acción:", "Action:")) + "</b> " + e(
            tr("MOVER: en el mismo disco se mueve al momento; desde otro disco se copia, se verifica y se borra del origen.",
               "MOVE: on the same drive files are moved instantly; from another drive they are copied, verified and deleted from the source.")
            if plan.move else tr("copiar (el origen no se toca).", "copy (the source is left untouched).")) + "<br><b>"
            + e(tr("Librería:", "Library:")) + "</b> " + e(str(plan.base)) + "<br>"
            + e(tr("Espacio libre en destino: {s}.", "Free space at the destination: {s}.", s=im.human_size(plan.free_bytes))) + "</p>")
        destinations = [(folder, _kind_text(kind), files, im.human_size(size))
                        for folder, kind, files, size in self._destinations(plan)]
        if destinations:
            h.append(self._table([tr("Destino en la librería", "Destination in the library"), tr("Tipo", "Type"),
                                  tr("Archivos", "Files"), tr("Tamaño", "Size")], destinations, 2))
        if any(not s.ready for s in plan.segments):
            h.append("<p>" + e(tr("Faltan carpetas hasta que elijas la sesión.",
                                  "Some folders are missing until you choose the session.")) + "</p>")
        return "".join(h)

    def _notes_html(self, plan: im.ImportPlan, pending: list) -> str:
        """Lo que impide importar y los avisos: solo si los hay."""
        e = html.escape
        h = []
        if self._unnamed():
            h.append("<p style='color:#e8a33d'>⚠ " + e(plural(
                self._unnamed(), "{n} archivo sin objeto: no se importa («← Volver» para escribir su nombre).",
                "{n} archivos sin objeto: no se importan («← Volver» para escribir su nombre).",
                "{n} file without a target: not imported (“← Back” to type its name).",
                "{n} files without a target: not imported (“← Back” to type their name).")) + "</p>")
        for b in plan.blockers:
            h.append("<p style='color:#ff6b6b'>⛔ " + e(b) + "</p>")
        if plan.move:
            n_del = len(pending) + len(plan.skipped)
            h.append("<p style='color:#e8a33d'>⚠ " + e(tr(
                "MOVER: hasta {n} archivos saldrán del origen. En el mismo disco se mueven sin copiar; si no, solo se borran "
                "los que queden verificados en destino (copiados, o ya existentes e idénticos). Lo que falle se queda en el origen.",
                "MOVE: up to {n} files will leave the source. On the same drive they are moved without copying; otherwise "
                "only those verified at the destination (copied, or already present and identical) are deleted. Anything "
                "that fails stays on the source.", n=n_del)) + "</p>")
        for w in plan.warnings:
            h.append("<p style='color:#e8a33d'>⚠ " + e(w.text()) + "</p>")
        if not pending and not plan.skipped and not plan.blockers:
            h.append("<p style='color:#ff6b6b'>" + e(tr("No hay nada que importar con esa selección.", "There is nothing to import with that selection.")) + "</p>")
        elif not pending and not plan.blockers:
            h.append("<p>" + e(tr("Todo está ya en la librería.", "Everything is already in the library.")) + "</p>")
        return "".join(h)

    # ---------------------------------------------------- ejecución #
    @property
    def ran(self) -> bool:
        """¿Se llegó a ejecutar la importación? (si no, la librería no ha cambiado)"""
        return self._ran

    @property
    def report(self) -> Optional[im.ImportReport]:
        return self._report

    @property
    def source_drive(self) -> Optional[Path]:
        """Unidad que se llegó a leer en Automático."""
        return Path(self._source.drive) if self._source is not None else None

    @property
    def plan_base(self) -> Optional[Path]:
        return Path(self._plan.base) if self._plan is not None else None

    def start_import(self) -> None:
        plan = self._plan
        if plan is None or not plan.ok:
            return
        self._remember_choice()
        self._save(library_base=str(plan.base))
        self._stop = False
        self.prog_bar.setRange(0, 1000)
        self.prog_title.setText(tr("Moviendo…", "Moving…") if plan.move else tr("Copiando…", "Copying…"))
        self.prog_file.setText("")
        self.prog_bar.setValue(0)
        self.prog_stats.setText("")
        self.btn_cancel_run.setEnabled(True)
        self.pages.setCurrentIndex(PAGE_PROGRESS)
        self._ran = True
        self._run(lambda progress, cancelled: im.execute_plan(plan, progress=progress, cancelled=cancelled),
                  self._finished, on_progress=self._on_import_progress)

    def _on_import_progress(self, p: im.ImportProgress) -> None:
        total = p.total_bytes
        done = min(p.done_bytes, total) / total if total > 0 else p.done_files / (p.total_files or 1)
        self.prog_bar.setValue(int(1000 * done))
        self.prog_file.setText(p.current)
        if not self._stop and self._plan is not None and self._plan.move:
            self.prog_title.setText(tr("Comprobando repetidos antes de borrarlos del origen…",
                                       "Checking repeated files before deleting them from the source…")
                                    if p.verifying else tr("Moviendo…", "Moving…"))
        if total <= 0:                       # todo se renombra: no hay nada que leer
            self.prog_stats.setText(tr("{d} de {t} archivos", "{d} of {t} files", d=p.done_files, t=p.total_files))
            return
        self.prog_stats.setText(tr("{d} de {t} archivos · {b} de {tb} · {v}/s · quedan {e}",
                                   "{d} of {t} files · {b} of {tb} · {v}/s · {e} left",
                                   d=p.done_files, t=p.total_files, b=im.human_size(p.done_bytes),
                                   tb=im.human_size(p.total_bytes), v=im.human_size(p.speed), e=_eta_text(p.eta)))

    def _cancel_run(self) -> None:
        self._stop = True
        if self._worker is not None:
            self._worker.cancel()
            self.btn_cancel_run.setEnabled(False)
            self.prog_title.setText(tr("Cancelando… (se termina el archivo en curso)", "Cancelling… (finishing the current file)")
                                    if self._ran else tr("Cancelando…", "Cancelling…"))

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
        if rep.objects:
            h.append("<p><b>" + e(tr("Objetos:", "Objects:")) + "</b></p><ul>")
            h += [f"<li>{e(name)} — {e(Path(path).relative_to(self._plan.base).as_posix())}</li>"
                  for name, path in sorted(rep.objects.items())]
            h.append("</ul><p>" + e(tr("Para analizar un objeto, selecciónalo en la Biblioteca y pulsa «Analizar Lights».",
                                       "To analyze an object, select it in the Library and press “Analyze Lights”.")) + "</p>")
        self.report_view.setHtml("".join(h))
        self.pages.setCurrentIndex(PAGE_REPORT)
        if self._dropped and not rep.errors and not rep.cancelled:
            self.accept()                       # ya se confirmó: el resultado se dice en la barra de estado

    # ------------------------------------------------------- hilos #
    def _drop_worker(self) -> None:
        """Cancela el hilo en curso y lo olvida: nada de lo que aún emita llega a la ventana."""
        w, self._worker = self._worker, None
        if w is not None:
            w.cancel()
            w.wait(5000)

    def _run(self, fn: Callable, on_result: Callable, on_progress: Optional[Callable] = None, busy: bool = True) -> None:
        self._drop_worker()
        w = _Worker(fn, self)
        self._worker = w
        if on_progress:
            def advance(p, w=w):
                if self._worker is w:          # un avance en cola de una lectura vieja no pisa la nueva
                    on_progress(p)

            w.progress.connect(advance)

        def done(res, w=w):
            if self._worker is w:
                self._worker = None
                on_result(res)
            w.deleteLater()

        def failed(msg, w=w):
            error_log.write(msg)
            if self._worker is not w:          # fallo de una lectura ya abandonada: solo se anota
                return
            self._worker = None
            self._set_reading(False)
            self.btn_refresh.setEnabled(True)
            self.scan_label.setText("")
            QMessageBox.critical(self, tr("Importar", "Import"), msg)
            self._need_user(PAGE_SELECT)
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
