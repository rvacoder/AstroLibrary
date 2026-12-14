"""
session_rename.py
=================

Quita el año del nombre de las carpetas de sesión, que ya está en la carpeta que las contiene
(``2026/Session_2026-01-04_RC8`` o ``Session_20260104_RC8`` → ``Session_0104_RC8``). Sin Qt.

Solo se ejecuta cuando el usuario lo confirma. Antes se respalda ``library.db``; nunca se sobrescribe nada (si dos
quedarían igual, la segunda lleva ``-2``); si una carpeta no se deja renombrar, las ya renombradas vuelven a su
nombre. Lo que los objetos guardan en su JSON son rutas relativas a su propia carpeta, así que no cambia; las que
nombran la sesión (``library.db``) se actualizan aquí y las de los ajustes, con ``remap``. Un registro en
``_catalog/`` permite terminar el trabajo si la app se cierra a medias.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import catalog as cat
from . import catalog_backup as bk
from . import folder_move as fm
from . import structure as st

PENDING = "session_rename_pending.json"


@dataclass
class Plan:
    base: Path
    renames: list = field(default_factory=list)      # [(carpeta actual, carpeta nueva)]
    suffixed: list = field(default_factory=list)     # los de ``renames`` que llevan -2, -3… para no coincidir
    skipped: list = field(default_factory=list)      # su nombre dice un año distinto al de su carpeta: no se tocan


@dataclass
class Result:
    renamed: list = field(default_factory=list)      # [(carpeta anterior, carpeta nueva)]
    error: str = ""                                   # si hay texto, no ha cambiado nada
    log: str = ""                                     # registro con los nombres anteriores


def plan(base: Path) -> Plan:
    """Sesiones con el año en el nombre. Solo lee."""
    result = Plan(Path(base))
    for camera in cat.camera_dirs(result.base):
        for year in cat._subdirs(camera):
            if not st.is_year(year.name):
                continue
            taken = {p.name.casefold() for p in cat._subdirs(year)}
            for folder in cat._subdirs(year):
                if not st.is_long_session(folder.name):
                    continue
                date, name, reducer = st.parse_session_name(folder.name, year.name)
                if date[:4] != year.name:             # quitarlo perdería el dato
                    result.skipped.append(folder)
                    continue
                new, n = st.session_name(date, name, reducer), 1
                while new.casefold() in taken:
                    n += 1
                    new = st.session_name(date, f"{name}-{n}", reducer)
                taken.add(new.casefold())
                result.renames.append((folder, year / new))
                if n > 1:
                    result.suffixed.append((folder, year / new))
    return result


def _keep_telescope(job: Plan) -> None:
    """A las que llevan número se les apunta su telescopio: el nombre ya no lo dice."""
    catalog = cat.Catalog(job.base)
    known = {k.casefold() for k in catalog.session_scopes()}
    for old, _new in job.suffixed:
        rel = old.relative_to(job.base).as_posix()
        if rel.casefold() not in known:
            catalog.set_session_scope(rel, st.parse_session_name(old.name, old.parent.name)[1])


def remap(value, pairs: list):
    """``value`` (texto, lista o diccionario de ajustes) con las carpetas renombradas en sus rutas."""
    if isinstance(value, str):
        for old, new in pairs:
            for a, b in ((str(old), str(new)), (Path(old).as_posix(), Path(new).as_posix())):
                low, head = value.casefold(), a.casefold()
                if low == head or low.startswith((head + "/", head + "\\")):
                    return b + value[len(a):]
        return value
    if isinstance(value, list):
        return [remap(v, pairs) for v in value]
    if isinstance(value, dict):
        return {remap(k, pairs): remap(v, pairs) for k, v in value.items()}
    return value


def _relative(base: Path, pairs: list) -> list:
    return [(old.relative_to(base).as_posix(), new.relative_to(base).as_posix()) for old, new in pairs]


def _pending(base: Path) -> Path:
    return bk.catalog_dir(base) / PENDING


def execute(job: Plan) -> Result:
    result = Result()
    if not job.renames:
        return result
    pending = _pending(job.base)
    try:
        bk.backup(job.base, force=True)               # antes de tocar nada
        _keep_telescope(job)
        pending.parent.mkdir(exist_ok=True)
        pending.write_text(json.dumps(_relative(job.base, job.renames), ensure_ascii=False, indent=1),
                           encoding="utf-8")
    except (OSError, sqlite3.Error) as exc:
        result.error = str(exc)
        return result
    done: list = []
    try:
        for old, new in job.renames:
            if new.exists():
                raise OSError(f"{new.name}: ya existe / already exists")        # i18n: ok
            fm.rename(old, new)
            done.append((old, new))
        cat.Catalog(job.base).move_paths(_relative(job.base, done))
    except (OSError, sqlite3.Error) as exc:
        result.error = str(exc)
        for old, new in reversed(done):
            try:
                fm.rename(new, old)
            except OSError as undo:
                result.error += f"\n{new.name}: {undo}"
                result.renamed.append((old, new))
        if not result.renamed:
            pending.unlink(missing_ok=True)
        return result
    result.renamed = done
    log = pending.with_name(f"session_rename_{datetime.now():%Y%m%d_%H%M%S}.json")
    try:
        os.replace(pending, log)
        result.log = str(log)
    except OSError:
        pass
    return result


def resume(base: Path) -> list:
    """Si un renombrado se cortó a medias, pone ``library.db`` al día con las carpetas que sí cambiaron.
    Devuelve esas parejas ``(anterior, nueva)`` para actualizar también los ajustes."""
    base = Path(base)
    pending = _pending(base)
    if not pending.is_file():
        return []
    try:
        pairs = [(base / old, base / new) for old, new in json.loads(pending.read_text(encoding="utf-8"))]
        done = [(old, new) for old, new in pairs if new.is_dir() and not old.exists()]
        cat.Catalog(base).move_paths(_relative(base, done))
        os.replace(pending, pending.with_name(f"session_rename_{datetime.now():%Y%m%d_%H%M%S}.json"))
    except (OSError, sqlite3.Error, ValueError):
        return []
    return done
