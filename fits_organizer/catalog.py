"""
catalog.py
==========

``<librería>/_catalog/library.db``: catálogo SQLite de cámaras, telescopios, reductores, sesiones y objetos. Sin Qt.

Es **solo un índice**: la verdad de cada toma sigue en el JSON de sesión de su objeto y la estructura sale de las
carpetas. ``refresh`` lo reconstruye reescaneando la librería; si se borra solo se pierden los nombres largos de los
equipos y las respuestas recordadas (los telescopios y reductores se recuperan de los nombres de las sesiones).
Por eso se respalda y se recupera (``catalog_backup.py``).
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import catalog_backup as bk
from . import structure as st
from .importer import is_fits_name, night_of, read_header

DB_NAME = bk.DB_NAME
FOCAL_TOLERANCE = 0.03          # FOCALLEN frente a focal del tubo × factor del reductor
REMEMBER_TOLERANCE = 0.02       # dos FOCALLEN que son «el mismo tren»

# i18n: off  (SQL)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (slug TEXT PRIMARY KEY, instrume TEXT);
CREATE TABLE IF NOT EXISTS telescopes (slug TEXT PRIMARY KEY, name TEXT, focal_mm REAL);
CREATE TABLE IF NOT EXISTS reducers (slug TEXT PRIMARY KEY, name TEXT, factor REAL);
CREATE TABLE IF NOT EXISTS sessions (path TEXT PRIMARY KEY, camera TEXT, year TEXT, date TEXT, telescope TEXT,
                                     reducer TEXT, first_night TEXT, last_night TEXT);
CREATE TABLE IF NOT EXISTS objects (path TEXT PRIMARY KEY, session TEXT, camera TEXT, name TEXT, frames INTEGER);
CREATE TABLE IF NOT EXISTS trains (camera TEXT, focal INTEGER, telescope TEXT, reducer TEXT,
                                   PRIMARY KEY (camera, focal));
CREATE TABLE IF NOT EXISTS aliases (object_id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS alias_folders (path TEXT PRIMARY KEY, object_id TEXT);
CREATE TABLE IF NOT EXISTS session_scopes (path TEXT PRIMARY KEY, telescope TEXT);
"""
# i18n: on


@dataclass
class Telescope:
    slug: str
    name: str
    focal_mm: float


@dataclass
class Reducer:
    slug: str
    name: str
    factor: float


@dataclass
class Session:
    """Una carpeta ``Session_…`` de la librería, tal como está en disco."""
    path: Path
    camera: str
    year: str
    date: str
    telescope: str
    reducer: Optional[str]
    first_night: str = ""
    last_night: str = ""
    focal: Optional[float] = None                  # mediana de FOCALLEN de sus tomas
    objects: dict = field(default_factory=dict)    # nombre de carpeta → nº de FITS
    loaded: bool = True                            # False: no se leyó (fuera del límite): noches y objetos son aproximados

    @property
    def name(self) -> str:
        return self.path.name


class Catalog:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = bk.migrate(self.root)

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    @contextlib.contextmanager
    def _db(self):
        """Conexión que crea el esquema, confirma y **cierra** (en Windows un archivo abierto no se puede mover)."""
        state = bk.check(self.path)
        if state == bk.CORRUPT or (state == bk.MISSING and bk.list_backups(self.root)):
            bk.recover(self.root)                  # se aparta la dañada y se restaura la última copia buena
        self.path.parent.mkdir(exist_ok=True)
        con = sqlite3.connect(self.path, timeout=10)
        con.executescript(_SCHEMA)
        try:
            with con:
                yield con
        finally:
            con.close()

    def _query(self, sql: str, args: tuple = ()) -> list:
        if not self.exists:
            return []
        with self._db() as con:
            return con.execute(sql, args).fetchall()

    # ---------------------------------------------------------- equipos #
    def telescopes(self) -> list[Telescope]:
        return [Telescope(*r) for r in self._query("SELECT slug, name, focal_mm FROM telescopes ORDER BY name")]

    def reducers(self) -> list[Reducer]:
        return [Reducer(*r) for r in self._query("SELECT slug, name, factor FROM reducers ORDER BY name")]

    def add_telescope(self, name: str, focal_mm: float) -> str:
        key = st.slug(name)
        if not key or not focal_mm or focal_mm <= 0:
            raise ValueError("telescope")
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO telescopes VALUES (?, ?, ?)", (key, name.strip(), float(focal_mm)))
        return key

    def add_reducer(self, name: str, factor: float) -> str:
        key = st.slug(name)
        if not key or not factor or factor <= 0:
            raise ValueError("reducer")
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO reducers VALUES (?, ?, ?)", (key, name.strip(), float(factor)))
        return key

    def remove_equipment(self, key: str, reducer: bool) -> None:
        """Quita un tubo o un reductor del catálogo y lo que se recordaba con él."""
        with self._db() as con:
            if reducer:
                con.execute("DELETE FROM reducers WHERE slug = ?", (key,))      # i18n: ok
                con.execute("DELETE FROM trains WHERE reducer = ?", (key,))     # i18n: ok
            else:
                con.execute("DELETE FROM telescopes WHERE slug = ?", (key,))    # i18n: ok
                con.execute("DELETE FROM trains WHERE telescope = ?", (key,))   # i18n: ok

    def candidates(self, focal: Optional[float]) -> list[tuple[str, Optional[str]]]:
        """Combinaciones (tubo, reductor) cuya focal resultante está dentro de la tolerancia, la más cercana antes."""
        if not focal:
            return []
        out = []
        for tel in self.telescopes():
            for red, factor in [(None, 1.0)] + [(r.slug, r.factor) for r in self.reducers()]:
                error = abs(tel.focal_mm * factor - focal) / focal
                if error <= FOCAL_TOLERANCE:
                    out.append((error, tel.slug, red or ""))
        return [(tel, red or None) for _e, tel, red in sorted(out)]

    def remember(self, camera: str, focal: Optional[float], telescope: str, reducer: Optional[str]) -> None:
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO trains VALUES (?, ?, ?, ?)",
                        (camera, round(focal or 0), telescope, reducer))

    def remembered(self, camera: str, focal: Optional[float]) -> Optional[tuple[str, Optional[str]]]:
        for stored, tel, red in self._query("SELECT focal, telescope, reducer FROM trains WHERE camera = ?", (camera,)):   # i18n: ok
            if (not focal and not stored) or (focal and stored and abs(stored - focal) / focal <= REMEMBER_TOLERANCE):
                return tel, red
        return None

    # ------------------------------------------------- alias de objeto #
    def aliases(self) -> dict[str, str]:
        """``{ID de objeto: nombre de su carpeta}`` (ver ``aliases.py``)."""
        return dict(self._query("SELECT object_id, name FROM aliases"))     # i18n: ok

    def set_alias(self, object_id: str, name: Optional[str]) -> None:
        with self._db() as con:
            if name:
                con.execute("INSERT OR REPLACE INTO aliases VALUES (?, ?)", (object_id, name))
            else:
                con.execute("DELETE FROM aliases WHERE object_id = ?", (object_id,))     # i18n: ok

    def alias_folders(self) -> dict[str, str]:
        """``{carpeta relativa: ID de objeto}`` de las carpetas con alias."""
        return dict(self._query("SELECT path, object_id FROM alias_folders"))     # i18n: ok

    def set_alias_folder(self, path: str, object_id: Optional[str]) -> None:
        with self._db() as con:
            con.execute("DELETE FROM alias_folders WHERE lower(path) = lower(?)", (path,))     # i18n: ok
            if object_id:
                con.execute("INSERT INTO alias_folders VALUES (?, ?)", (path, object_id))

    # ------------------------------------------- telescopio de sesión #
    def session_scopes(self) -> dict[str, str]:
        """``{carpeta de sesión relativa: telescopio}``: el nombre de la carpeta lo elige el usuario."""
        return dict(self._query("SELECT path, telescope FROM session_scopes"))     # i18n: ok

    def set_session_scope(self, path: str, telescope: str) -> None:
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO session_scopes VALUES (?, ?)", (path, telescope))

    def rename_objects(self, pairs: list) -> None:
        """Carpetas de objeto renombradas (rutas relativas): solo sus filas del índice, sin releer ninguna toma."""
        if not self.exists:
            return
        with self._db() as con:
            for old, new in pairs:
                con.execute("UPDATE OR REPLACE objects SET path = ?, name = ? WHERE lower(path) = lower(?)",   # i18n: ok
                            (new, new.rsplit("/", 1)[-1], old))

    def remove_paths(self, paths: list) -> None:
        """Archivos o carpetas borrados (rutas relativas): salen del índice sus sesiones y objetos, y el objeto que
        contenía un archivo ajusta su número de tomas listando solo su carpeta, sin leer ninguna."""
        if not self.exists or not paths:
            return
        gone = [p.casefold() for p in paths]

        def under(path: str, folder: str) -> bool:
            return path == folder or path.startswith(folder + "/")

        with self._db() as con:
            for (session,) in con.execute("SELECT path FROM sessions").fetchall():     # i18n: ok
                if any(under(session.casefold(), g) for g in gone):
                    con.execute("DELETE FROM sessions WHERE path = ?", (session,))     # i18n: ok
            for path, frames in con.execute("SELECT path, frames FROM objects").fetchall():     # i18n: ok
                low = path.casefold()
                if any(under(low, g) for g in gone):
                    con.execute("DELETE FROM objects WHERE path = ?", (path,))     # i18n: ok
                elif any(under(g, low) for g in gone):
                    count = 0
                    for dirpath, dirs, names in os.walk(self.root / path):
                        if Path(dirpath) == self.root / path:
                            dirs[:] = [d for d in dirs if d not in (st.STACKED_DIR, st.PROCESSED_DIR)]
                        count += sum(1 for n in names if is_fits_name(n))
                    con.execute("UPDATE objects SET frames = ? WHERE path = ?", (min(frames, count), path))   # i18n: ok

    def move_paths(self, pairs: list) -> None:
        """Carpetas de sesión renombradas (rutas relativas): todo lo que las nombra, en una sola transacción."""
        if not self.exists:
            return
        with self._db() as con:
            for old, new in pairs:
                for table, column in (("sessions", "path"), ("objects", "path"), ("objects", "session"),
                                      ("alias_folders", "path"), ("session_scopes", "path")):
                    for (value,) in con.execute(f"SELECT {column} FROM {table}").fetchall():     # i18n: ok
                        low = value.casefold()
                        if low == old.casefold() or low.startswith(old.casefold() + "/"):
                            con.execute(f"UPDATE OR REPLACE {table} SET {column} = ? WHERE {column} = ?",   # i18n: ok
                                        (new + value[len(old):], value))

    # ---------------------------------------------------------- índice #
    def has_index(self) -> bool:
        """¿Hay sesiones en el índice? (sin leer ninguna toma)"""
        return bool(self._query("SELECT 1 FROM sessions LIMIT 1"))     # i18n: ok

    def indexed_sessions(self) -> list["Session"]:
        """Sesiones según el índice, sin leer las tomas; si todavía no hay índice, se leen del disco."""
        rows = self._query("SELECT path, camera, year, date, telescope, reducer, first_night, last_night "     # i18n: ok
                           "FROM sessions")
        if not rows:
            return find_sessions(self.root)
        objects: dict = {}
        for session, name, frames in self._query("SELECT session, name, frames FROM objects"):     # i18n: ok
            objects.setdefault(session, {})[name] = frames
        return [Session(self.root / r[0], *r[1:8], objects=objects.get(r[0], {}))
                for r in rows if (self.root / r[0]).is_dir()]
    def refresh(self, sessions: Optional[list] = None) -> list["Session"]:
        """Reescribe sesiones, objetos y cámaras a partir de las carpetas y recupera equipos que falten."""
        sessions = find_sessions(self.root) if sessions is None else sessions
        with self._db() as con:
            con.execute("DELETE FROM sessions")
            con.execute("DELETE FROM objects")
            for s in sessions:
                self._insert(con, s.path.relative_to(self.root).as_posix(), s)
        self._recover_equipment(sessions)
        return sessions

    def update_sessions(self, folders: list) -> list["Session"]:
        """Pone al día solo las sesiones de ``folders`` (tras importar): no lee el resto de la librería."""
        root = Path(os.path.abspath(self.root))
        sessions = []
        with self._db() as con:
            for folder in map(Path, folders):
                rel = folder.relative_to(root).as_posix()
                con.execute("DELETE FROM sessions WHERE path = ?", (rel,))       # i18n: ok
                con.execute("DELETE FROM objects WHERE session = ?", (rel,))     # i18n: ok
                if folder.is_dir():
                    session = read_session(folder)
                    self._insert(con, rel, session)
                    sessions.append(session)
        self._recover_equipment(sessions)
        return sessions

    @staticmethod
    def _insert(con, rel: str, s: "Session") -> None:
        con.execute("INSERT OR IGNORE INTO cameras VALUES (?, ?)", (s.camera, ""))
        con.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (rel, s.camera, s.year, s.date, s.telescope, s.reducer, s.first_night, s.last_night))
        for name, frames in s.objects.items():
            con.execute("INSERT INTO objects VALUES (?, ?, ?, ?, ?)", (f"{rel}/{name}", rel, s.camera, name, frames))

    def recover(self) -> Optional[str]:
        """Al abrir la librería: si la base falta o está dañada, restaurar (ver ``catalog_backup.recover``)."""
        has_content = bool(camera_dirs(self.root))
        return bk.recover(self.root, has_content)

    def _recover_equipment(self, sessions: list) -> None:
        """Tubos y reductores que aparecen en nombres de sesión pero no en el catálogo (p. ej. se borró)."""
        known = {t.slug: t for t in self.telescopes()}
        for s in sessions:
            if s.telescope not in known and not s.reducer and s.focal:
                self.add_telescope(s.telescope, round(s.focal))
                known[s.telescope] = Telescope(s.telescope, s.telescope, round(s.focal))
        reducers = {r.slug for r in self.reducers()}
        for s in sessions:
            if s.reducer and s.reducer not in reducers and s.focal and s.telescope in known:
                self.add_reducer(s.reducer, round(s.focal / known[s.telescope].focal_mm, 3))
                reducers.add(s.reducer)


def _subdirs(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as it:
            return sorted((Path(e.path) for e in it
                           if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$"))),
                          key=lambda p: p.name.lower())
    except OSError:
        return []


def camera_dirs(root: Path) -> list[Path]:
    return [p for p in _subdirs(root) if not p.name.startswith("_") and st.is_camera_dir(p)]


def session_folder(root: Path, path) -> Optional[Path]:
    """La carpeta ``Session_…`` de la librería que contiene ``path`` (o es ``path``), a cualquier profundidad."""
    root = Path(os.path.abspath(root))
    try:
        parts = Path(os.path.abspath(path)).relative_to(root).parts
    except ValueError:
        return None
    if len(parts) < 3 or parts[0].startswith("_") or not st.is_year(parts[1]) or not st.parse_session_name(parts[2]):
        return None
    folder = root.joinpath(*parts[:3])
    return folder if folder.is_dir() else None


def read_session(folder: Path, on_file: Optional[Callable] = None) -> Session:
    """La sesión de ``folder`` tal como está en disco (lee los encabezados de sus tomas, salvo que la huella de su
    carpeta no haya cambiado desde la última vez: ``session_cache``)."""
    from . import session_cache as sc
    folder = Path(folder)
    year = folder.parent.name
    root = folder.parents[2]
    cache = sc.load(root)
    kept: dict = {}
    session = _session_of(folder, folder.parent.parent.name, year, st.parse_session_name(folder.name, year),
                          on_file, cache, kept)
    if {**cache, **kept} != cache:
        sc.save(root, {**cache, **kept})
    _apply_scopes(root, [session])
    return session


def _session_of(folder: Path, camera: str, year: str, parsed: tuple, on_file, cache: dict, kept: dict) -> Session:
    """Una sesión leída o recordada; lo que se lee de nuevo queda en ``kept``."""
    from . import scan_snapshot as snap
    from . import session_cache as sc
    key = sc.key_of(camera, year, folder.name)
    fp = snap.fingerprint(folder)
    entry = cache.get(key)
    if sc.fresh(entry, fp):
        session = Session(folder, camera, year, parsed[0], parsed[1], parsed[2], entry["first"], entry["last"],
                          entry.get("focal"), dict(entry["objects"]))
    else:
        session = _read_session(folder, camera, year, parsed, on_file)
        entry = sc.entry_of(fp, session) if fp else None
    if entry:
        kept[key] = entry
    return session


def _unread_session(folder: Path, camera: str, year: str, parsed: tuple, entry: Optional[dict]) -> Session:
    """Una sesión que no se lee (fuera del límite): lo recordado la última vez o, si no hay, solo lo que dice su nombre.
    ``loaded=False``: al elegirla se lee de verdad (``read_session``)."""
    date, telescope, reducer = parsed
    session = Session(folder, camera, year, date, telescope, reducer, date, date, loaded=False)
    if entry and isinstance(entry.get("objects"), dict) and isinstance(entry.get("first"), str) \
            and isinstance(entry.get("last"), str):
        session.first_night, session.last_night = entry["first"], entry["last"]
        session.focal, session.objects = entry.get("focal"), dict(entry["objects"])
    return session


def _apply_scopes(root: Path, sessions: list) -> None:
    """El telescopio confirmado al importar manda sobre lo que diga el nombre de la carpeta."""
    scopes = {k.casefold(): v for k, v in Catalog(root).session_scopes().items()}
    for s in sessions:
        rel = f"{s.camera}/{s.year}/{s.name}".casefold()
        if rel in scopes:
            s.telescope = scopes[rel]


def _read_session(path: Path, camera: str, year: str, parsed: tuple, on_file: Optional[Callable] = None) -> Session:
    date, telescope, reducer = parsed
    session = Session(path, camera, year, date, telescope, reducer)
    nights, focals = [], []
    for child in _subdirs(path):
        count = 0
        for dirpath, _dirs, files in os.walk(child):
            rel = Path(dirpath).relative_to(child).parts
            if rel and rel[0] in (st.STACKED_DIR, st.PROCESSED_DIR):
                continue
            for name in files:
                if not is_fits_name(name):
                    continue
                file = Path(dirpath) / name
                if on_file is not None:
                    on_file()
                header = read_header(file)
                if header is None:
                    continue
                count += 1
                try:
                    mtime = file.stat().st_mtime
                except OSError:
                    mtime = None
                nights.append(night_of(header.get("DATE-OBS"), name, mtime))
                focal = header.get("FOCALLEN")
                if isinstance(focal, (int, float)) and focal > 0:
                    focals.append(float(focal))
        if child.name.lower() in st.SESSION_RESULT_DIRS:
            continue
        if child.name not in st.SESSION_CALIB_DIRS:
            session.objects[child.name] = count
    session.first_night = min(nights, default=date)
    session.last_night = max(nights, default=date)
    session.focal = statistics.median(focals) if focals else None
    return session


RECENT_SESSIONS = 3             # Settings → Import: newest sessions per camera that Import reads (1-10)


def find_sessions(root: Path, cameras: Optional[set] = None, on_file: Optional[Callable] = None,
                  recent: Optional[int] = None, nights: Optional[list] = None, gap: int = 7) -> list[Session]:
    """Sesiones que hay en disco (lee los encabezados para saber qué noches abarca cada una). No escribe en la
    librería. ``on_file()`` se llama antes de leer cada toma (progreso; si lanza, se interrumpe la lectura).

    Lo leído se recuerda por sesión (``session_cache``) mientras la huella de su carpeta no cambie.
    ``recent`` (``None`` = todas se leen): solo se leen las ``recent`` últimas de cada cámara más las que quedan a menos
    de ``gap`` días de las ``nights`` que se importan. Las demás se devuelven igual (``loaded=False``, con lo recordado
    o lo que dice su nombre) para poder elegirlas; al elegirlas se leen."""
    from . import session_cache as sc
    root = Path(root)
    cache = sc.load(root)
    kept: dict = {}
    out = []
    for camera in camera_dirs(root):
        if cameras is not None and camera.name not in cameras:
            continue
        found = []
        for year in _subdirs(camera):
            if not st.is_year(year.name):
                continue
            for folder in _subdirs(year):
                parsed = st.parse_session_name(folder.name, year.name)
                if parsed:
                    found.append((parsed[0], (folder, year.name, parsed)))
        read = {id(i) for i in sc.select([(d, i) for d, i in found], recent, nights, gap)}
        for _date, item in found:
            folder, year, parsed = item
            if id(item) in read:
                out.append(_session_of(folder, camera.name, year, parsed, on_file, cache, kept))
            else:
                out.append(_unread_session(folder, camera.name, year, parsed,
                                           cache.get(sc.key_of(camera.name, year, folder.name))))
    merged = {**cache, **kept}               # what was not read this time stays remembered
    if merged != cache:
        sc.save(root, merged)
    _apply_scopes(root, out)
    return out
