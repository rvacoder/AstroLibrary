"""
library.py
==========

Modelo y escaneo de la **Biblioteca** (fase 1): resume lo que hay en una carpeta base. Sin Qt.

**Solo lectura** (lo que mueve archivos desde la Biblioteca está en ``library_ops.py``): no escribe, mueve, renombra ni crea nada (tampoco el JSON de sesión ni la migración del
antiguo ``fits_analysis.json``). No abre las imágenes: usa los encabezados FITS y el JSON de sesión de cada objeto.

Disposición actual (la que crea Importar)::

    <base>/<Objeto>/…                              una Carpeta Raíz por objeto
    <base>/_Calibracion/<Tipo>/<lote>/…            Dark, DarkFlat, Flat, Bias

Cuando llegue la estructura Cámara/Año/Sesión, lo que cambia es ``object_dirs`` y ``scan_calibration``; el resto
(estadísticas por objeto y filtro) se reutiliza.

Las cifras de cada objeto son las que vería el visor al abrirlo: mismas tomas (``file_organizer.load_project``,
sin apilados ni masters) y mismos estados (``AnalysisCache.match_and_restore``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import analysis_cache as ac
from . import equipment as eq
from . import file_organizer as fo
from . import importer as im
from .filter_names import canonical_filter_name
from .i18n import tr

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
class LibraryObject:
    name: str
    path: Path
    total: Stats = field(default_factory=Stats)
    filters: dict = field(default_factory=dict)      # nombre canónico del filtro → Stats
    calibration_inside: int = 0                      # darks/flats/bias sueltos en la carpeta: no cuentan como tomas
    ignored: int = 0                                 # apilados, masters, procesados (los que el visor ignora)
    has_session: bool = False
    session_error: Optional[str] = None
    layout: str = fo.MODE_NONE                       # disposición guardada (botón SEND TO SINGLE FOLDER / REORGANIZE)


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


def _subdirs(folder: Path) -> list[Path]:
    """Subcarpetas visibles de ``folder`` (sin enlaces), ordenadas sin distinguir mayúsculas."""
    with os.scandir(folder) as it:
        found = [Path(e.path) for e in it
                 if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$"))]
    return sorted(found, key=lambda p: p.name.lower())


def object_dirs(base: Path) -> list[Path]:
    """Carpetas candidatas a objeto: las de primer nivel, salvo las internas (``_Calibracion``, ``_Importaciones``…)."""
    return [p for p in _subdirs(base) if not p.name.startswith("_") and p.name.lower() != "system volume information"]


def is_object_folder(base: Path) -> bool:
    """¿La carpeta elegida como base es en realidad un solo objeto? (tiene su sesión o su estructura de carpetas)"""
    try:
        names = {p.name.lower() for p in _subdirs(base)}
        if names & {im.CALIB_DIR.lower(), "_importaciones"}:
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
    obj.ignored = sum(1 for i in ignored if i.is_fits and i.override != "frame")
    layout = (cache.session or {}).get("layout")
    if cache.legacy and cache.entries and not layout:
        layout = fo.detect_mode(folder, frames)
    obj.layout = layout if layout in (fo.MODE_ORGANIZED, fo.MODE_ALL) else fo.MODE_NONE
    profile = (cache.session or {}).get("filter_profile")
    settings = eq.FilterSettings.from_dict(profile)
    for f in frames:
        kind = im.kind_from_imagetyp(getattr(f.detection, "imagetyp", ""))
        if kind in CALIB_KINDS:
            obj.calibration_inside += 1
            continue
        name = canonical_filter_name(f.filter_raw, settings)
        try:
            mtime = f.path.stat().st_mtime
        except OSError:
            mtime = None
        night = im.night_of(f.date_obs, f.name, mtime)
        seconds, state = float(f.exptime or 0.0), _state_of(f)
        obj.total.add(seconds, state, night)
        obj.filters.setdefault(name, Stats()).add(seconds, state, night)
    return obj


def scan_calibration(base: Path, cancelled: CancelCb = _never) -> list[CalibBatch]:
    """Lotes de ``_Calibracion/<Tipo>/<lote>/`` (cuenta archivos y tamaño; no lee los FITS)."""
    out: list[CalibBatch] = []
    for kind in CALIB_KINDS:
        folder = Path(base) / im.CALIB_DIR / kind
        if not folder.is_dir():
            continue
        for batch in _subdirs(folder):
            if cancelled():
                return out
            entry = CalibBatch(kind, batch.name, batch)
            for path in fo.find_fits_files(batch):
                try:
                    entry.bytes += path.stat().st_size
                except OSError:
                    continue
                entry.files += 1
            if entry.files:
                out.append(entry)
    return out


def scan_library(base: Path, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> LibraryScan:
    """Escanea la carpeta base. ``progress(hechos, total, texto)`` cuenta objetos; un objeto con error no detiene
    los demás."""
    base = Path(base)
    scan = LibraryScan(base)
    single = is_object_folder(base)
    try:
        folders = [base] if single else object_dirs(base)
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
            if done % 25 == 0:
                progress(n, total, tr("{obj}: {done} de {count} archivos", "{obj}: {done} of {count} files",
                                      obj=folder.name, done=done, count=count))

        progress(n, total, folder.name)
        try:
            obj = scan_object(folder, inner, cancelled)
        except Exception as exc:  # noqa: BLE001 - una carpeta rara no debe tumbar la biblioteca
            scan.errors.append((folder.name, f"{type(exc).__name__}: {exc}"))
            continue
        if cancelled():
            break
        if obj.total.frames:
            scan.objects.append(obj)
        else:
            scan.other_folders.append(folder.name)
    # Sin objetos pero con FITS sueltos: la propia carpeta es el objeto (carpeta de una sesión sin estructura)
    if not scan.objects and scan.loose_files and not cancelled() and not (base / im.CALIB_DIR).is_dir():
        try:
            obj = scan_object(base, cancelled=cancelled)
            if obj.total.frames:
                scan.objects, scan.loose_files, scan.other_folders = [obj], 0, []
        except Exception as exc:  # noqa: BLE001
            scan.errors.append((base.name, f"{type(exc).__name__}: {exc}"))
    if not cancelled():
        try:
            scan.calibration = scan_calibration(base, cancelled)
        except OSError as exc:
            scan.errors.append((im.CALIB_DIR, str(exc)))
    scan.cancelled = cancelled()
    progress(total, total, "")
    return scan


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
