"""
file_organizer.py
=================

Gestión de la estructura de carpetas dentro de la Carpeta Raíz:

    <raíz>/
        organized/<FILTRO>/   tomas aceptadas agrupadas por filtro
        all/                  tomas aceptadas en una sola carpeta
        rejected/             tomas rechazadas

Todas las operaciones son reversibles (solo se mueven archivos, nunca se
borran, salvo el envío explícito a la Papelera con send2trash).

Este módulo no depende de Qt. Las funciones largas aceptan un callback de
progreso ``progress(done, total, mensaje)`` y una función ``cancelled()``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from send2trash import send2trash

from . import stack_detect as sd
from .i18n import plural, tr
from .fits_processor import REASON_UNREADABLE, FrameInfo, is_fits_file, read_frame_info

ORGANIZED_DIR = "organized"
ALL_DIR = "all"
REJECTED_DIR = "rejected"
MANAGED_DIRS = (ORGANIZED_DIR, ALL_DIR, REJECTED_DIR)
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
    if first == ORGANIZED_DIR:
        return LOC_ORGANIZED
    if first == ALL_DIR:
        return LOC_ALL
    if first == REJECTED_DIR:
        return LOC_REJECTED
    if first == PREVIEWS_DIR:
        return LOC_PREVIEWS
    return LOC_RAW


def find_fits_files(root: Path) -> list[Path]:
    """Busca recursivamente .fits/.fit/.fts (sin seguir enlaces, ignora ocultos)."""
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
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


def find_non_fits_files(root: Path) -> list[Path]:
    """Archivos que no son FITS (para listarlos como ignorados; solo los previews se mueven, a previews/).

    Mismo recorrido que ``find_fits_files``; omite los archivos propios de la app y del sistema.
    """
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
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
                 ignored_out: Optional[list] = None) -> list[FrameInfo]:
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
    paths = find_fits_files(root)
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
    for d in MANAGED_DIRS:
        (Path(root) / d).mkdir(parents=True, exist_ok=True)


def _remove_empty_filter_dirs(root: Path) -> None:
    org = Path(root) / ORGANIZED_DIR
    if not org.is_dir():
        return
    for sub in org.iterdir():
        if sub.is_dir():
            try:
                if not any(sub.iterdir()):
                    sub.rmdir()
            except OSError:
                pass


def target_dir_for(frame: FrameInfo, root: Path, mode: str) -> Path:
    root = Path(root)
    if not frame.useful:
        return root / REJECTED_DIR
    if mode == MODE_ALL:
        return root / ALL_DIR
    return root / ORGANIZED_DIR / frame.filter_name


def stale_filter_dirs(root: Path, frames: Iterable[FrameInfo]) -> dict[str, str]:
    """Carpetas ``organized/<nombre>/`` con aceptadas cuyo filtro canónico es otro.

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
    """``organized/HA`` → ``organized/Ha`` cuando solo cambia mayúsculas/minúsculas.

    En Windows/macOS (sin distinguir mayúsculas) mover a ``organized/Ha`` dejaría las tomas en
    ``HA``: se renombra la carpeta (vía nombre temporal) y se actualiza ``frame.path``.
    Si falla, se deja como está (las tomas siguen siendo accesibles).
    """
    org = Path(root) / ORGANIZED_DIR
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

    * Aceptadas   -> ``organized/<FILTRO>/`` (mode=organized) o ``all/`` (mode=all)
    * No aceptadas -> ``rejected/``

    Se usa para los tres botones:
        ORGANIZE FILES             -> apply_layout(mode=organized)
        SEND TO SINGLE FOLDER      -> apply_layout(mode=all)
        REORGANIZE                 -> apply_layout(mode=organized)
    """
    root = Path(root)
    ensure_structure(root)
    if mode == MODE_ORGANIZED:
        _fix_filter_dir_case(root, frames)       # organized/HA → organized/Ha (nombre canónico)
    res = OperationResult()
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
        dest_dir = target_dir_for(f, root, mode)
        try:
            new_path = _move(f.path, dest_dir)
            if new_path == f.path:
                res.skipped += 1
            else:
                f.path = new_path
                res.moved += 1
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"{f.name}: {exc}")
    _remove_empty_filter_dirs(root)
    progress(total, total, tr("Movimiento completado", "Move complete"))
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
                send2trash(str(f.path))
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
    """Orden que abre el gestor de archivos con ``path`` seleccionado (o su carpeta en Linux).

    Windows: una cadena ``explorer /select,"ruta"`` tal cual (explorer.exe no entiende el entrecomillado
    que haría subprocess con una lista si la ruta tiene espacios, p. ej. ``M 50``).
    """
    plat = platform or sys.platform
    p = full_path_text(path)
    if plat.startswith("win"):
        return f'explorer /select,"{p}"'
    if plat == "darwin":
        return ["open", "-R", p]
    return ["xdg-open", os.path.dirname(p)]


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
