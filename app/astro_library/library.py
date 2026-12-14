"""
library.py
==========

Modelo y escaneo de la **Biblioteca**: resume lo que hay en la librería. Sin Qt.

**No mueve ni cambia nada de las tomas** (lo que mueve está en ``library_ops.py``): no escribe JSON de sesión ni migra el
antiguo ``fits_analysis.json``. Lo único que escribe es ``library.db``, el índice de la librería (``catalog.py``).
No abre las imágenes: usa los encabezados FITS y el JSON de sesión de cada objeto.

Estructura (``structure.py``)::

    <librería>/<CÁMARA>/<AAAA>/Session_…/<OBJETO>/          una Carpeta Raíz por objeto y sesión
    <librería>/<CÁMARA>/00_MASTER_CALIBRATION/<AAAA-MM>/{Bias,Darks}/

Las carpetas de la disposición anterior (``<librería>/<Objeto>/`` y ``_Calibration``) se siguen listando aparte.

Las cifras de cada objeto son las que vería el visor al abrirlo: mismas tomas (``file_organizer.load_project``,
sin apilados ni masters) y mismos estados (``AnalysisCache.match_and_restore``).
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

from . import analysis_cache as ac
from . import catalog as cat
from . import disk_names as dn
from . import equipment as eq
from . import file_organizer as fo
from . import importer as im
from . import scan_snapshot as snap
from . import session_rename as sr
from . import stack_detect as sd
from . import structure as st
from .filter_names import canonical_filter_name
from .fits_processor import read_frame_info
from .i18n import tr
from .name_parser import parse_name
from . import reanalysis as ra

ACCEPTED, REJECTED, UNANALYZED = "accepted", "rejected", "unanalyzed"
CALIB_KINDS = (im.KIND_DARK, im.KIND_DARKFLAT, im.KIND_FLAT, im.KIND_BIAS)

ProgressCb = Callable[[int, int, str], None]
CancelCb = Callable[[], bool]


def _noop(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


@dataclass
class Stats:
    """Totales de un objeto o de uno de sus filtros."""
    frames: int = 0
    seconds: float = 0.0                 # integración total: suma de EXPTIME
    accepted: int = 0
    accepted_seconds: float = 0.0
    rejected: int = 0
    unanalyzed: int = 0
    nights: set = field(default_factory=set)

    def add(self, seconds: float, state: str, night: str) -> None:
        self.frames += 1
        self.seconds += seconds
        if state == ACCEPTED:
            self.accepted += 1
            self.accepted_seconds += seconds
        elif state == REJECTED:
            self.rejected += 1
        else:
            self.unanalyzed += 1
        self.nights.add(night)


@dataclass
class Shot:
    """Lo que el resumen del objeto necesita de cada toma."""
    filter: str
    seconds: float
    state: str
    size: int = 0
    fwhm: Optional[float] = None
    snr: Optional[float] = None
    focal: Optional[float] = None
    gain: Optional[float] = None
    temperature: Optional[float] = None
    camera: str = ""                                 # INSTRUME / TELESCOP: solo si las carpetas no lo dicen
    telescope: str = ""
    path: str = ""                                   # con la noche, para rehacer los totales al borrar sin releer
    night: str = ""


@dataclass
class LibraryObject:
    name: str
    path: Path
    total: Stats = field(default_factory=Stats)
    filters: dict = field(default_factory=dict)      # nombre canónico del filtro → Stats
    unreadable: list = field(default_factory=list)   # rutas de los FITS dañados o ilegibles (no detienen el escaneo)
    unreadable_reasons: dict = field(default_factory=dict)  # ruta de cada uno → por qué no se pudo leer
    calibration_inside: int = 0                      # darks/flats/bias sueltos en la carpeta: no cuentan como tomas
    ignored: int = 0                                 # apilados, masters, procesados (los que el visor ignora)
    ignored_kinds: dict = field(default_factory=dict)  # ruta de cada uno → stack_detect.KIND_*
    has_session: bool = False
    session_error: Optional[str] = None
    reanalysis: Optional[dict] = None                # rondas de rechazo (``reanalysis.py``)
    layout: str = fo.MODE_NONE                       # disposición guardada en su JSON
    camera: str = ""                                 # vacíos en la disposición anterior
    year: str = ""
    session: str = ""                                # nombre de la carpeta Session_…
    gear: str = ""                                   # telescopio confirmado al importar (``library.db``)
    prepared: bool = False                           # hay tomas en all/ (preparado para apilar)
    columns: dict = field(default_factory=dict)      # (ruta, fecha, tamaño) → FrameColumns, ya leído al escanear
    shots: list = field(default_factory=list)        # Shot por toma
    calibration_bytes: int = 0
    calibration_files: dict = field(default_factory=dict)  # ruta de cada toma de calibración suelta → bytes


@dataclass
class SessionRow:
    camera: str
    year: str
    name: str
    path: Path
    flats: int = 0
    darkflats: int = 0


@dataclass
class CalibBatch:
    kind: str
    name: str                                        # carpeta del lote
    path: Path
    files: int = 0
    bytes: int = 0


@dataclass
class LibraryScan:
    base: Path
    objects: list = field(default_factory=list)
    calibration: list = field(default_factory=list)
    other_folders: list = field(default_factory=list)    # carpetas sin tomas (desconocidas, vacías…)
    loose_files: int = 0                                  # FITS sueltos en la propia base
    errors: list = field(default_factory=list)            # (carpeta, texto)
    cancelled: bool = False
    sessions: list = field(default_factory=list)          # SessionRow
    ignored_kinds: dict = field(default_factory=dict)     # los de carpetas que solo tienen ignorados
    fingerprints: dict = field(default_factory=dict)      # carpeta de objeto → firma al leerla (``scan_snapshot``)
    from_snapshot: bool = False                           # viene de la última lectura guardada, sin tocar el disco
    offline: bool = False                                 # la carpeta base no se pudo leer (disco desconectado)
    changed: int = 0                                      # objetos que la verificación tuvo que leer de nuevo
    tree: Optional[list] = None                           # árbol de carpetas ya armado (``build_tree``); None = armarlo al pintar
    tree_changed: bool = False                            # la verificación encontró otro árbol que el guardado


def _subdirs(folder: Path) -> list[Path]:
    """Subcarpetas visibles de ``folder`` (sin enlaces), ordenadas sin distinguir mayúsculas."""
    with os.scandir(folder) as it:
        found = [Path(e.path) for e in it
                 if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$"))]
    return sorted(found, key=lambda p: p.name.lower())


def object_dirs(base: Path) -> list[Path]:
    """Carpetas candidatas a objeto: las de primer nivel, salvo las internas (``_Calibration``, ``_imports``…)."""
    return [p for p in _subdirs(base) if not p.name.startswith("_") and p.name.lower() != "system volume information"]


def is_object_folder(base: Path) -> bool:
    """¿La carpeta elegida como base es en realidad un solo objeto? (tiene su sesión o su estructura de carpetas)"""
    try:
        names = {p.name.lower() for p in _subdirs(base)}
        if names & {n.lower() for n in (dn.CALIB, dn.LEGACY_CALIB, dn.IMPORTS, dn.LEGACY_IMPORTS)} or (base / cat.DB_NAME).is_file() or (base / cat.bk.CATALOG_DIR).is_dir()             or cat.camera_dirs(base):
            return False
        return (base / ac.SESSION_FILENAME).is_file() or (base / ac.LEGACY_FILENAME).is_file()             or bool(names & {*fo.MANAGED_DIRS, "light"})
    except OSError:
        return False


def _state_of(frame) -> str:
    """Estado según el JSON de sesión. Sin análisis ni marca manual → sin analizar (ilegible → rechazada)."""
    judged = frame.analyzed or frame.manual or bool(frame.error)
    if not judged:
        return UNANALYZED
    return ACCEPTED if frame.useful else REJECTED


def scan_object(folder: Path, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> LibraryObject:
    """Resume la carpeta de un objeto. No modifica nada."""
    folder = Path(folder)
    obj = LibraryObject(folder.name, folder)
    cache = ac.AnalysisCache(folder)
    obj.has_session = cache.read(migrate=False)
    obj.session_error = cache.corrupt
    ignored: list = []
    frames = fo.load_project(folder, progress, cancelled, overrides=cache.overrides, ignored_out=ignored)
    if cancelled():
        return obj
    cache.ignored_rels = {i.rel_path for i in ignored if i.is_fits and i.override != "frame"}
    cache.match_and_restore(frames, cancelled=cancelled)
    obj.ignored_kinds = {str(i.path): i.kind for i in ignored if i.is_fits and i.override != "frame"}
    obj.ignored = len(obj.ignored_kinds)
    obj.reanalysis = ra.clean((cache.session or {}).get(ra.KEY))
    layout = (cache.session or {}).get("layout")
    if cache.legacy and cache.entries and not layout:
        layout = fo.detect_mode(folder, frames)
    obj.layout = layout if layout in (fo.MODE_ORGANIZED, fo.MODE_ALL) else fo.MODE_NONE
    obj.prepared = fo.is_prepared(folder)
    session = st.parse_session_name(folder.parent.name)
    if session:
        obj.session, obj.year = folder.parent.name, folder.parent.parent.name
        obj.camera = folder.parent.parent.parent.name
    profile = (cache.session or {}).get("filter_profile")
    settings = eq.FilterSettings.from_dict(profile)
    obj.unreadable = [f.path for f in frames if f.error]
    obj.unreadable_reasons = {str(f.path): f.error for f in frames if f.error}
    for f in frames:
        kind = im.kind_from_imagetyp(getattr(f.detection, "imagetyp", ""))
        if kind in CALIB_KINDS:
            obj.calibration_inside += 1
            try:
                obj.calibration_files[str(f.path)] = f.path.stat().st_size
            except OSError:
                obj.calibration_files[str(f.path)] = 0
            obj.calibration_bytes += obj.calibration_files[str(f.path)]
            continue
        name = canonical_filter_name(f.folder_filter or f.filter_raw, settings)
        size = 0
        try:
            info = f.path.stat()
            mtime, size = info.st_mtime, info.st_size
        except OSError:
            mtime = None
        else:
            if not f.error:
                obj.columns[(str(f.path), mtime, info.st_size)] = _columns(
                    f.path, f.filter_raw, f.exptime, f.width, f.height, f.bayer_pattern, settings)
        night = im.night_of(f.date_obs, f.name, mtime)
        seconds, state = float(f.exptime or 0.0), _state_of(f)
        obj.total.add(seconds, state, night)
        obj.filters.setdefault(name, Stats()).add(seconds, state, night)
        obj.shots.append(Shot(name, seconds, state, size, f.fwhm, f.snr, f.focal_mm, f.gain_setting, f.temperature,
                              f.instrume or "", f.telescope or "", str(f.path), night))
    return obj


def _batch(kind: str, name: str, folder: Path) -> CalibBatch:
    entry = CalibBatch(kind, name, folder)
    for path in fo.find_fits_files(folder):
        try:
            entry.bytes += path.stat().st_size
        except OSError:
            continue
        entry.files += 1
    return entry


def scan_calibration(base: Path, cancelled: CancelCb = _never) -> list[CalibBatch]:
    """Calibración maestra de cada cámara (``<mes>/Darks|Bias``) y lotes de ``_Calibracion`` (disposición anterior).
    Cuenta archivos y tamaño; no lee los FITS."""
    out: list[CalibBatch] = []
    for camera in cat.camera_dirs(base):
        master = st.master_dir(camera)
        if not master.is_dir():
            continue
        for month in _subdirs(master):
            for folder, kind in ((st.DARKS_DIR, im.KIND_DARK), (st.BIAS_DIR, im.KIND_BIAS)):
                if cancelled():
                    return out
                if (month / folder).is_dir():
                    entry = _batch(kind, f"{camera.name} · {month.name}", month / folder)
                    if entry.files:
                        out.append(entry)
    for kind in CALIB_KINDS:
        folder = Path(base) / im.CALIB_DIR / kind
        if not folder.is_dir():
            continue
        for batch in _subdirs(folder):
            if cancelled():
                return out
            entry = _batch(kind, batch.name, batch)
            if entry.files:
                out.append(entry)
    return out


def scan_sessions(base: Path) -> tuple[list[SessionRow], list[Path]]:
    """Sesiones de la estructura y las carpetas de objeto que contienen."""
    rows, folders = [], []
    for camera in cat.camera_dirs(base):
        for year in _subdirs(camera):
            if not st.is_year(year.name):
                continue
            for session in _subdirs(year):
                if not st.parse_session_name(session.name):
                    continue
                row = SessionRow(camera.name, year.name, session.name, session)
                for child in _subdirs(session):
                    if child.name == st.FLATS_DIR:
                        row.flats = len(fo.find_fits_files(child))
                    elif child.name == st.DARKFLATS_DIR:
                        row.darkflats = len(fo.find_fits_files(child))
                    elif child.name.lower() not in st.SESSION_RESULT_DIRS:
                        folders.append(child)
                rows.append(row)
    return rows, folders


def scan_library(base: Path, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> LibraryScan:
    """Escanea la librería. ``progress(hechos, total, texto)`` cuenta objetos; un objeto con error no detiene
    los demás."""
    base = Path(base)
    scan = LibraryScan(base)
    single = is_object_folder(base)
    try:
        if single:
            folders = [base]
        else:
            scan.sessions, folders = scan_sessions(base)
            cameras = set(cat.camera_dirs(base))
            folders += [p for p in object_dirs(base) if p not in cameras]
        with os.scandir(base) as it:
            scan.loose_files = 0 if single else sum(1 for e in it if e.is_file() and im.is_fits_name(e.name))
    except OSError as exc:
        scan.errors.append((base.name, str(exc)))
        return scan
    total = len(folders)
    for n, folder in enumerate(folders):
        if cancelled():
            break

        def inner(done: int, count: int, _msg: str, n=n, folder=folder) -> None:
            progress(n, total, tr("{obj}: {done} de {count} archivos", "{obj}: {done} of {count} files",
                                  obj=folder.name, done=done, count=count))

        progress(n, total, folder.name)
        scan.fingerprints[str(folder)] = snap.fingerprint(folder, cancelled)     # antes de leer: un cambio en curso se verá
        try:
            obj = scan_object(folder, inner, cancelled)
        except Exception as exc:  # noqa: BLE001 - una carpeta rara no debe tumbar la biblioteca
            scan.errors.append((folder.name, f"{type(exc).__name__}: {exc}"))
            scan.fingerprints.pop(str(folder), None)                              # se reintenta en la próxima verificación
            continue
        if cancelled():
            break
        if obj.total.frames:
            scan.objects.append(obj)
            continue
        scan.ignored_kinds.update(obj.ignored_kinds)
        if not obj.session:
            scan.other_folders.append(folder.name)
    # Sin objetos pero con FITS sueltos: la propia carpeta es el objeto (carpeta de una sesión sin estructura)
    if not scan.objects and not scan.sessions and scan.loose_files and not cancelled() \
            and not (base / im.CALIB_DIR).is_dir():
        try:
            scan.fingerprints[str(base)] = snap.fingerprint(base, cancelled)
            obj = scan_object(base, cancelled=cancelled)
            if obj.total.frames:
                scan.objects, scan.loose_files, scan.other_folders = [obj], 0, []
        except Exception as exc:  # noqa: BLE001
            scan.errors.append((base.name, f"{type(exc).__name__}: {exc}"))
            scan.fingerprints.pop(str(base), None)
    if not cancelled():
        try:
            scan.calibration = scan_calibration(base, cancelled)
            catalog = cat.Catalog(base)
            if not single:
                catalog.recover()
            if not single and (scan.sessions or catalog.exists):
                catalog.refresh()
            scopes = {k.casefold(): v for k, v in catalog.session_scopes().items()}
            for obj in scan.objects:
                if obj.session:
                    obj.gear = scopes.get(obj.path.parent.relative_to(base).as_posix().casefold(), "")
        except (OSError, sqlite3.Error) as exc:
            scan.errors.append((cat.DB_NAME, str(exc)))
    scan.cancelled = cancelled()
    progress(total, total, "")
    if not scan.cancelled:
        scan.tree = _tree_of(scan)
        snap.save(scan)                               # la próxima vez se muestra al instante (ver ``verify_scan``)
    return scan


def _tree_of(scan: LibraryScan) -> Optional[list]:
    """El árbol de carpetas de ``scan`` armado aquí (en el hilo del escaneo) para que pintar no toque el disco."""
    try:
        return build_tree(scan)
    except OSError:
        return None


def _enumerate(base: Path, single: bool) -> tuple[list, list]:
    """``(sesiones, carpetas de objeto)`` de la librería, solo con listados de carpetas (no abre ningún FITS)."""
    if single:
        return [], [base]
    sessions, folders = scan_sessions(base)
    cameras = set(cat.camera_dirs(base))
    folders += [p for p in object_dirs(base) if p not in cameras]
    return sessions, folders


def _rescan_folders(previous: LibraryScan, folders: list, touched: list, fingerprints: dict, sessions: list,
                    progress: ProgressCb = _noop, cancelled: CancelCb = _never,
                    recount_loose: bool = False) -> LibraryScan:
    """``previous`` con solo las carpetas de ``touched`` leídas de nuevo (``folders``: todas las de objeto que hay ahora;
    ``fingerprints``: su firma, ya tomada antes de leer). Las demás se quedan como estaban."""
    base = previous.base
    prefixes = tuple(str(f) + os.sep for f in touched)
    scan = LibraryScan(base, loose_files=previous.loose_files, sessions=sessions,
                       ignored_kinds={p: k for p, k in previous.ignored_kinds.items() if not str(p).startswith(prefixes)})
    if recount_loose:
        try:
            with os.scandir(base) as it:
                scan.loose_files = sum(1 for e in it if e.is_file() and im.is_fits_name(e.name))
        except OSError:
            pass
    known = {o.path: o for o in previous.objects}
    empty, failed = set(), []
    for n, folder in enumerate(touched):
        if cancelled():
            break
        progress(n, len(touched), folder.name)
        try:
            obj = scan_object(folder, cancelled=cancelled)
        except Exception as exc:  # noqa: BLE001 - ese objeto se queda como estaba
            failed.append((folder.name, f"{type(exc).__name__}: {exc}"))
            fingerprints.pop(str(folder), None)
            continue
        if cancelled():
            break
        if obj.total.frames:
            known[folder] = obj
        else:
            known.pop(folder, None)
            scan.ignored_kinds.update(obj.ignored_kinds)
            if not obj.session:
                empty.add(folder.name)
    scan.objects = [known[f] for f in folders if f in known]
    names = {f.name for f in touched}
    scan.errors = [e for e in previous.errors if e[0] not in names] + failed
    outside = {f.name for f in folders if f not in known and not st.parse_session_name(f.parent.name)}
    scan.other_folders = [n for n in previous.other_folders if n in outside and n not in names] + sorted(empty)
    scan.fingerprints = {str(f): fingerprints[str(f)] for f in folders if fingerprints.get(str(f))}
    try:
        scan.calibration = scan_calibration(base, cancelled)
    except OSError as exc:
        scan.errors.append((base.name, str(exc)))
    scan.cancelled = cancelled()
    if not scan.cancelled:
        scan.tree = _tree_of(scan)
    return scan


def update_scan(previous: LibraryScan, paths: list, progress: ProgressCb = _noop,
                cancelled: CancelCb = _never) -> LibraryScan:
    """``previous`` puesto al día tras importar: solo se leen los objetos en los que cambió algún archivo de
    ``paths``; los demás se quedan como estaban. No modifica ``previous`` ni toca ``library.db`` (ya lo hizo Importar).
    Si la carpeta elegida era un solo objeto, se escanea entera."""
    base = previous.base
    if any(o.path == base for o in previous.objects) or is_object_folder(base):
        return scan_library(base, progress, cancelled)
    try:
        sessions, folders = _enumerate(base, False)
    except OSError as exc:
        previous.errors.append((base.name, str(exc)))
        return previous
    changed: set = set()
    for path in map(Path, paths):
        changed.update(path.parents)
    touched = [f for f in folders if f in changed]
    fingerprints = dict(previous.fingerprints)
    for folder in touched:
        fingerprints[str(folder)] = snap.fingerprint(folder, cancelled)
    scan = _rescan_folders(previous, folders, touched, fingerprints, sessions, progress, cancelled)
    progress(len(touched), len(touched), "")
    snap.save(scan)
    return scan


def load_snapshot(base: Path) -> Optional[LibraryScan]:
    """Lo que encontró la última lectura de ``base``, sin tocar la librería (``None`` si no hay o no sirve)."""
    return snap.load(base)


def verify_scan(previous: LibraryScan, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> LibraryScan:
    """Verificación rápida en segundo plano de ``previous`` (la última lectura guardada o lo que se muestra):
    compara con listados de carpetas el tamaño y la fecha de cada archivo de cada objeto y **solo lee de nuevo
    los objetos que cambiaron** (nuevos, modificados o desaparecidos). No abre ningún FITS de los que no cambiaron.
    Si la carpeta base no se puede leer (disco desconectado), devuelve ``previous`` con ``offline=True`` sin más.
    No modifica ``previous``. Es lo que se hace al arrancar y con «Actualizar»; leer todo es ``scan_library``."""
    base = previous.base
    if not snap.is_available(base):
        return replace(previous, offline=True, changed=0, cancelled=cancelled())
    single = is_object_folder(base)
    try:
        sessions, folders = _enumerate(base, single)
    except OSError as exc:
        return replace(previous, errors=[(base.name, str(exc))], offline=False, changed=0)
    total = len(folders)
    fingerprints: dict = {}
    for n, folder in enumerate(folders):
        if cancelled():
            return replace(previous, cancelled=True)
        progress(n, total, tr("Verificando {obj}", "Verifying {obj}", obj=folder.name))
        fingerprints[str(folder)] = snap.fingerprint(folder, cancelled)
    stale = [f for f in folders if not fingerprints[str(f)] or fingerprints[str(f)] != previous.fingerprints.get(str(f))]
    gone = [o for o in previous.objects if o.path not in set(folders)]
    scan = _rescan_folders(previous, folders, stale, fingerprints, sessions,
                           lambda d, t, m: progress(d, max(t, 1), m), cancelled, recount_loose=not single)
    scan.offline, scan.changed = False, len(stale) + len(gone)
    scan.tree_changed = scan.tree != previous.tree
    if scan.cancelled:
        return scan
    try:
        catalog = cat.Catalog(base)
        if not single:
            catalog.recover()
            if scan.sessions or catalog.exists:
                if not catalog.has_index():
                    catalog.refresh()
                else:                                  # solo las sesiones de lo que cambió
                    stale_sessions = sorted({f.parent for f in stale if st.parse_session_name(f.parent.name)
                                             and f.parent.is_dir()})
                    if stale_sessions:
                        catalog.update_sessions(stale_sessions)
        scopes = {k.casefold(): v for k, v in catalog.session_scopes().items()}
        for obj in scan.objects:
            if obj.session:
                obj.gear = scopes.get(obj.path.parent.relative_to(base).as_posix().casefold(), "")
    except (OSError, sqlite3.Error) as exc:
        scan.errors.append((cat.DB_NAME, str(exc)))
    if scan.changed or scan.tree_changed or set(scan.fingerprints) != set(previous.fingerprints) \
            or not previous.from_snapshot:
        snap.save(scan)
    return scan


def rename_scan(previous: LibraryScan, renames: list) -> LibraryScan:
    """``previous`` con las carpetas de objeto de ``renames`` (``[(antes, después)]``, alias) en su nombre nuevo.
    No lee el disco: cambian las rutas, y el análisis y las columnas ya leídas siguen valiendo. No modifica
    ``previous``; ``library.db`` ya lo puso al día ``aliases.apply_rename``."""
    pairs = [(Path(old), Path(new)) for old, new in renames]
    new_names = {old: new.name for old, new in pairs}
    base = previous.base

    def moved(path):
        return type(path)(sr.remap(str(path), pairs))

    objects = []
    for obj in previous.objects:
        new_path = moved(obj.path)
        if new_path != obj.path or new_path.name != obj.name:
            obj = replace(obj, path=new_path, name=new_path.name,
                          columns=renamed_columns(obj.columns, pairs),
                          unreadable=[moved(p) for p in obj.unreadable],
                          unreadable_reasons={moved(p): why for p, why in obj.unreadable_reasons.items()},
                          ignored_kinds={moved(p): kind for p, kind in obj.ignored_kinds.items()},
                          calibration_files={moved(p): size for p, size in obj.calibration_files.items()},
                          shots=[replace(s, path=moved(s.path)) for s in obj.shots])
        objects.append(obj)
    order: dict = {}                                  # el orden del escaneo: por carpeta madre y, dentro, por nombre
    for obj in objects:
        order.setdefault(obj.path.parent, len(order))
    objects.sort(key=lambda o: (order[o.path.parent], o.name.lower()))
    root_names = {old.name: name for old, name in new_names.items() if old.parent == base}
    return replace(previous, objects=objects, tree=None,
                   other_folders=[root_names.get(n, n) for n in previous.other_folders],
                   ignored_kinds={moved(p): kind for p, kind in previous.ignored_kinds.items()})


def delete_from_scan(previous: LibraryScan, deleted: list) -> LibraryScan:
    """``previous`` sin ``deleted`` (archivos o carpetas ya enviados a la Papelera): los totales se rehacen con lo
    que ya se había leído, sin abrir ningún FITS. Solo se vuelven a listar sesiones y calibración. No modifica
    ``previous``; el JSON de sesión y ``library.db`` ya los puso al día ``library_delete.delete``."""
    base = previous.base
    gone = {os.path.normcase(str(p)) for p in deleted}

    def lost(path) -> bool:
        path = Path(path)
        return any(os.path.normcase(str(p)) in gone for p in (path, *path.parents))

    def kept(by_path: dict) -> dict:
        return {path: value for path, value in by_path.items() if not lost(path)}

    scan = replace(previous, objects=[], tree=None, ignored_kinds=kept(previous.ignored_kinds))
    emptied: list = []
    for obj in previous.objects:
        if lost(obj.path):
            continue
        if not any(Path(p).is_relative_to(obj.path) for p in deleted):
            scan.objects.append(obj)
            continue
        shots = [s for s in obj.shots if not lost(s.path)]
        total, filters = Stats(), {}
        for shot in shots:
            total.add(shot.seconds, shot.state, shot.night)
            filters.setdefault(shot.filter, Stats()).add(shot.seconds, shot.state, shot.night)
        calibration, ignored = kept(obj.calibration_files), kept(obj.ignored_kinds)
        new = replace(obj, total=total, filters=filters, shots=shots,
                      columns={key: data for key, data in obj.columns.items() if not lost(key[0])},
                      unreadable=[p for p in obj.unreadable if not lost(p)],
                      unreadable_reasons=kept(obj.unreadable_reasons),
                      calibration_files=calibration, calibration_inside=len(calibration),
                      calibration_bytes=sum(calibration.values()),
                      ignored=len(ignored), ignored_kinds=ignored, prepared=obj.prepared and fo.is_prepared(obj.path))
        if total.frames:
            scan.objects.append(new)
            continue
        scan.ignored_kinds.update(ignored)
        if not obj.session:
            emptied.append(obj.name)
    names = {Path(p).name for p in deleted}
    scan.errors = [e for e in previous.errors if e[0] not in names]
    scan.other_folders = [n for n in previous.other_folders if not lost(base / n)] + emptied
    if any(o.path == base for o in previous.objects):          # la carpeta elegida es un solo objeto
        return scan
    try:
        scan.sessions = scan_sessions(base)[0]
        scan.calibration = scan_calibration(base)
        with os.scandir(base) as it:
            scan.loose_files = sum(1 for e in it if e.is_file() and im.is_fits_name(e.name))
    except OSError as exc:
        scan.errors.append((base.name, str(exc)))
    return scan


def renamed_columns(columns: dict, renames: list) -> dict:
    """Las columnas ya leídas (``(ruta, fecha, tamaño)`` → datos) con las carpetas renombradas en sus rutas."""
    return {(sr.remap(path, renames), mtime, size): data for (path, mtime, size), data in columns.items()}


# --------------------------------------------------------------------------- #
# Árbol de carpetas y listado de archivos (pantalla principal)
# --------------------------------------------------------------------------- #

NODE_CAMERA, NODE_YEAR, NODE_SESSION, NODE_OBJECT = "camera", "year", "session", "object"
NODE_FILTER, NODE_FOLDER, NODE_FLATS, NODE_CALIB = "filter", "folder", "flats", "calib"
_STANDARD_DIRS = (fo.ALL_DIR, fo.REJECTED_DIR, fo.PREVIEWS_DIR, st.STACKED_DIR, st.PROCESSED_DIR)
_WRAPPER_DIRS = (fo.LIGHT_DIR, fo.ORGANIZED_DIR)          # no son un nivel del árbol: sus filtros cuelgan del objeto


@dataclass
class Node:
    """Una carpeta del árbol. ``obj`` es la carpeta del objeto al que pertenece (``None`` si agrupa o es calibración)."""
    name: str
    path: Path
    kind: str
    files: int = 0                        # FITS dentro (en un objeto: sus tomas)
    obj: Optional[Path] = None
    readonly: bool = False                # flats, darkflats y calibración: se ven, no se organizan ni analizan
    shown: Optional[int] = None           # cifra del árbol si no son los FITS (processed/: todos sus archivos)
    children: list = field(default_factory=list)


def _fits_here(folder: Path) -> int:
    try:
        with os.scandir(folder) as it:
            return sum(1 for e in it if e.is_file() and im.is_fits_name(e.name))
    except OSError:
        return 0


def _safe_subdirs(folder: Path) -> list[Path]:
    try:
        return _subdirs(folder)
    except OSError:
        return []


def _has_files(folder: Path) -> bool:
    for _dir, _names, files in os.walk(folder):
        if any(not f.startswith(".") for f in files):
            return True
    return False


_PROCESSED_NAMES = (st.PROCESSED_DIR, "procesados")      # i18n: ok


def _files_here(folder: Path) -> int:
    """Todos los archivos de la carpeta (imágenes, FITS, XISF…), sin ocultos ni los propios de la app."""
    try:
        with os.scandir(folder) as it:
            return sum(1 for e in it if e.is_file() and not e.name.startswith(".") and not sd.APP_FILES.match(e.name))
    except OSError:
        return 0


def _folder_node(folder: Path, kind: str, obj: Optional[Path] = None, readonly: bool = False,
                 name: str = "", processed: bool = False) -> Node:
    """``files`` cuenta FITS (es lo que suma hacia arriba); en ``processed/`` el árbol muestra todos los archivos."""
    node = Node(name or folder.name, folder, kind, _fits_here(folder), obj, readonly)
    processed = processed or folder.name.lower() in _PROCESSED_NAMES
    if processed:
        node.shown = _files_here(folder)
    child_kind = NODE_CALIB if readonly else NODE_FOLDER
    for sub in _safe_subdirs(folder):
        child = _folder_node(sub, child_kind, obj, readonly, processed=processed)
        node.files += child.files
        if processed:
            node.shown += child.shown
        node.children.append(child)
    return node


# Carpetas de una sesión que van antes que los objetos, en este orden
_SESSION_FIRST = (st.FLATS_DIR.lower(), st.DARKFLATS_DIR.lower(), st.PROCESSED_DIR, "procesados",   # i18n: ok
                  st.STACKED_DIR)


def _session_rank(node: "Node") -> int:
    name = node.path.name.lower()
    return _SESSION_FIRST.index(name) if name in _SESSION_FIRST else len(_SESSION_FIRST)


def _object_rank(node: "Node") -> int:
    """Orden fijo dentro de un objeto: processed, stacked, lights (filtros y demás carpetas) y rejected."""
    name = node.path.name.lower()
    if name in (st.PROCESSED_DIR, "procesados"):          # i18n: ok
        return 0
    if name == st.STACKED_DIR:
        return 1
    return 3 if name == fo.REJECTED_DIR and node.kind == NODE_FOLDER else 2


def _object_node(obj: "LibraryObject") -> Node:
    """Objeto → filtros (``light/<F>``) → carpetas extra del usuario; y sus demás carpetas.

    Si el objeto tiene un solo filtro su carpeta no se muestra (sus archivos se ven al elegir el objeto); las carpetas que el
    usuario tenga dentro de ella cuelgan directamente del objeto."""
    path = obj.path
    node = Node(obj.name, path, NODE_OBJECT, obj.total.frames, path)
    others: list = []
    for sub in _safe_subdirs(path):
        if sub.name.lower() in _WRAPPER_DIRS:
            node.children.extend(_folder_node(f, NODE_FILTER, path) for f in _safe_subdirs(sub))
        elif sub.name.lower() not in _STANDARD_DIRS or _has_files(sub):
            others.append(_folder_node(sub, NODE_FOLDER, path))
    if len(node.children) == 1 and len(obj.filters) <= 1:
        node.children = node.children[0].children
    node.children.extend(others)
    # estable: en lights, primero los filtros (alfabéticos) y luego las demás carpetas
    node.children.sort(key=lambda c: (_object_rank(c), c.kind != NODE_FILTER,
                                      c.path.name.lower() if c.kind == NODE_FILTER else ""))
    return node


def _session_node(session: Path, objects: dict) -> Node:
    node = Node(session.name, session, NODE_SESSION)
    for sub in _safe_subdirs(session):
        if sub in objects:
            child = _object_node(objects[sub])
        elif sub.name in (st.FLATS_DIR, st.DARKFLATS_DIR):
            if not _has_files(sub):
                continue
            child = _folder_node(sub, NODE_FLATS if sub.name == st.FLATS_DIR else NODE_CALIB, readonly=True)
        else:
            child = _folder_node(sub, NODE_FOLDER)
        node.children.append(child)
    node.children.sort(key=_session_rank)          # estable: el resto conserva su orden
    node.files = sum(c.files for c in node.children)
    return node


def _camera_node(camera: Path, objects: dict) -> Node:
    node = Node(camera.name, camera, NODE_CAMERA)
    for sub in _safe_subdirs(camera):
        if sub.name in st.MASTER_DIRS:
            child = _folder_node(sub, NODE_CALIB, readonly=True)
        elif st.is_year(sub.name):
            child = Node(sub.name, sub, NODE_YEAR)
            for session in _safe_subdirs(sub):
                child.children.append(_session_node(session, objects) if st.parse_session_name(session.name)
                                      else _folder_node(session, NODE_FOLDER))
            child.files = sum(c.files for c in child.children)
        else:
            child = _folder_node(sub, NODE_FOLDER)
        node.children.append(child)
    node.files = sum(c.files for c in node.children)
    return node


def search_key(text: str) -> str:
    """Clave de búsqueda de objetos: sin mayúsculas, espacios, guiones ni ``_`` (``M 41`` = ``m41``)."""
    return "".join(c for c in str(text).casefold() if c not in " _-	")


def build_tree(scan: "LibraryScan") -> list[Node]:
    """Directorios de la librería: cámara / año / sesión / objeto / filtro. Solo lee."""
    objects = {o.path: o for o in scan.objects}
    if scan.base in objects:                              # la carpeta elegida es un solo objeto
        return [_object_node(objects[scan.base])]
    nodes: list = []
    cameras = set(cat.camera_dirs(scan.base))
    for folder in _safe_subdirs(scan.base):
        if folder in cameras:
            nodes.append(_camera_node(folder, objects))
        elif folder.name in (im.CALIB_DIR, dn.LEGACY_CALIB):
            nodes.append(_folder_node(folder, NODE_CALIB, readonly=True))
        elif folder in objects:
            nodes.append(_object_node(objects[folder]))
        elif not folder.name.startswith("_") and folder.name.lower() != "system volume information":
            nodes.append(_folder_node(folder, NODE_FOLDER))
    return nodes


ST_ACCEPTED, ST_REJECTED, ST_NEW, ST_CALIB, ST_OTHER = ACCEPTED, REJECTED, UNANALYZED, "calibration", "other"
ST_IGNORED = "ignored"                # apilado, master, procesado…: no es una toma (ver stack_detect)
_CALIB_PREFIX = ("dark", "flat", "bias", "darkflat")
_CALIB_FOLDERS = (st.FLATS_DIR, st.DARKFLATS_DIR, *st.MASTER_DIRS, im.CALIB_DIR, dn.LEGACY_CALIB)


@dataclass
class FileRow:
    path: Path
    folder: str                       # carpeta relativa a la seleccionada
    size: int
    mtime: float
    state: str                        # ST_*
    settings: Optional["eq.FilterSettings"] = None       # perfil de filtros de su objeto
    kind: str = ""                    # stack_detect.KIND_* si state == ST_IGNORED
    obj: Optional[Path] = None        # carpeta del objeto al que pertenece
    manual: bool = False              # estado fijado a mano


@dataclass
class FrameColumns:
    """Lo que el listado muestra y sale del encabezado de la imagen (vacío si no es una imagen)."""
    filter: str = ""
    exptime: Optional[float] = None
    width: int = 0
    height: int = 0


def _number(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _columns(path: Path, raw, exptime: Optional[float], width: int, height: int, bayer,
             settings: Optional["eq.FilterSettings"]) -> FrameColumns:
    """Columnas del listado a partir de lo que dice el encabezado. Sin FILTER: la carpeta ``light/<FILTRO>/``,
    el nombre del archivo o «OSC» si hay matriz de Bayer."""
    if raw not in (None, ""):
        name = canonical_filter_name(str(raw), settings)
    elif path.parent.parent.name.lower() in _WRAPPER_DIRS:
        name = path.parent.name
    else:
        found = parse_name(path.name).filter
        name = canonical_filter_name(found, settings) if found else ("OSC" if bayer else "")
    if exptime is None:
        exptime = parse_name(path.name).exp
    return FrameColumns(name, exptime, width, height)


def frame_columns(path: Path, settings: Optional["eq.FilterSettings"] = None) -> FrameColumns:
    """Filtro, exposición y resolución de un FITS leyendo solo sus encabezados."""
    path = Path(path)
    header = im.read_header(path)
    if header is None or not header.get("NAXIS1"):             # imagen en una extensión o comprimida
        info = read_frame_info(path)
        if info.error:
            return FrameColumns()
        return _columns(path, info.filter_raw, info.exptime, info.width, info.height, info.bayer_pattern, settings)

    def first(*keys):
        return next((header[k] for k in keys if header.get(k) not in (None, "")), None)

    return _columns(path, first("FILTER", "FILTNAME", "FILTER1"), _number(first("EXPTIME", "EXPOSURE", "EXP_TIME")),
                    int(_number(header.get("NAXIS1")) or 0), int(_number(header.get("NAXIS2")) or 0),
                    first("BAYERPAT", "COLORTYP", "CFAPAT"), settings)


def _session_states(obj_path: Path) -> tuple[dict, dict, "eq.FilterSettings", set]:
    """``{ruta relativa: estado}``, ``{(nombre, tamaño): estado}``, el perfil de filtros y las claves de ambos con
    marca manual, según el JSON de sesión del objeto."""
    cache = ac.AnalysisCache(obj_path)
    by_rel: dict = {}
    by_name: dict = {}
    marked: set = set()
    if cache.read(migrate=False):
        for e in cache.entries:
            state = e.get("state") or {}
            if not (e.get("metrics") or state.get("manual")):
                value = ST_NEW
            else:
                value = ST_ACCEPTED if state.get("useful", True) else ST_REJECTED
            by_rel[e.get("rel_path")] = value
            by_name[(e.get("name"), e.get("size"))] = value
            if state.get("manual"):
                marked |= {e.get("rel_path"), (e.get("name"), e.get("size"))}
    return by_rel, by_name, eq.FilterSettings.from_dict((cache.session or {}).get("filter_profile")), marked


def _is_calibration_path(path: Path, base: Path) -> bool:
    try:
        parts = path.relative_to(base).parts[:-1]
    except ValueError:
        parts = path.parts[:-1]
    if any(p in _CALIB_FOLDERS for p in parts):
        return True
    return path.name.split("_", 1)[0].lower() in _CALIB_PREFIX


def _result_dir_kind(path: Path, owner: Path) -> Optional[str]:
    """Lo que hay en ``<objeto>/stacked|processed/`` no son tomas (el escaneo ni lo lee)."""
    first = path.relative_to(owner).parts[0].lower()
    return {st.STACKED_DIR: sd.KIND_STACK, st.PROCESSED_DIR: sd.KIND_PROCESSED}.get(first)


def list_files(folders: list, base: Path, objects: list, cancelled: CancelCb = _never,
               ignored: Optional[dict] = None) -> list[FileRow]:
    """Archivos de ``folders`` y sus subcarpetas (sin los propios de la app ni ocultos). ``objects``: carpetas
    de los objetos, para tomar el estado de cada toma de su JSON de sesión. ``ignored``: ``{ruta: tipo}`` de los
    FITS que el escaneo descartó como tomas (``LibraryObject.ignored_kinds``)."""
    objects = [Path(o) for o in objects]
    ignored = ignored or {}
    states: dict = {}
    rows: dict = {}
    for top in map(Path, folders):
        for dirpath, dirnames, names in os.walk(top):
            if cancelled():
                break
            dirnames[:] = sorted((d for d in dirnames
                                  if not d.startswith((".", "$")) and d not in (cat.bk.CATALOG_DIR, dn.LEGACY_CATALOG)), key=str.lower)
            here = Path(dirpath)
            owner = next((o for o in objects if here == o or o in here.parents), None)
            if owner is not None and owner not in states:
                states[owner] = _session_states(owner)
            rel_folder = here.relative_to(top).as_posix()
            for name in sorted(names, key=str.lower):
                if name.startswith(".") or sd.APP_FILES.match(name) or name.lower() == cat.DB_NAME:
                    continue
                path = here / name
                try:
                    info = path.stat()
                except OSError:
                    continue
                state, kind, manual = ST_OTHER, "", False
                if im.is_fits_name(name):
                    if _is_calibration_path(path, base):
                        state = ST_CALIB
                    elif str(path) in ignored:
                        state, kind = ST_IGNORED, ignored[str(path)]
                    elif owner is not None and (done := _result_dir_kind(path, owner)):
                        state, kind = ST_IGNORED, done
                    elif owner is not None:
                        by_rel, by_name, _settings, marked = states[owner]
                        rel = path.relative_to(owner).as_posix()
                        state = by_rel.get(rel) or by_name.get((name, info.st_size), ST_NEW)
                        manual = (rel if rel in by_rel else (name, info.st_size)) in marked
                    else:
                        state = ST_NEW
                rows[path] = FileRow(path, "" if rel_folder == "." else rel_folder, info.st_size, info.st_mtime, state,
                                     states[owner][2] if owner is not None else None, kind, owner, manual)
    return list(rows.values())


def format_duration(seconds: float) -> str:
    """``9300`` → ``2 h 35 min``; menos de un minuto → ``45 s`` (igual en los dos idiomas)."""
    if seconds <= 0:
        return "—"
    if seconds < 60:
        return f"{seconds:.0f} s"
    hours, minutes = divmod(int(round(seconds / 60)), 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes:02d} min"
