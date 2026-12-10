"""
file_organizer.py
=================

Gestión de la estructura de carpetas dentro de la Carpeta Raíz (la carpeta de un objeto):

    <objeto>/
        light/<FILTRO>/       tomas aceptadas agrupadas por filtro
        all/                  temporal: aceptadas juntas para apilar, con registro para devolverlas (``restore_all``)
        rejected/             tomas rechazadas
        stacked/ processed/   resultados del usuario: no se leen ni se tocan

``organized/<FILTRO>/`` es la disposición anterior: se lee igual y ORGANIZE la pasa a ``light/``.

Todas las operaciones son reversibles (solo se mueven archivos, nunca se
borran, salvo el envío explícito a la Papelera con send2trash).

Este módulo no depende de Qt. Las funciones largas aceptan un callback de
progreso ``progress(done, total, mensaje)`` y una función ``cancelled()``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from astropy.io import fits
from send2trash import send2trash

from . import recycle_bin as rb
from . import stack_detect as sd
from .i18n import plural, tr
from .filter_names import canonical_filter_name
from .fits_processor import REASON_UNREADABLE, FrameInfo, is_fits_file, read_frame_info

LIGHT_DIR = "light"
ORGANIZED_DIR = "organized"           # disposición anterior
ALL_DIR = "all"
REJECTED_DIR = "rejected"
MANAGED_DIRS = (LIGHT_DIR, ORGANIZED_DIR, ALL_DIR, REJECTED_DIR)
RESULT_DIRS = ("stacked", "processed")        # masters y exportaciones del usuario: fuera del recorrido
ALL_JOURNAL = "fits_organizer_all.json"       # de dónde salió cada toma que está en all/
# Vistas previas JPG/PNG de las tomas (ASIAIR las guarda junto al FITS). Solo ORGANIZE FILES las mueve aquí
# (plana, mismo nombre; colisión → _1, _2…). No se crea si no hay previews.
PREVIEWS_DIR = "previews"

# Estado del botón reversible
MODE_ORGANIZED = "organized"   # aceptadas en organized/<FILTRO>  -> botón "SEND TO SINGLE FOLDER"
MODE_ALL = "all"               # aceptadas en all/                -> botón "REORGANIZE"
MODE_NONE = "none"             # aún no organizado             -> botón deshabilitado

ProgressCb = Callable[[int, int, str], None]
CancelCb = Callable[[], bool]

# Ubicación de cada archivo respecto a la raíz
LOC_RAW = "raw"
LOC_ORGANIZED = "organized"
LOC_ALL = "all"
LOC_REJECTED = "rejected"
LOC_PREVIEWS = "previews"


def _noop_progress(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


@dataclass
class OperationResult:
    moved: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    removed_uids: list[int] = field(default_factory=list)   # para la papelera
    cancelled: bool = False
    previews_moved: int = 0        # vistas previas llevadas a previews/ (solo ORGANIZE FILES)

    def summary(self) -> str:
        parts = [plural(self.moved, "{n} archivo procesado", "{n} archivos procesados",
                        "{n} file processed", "{n} files processed")]
        if self.previews_moved:
            parts.append(tr("{n} previews a {d}/", "{n} previews to {d}/", n=self.previews_moved, d=PREVIEWS_DIR))
        if self.skipped:
            parts.append(plural(self.skipped, "{n} ya estaba en su sitio", "{n} ya estaban en su sitio",
                                "{n} already in place", "{n} already in place"))
        if self.errors:
            parts.append(plural(len(self.errors), "{n} error", "{n} errores", "{n} error", "{n} errors"))
        if self.cancelled:
            parts.append(tr("operación cancelada", "operation cancelled"))
        return ", ".join(parts)


# --------------------------------------------------------------------------- #
# Escaneo y ubicación
# --------------------------------------------------------------------------- #

def location_of(path: Path, root: Path) -> str:
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return LOC_RAW
    first = rel.parts[0].lower() if len(rel.parts) > 1 else ""
    if first == ORGANIZED_DIR or (first == LIGHT_DIR and len(rel.parts) > 2):
        return LOC_ORGANIZED
    if first == ALL_DIR:
        return LOC_ALL
    if first == REJECTED_DIR:
        return LOC_REJECTED
    if first == PREVIEWS_DIR:
        return LOC_PREVIEWS
    return LOC_RAW


def _walk_dirs(root: Path, dirpath: str, dirnames: list, include_results: bool = False) -> list:
    """Subcarpetas a recorrer: sin ocultas y, en el primer nivel, sin ``stacked/`` ni ``processed/``."""
    top = Path(dirpath) == root and not include_results
    return sorted(d for d in dirnames if not d.startswith(".") and not (top and d.lower() in RESULT_DIRS))


def _skip_all_duplicates(paths: list, root: Path) -> list:
    """Una toma en ``all/`` que también está fuera (mismo nombre y tamaño) se cuenta una sola vez."""
    in_all = [p for p in paths if location_of(p, root) == LOC_ALL]
    if not in_all:
        return paths

    def key(p: Path):
        try:
            return p.name.lower(), p.stat().st_size
        except OSError:
            return p.name.lower(), None

    skip = set(in_all)
    outside = {key(p) for p in paths if p not in skip}
    return [p for p in paths if p not in skip or key(p) not in outside]


def find_fits_files(root: Path, include_results: bool = False) -> list[Path]:
    """Busca recursivamente .fits/.fit/.fts (sin seguir enlaces, ignora ocultos)."""
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = _walk_dirs(root, dirpath, dirnames, include_results)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if is_fits_file(p):
                found.append(p)
    return found


def rel_path(path: Path, root: Path) -> str:
    """Ruta relativa a la raíz en formato POSIX (misma forma que el caché)."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def in_results(path: Path, root: Path) -> bool:
    """¿Está en la ``stacked/`` o ``processed/`` del objeto?"""
    return is_within(Path(path).parent, [Path(root) / name for name in RESULT_DIRS])


def is_surely_light(frame: FrameInfo) -> bool:
    """Una toma sin lugar a dudas (``IMAGETYP`` Light y ninguna señal de apilado o procesado, sin contar el nombre
    de la carpeta). Lo que hay en ``stacked/`` / ``processed/`` solo se trata como toma si lo es así: el resto son
    resultados del usuario."""
    if frame.error or frame.detection is None or "light" not in str(frame.detection.imagetyp).lower():
        return False
    try:
        headers = [fits.getheader(frame.path, ext=0, ignore_missing_end=True)]
    except (OSError, ValueError):
        return False
    return sd.score_headers(headers, Path(frame.path.name)).score == 0


def find_non_fits_files(root: Path) -> list[Path]:
    """Archivos que no son FITS (para listarlos como ignorados; solo los previews se mueven, a previews/).

    Mismo recorrido que ``find_fits_files``; omite los archivos propios de la app y del sistema.
    """
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = _walk_dirs(root, dirpath, dirnames)
        for name in sorted(filenames):
            if name.startswith(".") or sd.APP_FILES.match(name):
                continue
            p = Path(dirpath) / name
            if p.is_file() and not is_fits_file(p):
                found.append(p)
    return found


def find_override(overrides: Optional[dict], rel: str, name: str, size: Optional[int]) -> Optional[str]:
    """Decisión manual («frame» / «ignore») de un archivo: por ruta relativa o por nombre + tamaño."""
    if not overrides:
        return None
    o = overrides.get(rel)
    if isinstance(o, dict) and o.get("action") in (sd.OVERRIDE_FRAME, sd.OVERRIDE_IGNORE):
        return o["action"]
    for o in overrides.values():
        if isinstance(o, dict) and o.get("name") == name and size is not None and o.get("size") == size \
                and o.get("action") in (sd.OVERRIDE_FRAME, sd.OVERRIDE_IGNORE):
            return o["action"]
    return None


def load_project(root: Path, progress: ProgressCb = _noop_progress,
                 cancelled: CancelCb = _never, overrides: Optional[dict] = None,
                 ignored_out: Optional[list] = None, include_results: bool = False) -> list[FrameInfo]:
    """Lee los headers de todas las tomas de la raíz.

    **La subcarpeta no decide el estado**: una toma en ``rejected/``, ``organized/`` o ``all/`` se carga
    igual que una suelta en la raíz (nueva, sin analizar). El estado Aceptada / Rechazada, las marcas ✋ y
    las métricas solo salen del JSON de sesión (``AnalysisCache.match_and_restore``); sin JSON, nada se
    recuerda. ORGANIZE FILES pone luego cada toma en la carpeta de su estado.

    Los FITS que **no son tomas** (apilados, masters de calibración, intermedios procesados, FITS sin
    imagen; ver ``stack_detect``) y los archivos que no son FITS **no se devuelven**: van a
    ``ignored_out`` (lista de ``stack_detect.IgnoredFile``) y así nunca se analizan, cuentan, muestran,
    mueven ni envían a la Papelera. ``overrides`` = ``{rel_path: {"action": "frame"|"ignore", ...}}``
    (decisiones del usuario, guardadas en el caché).
    """
    root = Path(root)
    paths = _skip_all_duplicates(find_fits_files(root, include_results), root)
    infos: list[FrameInfo] = []
    total = len(paths)
    for i, p in enumerate(paths):
        if cancelled():
            break
        progress(i, total, tr("Leyendo {name}", "Reading {name}", name=p.name))
        infos.append(read_frame_info(p, root))

    # Segunda pasada: tamaño distinto de la mayoría de su carpeta (solo suma a los dudosos)
    sd.apply_folder_context((f.detection, f.width, f.height, str(f.path.parent))
                            for f in infos if f.detection is not None)

    frames: list[FrameInfo] = []
    ignored: list = []
    for info in infos:
        p = info.path
        rel = rel_path(p, root)
        try:
            size = p.stat().st_size
        except OSError:
            size = None
        det = info.detection
        auto_kind = sd.KIND_NO_IMAGE if info.no_image else (det.kind if det is not None else None)
        reasons = [tr("FITS válido sin ninguna imagen 2D", "Valid FITS without any 2D image")] if info.no_image else (list(det.reasons) if det else [])
        ov = find_override(overrides, rel, p.name, size)
        if ov == sd.OVERRIDE_IGNORE or (auto_kind is not None and ov != sd.OVERRIDE_FRAME):
            kind = auto_kind or sd.KIND_FORCED
            ignored.append(sd.IgnoredFile(path=p, rel_path=rel, kind=kind, reasons=reasons,
                                          score=det.score if det else 0, size=size,
                                          detected_kind=auto_kind, override=ov))
            continue
        if ov == sd.OVERRIDE_FRAME and auto_kind is not None:
            # El usuario lo quiere como toma: se lista también en «Archivos ignorados» para poder deshacerlo
            ignored.append(sd.IgnoredFile(path=p, rel_path=rel, kind=auto_kind, reasons=reasons,
                                          score=det.score if det else 0, size=size,
                                          detected_kind=auto_kind, override=ov))
        if info.error:
            # FITS ilegible: rechazada por defecto (irá a rejected/, nunca se borra solo)
            info.useful = False
            info.reject_reasons = [REASON_UNREADABLE]   # rejection.reason_text lo traduce
        frames.append(info)

    if not cancelled():
        # Índice de FITS por nombre base (en toda la raíz: el preview puede haberse quedado atrás si la toma
        # ya se organizó) para reconocer las vistas previas
        fits_sizes: dict = {}
        for p in paths:
            try:
                fits_sizes.setdefault(p.stem.lower(), (p.name, p.stat().st_size))
            except OSError:
                pass
        for p in find_non_fits_files(root):
            try:
                size = p.stat().st_size
            except OSError:
                size = None
            in_prev = location_of(p, root) == LOC_PREVIEWS
            why = sd.match_preview(p, size, fits_sizes)
            if why or (in_prev and sd.preview_key(p) is not None):
                ignored.append(sd.IgnoredFile(
                    path=p, rel_path=rel_path(p, root), kind=sd.KIND_PREVIEW, size=size, in_previews=in_prev,
                    reasons=[why or tr("en previews/", "in previews/")]
                    + ([] if in_prev else [tr("ORGANIZE FILES lo moverá a previews/",
                                              "ORGANIZE FILES will move it to previews/")])))
                continue
            ignored.append(sd.IgnoredFile(path=p, rel_path=rel_path(p, root), kind=sd.KIND_NOT_FITS,
                                          reasons=[tr("extensión «{ext}»: no es una imagen FITS",
                                                     "extension “{ext}”: not a FITS image",
                                                     ext=p.suffix or tr("sin extensión", "no extension"))],
                                          size=size))
    if ignored_out is not None:
        ignored_out.extend(ignored)
    apply_folder_filters(frames, root)
    progress(total, total, tr("Lectura completada", "Reading complete"))
    return frames


def detect_mode(root: Path, frames: Optional[Iterable[FrameInfo]] = None) -> str:
    """Estado del botón reversible según dónde están las aceptadas.

    Solo para migrar un JSON antiguo (sin ``session.layout``). Al abrir una carpeta la disposición sale del
    JSON de sesión; sin JSON es ``MODE_NONE`` aunque existan organized/ o all/.
    """
    root = Path(root)
    if frames is None:
        frames = [FrameInfo(path=p) for p in find_fits_files(root)]
    n_org = n_all = 0
    for f in frames:
        loc = location_of(f.path, root)
        if loc == LOC_ORGANIZED:
            n_org += 1
        elif loc == LOC_ALL:
            n_all += 1
    if n_all == 0 and n_org == 0:
        return MODE_NONE
    return MODE_ALL if n_all > n_org else MODE_ORGANIZED


# --------------------------------------------------------------------------- #
# Movimiento de archivos
# --------------------------------------------------------------------------- #

def unique_destination(dest_dir: Path, filename: str) -> Path:
    """Evita sobrescribir: añade _1, _2, ... si el nombre ya existe."""
    target = dest_dir / filename
    if not target.exists():
        return target
    stem, suffix = Path(filename).stem, Path(filename).suffix
    i = 1
    while True:
        candidate = dest_dir / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def _move(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if src.parent.resolve() == dest_dir.resolve():
        return src
    target = unique_destination(dest_dir, src.name)
    shutil.move(str(src), str(target))
    return target


def ensure_structure(root: Path) -> None:
    for d in (LIGHT_DIR, REJECTED_DIR):
        (Path(root) / d).mkdir(parents=True, exist_ok=True)


def _remove_empty_filter_dirs(root: Path) -> None:
    for name in (LIGHT_DIR, ORGANIZED_DIR):
        top = Path(root) / name
        if not top.is_dir():
            continue
        for sub in top.iterdir():
            if sub.is_dir():
                try:
                    if not any(sub.iterdir()):
                        sub.rmdir()
                except OSError:
                    pass
        if name == ORGANIZED_DIR:
            try:
                top.rmdir()                  # disposición anterior: fuera si quedó vacía
            except OSError:
                pass


def is_within(path: Path, folders) -> bool:
    """¿``path`` es una de ``folders`` o está dentro de alguna? (sin distinguir mayúsculas en Windows)"""
    text = os.path.normcase(str(path))
    for folder in folders:
        top = os.path.normcase(str(folder))
        if text == top or text.startswith(top.rstrip("\\/") + os.sep):
            return True
    return False


def target_dir_for(frame: FrameInfo, root: Path, mode: str) -> Path:
    """Carpeta de la toma según su estado. Si ya está en ella **o en una subcarpeta creada por el usuario**
    (``light/Ha/mejores/``), se queda donde está: ordenar no aplana esas carpetas."""
    root = Path(root)
    if not frame.useful:
        folder = root / REJECTED_DIR
    elif mode == MODE_ALL:
        folder = root / ALL_DIR
    else:
        folder = root / LIGHT_DIR / frame.filter_name
    return frame.path.parent if is_within(frame.path.parent, [folder]) else folder


def folder_filter_of(rel: str) -> Optional[str]:
    """Filtro que impone la carpeta: lo que está en una carpeta extra dentro de un filtro
    (``light/<FILTRO>/<extra>/toma.fits``) cuenta como toma de ese filtro, diga lo que diga su encabezado."""
    parts = Path(rel).parts
    if len(parts) >= 4 and parts[0].lower() in (LIGHT_DIR, ORGANIZED_DIR):
        return parts[1]
    return None


def apply_folder_filters(frames: Iterable[FrameInfo], root: Path) -> None:
    """Pone ``folder_filter`` (y el nombre del filtro) a las tomas de carpetas extra; las que están en ``all/``
    se miran por la carpeta de la que salieron."""
    root = Path(root)
    origins = {e["to"]: e["from"] for e in read_all_journal(root)}
    for f in frames:
        rel = rel_path(f.path, root)
        name = folder_filter_of(origins.get(rel, rel))
        if name:
            f.folder_filter = name
            f.filter_name = canonical_filter_name(name)


def stale_filter_dirs(root: Path, frames: Iterable[FrameInfo]) -> dict[str, str]:
    """Carpetas ``light/<nombre>/`` (u ``organized/<nombre>/``) con aceptadas cuyo filtro canónico es otro.

    Devuelve ``{carpeta actual: nombre canónico}`` (p. ej. ``{"Blue": "B", "HA": "Ha"}``) para
    avisar de que ORGANIZE FILES / REORGANIZE las unificará. No toca el disco.
    """
    root = Path(root)
    out: dict[str, str] = {}
    for f in frames:
        if not f.useful or location_of(f.path, root) != LOC_ORGANIZED:
            continue
        try:
            parts = f.path.relative_to(root).parts
        except ValueError:
            continue
        if len(parts) >= 3 and parts[1] != f.filter_name:
            out[parts[1]] = f.filter_name
    return out


def _only_tracked(folder: Path, frames: list[FrameInfo]) -> bool:
    """True si ``folder`` solo contiene tomas cargadas (sin subcarpetas ni otros archivos)."""
    tracked = {f.path.name for f in frames if f.path.parent == folder}
    try:
        return all(e.is_file() and e.name in tracked for e in folder.iterdir())
    except OSError:
        return False


def _fix_filter_dir_case(root: Path, frames: list[FrameInfo]) -> None:
    """``light/HA`` → ``light/Ha`` cuando solo cambia mayúsculas/minúsculas.

    En Windows/macOS (sin distinguir mayúsculas) mover a ``light/Ha`` dejaría las tomas en
    ``HA``: se renombra la carpeta (vía nombre temporal) y se actualiza ``frame.path``.
    Si falla, se deja como está (las tomas siguen siendo accesibles).
    """
    org = Path(root) / LIGHT_DIR
    if not org.is_dir():
        return
    wanted = {f.filter_name for f in frames if f.useful}
    try:
        existing = [d for d in org.iterdir() if d.is_dir()]
    except OSError:
        return
    names = {d.name for d in existing}
    for name in wanted:
        if name in names:
            continue
        for d in existing:
            if d.name != name and d.name.casefold() == name.casefold():
                if not _only_tracked(d, frames):
                    break       # contiene archivos que no son tomas (apilados, no FITS…): no se renombra
                tmp = org / f".rename-{name}-tmp"
                try:
                    os.rename(d, tmp)
                    os.rename(tmp, org / name)
                except OSError:
                    if tmp.exists() and not d.exists():
                        try:
                            os.rename(tmp, d)
                        except OSError:
                            pass
                    break
                for f in frames:
                    if f.path.parent == d:
                        f.path = org / name / f.path.name
                names.discard(d.name)
                names.add(name)
                break


def apply_layout(frames: list[FrameInfo], root: Path, mode: str,
                 progress: ProgressCb = _noop_progress,
                 cancelled: CancelCb = _never) -> OperationResult:
    """Coloca cada toma donde le corresponde y actualiza ``frame.path``.

    * Aceptadas   -> ``light/<FILTRO>/`` (mode=organized) o ``all/`` (mode=all, anotando antes en ``ALL_JOURNAL``)
    * No aceptadas -> ``rejected/``

    Se usa para organizar, PREPARE FOR STACKING (mode=all) y al terminar un análisis.
    """
    root = Path(root)
    ensure_structure(root)
    if mode == MODE_ORGANIZED:
        _fix_filter_dir_case(root, frames)       # light/HA → light/Ha (nombre canónico)
    res = OperationResult()
    targets: dict = {}
    if mode == MODE_ALL:
        try:
            targets = _journal_moves(frames, root)
        except OSError as exc:                   # sin registro no se mueve nada a all/
            res.errors.append(f"{ALL_JOURNAL}: {exc}")
            return res
    elif mode == MODE_ORGANIZED:
        targets = _origins_in_all(frames, root)  # lo de all/ vuelve a la carpeta extra de la que salió
    total = len(frames)
    for i, f in enumerate(frames):
        if cancelled():
            res.cancelled = True
            break
        progress(i, total, tr("Moviendo {name}", "Moving {name}", name=f.name))
        if not f.path.exists():
            res.errors.append(tr("{name}: el archivo ya no existe", "{name}: the file no longer exists", name=f.name))
            continue
        if not is_fits_file(f.path):
            res.skipped += 1            # nunca se mueve un archivo que no es FITS
            continue
        try:
            target = targets.get(f.uid)
            if target is not None:
                if target.exists():
                    raise FileExistsError(str(target))
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f.path), str(target))
                new_path = target
            else:
                new_path = _move(f.path, target_dir_for(f, root, mode))
            if new_path == f.path:
                res.skipped += 1
            else:
                f.path = new_path
                res.moved += 1
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"{f.name}: {exc}")
    _remove_empty_filter_dirs(root)
    _trim_journal(root)
    progress(total, total, tr("Movimiento completado", "Move complete"))
    return res


# --------------------------------------------------------------------------- #
# all/ temporal y reversible (para apilar)
# --------------------------------------------------------------------------- #

def read_all_journal(root: Path) -> list:
    """Entradas ``{name, size, from, to}`` (rutas relativas al objeto) de las tomas llevadas a ``all/``."""
    try:
        data = json.loads((Path(root) / ALL_JOURNAL).read_text(encoding="utf-8"))
        entries = data["entries"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [e for e in entries if isinstance(e, dict) and all(
        isinstance(e.get(k), str) and ".." not in Path(e[k]).parts and not Path(e[k]).is_absolute()
        for k in ("name", "from", "to"))]


def _write_all_journal(root: Path, entries: list) -> None:
    path = Path(root) / ALL_JOURNAL
    if not entries:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"format": "fits-organizer-all", "version": 1, "entries": entries}, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _journal_moves(frames: list, root: Path) -> dict:
    """Decide el nombre de cada aceptada dentro de ``all/`` y lo anota **antes** de mover. ``{uid: destino}``."""
    folder = root / ALL_DIR
    entries = read_all_journal(root)
    taken = {p.name.lower() for p in folder.iterdir()} if folder.is_dir() else set()
    targets: dict = {}
    for f in frames:
        if not f.useful or location_of(f.path, root) == LOC_ALL or not f.path.is_file() or not is_fits_file(f.path):
            continue
        stem, suffix, name, k = f.path.stem, f.path.suffix, f.path.name, 0
        while name.lower() in taken:
            k += 1
            name = f"{stem}_{k}{suffix}"
        taken.add(name.lower())
        targets[f.uid] = folder / name
        entries = [e for e in entries if e["to"] != f"{ALL_DIR}/{name}"]
        home = root / LIGHT_DIR / f.filter_name
        origin = rel_path(f.path, root) if is_within(f.path.parent, [home]) \
            else f"{LIGHT_DIR}/{f.filter_name}/{f.path.name}"
        entries.append({"name": f.path.name, "size": f.path.stat().st_size, "from": origin, "to": f"{ALL_DIR}/{name}"})
    if targets:
        _write_all_journal(root, entries)
    return targets


def _origins_in_all(frames: list, root: Path) -> dict:
    """``{uid: destino}`` de las aceptadas que están en ``all/`` y salieron de dentro de su filtro."""
    origins = {e["to"]: e["from"] for e in read_all_journal(root)}
    targets: dict = {}
    for f in frames:
        origin = origins.get(rel_path(f.path, root)) if f.useful and origins else None
        if origin and is_within(root / origin, [root / LIGHT_DIR / f.filter_name]) and not (root / origin).exists():
            targets[f.uid] = root / origin
    return targets


def trim_all_journal(root: Path) -> None:
    """Tras borrar archivos: quita del registro de ``all/`` lo que ya no está."""
    _trim_journal(Path(root))


def prepared_in(root: Path, folders: list) -> bool:
    """¿Hay algo en ``all/`` que haya salido de ``folders`` o esté dentro de ellas?"""
    root = Path(root)
    for e in read_all_journal(root):
        if (root / e["to"]).is_file() and (is_within(root / e["from"], folders) or is_within(root / e["to"], folders)):
            return True
    return any(is_within(p, folders) for p in _loose_in_all(root))


def _trim_journal(root: Path) -> None:
    """Quita del registro lo que ya no está en ``all/``."""
    entries = read_all_journal(root)
    if entries:
        left = [e for e in entries if (Path(root) / e["to"]).is_file()]
        if len(left) != len(entries):
            _write_all_journal(root, left)


def _loose_in_all(root: Path) -> list[Path]:
    folder = Path(root) / ALL_DIR
    try:
        return sorted(p for p in folder.iterdir() if p.is_file() and is_fits_file(p))
    except OSError:
        return []


def is_prepared(root: Path) -> bool:
    """¿Quedan tomas en ``all/`` (preparado para apilar, o un cierre a medias)?"""
    root = Path(root)
    if any((root / e["to"]).is_file() for e in read_all_journal(root)):
        return True
    for path in _loose_in_all(root):             # sin registro: solo cuenta lo que es una toma
        info = read_frame_info(path, root)
        if info.detection is None or info.detection.kind is None:
            return True
    return False


def restore_all(root: Path, progress: ProgressCb = _noop_progress, cancelled: CancelCb = _never,
                scope: Optional[list] = None) -> OperationResult:
    """Devuelve las tomas de ``all/`` a su ``light/<FILTRO>/``. Se puede repetir si queda a medias.

    Las del registro se reconocen por nombre y tamaño; las que no estén anotadas van al filtro de su encabezado.
    Apilados y masters que se hayan guardado en ``all/`` se quedan. Con ``scope`` (carpetas) solo vuelve lo que
    salió de ellas o está dentro de ellas."""
    root = Path(root)
    res = OperationResult()
    entries = read_all_journal(root)
    left: list = []
    handled: set = set()
    for i, e in enumerate(entries):
        source, origin = root / e["to"], root / e["from"]
        if cancelled():
            res.cancelled = True
            left.extend(entries[i:])
            break
        progress(i, len(entries), tr("Moviendo {name}", "Moving {name}", name=e["name"]))
        handled.add(source.name.lower())
        if scope and not (is_within(origin, scope) or is_within(source, scope)):
            left.append(e)
            continue
        try:
            if source.is_file() and source.stat().st_size == e["size"]:
                origin.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(unique_destination(origin.parent, e["name"])))
                res.moved += 1
            elif not (origin.is_file() and origin.stat().st_size == e["size"]):
                if source.is_file():
                    left.append(e)
                    res.errors.append(tr("{name}: cambió en all/; se deja ahí", "{name}: changed in all/; left there",
                                         name=e["name"]))
                else:
                    res.errors.append(tr("{name}: no está ni en all/ ni en su filtro",
                                         "{name}: neither in all/ nor in its filter folder", name=e["name"]))
        except OSError as exc:
            left.append(e)
            res.errors.append(f"{e['name']}: {exc}")
    if not res.cancelled:
        for path in _loose_in_all(root):
            if path.name.lower() in handled or (scope and not is_within(path, scope)):
                continue
            info = read_frame_info(path, root)
            if info.no_image or info.error or (info.detection is not None and info.detection.kind is not None):
                continue
            try:
                _move(path, root / LIGHT_DIR / info.filter_name)
                res.moved += 1
            except OSError as exc:
                res.errors.append(f"{path.name}: {exc}")
    _write_all_journal(root, left)
    return res


def move_previews(items: list, root: Path, progress: ProgressCb = _noop_progress,
                  cancelled: CancelCb = _never) -> OperationResult:
    """Mueve las vistas previas (``stack_detect.IgnoredFile`` con ``to_move``) a ``previews/`` (plana).

    Solo la llama ORGANIZE FILES (SEND TO SINGLE FOLDER / REORGANIZE no tocan previews). Actualiza
    ``path``, ``rel_path`` e ``in_previews`` de cada elemento movido. Nunca sobrescribe (sufijo _1, _2…)
    y nunca toca un archivo que no sea un preview reconocido.
    """
    root = Path(root)
    res = OperationResult()
    todo = [it for it in items if getattr(it, "to_move", False)]
    total = len(todo)
    for i, it in enumerate(todo):
        if cancelled():
            res.cancelled = True
            break
        progress(i, total, tr("Moviendo preview {name}", "Moving preview {name}", name=it.name))
        if not it.path.is_file():
            res.errors.append(tr("{name}: el archivo ya no existe", "{name}: the file no longer exists", name=it.name))
            continue
        try:
            new_path = _move(it.path, root / PREVIEWS_DIR)
            it.path = new_path
            it.rel_path = rel_path(new_path, root)
            it.in_previews = True
            it.reasons = [r for r in it.reasons if not r.startswith("ORGANIZE FILES")]
            res.moved += 1
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"{it.name}: {exc}")
    return res


def organize_with_previews(frames: list[FrameInfo], root: Path, previews: list,
                           progress: ProgressCb = _noop_progress,
                           cancelled: CancelCb = _never) -> OperationResult:
    """ORGANIZE FILES: ``apply_layout(mode=organized)`` + vistas previas a ``previews/``."""
    res = apply_layout(frames, root, MODE_ORGANIZED, progress, cancelled)
    if res.cancelled or not any(getattr(it, "to_move", False) for it in previews or []):
        return res
    pr = move_previews(previews, root, progress, cancelled)
    res.previews_moved = pr.moved
    res.errors.extend(pr.errors)
    res.cancelled = pr.cancelled
    return res


def organize(frames, root, progress=_noop_progress, cancelled=_never) -> OperationResult:
    return apply_layout(frames, root, MODE_ORGANIZED, progress, cancelled)


def send_to_single_folder(frames, root, progress=_noop_progress, cancelled=_never) -> OperationResult:
    return apply_layout(frames, root, MODE_ALL, progress, cancelled)


def reorganize(frames, root, progress=_noop_progress, cancelled=_never) -> OperationResult:
    return apply_layout(frames, root, MODE_ORGANIZED, progress, cancelled)


# --------------------------------------------------------------------------- #
# Papelera
# --------------------------------------------------------------------------- #

def _windows_trash_is_safe() -> bool:
    """¿Está disponible la vía de ``send2trash`` que **nunca** borra de forma permanente? (necesita pywin32).
    La vía antigua (SHFileOperation) borra sin preguntar lo que no cabe o no puede ir a la Papelera."""
    try:
        import send2trash.win.modern  # noqa: F401
    except ImportError:
        return False
    return True


def send_to_trash(path) -> None:
    """Envía un archivo o carpeta a la Papelera del sistema. Si no se puede (unidad sin Papelera, red…) lanza
    ``OSError`` y **no borra nada**. En Windows se comprueba antes (``recycle_bin.blocker``)."""
    if sys.platform.startswith("win") and not _windows_trash_is_safe():
        raise OSError(tr("falta el componente pywin32 para usar la Papelera con seguridad (en Windows: run.bat "
                         "--reinstall); no se ha borrado nada",
                         "the pywin32 component needed to use the Recycle Bin safely is missing (on Windows: "
                         "run.bat --reinstall); nothing was deleted"))
    why = rb.blocker(path) if sys.platform.startswith("win") else None
    if why:
        raise OSError(tr("{why}; no se ha borrado", "{why}; it was not deleted", why=why))
    try:
        send2trash(str(path))
    except OSError as exc:
        raise OSError(tr("no se pudo enviar a la Papelera (¿la unidad no tiene Papelera?); no se ha borrado: {e}",
                         "could not send it to the Trash (does the drive have one?); it was not deleted: {e}",
                         e=exc)) from exc


def trash_frames(frames: list[FrameInfo], progress: ProgressCb = _noop_progress,
                 cancelled: CancelCb = _never) -> OperationResult:
    """Envía las tomas a la Papelera del sistema (recuperables) con send2trash."""
    res = OperationResult()
    total = len(frames)
    for i, f in enumerate(frames):
        if cancelled():
            res.cancelled = True
            break
        progress(i, total, tr("Enviando a la papelera {name}", "Sending to the trash {name}", name=f.name))
        if f.path.exists() and not is_fits_file(f.path):
            res.errors.append(tr("{name}: no es un FITS, no se envía a la Papelera",
                                  "{name}: not a FITS file, not sent to the Trash", name=f.name))
            continue
        try:
            if f.path.exists():
                send_to_trash(f.path)
            res.moved += 1
            res.removed_uids.append(f.uid)
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"{f.name}: {exc}")
    progress(total, total, tr("Papelera completada", "Trash complete"))
    return res


# --------------------------------------------------------------------------- #
# Mostrar en el Explorador / Finder (menú de clic derecho del listado). Solo abre una ventana del
# gestor de archivos: no mueve, renombra ni toca la toma.
# --------------------------------------------------------------------------- #

def reveal_label(platform: Optional[str] = None) -> str:
    """Texto de la acción según el sistema: Explorador (Windows), Finder (macOS) o carpeta (Linux)."""
    plat = platform or sys.platform
    if plat.startswith("win"):
        return tr("Mostrar en el Explorador", "Show in Explorer")
    if plat == "darwin":
        return tr("Mostrar en el Finder", "Show in Finder")
    return tr("Abrir la carpeta contenedora", "Open containing folder")


def full_path_text(path) -> str:
    """Ruta completa con los separadores del sistema (``D:\\…\\toma.fits`` en Windows)."""
    return os.path.normpath(os.path.abspath(str(path)))


def reveal_command(path, platform: Optional[str] = None):
    """Orden que abre el gestor de archivos: una **carpeta** se abre mostrando su contenido (nunca la de encima);
    un archivo se muestra seleccionado en su carpeta (en Linux solo se abre la carpeta).

    Windows: una cadena ``explorer /select,"ruta"`` tal cual (explorer.exe no entiende el entrecomillado
    que haría subprocess con una lista si la ruta tiene espacios, p. ej. ``M 50``).
    """
    plat = platform or sys.platform
    p = full_path_text(path)
    folder = os.path.isdir(p)
    if plat.startswith("win"):
        return f'explorer "{p}"' if folder else f'explorer /select,"{p}"'
    if plat == "darwin":
        return ["open", p] if folder else ["open", "-R", p]
    return ["xdg-open", p if folder else os.path.dirname(p)]


def reveal_in_file_manager(path) -> Optional[str]:
    """Abre el Explorador / Finder con la toma seleccionada. Devuelve un texto de error o None.

    Si la toma ya no existe (movida fuera de la app) abre la carpeta si sigue ahí.
    """
    p = Path(full_path_text(path))
    target = p
    if not p.exists():
        if not p.parent.is_dir():
            return tr("No se encuentra el archivo ni su carpeta:\n{p}",
                      "Neither the file nor its folder can be found:\n{p}", p=p)
        target = p.parent
    if target == p:
        cmd = reveal_command(p)
    elif sys.platform.startswith("win"):
        cmd = f'explorer "{target}"'               # carpeta sin selección
    elif sys.platform == "darwin":
        cmd = ["open", str(target)]
    else:
        cmd = ["xdg-open", str(target)]
    prog = cmd.split()[0] if isinstance(cmd, str) else cmd[0]
    try:
        kw = {}
        if sys.platform.startswith("win"):
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, **kw)
    except OSError as exc:
        return tr("No se pudo abrir el gestor de archivos ({prog}):\n{exc}",
                  "Could not open the file manager ({prog}):\n{exc}", prog=prog, exc=exc)
    return None
