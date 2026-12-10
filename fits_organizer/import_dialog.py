"""
import_dialog.py
================

Diálogo «Importar»: trae las tomas nuevas (USB del ASIAIR / Stellavita o cualquier carpeta) a la librería.

Pasos: 1) elegir origen (modo Automático = unidades detectadas, modo Manual = arrastrar o elegir carpeta) y qué
importar y copiar / mover → 2) resumen obligatorio, donde se **confirman el telescopio, el reductor y la sesión** →
3) progreso (hilo aparte, cancelable) → 4) informe. No analiza nada: eso se hace en la Biblioteca, un objeto cada vez.
El trabajo lo hace ``importer.py`` (sin Qt).
"""

from __future__ import annotations

import dataclasses
import html
import threading
import traceback
from collections import Counter
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QStackedWidget, QTextBrowser,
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


def _kind_text(kind: str) -> str:
    return {im.KIND_STACKED: tr("Apilado", "Stack"), im.KIND_PROCESSED: tr("Procesada", "Processed")}.get(kind, kind)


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
                           "#dropZone[hover=true] { background: palette(button); }")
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
    """Nuevo telescopio (del catálogo «Marca – Modelo» o escrito a mano, con su focal) o nuevo reductor (nombre y
    factor). ``value``: la focal que traen las tomas (FOCALLEN) o el factor que se deduce de ella."""

    def __init__(self, parent, reducer: bool, value: float = 0.0):
        super().__init__(parent)
        self.setWindowTitle(tr("Nuevo reductor / corrector", "New reducer / flattener") if reducer
                            else tr("Nuevo telescopio / objetivo", "New telescope / lens"))
        lay = QFormLayout(self)
        self._detected = 0.0 if reducer else float(value or 0)
        self.catalog = None
        self.name = QLineEdit()
        self.name.setPlaceholderText("0.8x" if reducer else tr("Marca – Modelo", "Brand – Model"))
        self.value = QDoubleSpinBox()
        if reducer:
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
            completer = self.catalog.completer()
            completer.setCompletionMode(QCompleter.PopupCompletion)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            self.catalog.lineEdit().setPlaceholderText(tr("Busca por marca o modelo", "Search by brand or model"))
            self.catalog.currentIndexChanged.connect(self._from_catalog)
            lay.addRow(tr("Catálogo", "Catalog"), self.catalog)
        lay.addRow(tr("Nombre", "Name"), self.name)
        lay.addRow(tr("Factor", "Factor") if reducer else tr("Focal nativa", "Native focal length"), self.value)
        if self._detected:
            hint = QLabel(tr("Las tomas indican {f:g} mm (FOCALLEN). Confirma la focal nativa del tubo.",
                             "The frames say {f:g} mm (FOCALLEN). Confirm the native focal length of the telescope.",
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

    def _from_catalog(self, index: int) -> None:
        label, focal = self.catalog.itemText(index), self.catalog.itemData(index)
        if index <= 0:
            return
        self.name.setText(label)
        self.value.setValue(focal or self._detected)

    def _update_ok(self, *_args) -> None:
        self.btn_ok.setEnabled(bool(self.name.text().strip()) and self.value.value() > 0)


class ImportDialog(QDialog):
    def __init__(self, parent, settings: dict, save_settings: Callable, start_dir: str = "",
                 drives_provider: Optional[Callable] = None, session: Optional[Path] = None):
        super().__init__(parent)
        self.session = Path(session) if session else None      # «Importar a esta sesión»
        self._target = None                                    # catalog.Session leída del disco
        self.setWindowTitle(tr("Importar tomas", "Import frames") if self.session is None else
                            tr("Importar a la sesión {s}", "Import into session {s}", s=self.session.name))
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
        self._result_choices: dict = {}             # objeto → sesión de sus apilados / procesadas
        self._preparing = False                     # soltado sobre una sesión: leyendo, antes de confirmar
        self._dropped = False
        self._stop = False                          # el usuario canceló mientras se preparaba
        self._known: list = []                      # sesiones que ofrece el selector (catalog.Session)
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

    # ------------------------------------------------- sesión de destino #
    def _build_session_box(self) -> QWidget:
        """Detección automática (por defecto), las 3 sesiones más recientes u otra cualquiera."""
        box = QFrame()
        box.setObjectName("panel")
        box.setStyleSheet("QLabel { background: transparent; }")
        lay = QVBoxLayout(box)
        lay.setSpacing(4)
        title = QLabel(tr("Sesión de destino", "Destination session"))
        title.setStyleSheet("font-weight: 600;")
        lay.addWidget(title)
        self.session_group = QButtonGroup(self)
        self.rb_auto_session = QRadioButton(tr("Detectar sesión automáticamente", "Detect the session automatically"))
        self.rb_auto_session.setChecked(True)
        self.session_group.addButton(self.rb_auto_session)
        lay.addWidget(self.rb_auto_session)
        self._load_equipment()
        if self.base is not None and self.base.is_dir():
            self._known = sorted(Catalog(self.base).indexed_sessions(),
                                 key=lambda s: (s.last_night, s.date, str(s.path).lower()), reverse=True)
        self.recent_radios: list = []                # [(radio, ruta)]
        for s in self._known[:3]:
            radio = QRadioButton(self._session_label(s, "\n"))
            radio.setToolTip(s.name)
            self.session_group.addButton(radio)
            self.recent_radios.append((radio, s.path))
            lay.addWidget(radio)
        row = QHBoxLayout()
        self.rb_other_session = QRadioButton(tr("Otra sesión…", "Another session…"))
        self.session_group.addButton(self.rb_other_session)
        self.session_combo_all = QComboBox()
        self.session_combo_all.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.session_combo_all.setMinimumContentsLength(30)
        for s in self._known:
            self.session_combo_all.addItem(self._session_label(s), str(s.path))
        self._widen_popup(self.session_combo_all)
        row.addWidget(self.rb_other_session)
        row.addWidget(self.session_combo_all, 1)
        lay.addLayout(row)
        lay.addStretch(1)
        self.rb_other_session.setVisible(bool(self._known))
        self.session_combo_all.setVisible(bool(self._known))
        if self.session is not None:                 # «Importar a esta sesión»: ya viene elegida
            radio = next((r for r, p in self.recent_radios if p == self.session), None)
            if radio is None:
                self.session_combo_all.setCurrentIndex(max(self.session_combo_all.findData(str(self.session)), 0))
                radio = self.rb_other_session
            radio.setChecked(True)
        self.session_combo_all.setEnabled(self.rb_other_session.isChecked())
        self.session_group.buttonClicked.connect(lambda _b: self._on_session_picked())
        self.session_combo_all.currentIndexChanged.connect(lambda _i: self._on_session_picked())
        return box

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

    def _session_label(self, s, sep: str = "  —  ") -> str:
        """Primero el equipo (así se reconoce una sesión) y después, más corto, la fecha y los objetos."""
        night = s.date if s.last_night in ("", s.date) else f"{s.date} … {s.last_night}"
        names = sorted(s.objects, key=str.lower)
        objects = ", ".join(names[:3]) + (f", +{len(names) - 3}" if len(names) > 3 else "")
        return (self._equipment_text(s.camera, s.telescope, s.reducer, s.focal) + sep
                + " · ".join(p for p in (night, objects) if p))

    def _folder_label(self, path: Path) -> str:
        """Lo mismo a partir de la ruta de una sesión (que puede no existir todavía)."""
        parsed = im.st.parse_session_name(path.name)
        if not parsed:
            return " / ".join(path.parts[-3:])
        known = next((s for s in self._known if s.path == path), None)
        if known is not None:
            return self._session_label(known)
        date, telescope, reducer = parsed
        return self._equipment_text(path.parent.parent.name, telescope, reducer) + "  —  " + date

    @staticmethod
    def _widen_popup(combo: QComboBox) -> None:
        """La lista desplegada, tan ancha como su texto más largo: el equipo no se corta."""
        if combo.count():
            combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 30)

    def _chosen_session(self) -> Optional[Path]:
        if self.rb_other_session.isChecked():
            data = self.session_combo_all.currentData()
            return Path(data) if data else None
        return next((p for r, p in self.recent_radios if r.isChecked()), None)

    def _on_session_picked(self) -> None:
        self.session_combo_all.setEnabled(self.rb_other_session.isChecked())
        session = self._chosen_session()
        if session != self.session:
            self.session, self._target = session, None
            self._set_title()
        self._update_next()

    def _set_title(self) -> None:
        self.setWindowTitle(tr("Importar tomas", "Import frames") if self.session is None else
                            tr("Importar a la sesión {s}", "Import into session {s}", s=self.session.name))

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
        lines = ["⛔ " + tr("La sesión elegida es de la cámara {c} y hay archivos de otra cámara ({o}). Selecciona una "
                            "sesión válida o usa la importación sugerida.",
                            "The chosen session belongs to camera {c} and some files come from another camera ({o}). "
                            "Choose a valid session or use the suggested import.",
                            c=camera, o=", ".join(sorted(other)))]
        lines.append(tr("Importación sugerida (detección automática):", "Suggested import (automatic detection):"))
        for name, count in sorted(cameras.items()):
            nights = {i.night for i in tied if (i.camera if i.instrume else camera) == name}
            near = [s for s in self._known if s.camera.lower() == name.lower() and any(
                ss._distance(ss.Segment(s.camera, s.telescope, s.reducer, s.first_night, s.last_night), n)
                <= ss.GAP_DAYS for n in nights)]
            where = " · ".join(self._session_label(s) for s in near[:2]) if near else \
                tr("sesión nueva", "new session")
            lines.append(f"    {name} ({count}) → {where}")
        return "\n".join(lines)

    def use_suggestion(self) -> None:
        self.rb_auto_session.setChecked(True)
        self._on_session_picked()
        self.go_summary()

    def _build_select(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        top = QHBoxLayout()
        top.addWidget(self._build_session_box(), 1)
        top.addWidget(self._build_tips_box(), 1)
        lay.addLayout(top)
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
        self.confirm_box = QFrame()
        self.confirm_box.setObjectName("panel")
        self.confirm_box.setStyleSheet("QLabel { background: transparent; }")
        self.confirm_grid = QGridLayout(self.confirm_box)
        self.confirm_grid.setColumnStretch(3, 1)
        self.train_combos: dict = {}                # key → (combo de tubo, combo de reductor)
        self.session_combos: dict = {}              # sid → combo de sesión
        self.result_combos: dict = {}               # objeto → combo de sesión de sus resultados
        lay.addWidget(self.confirm_box)
        self.summary_view = QTextBrowser()
        lay.addWidget(self.summary_view, 1)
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
        b_back.clicked.connect(lambda: self.pages.setCurrentIndex(PAGE_SELECT))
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
        row = QHBoxLayout()
        self.btn_close = QPushButton(tr("Cerrar", "Close"))
        self.btn_close.setObjectName("primary")
        self.btn_close.clicked.connect(self.accept)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        return page

    # ------------------------------------------- soltado en una sesión #
    def import_dropped(self, paths: list) -> None:
        """Lo arrastrado sobre una sesión (``session``): se lee y se pasa a la pantalla de confirmación, donde se
        elige copiar o mover y se ven sesión, objetos, cámara, filtros y avisos. Nada se toca sin confirmar."""
        self._preparing = self._dropped = True
        self.prog_title.setText(tr("Revisando lo que se importará a la sesión {s}…",
                                   "Checking what will be imported into session {s}…", s=self.session.name))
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

    def _detected_html(self) -> str:
        """Lo que dicen los propios archivos: objeto, tipo, cámara, filtro y noches."""
        e = html.escape
        rows: dict = {}
        for i in self._items:
            camera = i.camera if i.instrume else tr("sin dato", "no data")
            key = (i.obj or "—", _kind_text(i.kind), camera, i.filter or "—")
            row = rows.setdefault(key, [0, set()])
            row[0] += 1
            row[1].add(i.night)
        h = [f"<p><b>{e(tr('Detectado en los archivos', 'Detected in the files'))}</b> — " + e(tr(
            "cada toma va al objeto que indica su archivo, no a la carpeta donde la soltaste.",
            "each frame goes to the target its file says, not to the folder you dropped it on.")) + "</p>"]
        h.append("<table cellpadding='4' cellspacing='0' width='100%'><tr style='background:#2a3045'>"
                 + "".join(f"<th align='left'>{e(t)}</th>" for t in (
                     tr("Objeto", "Target"), tr("Tipo", "Type"), tr("Cámara", "Camera"), tr("Filtro", "Filter"),
                     tr("Archivos", "Files"), tr("Noches", "Nights"))) + "</tr>")
        for key, (count, nights) in sorted(rows.items()):
            cells = [*key, str(count), ", ".join(sorted(nights))]
            h.append("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in cells) + "</tr>")
        h.append("</table>")
        if self._unnamed():
            h.append("<p style='color:#e8a33d'>⚠ " + e(plural(
                self._unnamed(), "{n} archivo sin objeto: no se importa («← Volver» para escribir su nombre).",
                "{n} archivos sin objeto: no se importan («← Volver» para escribir su nombre).",
                "{n} file without a target: not imported (“← Back” to type its name).",
                "{n} files without a target: not imported (“← Back” to type their name).")) + "</p>")
        return "".join(h)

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
        self._result_choices = {}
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
            row = QTreeWidgetItem(parent, [title, str(g.files), im.human_size(g.bytes), nights, detail])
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

    def _update_next(self) -> None:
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

    # ------------------------------------------------------- resumen #
    def go_summary(self) -> None:
        if not (self._scan and self.base):
            return
        if self._camera_conflict() and not self._dropped:    # al soltar, el bloqueo se ve en la confirmación
            return
        self._items = self._selected_items()
        self._sessions = None
        self.btn_next.setEnabled(False)
        self.scan_label.setText(tr("Preparando el resumen…", "Preparing the summary…"))
        self._replan()

    def _replan(self) -> None:
        """(Re)hace el plan con el equipo y las sesiones confirmados hasta ahora."""
        items, scan, src, base = self._items, self._scan, self._source, self.base
        move = self.action() == im.ACTION_MOVE
        trains, choices, known = dict(self._trains), dict(self._choices), self._sessions
        session, target = self.session, self._target
        result_choices = dict(self._result_choices)

        def work(progress, cancelled):
            if session is not None:
                return im.build_plan(items, base, move, scan=scan, source=src,
                                     target=target or read_session(session))
            cameras = None if any(i.kind in im.RESULT_KINDS for i in items) else {i.camera for i in items}
            sessions = known if known is not None else find_sessions(base, cameras)
            return im.build_plan(items, base, move, scan=scan, source=src, trains=trains, choices=choices,
                                 sessions=sessions, result_choices=result_choices)

        self.btn_go.setEnabled(False)
        self._run(work, self._plan_ready)

    def _plan_ready(self, plan: im.ImportPlan) -> None:
        self._plan = plan
        self._sessions = plan.sessions
        if self.session is not None and plan.sessions:
            self._target = plan.sessions[0]
        self._describe_scan(self._scan)
        self._update_next()
        self._fill_confirm(plan)
        self.summary_view.setHtml(self._summary_html(plan))
        if plan.move:
            self.btn_go.setText(tr("Mover {n} archivos (borra del origen)", "Move {n} files (deletes from the source)",
                                   n=len(plan.to_write) + len(plan.skipped)))
        else:
            self.btn_go.setText(tr("Copiar {n} archivos", "Copy {n} files", n=len(plan.to_write)))
        self.btn_go.setEnabled(plan.ok and (bool(plan.to_write) or plan.move and bool(plan.skipped)))
        self.drop_action.setVisible(self._dropped)
        if self._dropped:
            for radio, on in ((self.rb_go_copy, not plan.move), (self.rb_go_move, plan.move)):
                radio.blockSignals(True)
                radio.setChecked(on)
                radio.blockSignals(False)
        if self._preparing and self._stop:
            self.reject()
        elif self._preparing:
            self._need_user(PAGE_SUMMARY)
        else:
            self.pages.setCurrentIndex(PAGE_SUMMARY)

    # ------------------------------------- confirmar equipo y sesión #
    def _fill_confirm(self, plan: im.ImportPlan) -> None:
        grid = self.confirm_grid
        while grid.count():
            w = grid.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self.train_combos, self.session_combos, self.result_combos = {}, {}, {}
        self.confirm_box.setVisible(bool(plan.trains or plan.results))
        if not (plan.trains or plan.results):
            return
        catalog = Catalog(plan.base)
        telescopes, reducers = catalog.telescopes(), catalog.reducers()
        self._load_equipment()                       # puede haber tubos recién añadidos
        title = QLabel(tr("Confirma el equipo y la sesión", "Confirm the equipment and the session")
                       if plan.trains else tr("Confirma la sesión", "Confirm the session"))
        title.setStyleSheet("font-weight: 600;")
        grid.addWidget(title, 0, 0, 1, 4)
        row = 1
        for g in plan.trains:
            focal = f"{g.focal} mm" if g.focal else tr("sin FOCALLEN", "no FOCALLEN")
            grid.addWidget(QLabel(f"{g.camera} · {focal} · " + plural(g.frames, "{n} toma", "{n} tomas",
                                                                      "{n} frame", "{n} frames")), row, 0)
            tel = QComboBox()
            tel.addItem(tr("Elige el telescopio…", "Choose the telescope…"), None)
            for t in telescopes:
                tel.addItem(f"{t.name} ({t.focal_mm:g} mm)", t.slug)
            tel.addItem(tr("Nuevo telescopio…", "New telescope…"), "+")
            red = QComboBox()
            red.addItem(tr("Sin reductor", "No reducer"), None)
            for r in reducers:
                red.addItem(f"{r.name} (×{r.factor:g})", r.slug)
            red.addItem(tr("Nuevo reductor…", "New reducer…"), "+")
            if g.choice:
                tel.setCurrentIndex(max(tel.findData(g.choice[0]), 0))
                if g.choice[1]:
                    red.setCurrentIndex(max(red.findData(g.choice[1]), 0))
            tel.activated.connect(lambda _i, key=g.key: self._on_equipment(key, False))
            red.activated.connect(lambda _i, key=g.key: self._on_equipment(key, True))
            grid.addWidget(tel, row, 1)
            grid.addWidget(red, row, 2)
            self.train_combos[g.key] = (tel, red)
            row += 1
        for seg in plan.segments:
            nights = sorted(seg.nights)
            span = nights[0] if len(nights) == 1 else f"{nights[0]} … {nights[-1]}"
            grid.addWidget(QLabel(tr("Noches {n} → sesión", "Nights {n} → session", n=span)), row, 0)
            combo = QComboBox()
            same = [x for x in plan.sessions
                    if (x.camera, x.telescope, x.reducer) == (seg.camera, seg.telescope, seg.reducer)]
            for x in same:
                combo.addItem(tr("Existente: {s}", "Existing: {s}", s=self._session_label(x)), str(x.path))
                combo.setItemData(combo.count() - 1, x.name, Qt.ToolTipRole)
            fresh = seg.path is None
            name = plan.session_dir(seg).name if fresh else \
                im.st.session_name(nights[0], seg.telescope, seg.reducer)
            if not any(x.name == name for x in same):
                combo.addItem(tr("Nueva: {s}", "New: {s}", s=self._equipment_text(
                    seg.camera, seg.telescope, seg.reducer) + "  —  " + nights[0]), ss.NEW)
                combo.setItemData(combo.count() - 1, name, Qt.ToolTipRole)
            combo.setCurrentIndex(max(combo.findData(ss.NEW if fresh else str(seg.path)), 0))
            self._widen_popup(combo)
            combo.activated.connect(lambda _i, sid=seg.sid: self._on_session(sid))
            grid.addWidget(combo, row, 1, 1, 2)
            self.session_combos[seg.sid] = combo
            row += 1
        for g in plan.results:
            grid.addWidget(QLabel(tr("Apilados / procesadas de {o} → sesión", "Stacks / processed of {o} → session",
                                     o=g.obj)), row, 0)
            combo = QComboBox()
            combo.addItem(tr("Elige la sesión…", "Choose the session…"), None)
            for path in g.options:
                label = self._folder_label(path)
                combo.addItem(label if path.is_dir() else tr("Nueva: {s}", "New: {s}", s=label), str(path))
                combo.setItemData(combo.count() - 1, " / ".join(path.parts[-3:]), Qt.ToolTipRole)
            if g.choice is not None:
                combo.setCurrentIndex(max(combo.findData(str(g.choice)), 0))
            self._widen_popup(combo)
            combo.activated.connect(lambda _i, obj=g.obj: self._on_result_session(obj))
            grid.addWidget(combo, row, 1, 1, 2)
            self.result_combos[g.obj] = combo
            row += 1

    def _on_equipment(self, key: str, reducer: bool) -> None:
        tel, red = self.train_combos[key]
        combo = red if reducer else tel
        if combo.currentData() == "+":
            self._new_equipment(key, reducer)
            return
        if tel.currentData() is None:
            self._trains.pop(key, None)
        else:
            self._trains[key] = (tel.currentData(), red.currentData())
        self._choices.clear()
        self._result_choices.clear()
        self._replan()

    def _new_equipment(self, key: str, reducer: bool) -> None:
        group = next(g for g in self._plan.trains if g.key == key)
        catalog = Catalog(self.base)
        tel, red = self.train_combos[key]
        value = float(group.focal or 0)
        if reducer:                                  # factor que explica la focal con el tubo elegido
            chosen = next((t for t in catalog.telescopes() if t.slug == tel.currentData()), None)
            value = round(group.focal / chosen.focal_mm, 3) if chosen and group.focal else 0.0
        dlg = self.equipment_dialog(reducer, value)
        if not dlg.exec():
            self._fill_confirm(self._plan)
            return
        try:
            if reducer:
                new = catalog.add_reducer(dlg.name.text(), dlg.value.value())
                choice = (tel.currentData(), new)
            else:
                new = catalog.add_telescope(dlg.name.text(), dlg.value.value())
                choice = (new, red.currentData() if red.currentData() != "+" else None)
        except ValueError:
            QMessageBox.warning(self, tr("Importar", "Import"),
                                tr("Ese nombre no es válido.", "That name is not valid."))
            self._fill_confirm(self._plan)
            return
        if choice[0] and choice[0] != "+":
            self._trains[key] = choice
        self._choices.clear()
        self._replan()

    def equipment_dialog(self, reducer: bool, value: float) -> EquipmentDialog:
        return EquipmentDialog(self, reducer, value)

    def _on_session(self, sid: str) -> None:
        self._choices[sid] = self.session_combos[sid].currentData()
        self._replan()

    def _on_result_session(self, obj: str) -> None:
        self._result_choices[obj] = self.result_combos[obj].currentData()
        self._replan()

    def _destinations(self, plan: im.ImportPlan) -> list:
        """[(carpeta relativa, tipo, archivos, bytes)] de lo que se importará."""
        rows: dict = {}
        for e in plan.entries:
            folder = e.dest.parent.relative_to(plan.base).as_posix() + "/"
            row = rows.setdefault(folder, [folder, e.item.kind, 0, 0])
            row[2] += 1
            row[3] += e.item.size
        return [rows[k] for k in sorted(rows)]

    def _summary_html(self, plan: im.ImportPlan) -> str:
        e = html.escape
        h = [f"<h2>{e(tr('Resumen de la importación', 'Import summary'))}</h2>"]
        h.append("<p><b>" + e(tr("Acción:", "Action:")) + "</b> " + e(
            tr("MOVER: tras verificar cada archivo en destino se borra del origen.", "MOVE: after verifying each file at the destination it is deleted from the source.")
            if plan.move else tr("copiar (el origen no se toca).", "copy (the source is left untouched).")) + "</p>")
        h.append("<p><b>" + e(tr("Librería:", "Library:")) + "</b> " + e(str(plan.base)) + "</p>")
        if self.session is not None:
            h.append("<p><b>" + e(tr("Sesión de destino:", "Destination session:")) + "</b> "
                     + e(self._session_text()) + "</p>")
        if self._dropped:
            h.append(self._detected_html())
            h.append("<p></p>")
        h.append("<table cellpadding='4' cellspacing='0' width='100%'><tr style='background:#2a3045'>"
                 f"<th align='left'>{e(tr('Destino en la librería', 'Destination in the library'))}</th>"
                 f"<th align='left'>{e(tr('Tipo', 'Type'))}</th>"
                 f"<th align='right'>{e(tr('Archivos', 'Files'))}</th><th align='right'>{e(tr('Tamaño', 'Size'))}</th></tr>")
        for folder, kind, files, size in self._destinations(plan):
            h.append(f"<tr><td>{e(folder)}</td><td>{e(_kind_text(kind))}</td><td align='right'>{files}</td>"
                     f"<td align='right'>{e(im.human_size(size))}</td></tr>")
        h.append("</table>")
        h.append("<p>" + e(tr("A escribir: {n} archivos, {s}.", "To write: {n} files, {s}.",
                              n=len(plan.to_write), s=im.human_size(plan.bytes_to_write))) + "<br>"
                 + e(tr("Espacio libre en destino: {s}.", "Free space at the destination: {s}.", s=im.human_size(plan.free_bytes))) + "<br>"
                 + e(tr("Se saltan por repetidos (el mismo archivo ya está, no se sobrescribe): {n}.",
                        "Skipped as repeated (the same file is already there, never overwritten): {n}.", n=len(plan.skipped))) + "</p>")
        if plan.move:
            n_del = len(plan.to_write) + len(plan.skipped)
            h.append("<p style='color:#e8a33d'>" + e(tr(
                "Se borrarán del origen hasta {n} archivos, y solo los que queden verificados en destino (copiados, o ya existentes e idénticos). "
                "Lo que falle se queda en el origen. No se tocan logs ni otras carpetas.",
                "Up to {n} files will be deleted from the source, and only those verified at the destination (copied, or already present and identical). "
                "Anything that fails stays on the source. Logs and other folders are not touched.", n=n_del)) + "</p>")
        for w in plan.warnings:
            h.append("<p style='color:#e8a33d'>⚠ " + e(w.text()) + "</p>")
        for b in plan.blockers:
            h.append("<p style='color:#ff6b6b'>⛔ " + e(b) + "</p>")
        if not plan.entries and not plan.blockers:
            h.append("<p style='color:#ff6b6b'>" + e(tr("No hay nada que importar con esa selección.", "There is nothing to import with that selection.")) + "</p>")
        elif not plan.to_write and not plan.blockers:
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
    def plan_base(self) -> Optional[Path]:
        return Path(self._plan.base) if self._plan is not None else None

    def start_import(self) -> None:
        plan = self._plan
        if plan is None or not plan.ok:
            return
        # Ajustes: la elección de copiar/mover solo se recuerda si el usuario lo marca
        remember = self.chk_remember.isChecked()
        if self._dropped:                       # lo elegido al soltar no cambia el valor por defecto
            self._save(library_base=str(plan.base))
        else:
            self._save(import_remember=remember, import_action=(self.action() if remember else None),
                       library_base=str(plan.base))
        self._stop = False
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
        total = p.total_bytes or 1
        self.prog_bar.setValue(int(1000 * min(p.done_bytes, total) / total))
        self.prog_file.setText(p.current)
        self.prog_stats.setText(tr("{d} de {t} archivos · {b} de {tb} · {v}/s · quedan {e}",
                                   "{d} of {t} files · {b} of {tb} · {v}/s · {e} left",
                                   d=p.done_files, t=p.total_files, b=im.human_size(p.done_bytes),
                                   tb=im.human_size(p.total_bytes), v=im.human_size(p.speed), e=_eta_text(p.eta)))

    def _cancel_run(self) -> None:
        self._stop = True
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
            error_log.write(msg)
            if self._worker is w:
                self._worker = None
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
