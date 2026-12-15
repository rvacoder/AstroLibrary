"""
settings_dialog.py
==================

**Configuración** (Archivo → Configuración): secciones en una lista lateral. Cada cambio se guarda y se aplica al
momento. Lo que ya existía (idioma, restaurar respaldo, alta de equipos…) se reutiliza desde aquí.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget, QMessageBox,
                               QPushButton, QRadioButton, QSpinBox, QStackedWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from . import catalog as cat
from . import catalog_backup as bk
from . import drive_watch
from . import error_log
from . import file_organizer as fo
from . import i18n
from . import importer as im
from . import object_names
from . import main as M
from . import rejection as rj
from . import structure as st
from . import themes
from .i18n import tr
from .import_dialog import EquipmentDialog

SLUG_ROLE = Qt.UserRole
(LIBRARY, BACKUPS, IMPORT, EQUIPMENT, REJECTION, APPEARANCE, DELETION, MAINTENANCE) = range(8)


def section_names() -> list:
    return [tr("Librería", "Library"), tr("Respaldos", "Backups"), tr("Importar", "Import"),
            tr("Equipo", "Equipment"), tr("Rechazo", "Rejection"), tr("Apariencia", "Appearance"),
            tr("Borrado", "Deletion"), tr("Mantenimiento", "Maintenance")]


def color_names() -> dict:
    return {"accent": tr("Color principal", "Main color"), "flats": "Flats", "stacked": "stacked",
            "processed": "processed"}


class SettingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window                              # la Biblioteca (``LibraryWindow``)
        self.language: Optional[str] = None                # idioma elegido: se aplica al cerrar
        self.setWindowTitle(tr("Configuración", "Settings"))
        self.resize(860, 560)
        settings = M.load_settings()

        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        self.sections = QListWidget()
        self.sections.addItems(section_names())
        self.sections.setFixedWidth(180)
        self.pages = QStackedWidget()
        for build in (self._library_page, self._backups_page, self._import_page, self._equipment_page,
                      self._rejection_page, self._appearance_page, self._deletion_page, self._maintenance_page):
            self.pages.addWidget(build(settings))
        self.sections.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.sections.setCurrentRow(0)
        body.addWidget(self.sections)
        body.addWidget(self.pages, 1)
        lay.addLayout(body, 1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        close = QPushButton(tr("Cerrar", "Close"))
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        lay.addLayout(foot)

    @property
    def base(self) -> Optional[Path]:
        return self.window_.base

    # ------------------------------------------------------------ piezas #
    @staticmethod
    def _page(title: str) -> tuple:
        page = QWidget()
        lay = QVBoxLayout(page)
        head = QLabel(title)
        head.setStyleSheet("font-size: 15px; font-weight: 600;")
        lay.addWidget(head)
        return page, lay

    @staticmethod
    def _note(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    @staticmethod
    def _button(text: str, action: Callable) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _=False: action())
        return button

    @staticmethod
    def _row(*widgets) -> QHBoxLayout:
        row = QHBoxLayout()
        for w in widgets:
            row.addWidget(w)
        row.addStretch(1)
        return row

    @staticmethod
    def _save(**values) -> None:
        M.save_settings(**values)
        M.apply_preferences(M.load_settings())

    def _open_folder(self, path: Optional[Path]) -> None:
        if path is None or not Path(path).exists():
            QMessageBox.information(self, self.windowTitle(), tr("Todavía no existe.", "It does not exist yet."))
            return
        fo.reveal_in_file_manager(Path(path))

    # ---------------------------------------------------------- librería #
    def _library_page(self, _settings: dict) -> QWidget:
        page, lay = self._page(tr("Librería", "Library"))
        self.library_path = QLabel(str(self.base) if self.base else tr("Ninguna elegida", "None chosen"))
        self.library_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.library_path.setWordWrap(True)
        lay.addWidget(self.library_path)
        lay.addLayout(self._row(self._button(tr("Abrir su carpeta", "Open its folder"),
                                             lambda: self._open_folder(self.base)),
                                self._button(tr("Cambiar de librería…", "Change library…"), self.change_library)))
        lay.addSpacing(12)
        self.object_names = QCheckBox(tr("Poner el nombre del objeto en su carpeta (M33 [Galaxia del Triángulo])",
                                         "Add the object's name to its folder (M33 [Triangulum Galaxy])"))
        self.object_names.setChecked(object_names.enabled(_settings))
        self.object_names.toggled.connect(lambda on: self._save(**{object_names.SETTING: on}))
        lay.addWidget(self.object_names)
        lay.addWidget(self._note(tr(
            "Al importar y al Actualizar, según el idioma elegido (catálogo de Astro Gallery: Messier, Caldwell, NGC, IC…). "
            "Al Actualizar se pide confirmación antes de renombrar. Los nombres que escribas tú no se tocan.",
            "When importing and refreshing, in the chosen language (Astro Gallery catalog: Messier, Caldwell, NGC, IC…). "
            "Refreshing asks before renaming. Names you type yourself are never touched.")))
        lay.addStretch(1)
        return page

    def change_library(self) -> None:
        before = self.base
        self.window_.choose_base()
        if self.base != before:
            self.accept()                      # a la vista el escaneo de la nueva librería

    # --------------------------------------------------------- respaldos #
    def _backups_page(self, _settings: dict) -> QWidget:
        page, lay = self._page(tr("Respaldos", "Backups"))
        lay.addWidget(self._note(tr(
            "Copias del catálogo (library.db: equipos y alias). Una en la librería y otra en la carpeta de abajo. "
            "Además de las más recientes se guarda la última de cada uno de los últimos 7 días.",
            "Copies of the catalog (library.db: equipment and aliases). One inside the library and another in the "
            "folder below. Besides the most recent ones, the last one of each of the last 7 days is kept.")))
        form = QFormLayout()
        self.keep = QSpinBox()
        self.keep.setRange(1, 200)
        self.keep.setValue(bk.KEEP_RECENT)
        self.keep.valueChanged.connect(lambda v: self._save(backup_keep=v))
        form.addRow(tr("Copias recientes que se conservan", "Recent copies kept"), self.keep)
        lay.addLayout(form)
        lay.addWidget(QLabel(tr("Carpeta de la segunda copia", "Folder of the second copy")))
        self.mirror_path = QLabel(str(bk.MIRROR_ROOT or ""))
        self.mirror_path.setWordWrap(True)
        self.mirror_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.mirror_path)
        lay.addLayout(self._row(self._button(tr("Cambiar…", "Change…"), self.choose_mirror),
                                self._button(tr("Junto a la app (por defecto)", "Next to the app (default)"),
                                             lambda: self.set_mirror(None)),
                                self._button(tr("Abrir", "Open"), lambda: self._open_folder(bk.MIRROR_ROOT))))
        self.backup_result = self._note("")
        lay.addSpacing(12)
        lay.addLayout(self._row(self._button(tr("Respaldar ahora", "Back up now"), self.back_up_now),
                                self._button(tr("Restaurar desde respaldo…", "Restore from backup…"),
                                             self.window_.restore_backup)))
        lay.addWidget(self.backup_result)
        lay.addStretch(1)
        return page

    def choose_mirror(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Carpeta de la segunda copia", "Folder of the second copy"),
                                                  st.folder_dialog_start(bk.MIRROR_ROOT))
        if folder:
            self.set_mirror(Path(folder))

    def set_mirror(self, folder: Optional[Path]) -> None:
        self._save(backup_mirror=str(folder) if folder else None)
        self.mirror_path.setText(str(bk.MIRROR_ROOT or ""))

    def back_up_now(self) -> None:
        made = bk.backup(self.base, force=True) if self.base else []
        self.backup_result.setText(
            tr("Copias hechas:", "Copies made:") + "\n" + "\n".join(str(p) for p in made) if made else
            tr("No se pudo hacer la copia (¿hay librería con catálogo?).",
               "Could not make the copy (is there a library with a catalog?)."))

    # ---------------------------------------------------------- importar #
    def _import_page(self, settings: dict) -> QWidget:
        page, lay = self._page(tr("Importar", "Import"))
        lay.addWidget(QLabel(tr("Al importar, por defecto:", "When importing, by default:")))
        self.rb_copy = QRadioButton(tr("COPIAR ARCHIVOS", "COPY FILES"))
        self.rb_move = QRadioButton(tr("MOVER ARCHIVOS", "MOVE FILES"))
        move = bool(settings.get("import_remember")) and settings.get("import_action") == im.ACTION_MOVE
        (self.rb_move if move else self.rb_copy).setChecked(True)
        self.rb_copy.toggled.connect(lambda on: self._save(
            import_action=im.ACTION_COPY if on else im.ACTION_MOVE, import_remember=True))
        lay.addWidget(self.rb_copy)
        lay.addWidget(self.rb_move)
        lay.addWidget(self._note(tr(
            "Al arrastrar sobre una sesión, la confirmación empieza con esta opción y puedes cambiarla ahí.",
            "When dropping onto a session, the confirmation starts with this option and you can change it there.")))
        lay.addSpacing(12)
        self.open_on_usb = QCheckBox(tr("Abrir Importar al conectar una memoria USB",
                                        "Open Import when a USB drive is connected"))
        self.open_on_usb.setChecked(drive_watch.enabled(settings))
        self.open_on_usb.toggled.connect(lambda on: self._save(**{drive_watch.SETTING: on}))
        lay.addWidget(self.open_on_usb)
        lay.addWidget(self._note(tr(
            "También tarjetas y discos externos con tomas FITS (ASIAIR, Stellavita u otros). No importa nada por sí solo.",
            "Cards and external disks with FITS frames too (ASIAIR, Stellavita or others). Nothing is imported by itself.")))
        lay.addSpacing(12)
        form = QFormLayout()
        self.gap_days = QSpinBox()
        self.gap_days.setRange(1, 365)
        self.gap_days.setValue(im.WARN_GAP_DAYS)
        self.gap_days.setSuffix(tr(" días", " days"))
        self.gap_days.valueChanged.connect(lambda v: self._save(import_gap_days=v))
        form.addRow(tr("Avisar si las noches se alejan de la sesión más de",
                       "Warn if the nights are further from the session than"), self.gap_days)
        self.focal = QSpinBox()
        self.focal.setRange(1, 50)
        self.focal.setValue(round(im.WARN_FOCAL * 100))
        self.focal.setSuffix(" %")
        self.focal.valueChanged.connect(lambda v: self._save(import_focal_percent=v))
        form.addRow(tr("Avisar si la focal difiere de la sesión más de",
                       "Warn if the focal length differs from the session by more than"), self.focal)
        self.recent = QSpinBox()
        self.recent.setRange(1, 10)
        self.recent.setValue(cat.RECENT_SESSIONS)
        self.recent.valueChanged.connect(lambda v: self._save(import_recent_sessions=v))
        form.addRow(tr("Sesiones recientes de cada cámara que se leen al importar",
                       "Newest sessions of each camera read when importing"), self.recent)
        lay.addLayout(form)
        lay.addWidget(self._note(tr(
            "Afectan a los avisos al importar a una sesión que ya existe.",
            "They affect the warnings when importing into an existing session.")))
        lay.addWidget(self._note(tr(
            "Las sesiones más antiguas solo se leen si sus fechas quedan cerca de las noches que importas; lo ya leído se recuerda.",
            "Older sessions are only read when their dates are close to the nights you import; what was read is remembered.")))
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ equipo #
    def _equipment_page(self, _settings: dict) -> QWidget:
        page, lay = self._page(tr("Equipo", "Equipment"))
        self.equipment = QTreeWidget()
        self.equipment.setColumnCount(2)
        self.equipment.setHeaderLabels([tr("Nombre", "Name"), tr("Focal / factor", "Focal length / factor")])
        self.equipment.setSelectionMode(QAbstractItemView.SingleSelection)
        self.equipment.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.equipment.header().setStretchLastSection(False)
        lay.addWidget(self.equipment, 1)
        self.equipment_buttons = [
            self._button(tr("Añadir telescopio / lente…", "Add telescope / lens…"), lambda: self.add_equipment(False)),
            self._button(tr("Añadir reductor…", "Add reducer…"), lambda: self.add_equipment(True)),
            self._button(tr("Cambiar focal / factor…", "Change focal length / factor…"), self.edit_equipment),
            self._button(tr("Quitar", "Remove"), self.remove_equipment)]
        lay.addLayout(self._row(*self.equipment_buttons))
        lay.addWidget(self._note(tr("Las cámaras salen de las carpetas de la librería. No se puede quitar un equipo "
                                    "que use alguna sesión.", "Cameras come from the library folders. Equipment used "
                                    "by a session cannot be removed.")))
        self._fill_equipment()
        return page

    def _catalog(self) -> Optional["cat.Catalog"]:
        return cat.Catalog(self.base) if self.base is not None and self.base.is_dir() else None

    def _fill_equipment(self) -> None:
        self.equipment.clear()
        catalog = self._catalog()
        for button in self.equipment_buttons:
            button.setEnabled(catalog is not None)
        if catalog is None:
            return
        groups = ((tr("Telescopios / Lentes", "Telescopes / Lenses"), "tel",
                   [(t.name, f"{t.focal_mm:g} mm", t.slug) for t in catalog.telescopes()]),
                  (tr("Reductores", "Reducers"), "red",
                   [(r.name, f"×{r.factor:g}", r.slug) for r in catalog.reducers()]),
                  (tr("Cámaras", "Cameras"), "cam",
                   [(p.name, "", p.name) for p in cat.camera_dirs(self.base)]))
        for title, kind, rows in groups:
            top = QTreeWidgetItem(self.equipment, [title])
            top.setFlags(Qt.ItemIsEnabled)
            for name, value, slug in rows:
                item = QTreeWidgetItem(top, [name, value])
                item.setData(0, SLUG_ROLE, (kind, slug))
            top.setExpanded(True)

    def _selected_equipment(self) -> tuple:
        items = self.equipment.selectedItems()
        data = items[0].data(0, SLUG_ROLE) if items else None
        return (data[0], data[1], items[0].text(0)) if data else (None, None, "")

    def equipment_dialog(self, reducer: bool) -> EquipmentDialog:
        return EquipmentDialog(self, reducer)

    def add_equipment(self, reducer: bool) -> None:
        catalog = self._catalog()
        dlg = self.equipment_dialog(reducer)
        if catalog is None or not dlg.exec():
            return
        try:
            (catalog.add_reducer if reducer else catalog.add_telescope)(dlg.name.text(), dlg.value.value())
        except ValueError:
            QMessageBox.warning(self, self.windowTitle(), tr("Ese nombre no es válido.", "That name is not valid."))
        self._fill_equipment()

    def edit_equipment(self) -> None:
        kind, _slug, name = self._selected_equipment()
        catalog = self._catalog()
        if kind not in ("tel", "red") or catalog is None:
            return
        reducer = kind == "red"
        current = next((r.factor for r in catalog.reducers() if r.name == name), 0.8) if reducer else \
            next((t.focal_mm for t in catalog.telescopes() if t.name == name), 0.0)
        value, ok = QInputDialog.getDouble(self, self.windowTitle(), name, current,
                                           0.2 if reducer else 1, 5.0 if reducer else 20000, 3 if reducer else 0)
        if ok:
            (catalog.add_reducer if reducer else catalog.add_telescope)(name, value)
            self._fill_equipment()

    def remove_equipment(self) -> None:
        kind, slug, name = self._selected_equipment()
        catalog = self._catalog()
        if kind not in ("tel", "red") or catalog is None:
            return
        used = [s for s in cat.find_sessions(self.base) if slug == (s.telescope if kind == "tel" else s.reducer)]
        if used:
            QMessageBox.information(self, self.windowTitle(), tr(
                "«{n}» no se puede quitar: lo usan estas sesiones:\n{s}", "“{n}” cannot be removed: these sessions "
                "use it:\n{s}", n=name, s="\n".join(f"{s.camera} / {st.with_year(s.name, s.year)}" for s in used[:8])))
            return
        if self.confirm(tr("¿Quitar «{n}» del catálogo?", "Remove “{n}” from the catalog?", n=name)):
            catalog.remove_equipment(slug, kind == "red")
            self._fill_equipment()

    def confirm(self, text: str) -> bool:
        return QMessageBox.question(self, self.windowTitle(), text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    # ----------------------------------------------------------- rechazo #
    def _rejection_page(self, _settings: dict) -> QWidget:
        page, lay = self._page(tr("Rechazo", "Rejection"))
        form = QFormLayout()
        self.level = QComboBox()
        self.level.addItems(rj.level_names())
        self.level.setCurrentIndex(rj.user_level)
        form.addRow(tr("Nivel por defecto", "Default level"), self.level)
        lay.addLayout(form)
        self.level_help = self._note(rj.level_help()[rj.user_level])
        lay.addWidget(self.level_help)
        self.level.currentIndexChanged.connect(self._on_level)
        lay.addSpacing(12)
        lay.addWidget(self._note(tr(
            "Vale para los objetos que todavía no tienen análisis ni marcas; los demás conservan su nivel. Los "
            "umbrales de cada filtro se ajustan por objeto en el panel de rechazo del Analizador.",
            "It applies to targets without analysis or marks yet; the others keep their level. The thresholds of "
            "each filter are adjusted per target in the Analyzer's rejection panel.")))
        lay.addStretch(1)
        return page

    def _on_level(self, level: int) -> None:
        self._save(rejection_level=level)
        self.level_help.setText(rj.level_help()[level])

    # -------------------------------------------------------- apariencia #
    def _appearance_page(self, settings: dict) -> QWidget:
        page, lay = self._page(tr("Apariencia", "Appearance"))
        form = QFormLayout()
        self.lang = QComboBox()
        for code, name in i18n.LANGUAGES.items():
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(max(self.lang.findData(i18n.language()), 0))
        self.lang.activated.connect(lambda _i: self._on_language())
        form.addRow(tr("Idioma", "Language"), self.lang)
        self.theme = QComboBox()
        for key, name in themes.names().items():
            self.theme.addItem(name, key)
        self.theme.setCurrentIndex(max(self.theme.findData(themes.theme_id(settings)), 0))
        self.theme.activated.connect(lambda _i: self.set_theme(self.theme.currentData()))
        form.addRow(tr("Tema de color", "Color theme"), self.theme)
        self.color_buttons: dict = {}
        for key, name in color_names().items():
            button = self._button("", lambda k=key: self.choose_color(k))
            button.setFixedWidth(130)
            self.color_buttons[key] = button
            form.addRow(name, button)
        red = QLabel("rejected  ·  " + tr("siempre en rojo", "always red"))
        red.setStyleSheet(f"color: {M.BAD_TEXT}; font-weight: 600;")
        form.addRow("", red)
        lay.addLayout(form)
        lay.addLayout(self._row(self._button(tr("Volver a los colores del tema", "Back to the theme's colors"),
                                             lambda: self.set_theme(self.theme.currentData()))))
        lay.addStretch(1)
        self._paint_swatches()
        return page

    def _on_language(self) -> None:
        code = self.lang.currentData()
        if code != i18n.language():
            M.save_settings(language=code)
            self.language = code
            self.accept()                      # la ventana se reconstruye en el idioma nuevo

    def set_theme(self, key: str) -> None:
        """Elige el tema (y descarta los colores cambiados a mano)."""
        self._save(theme=key, theme_colors={})
        self._apply_colors()

    def pick_color(self, current: str, title: str) -> Optional[str]:
        color = QColorDialog.getColor(QColor(current), self, title)
        return color.name() if color.isValid() else None

    def choose_color(self, key: str) -> None:
        settings = M.load_settings()
        color = self.pick_color(themes.colors(settings)[key], color_names()[key])
        if color:
            self._save(theme_colors=dict(themes.custom_colors(settings), **{key: color}))
            self._apply_colors()

    def _apply_colors(self) -> None:
        self.window_.apply_colors()
        self._paint_swatches()

    def _paint_swatches(self) -> None:
        colors = themes.colors(M.load_settings())
        for key, button in self.color_buttons.items():
            value = colors[key]
            ink = "#000000" if QColor(value).lightness() > 140 else "#ffffff"
            button.setText(value)
            button.setStyleSheet(f"background: {value}; color: {ink};")

    # ----------------------------------------------------------- borrado #
    def _deletion_page(self, settings: dict) -> QWidget:
        page, lay = self._page(tr("Borrado", "Deletion"))
        lay.addWidget(self._note(tr(
            "Borrar siempre pide confirmación y envía a la Papelera del sistema. Si la unidad no tiene Papelera (red, "
            "extraíble, desactivada o demasiado pequeña), no se borra nada.",
            "Deleting always asks for confirmation and sends to the system Trash. If the drive has no Trash (network, "
            "removable, turned off or too small), nothing is deleted.")))
        self.enter_confirms = QCheckBox(tr("En la confirmación, Enter envía los archivos sueltos a la Papelera",
                                           "In the confirmation, Enter sends loose files to the Trash"))
        self.enter_confirms.setChecked(bool(settings.get("delete_enter_confirms", True)))
        self.enter_confirms.toggled.connect(lambda on: self._save(delete_enter_confirms=on))
        lay.addWidget(self.enter_confirms)
        lay.addWidget(self._note(tr("Desactivado, el botón por defecto es Cancelar. Con carpetas siempre lo es.",
                                    "When off, the default button is Cancel. With folders it always is.")))
        lay.addStretch(1)
        return page

    # ----------------------------------------------------- mantenimiento #
    def _maintenance_page(self, _settings: dict) -> QWidget:
        page, lay = self._page(tr("Mantenimiento", "Maintenance"))
        chosen = self.window_.selected_paths()
        self.btn_organize = self._button(M.ORGANIZE_TEXT, self.organize)
        self.btn_organize.setEnabled(bool(chosen))
        lay.addLayout(self._row(self.btn_organize))
        lay.addWidget(self._note(
            tr("Pone las tomas de lo seleccionado en la Biblioteca en light/<FILTRO>/ y rejected/, con resumen antes "
               "de mover. Seleccionado: {s}.", "Puts the frames of what is selected in the Library into "
               "light/<FILTER>/ and rejected/, with a summary before moving. Selected: {s}.",
               s=", ".join(Path(p).name for p in chosen[:6])) if chosen else
            tr("Selecciona antes en la Biblioteca los objetos o carpetas a organizar.",
               "First select in the Library the targets or folders to organize.")))
        lay.addSpacing(8)
        for text, note, action in (
                (tr("Acortar los nombres de sesión…", "Shorten the session names…"),
                 tr("Deja en las carpetas Session_… solo mes y día, con la lista delante antes de cambiar nada.",
                    "Keeps only month and day in the Session_… folders, showing the list before changing anything."),
                 self.rename_sessions),
                (tr("Reescanear la librería", "Rescan the library"),
                 tr("Vuelve a leer todas las carpetas.", "Reads all folders again."), self.rescan),
                (tr("Limpiar la caché de lectura", "Clear the reading cache"),
                 tr("Olvida los encabezados ya leídos y reescanea. No borra análisis ni marcas.",
                    "Forgets the headers already read and rescans. It deletes no analysis or marks."), self.clear_cache),
                (tr("Abrir el registro de errores", "Open the error log"),
                 tr("Errores inesperados de la app, para informar de un fallo.",
                    "Unexpected errors of the app, to report a problem."), self.open_log)):
            lay.addLayout(self._row(self._button(text, action)))
            lay.addWidget(self._note(note))
            lay.addSpacing(8)
        lay.addStretch(1)
        return page

    def organize(self) -> None:
        self.accept()
        self.window_.organize_selected()

    def rename_sessions(self) -> None:
        self.accept()
        self.window_.rename_sessions()

    def rescan(self) -> None:
        self.accept()
        self.window_.rescan()

    def clear_cache(self) -> None:
        self.window_._columns.clear()
        self.rescan()

    def open_log(self) -> None:
        if error_log.path is None or not error_log.path.is_file():
            QMessageBox.information(self, self.windowTitle(), tr("No se ha registrado ningún error.",
                                                                 "No error has been recorded."))
            return
        self._open_folder(error_log.path)
