"""
aliases.py
==========

**Alias de objeto**: el nombre que el usuario quiere para la carpeta de un objeto (``IC1805`` → ``Corazon``). Sin Qt.

La relación ``ID → alias`` se guarda en ``library.db`` (tabla ``aliases``, se respalda con ella) y vale para toda la
librería: renombrar cambia la carpeta del objeto en **todas** sus sesiones, e Importar sigue mandando las tomas de ese
ID a la carpeta con el alias. El ID es el que sale de los archivos (``importer.normalize_object``).

Los nombres **pueden repetirse** entre sesiones (dos objetos con el mismo alias, o un alias igual a la designación de
otro objeto); solo no puede haber dos carpetas con el mismo nombre en una sesión. Por eso la tabla ``alias_folders``
anota de qué ID es cada carpeta (ver ``Book.id_of``).

Renombrar es todo o nada: primero se comprueban todos los destinos; si algo falla a medias, se deshace.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import catalog as cat
from . import folder_move as fm
from . import importer as im
from . import object_names as on
from . import structure as st
from .i18n import tr

MAX_LENGTH = 80
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
# nombres que la app usa para otras cosas: un objeto llamado así se confundiría con ellas
_RESERVED = {n.lower() for n in (*st.OBJECT_SUBDIRS, *st.SESSION_CALIB_DIRS, *st.SESSION_RESULT_DIRS,
                                 *st.MASTER_DIRS, "organized", "previews")} | im.GENERIC_DIRS


@dataclass
class Book:
    """Los alias de una librería."""
    base: Path
    names: dict = field(default_factory=dict)       # ID → alias
    folders: dict = field(default_factory=dict)     # carpeta relativa (sin mayúsculas) → ID

    def key(self, folder: Path) -> str:
        return Path(folder).relative_to(self.base).as_posix().casefold()

    def id_of(self, folder: Path) -> str:
        """ID del objeto de una carpeta: el anotado; si no hay nota y el nombre es el alias de un solo objeto (y no
        una designación de catálogo), ese; si no, el propio nombre normalizado."""
        folder = Path(folder)
        try:
            ident = self.folders.get(self.key(folder))
        except ValueError:
            ident = None
        if ident:
            return ident
        low = folder.name.casefold()
        owners = [i for i, a in self.names.items() if a.casefold() == low]
        if len(owners) == 1 and not im._CATALOG_RE.match(folder.name):
            return owners[0]
        head = folder.name.split(" [", 1)[0]
        if head != folder.name and on.is_auto(head, folder.name):        # «M33 [Triangulum Galaxy]»
            return head
        return im.normalize_object(folder.name) or folder.name


def load(base: Path) -> Book:
    catalog = cat.Catalog(base)
    return Book(Path(base), catalog.aliases(),
                {path.casefold(): ident for path, ident in catalog.alias_folders().items()})


def object_folders(base: Path) -> list[Path]:
    """Carpetas de objeto de la librería: las de cada sesión y las de la disposición anterior (en la raíz)."""
    out: list[Path] = []
    cameras = cat.camera_dirs(base)
    for camera in cameras:
        for year in cat._subdirs(camera):
            if not st.is_year(year.name):
                continue
            for session in cat._subdirs(year):
                if st.parse_session_name(session.name):
                    out += [c for c in cat._subdirs(session)
                            if c.name not in st.SESSION_CALIB_DIRS and c.name.lower() not in st.SESSION_RESULT_DIRS]
    out += [p for p in cat._subdirs(base) if p not in cameras and not p.name.startswith("_")]
    return out


@dataclass
class RenamePlan:
    base: Path
    object_id: str
    name: str                                         # alias nuevo
    renames: list = field(default_factory=list)       # [(carpeta actual, carpeta nueva)]
    errors: list = field(default_factory=list)        # textos: si hay alguno no se renombra nada

    @property
    def ok(self) -> bool:
        return not self.errors


def _name_error(name: str) -> str:
    if not name:
        return tr("Escribe un nombre.", "Type a name.")
    if _INVALID.search(name):
        return tr('El nombre no puede llevar estos caracteres: < > : " / \\ | ? *',
                  'The name cannot contain these characters: < > : " / \\ | ? *')
    if len(name) > MAX_LENGTH:
        return tr("El nombre es demasiado largo (máximo {n} caracteres).",
                  "The name is too long (at most {n} characters).", n=MAX_LENGTH)
    if name.startswith((".", "_", "$")) or name.endswith("."):
        return tr("El nombre no puede empezar por «.», «_» o «$», ni acabar en punto.",
                  "The name cannot start with “.”, “_” or “$”, nor end with a dot.")
    if name.split(".")[0].strip().lower() in _DEVICES:
        return tr("Windows reserva ese nombre.", "Windows reserves that name.")
    if name.lower() in _RESERVED or im.strip_angle(name) != name:
        return tr("La app usa ese nombre para otra cosa (carpetas de tomas, calibración o ángulo de cámara).",
                  "The app uses that name for something else (frame or calibration folders, or camera angle).")
    return ""


def plan_rename(base: Path, folder: Path, name: str) -> RenamePlan:
    """Qué carpetas se renombrarían al poner ``name`` como alias del objeto de ``folder``. No modifica nada."""
    base, folder = Path(base), Path(folder)
    book = load(base)
    ident = book.id_of(folder)
    name = str(name or "").strip()
    plan = RenamePlan(base, ident, name)
    error = _name_error(name)
    if error:
        plan.errors.append(error)
        return plan
    mine = [f for f in object_folders(base) if f == folder or (im.strip_angle(f.name) == f.name
                                                               and book.id_of(f) == ident)]
    taken: set = set()
    for old in mine:
        new = old.with_name(name)
        if old.name == name:
            continue
        where = new.relative_to(base).as_posix()
        if os.path.normcase(str(new)) in taken or (new.exists() and not os.path.samefile(old, new)):
            plan.errors.append(tr("Ya existe la carpeta {p} en esa sesión.",
                                  "The folder {p} already exists in that session.", p=where))
            continue
        taken.add(os.path.normcase(str(new)))
        plan.renames.append((old, new))
    return plan


def _remember(plan: RenamePlan, done: list) -> None:
    """Guarda el alias y de qué objeto es cada carpeta que ahora lleva ese nombre."""
    base, ident = plan.base, plan.object_id
    book = load(base)
    renamed = {new for _old, new in done}
    low = plan.name.casefold()
    # las que ya se llamaban así y son de otro objeto: se anota el suyo para no confundirlas con este
    others = {f: book.id_of(f) for f in object_folders(base) if f not in renamed and f.name.casefold() == low}
    catalog = cat.Catalog(base)
    catalog.rename_objects([(old.relative_to(base).as_posix(), new.relative_to(base).as_posix()) for old, new in done])
    catalog.set_alias(ident, plan.name if plan.name != ident else None)
    for old, new in done:
        catalog.set_alias_folder(old.relative_to(base).as_posix(), None)
        catalog.set_alias_folder(new.relative_to(base).as_posix(), ident if plan.name != ident else None)
    for folder, other in others.items():
        catalog.set_alias_folder(folder.relative_to(base).as_posix(), other)


def _rename_error(folder: Path, exc: OSError) -> str:
    """El fallo de un renombrado, diciendo qué programa tiene la carpeta en uso si se puede saber."""
    programs = fm.blockers(folder) if isinstance(exc, PermissionError) else []
    if programs:
        names = [tr("el Explorador de Windows", "Windows Explorer") if p.lower() == "explorer.exe" else p
                 for p in programs]
        return tr("No se pudo renombrar {p}: la está usando {w}. Cierra esas ventanas o programas y vuelve a "
                  "intentarlo.", "Could not rename {p}: it is being used by {w}. Close those windows or programs and "
                  "try again.", p=folder, w=", ".join(names))
    return tr("No se pudo renombrar {p}: {e}", "Could not rename {p}: {e}", p=folder, e=exc)


def apply_rename(plan: RenamePlan) -> list[str]:
    """Renombra las carpetas y guarda el alias. Devuelve los errores; si los hay, no queda nada cambiado."""
    if not plan.ok:
        return list(plan.errors)
    done: list = []

    def undo() -> list[str]:
        failed = []
        for old, new in reversed(done):
            try:
                fm.rename(new, old)
            except OSError as exc:
                failed.append(f"{new}: {exc}")
        return failed

    for old, new in plan.renames:
        try:
            fm.rename(old, new)
        except OSError as exc:
            return [_rename_error(old, exc)] + undo()
        done.append((old, new))
    try:
        _remember(plan, done)
    except (OSError, sqlite3.Error) as exc:
        return [tr("No se pudo guardar el alias: {e}", "Could not save the alias: {e}", e=exc)] + undo()
    return []


def plan_catalog_names(base: Path) -> tuple[list, int]:
    """Renombrados a «M33 [Nombre]» (idioma actual) de los objetos de catálogo. No modifica nada.

    Solo carpetas que se llaman como el ID (``M33``, ``M 33``) o con el nombre de catálogo en el otro idioma; un alias
    del usuario (o una carpeta con otro nombre) deja ese objeto en paz. Devuelve (planes sin errores, objetos que no
    se pudieron planear: ya existe la carpeta, etc.). Vacío con el ajuste apagado."""
    if not on.ENABLED:
        return [], 0
    base = Path(base)
    book = load(base)
    by_id: dict = {}
    for folder in object_folders(base):
        if im.strip_angle(folder.name) != folder.name:
            continue
        by_id.setdefault(book.id_of(folder), []).append(folder)
    plans: list = []
    skipped = 0
    for ident, folders in sorted(by_id.items()):
        target = on.display_name(ident)
        if target is None:
            continue
        alias = book.names.get(ident)
        if alias and not on.is_auto(ident, alias):
            continue
        if any(im.normalize_object(f.name) != ident and not on.is_auto(ident, f.name) for f in folders):
            continue
        todo = [f for f in folders if f.name != target]
        if not todo:
            continue
        plan = plan_rename(base, todo[0], target)
        if plan.ok and plan.renames:
            plans.append(plan)
        elif not plan.ok:
            skipped += 1
    return plans, skipped
