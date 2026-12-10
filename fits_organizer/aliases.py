"""
aliases.py
==========

**Alias de objeto**: el nombre que el usuario quiere para la carpeta de un objeto (``IC1805`` → ``Corazon``). Sin Qt.

La relación ``ID → alias`` se guarda en ``library.db`` (tabla ``aliases``, se respalda con ella) y vale para toda la
librería: renombrar cambia la carpeta del objeto en **todas** sus sesiones, e Importar sigue mandando las tomas de ese
ID a la carpeta con el alias. El ID es el que sale de los archivos (``importer.normalize_object``).

Renombrar es todo o nada: primero se comprueban todos los destinos; si algo falla a medias, se deshace.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import catalog as cat
from . import import_log as il
from . import importer as im
from . import structure as st
from .i18n import tr

MAX_LENGTH = 80
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
# nombres que la app usa para otras cosas: un objeto llamado así se confundiría con ellas
_RESERVED = {n.lower() for n in (*st.OBJECT_SUBDIRS, *st.SESSION_CALIB_DIRS, *st.SESSION_RESULT_DIRS,
                                 st.MASTER_DIR, "organized", "previews")} | im.GENERIC_DIRS


def object_id(name: str, aliases: dict) -> str:
    """ID de objeto de un nombre: si es el alias de alguno, ese ID; si no, el propio nombre normalizado."""
    clean = im.normalize_object(name) or str(name)
    key = clean.casefold()
    for ident, alias in aliases.items():
        if (im.normalize_object(alias) or alias).casefold() == key:
            return ident
    return clean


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


def _name_error(name: str, ident: str) -> str:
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
    if im._CATALOG_RE.match(name) and im.normalize_object(name) != ident:
        return tr("«{n}» es la designación de otro objeto de catálogo.",
                  "“{n}” is the designation of another catalog object.", n=name)
    return ""


def plan_rename(base: Path, folder: Path, name: str) -> RenamePlan:
    """Qué carpetas se renombrarían al poner ``name`` como alias del objeto de ``folder``. No modifica nada."""
    base, folder = Path(base), Path(folder)
    aliases = cat.Catalog(base).aliases()
    ident = object_id(folder.name, aliases)
    name = str(name or "").strip()
    plan = RenamePlan(base, ident, name)
    error = _name_error(name, ident)
    if error:
        plan.errors.append(error)
        return plan
    key = (im.normalize_object(name) or name).casefold()
    folders = object_folders(base)
    mine = [f for f in folders if f == folder or (im.strip_angle(f.name) == f.name
                                                   and object_id(f.name, aliases) == ident)]
    if any(i != ident and (key == i.casefold() or key == (im.normalize_object(a) or a).casefold())
           for i, a in aliases.items()) \
            or any(f not in mine and object_id(f.name, aliases).casefold() == key for f in folders):
        plan.errors.append(tr("Ya hay otro objeto con el nombre «{n}».", "Another object is already called “{n}”.",
                              n=name))
        return plan
    taken: set = set()
    for old in mine:
        new = old.with_name(name)
        if old.name == name:
            continue
        where = new.relative_to(base).as_posix()
        if os.path.normcase(str(new)) in taken or (new.exists() and not os.path.samefile(old, new)):
            plan.errors.append(tr("Ya existe la carpeta {p}.", "The folder {p} already exists.", p=where))
            continue
        taken.add(os.path.normcase(str(new)))
        plan.renames.append((old, new))
    return plan


def apply_rename(plan: RenamePlan) -> list[str]:
    """Renombra las carpetas y guarda el alias. Devuelve los errores; si los hay, no queda nada cambiado."""
    if not plan.ok:
        return list(plan.errors)
    done: list = []

    def undo() -> list[str]:
        failed = []
        for old, new in reversed(done):
            try:
                os.rename(new, old)
            except OSError as exc:
                failed.append(f"{new}: {exc}")
        return failed

    for old, new in plan.renames:
        try:
            if new.exists() and not os.path.samefile(old, new):
                raise FileExistsError(str(new))
            os.rename(old, new)
        except OSError as exc:
            return [tr("No se pudo renombrar {p}: {e}", "Could not rename {p}: {e}", p=old, e=exc)] + undo()
        done.append((old, new))
    try:
        cat.Catalog(plan.base).set_alias(plan.object_id, plan.name if plan.name != plan.object_id else None)
    except (OSError, sqlite3.Error) as exc:
        return [tr("No se pudo guardar el alias: {e}", "Could not save the alias: {e}", e=exc)] + undo()
    try:                          # que «Deimportar» no devuelva nada a la carpeta con el nombre anterior
        il.rename_paths(plan.base, {old.relative_to(plan.base).as_posix(): new.relative_to(plan.base).as_posix()
                                    for old, new in done})
    except OSError:
        pass
    return []
