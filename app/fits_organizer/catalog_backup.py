"""
catalog_backup.py
=================

Dónde vive ``library.db``, sus respaldos y su recuperación. Sin Qt.

    <librería>/_catalog/library.db
    <librería>/_catalog/backups/library_AAAA-MM-DD_HHMM.db
    <MIRROR_ROOT>/<nombre de la librería>/library_AAAA-MM-DD_HHMM.db     segunda copia, junto a la app

Las copias se hacen con la API de respaldo de SQLite (copia consistente). Solo se copia si el contenido cambió
desde la última, como mucho una por hora. Se conservan las ``KEEP_RECENT`` más recientes y la última de cada uno
de los últimos ``KEEP_DAYS`` días.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import disk_names as dn

CATALOG_DIR = dn.CATALOG
BACKUPS_DIR = "backups"
DB_NAME = "library.db"
KEEP_RECENT = 10
KEEP_DAYS = 7
MIN_INTERVAL = timedelta(hours=1)
OK, MISSING, CORRUPT, BUSY = "ok", "missing", "corrupt", "busy"
RESTORED, REBUILT = "restored", "rebuilt"

# Carpeta de las segundas copias. La pone la app al arrancar (junto a ella); sin ella no hay segunda copia.
MIRROR_ROOT: Optional[Path] = None
notices: list = []                 # [(RESTORED | REBUILT, detalle)] pendientes de avisar al usuario

_NAME_RE = re.compile(r"^library_(\d{4}-\d{2}-\d{2}_\d{4})\.db$")
_STAMP = "%Y-%m-%d_%H%M"
_TABLES = {"telescopes", "reducers", "sessions"}      # i18n: ok
_EQUIPMENT = ("cameras", "telescopes", "reducers", "trains", "aliases", "alias_folders")


@dataclass
class Backup:
    path: Path
    when: datetime
    mirror: bool                   # copia que está junto a la app


# --------------------------------------------------------------------------- #
# Rutas y migración
# --------------------------------------------------------------------------- #

def catalog_dir(root: Path) -> Path:
    """``_catalog/``; la de nombre antiguo solo mientras no se haya podido renombrar."""
    new, old = Path(root) / CATALOG_DIR, Path(root) / dn.LEGACY_CATALOG
    return old if old.is_dir() and not new.exists() else new


def backups_dir(root: Path) -> Path:
    return catalog_dir(root) / BACKUPS_DIR


def mirror_dir(root: Path) -> Optional[Path]:
    if MIRROR_ROOT is None:
        return None
    root = Path(os.path.abspath(root))
    # Un disco entero (D:\) no tiene nombre de carpeta
    name = root.name or "drive_" + re.sub(r"[^A-Za-z0-9]+", "", root.anchor)
    return Path(MIRROR_ROOT) / name


def _remove_sidecars(path: Path) -> None:
    for suffix in ("-journal", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            os.remove(str(path) + suffix)


def _migrate_folder(root: Path, report: "dn.Report") -> None:
    """``_catalogo/`` → ``_catalog/``. Si ya están las dos, se juntan: los equipos de la antigua se añaden al
    ``library.db`` nuevo, ese archivo antiguo se guarda aparte y los respaldos se reúnen."""
    old, new = root / dn.LEGACY_CATALOG, root / CATALOG_DIR
    if not old.is_dir():
        return
    old_db, new_db = old / DB_NAME, new / DB_NAME
    try:
        if old_db.is_file() and check(old_db) == BUSY:
            return                                                  # la usa alguien: otra vez será
        if old_db.is_file() and new_db.is_file():
            if check(old_db) == OK and check(new_db) == OK:
                _merge_equipment(old_db, new_db)
            os.replace(old_db, new / f"library_root_{time.time_ns()}.db")
    except (OSError, sqlite3.Error) as exc:
        report.failed.append((str(old), str(exc)))
        return
    dn.move_dir(old, new, report, root)


def migrate(root: Path, report: Optional["dn.Report"] = None) -> Path:
    """Lleva el catálogo de versiones anteriores a ``_catalog/`` (desde ``_catalogo/`` o desde la raíz de la
    librería). Devuelve la ruta a usar.

    Si ya hay uno y además aparece otro en la raíz (lo recreó una versión anterior), sus equipos se añaden al actual
    y el archivo se guarda aparte. Si no se puede mover, se sigue usando donde está."""
    root = Path(root)
    report = report if report is not None else dn.Report()
    _migrate_folder(root, report)
    dn.rename_files(catalog_dir(root), report)
    dn.rename_files(backups_dir(root), report)
    old, new = root / DB_NAME, catalog_dir(root) / DB_NAME
    if not old.is_file():
        return new
    try:
        if check(old) == BUSY:
            return new if new.is_file() else old
        new.parent.mkdir(exist_ok=True)
        if not new.exists():
            os.replace(old, new)
        else:
            if check(old) == OK and check(new) == OK:
                _merge_equipment(old, new)
            os.replace(old, new.parent / f"library_root_{int(time.time())}.db")
    except (OSError, sqlite3.Error):
        return new if new.is_file() else old
    return new


def _merge_equipment(source: Path, target: Path) -> None:
    with contextlib.closing(sqlite3.connect(target, timeout=10)) as con:
        con.execute("ATTACH DATABASE ? AS old", (str(source),))              # i18n: ok
        have = {r[0] for r in con.execute("SELECT name FROM old.sqlite_master WHERE type = 'table'")}  # i18n: ok
        with con:
            for table in _EQUIPMENT:
                if table in have:
                    con.execute(f"INSERT OR IGNORE INTO {table} SELECT * FROM old.{table}")     # i18n: ok


# --------------------------------------------------------------------------- #
# Estado
# --------------------------------------------------------------------------- #

def check(path: Path) -> str:
    """¿Se puede usar esa base? ``BUSY`` = no se pudo comprobar (bloqueada, sin acceso): no se toca."""
    path = Path(path)
    try:
        if not path.is_file():
            return MISSING
        if path.stat().st_size == 0:
            return CORRUPT
        with contextlib.closing(sqlite3.connect(path, timeout=5)) as con:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":      # i18n: ok
                return CORRUPT
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}  # i18n: ok
    except sqlite3.OperationalError:
        return BUSY
    except sqlite3.DatabaseError:
        return CORRUPT
    except OSError:
        return BUSY
    return OK if _TABLES <= tables else CORRUPT


# --------------------------------------------------------------------------- #
# Respaldos
# --------------------------------------------------------------------------- #

def _copy_db(source: Path, dest: Path) -> None:
    """Copia consistente con la API de respaldo de SQLite, escrita aparte y renombrada al terminar."""
    tmp = dest.with_name(dest.name + ".tmp")
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    with contextlib.closing(sqlite3.connect(source, timeout=10)) as src, \
            contextlib.closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
    os.replace(tmp, dest)


def _digest(path: Path) -> str:
    """Huella del contenido (no de los bytes: reindexar reescribe las mismas filas)."""
    h = hashlib.sha256()
    with contextlib.closing(sqlite3.connect(path, timeout=10)) as con:
        for line in con.iterdump():
            h.update(line.encode("utf-8", "replace"))
    return h.hexdigest()


def _in_folder(folder: Path, mirror: bool) -> list:
    out = []
    try:
        for p in Path(folder).iterdir():
            m = _NAME_RE.match(p.name)
            if m and p.is_file():
                try:
                    out.append(Backup(p, datetime.strptime(m.group(1), _STAMP), mirror))
                except ValueError:
                    continue
    except OSError:
        return []
    return sorted(out, key=lambda b: b.when, reverse=True)


def list_backups(root: Path) -> list:
    """Copias de la librería y de junto a la app, de la más reciente a la más antigua."""
    found = _in_folder(backups_dir(root), False)
    mirror = mirror_dir(root)
    if mirror is not None:
        found += _in_folder(mirror, True)
    return sorted(found, key=lambda b: (b.when, not b.mirror), reverse=True)


def to_remove(found: list, now: datetime) -> list:
    """De las copias ``found`` (una sola carpeta), las que sobran."""
    ordered = sorted(found, key=lambda b: b.when, reverse=True)
    keep = {b.path for b in ordered[:KEEP_RECENT]}
    for back in range(KEEP_DAYS):
        day = (now - timedelta(days=back)).date()
        last = next((b for b in ordered if b.when.date() == day), None)
        if last is not None:
            keep.add(last.path)
    return [b for b in ordered if b.path not in keep]


def _backup_into(db: Path, folder: Path, digest: str, now: datetime, force: bool = False) -> Optional[Path]:
    found = _in_folder(folder, False)
    if found and not force:
        last = found[0]
        if timedelta(0) <= now - last.when < MIN_INTERVAL:
            return None
        if check(last.path) == OK and _digest(last.path) == digest:
            return None
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"library_{now.strftime(_STAMP)}.db"
    _copy_db(db, dest)
    for old in to_remove(_in_folder(folder, False), now):
        with contextlib.suppress(OSError):
            os.remove(old.path)
    return dest


def backup(root: Path, now: Optional[datetime] = None, force: bool = False) -> list:
    """Respalda el catálogo de ``root`` en la librería y junto a la app. Devuelve las copias creadas.

    Con ``force`` («Respaldar ahora») copia aunque no haya cambios ni haya pasado una hora.

    No hace nada (sin error) si la librería no está (disco desconectado) o la base no está sana: una base dañada
    nunca desplaza a las copias buenas."""
    root = Path(root)
    now = now or datetime.now()
    db = catalog_dir(root) / DB_NAME
    made = []
    try:
        if not root.is_dir() or check(db) != OK:
            return made
        digest = _digest(db)
    except (OSError, sqlite3.Error):
        return made
    for folder in (backups_dir(root), mirror_dir(root)):
        if folder is None:
            continue
        try:
            dest = _backup_into(db, folder, digest, now, force)
        except (OSError, sqlite3.Error):
            continue                      # una carpeta sin permiso o llena no impide la otra copia
        if dest is not None:
            made.append(dest)
    return made


# --------------------------------------------------------------------------- #
# Restaurar
# --------------------------------------------------------------------------- #

def restore(root: Path, source: Path) -> Optional[Path]:
    """Pone la copia ``source`` como catálogo. La base actual, si la hay, se guarda aparte (no se pierde).

    Devuelve dónde quedó la base anterior (``None`` si no había)."""
    if check(source) != OK:
        raise sqlite3.DatabaseError("backup")
    db = migrate(Path(root))
    db.parent.mkdir(exist_ok=True)
    kept = None
    if db.is_file():
        kept = db.parent / f"library_before_restore_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db"
        shutil.copy2(db, kept)
    _remove_sidecars(db)
    _copy_db(Path(source), db)
    return kept


def recover(root: Path, has_content: bool = False) -> Optional[str]:
    """Si el catálogo falta o no abre, restaura la copia más reciente que sí abra.

    Una base que falta solo se da por perdida si la librería ya tenía ``_catalog/``, o si tiene sesiones
    (``has_content``) y hay copias junto a la app: una librería que nunca tuvo catálogo no avisa.
    Devuelve ``RESTORED``, ``REBUILT`` (no había copia válida: se reconstruye reescaneando) o ``None``, y lo anota
    en ``notices``."""
    root = Path(root)
    db = migrate(root)
    state = check(db)
    if state in (OK, BUSY):
        return None
    if state == MISSING and not catalog_dir(root).is_dir() and not (has_content and list_backups(root)):
        return None
    if state == CORRUPT:
        os.replace(db, db.with_name(f"{DB_NAME}.corrupt-{int(time.time())}"))
        _remove_sidecars(db)
    for candidate in list_backups(root):
        if check(candidate.path) == OK:
            db.parent.mkdir(exist_ok=True)
            _copy_db(candidate.path, db)
            notices.append((RESTORED, candidate.path.name))
            return RESTORED
    notices.append((REBUILT, ""))
    return REBUILT
