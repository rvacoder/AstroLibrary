"""
library_delete.py
=================

Borrar desde la Biblioteca archivos y carpetas, como en un explorador: **siempre a la Papelera del sistema**
(``file_organizer.send_to_trash``), nunca de forma permanente. Sin Qt; la confirmación la pide la ventana.

Después de borrar, el JSON de sesión del objeto que contenía los archivos queda coherente: salen sus entradas (y
las del registro de ``all/``); lo demás no se toca. Borrar la carpeta de un objeto se lleva su JSON.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import analysis_cache as ac
from . import catalog as cat
from . import file_organizer as fo
from . import importer as im
from . import reanalysis as ra
from . import structure as st
from .i18n import tr

ProgressCb = Callable[[int, int, str], None]
CancelCb = Callable[[], bool]

_CALIB_FOLDERS = tuple(n.lower() for n in (st.FLATS_DIR, st.DARKFLATS_DIR, *st.MASTER_DIRS,
                                               im.CALIB_DIR, "_Calibracion"))                 # i18n: ok


def _noop(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


@dataclass
class DeletePlan:
    base: Path
    targets: list = field(default_factory=list)      # rutas a enviar a la Papelera (sin anidadas)
    files: int = 0                                   # archivos que se van, contando los de las carpetas
    bytes: int = 0
    objects: list = field(default_factory=list)      # objetos (con sesión) que se van enteros
    calibration: bool = False


@dataclass
class DeleteReport:
    deleted: list = field(default_factory=list)
    failed: list = field(default_factory=list)       # rutas que no se pudieron borrar (enteras o en parte)
    errors: list = field(default_factory=list)
    reanalyze: dict = field(default_factory=dict)    # objeto → (rechazadas borradas, registro de ``reanalysis.py``)


def _is_inside(path: Path, folder: Path) -> bool:
    return os.path.normcase(str(path)) != os.path.normcase(str(folder)) and fo.is_within(path, [folder])


def plan_delete(paths: list, base: Path) -> DeletePlan:
    """Qué se borraría. Solo acepta lo que está **dentro** de la librería (nunca su carpeta raíz ni
    ``_catalog/``) y quita lo que ya va dentro de otra carpeta elegida."""
    base = Path(os.path.abspath(base))
    plan = DeletePlan(base)
    chosen = sorted({Path(os.path.abspath(p)) for p in paths}, key=lambda p: (len(p.parts), str(p).lower()))
    for path in chosen:
        protected = (base / cat.DB_NAME, base / cat.bk.CATALOG_DIR, cat.bk.catalog_dir(base))
        if not _is_inside(path, base) or not os.path.lexists(path) or fo.is_within(path, protected):
            continue
        if any(_is_inside(path, other) for other in plan.targets):
            continue
        plan.targets.append(path)
        rel = [p.lower() for p in path.relative_to(base).parts]
        plan.calibration = plan.calibration or any(p in _CALIB_FOLDERS for p in rel)
        if not path.is_dir():
            _count(plan, path)
            continue
        for dirpath, dirnames, names in os.walk(path):
            plan.calibration = plan.calibration or any(d.lower() in _CALIB_FOLDERS for d in dirnames)
            if ac.SESSION_FILENAME in names or ac.LEGACY_FILENAME in names:
                plan.objects.append(Path(dirpath).name)
            for name in names:
                if not name.startswith("."):
                    _count(plan, Path(dirpath) / name)
    return plan


def _count(plan: DeletePlan, path: Path) -> None:
    try:
        plan.bytes += path.stat().st_size
    except OSError:
        return
    plan.files += 1


def _owner(path: Path, base: Path) -> Optional[Path]:
    """Carpeta de objeto (con JSON de sesión) que contiene ``path``, sin salir de la librería."""
    for folder in path.parents:
        if not fo.is_within(folder, [base]):
            return None
        if (folder / ac.SESSION_FILENAME).is_file() or (folder / ac.LEGACY_FILENAME).is_file():
            return folder
    return None


def _prune_session(root: Path, removed: list) -> Optional[tuple]:
    """Quita del JSON de sesión de ``root`` lo borrado (rutas relativas, archivo o carpeta). Un JSON ilegible o
    ajeno no se toca. Escritura atómica. Si se fueron rechazadas y quedan tomas analizadas, marca el re-análisis
    y devuelve ``(cuántas, registro)``."""
    gone = [os.path.normcase(p.relative_to(root).as_posix()) for p in removed]

    def keep(rel: str) -> bool:
        text = os.path.normcase(rel)
        return not any(text == g or text.startswith(g + os.sep) for g in gone)

    marked = None
    for name in (ac.SESSION_FILENAME, ac.LEGACY_FILENAME):
        path = root / name
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("frames"), list):
            continue
        frames = [e for e in data["frames"]
                  if not (isinstance(e, dict) and isinstance(e.get("rel_path"), str)) or keep(e["rel_path"])]
        overrides = data.get("ignore_overrides")
        kept = {k: v for k, v in overrides.items() if keep(k)} if isinstance(overrides, dict) else overrides
        if len(frames) == len(data["frames"]) and kept == overrides:
            continue
        rejected = sum(1 for e in data["frames"] if _rejected(e))
        gone_rejected = rejected - sum(1 for e in frames if _rejected(e))
        if gone_rejected and any(isinstance(e, dict) and e.get("metrics") for e in frames):
            session = data["session"] if isinstance(data.get("session"), dict) else {}
            session[ra.KEY] = ra.after_delete(session.get(ra.KEY), rejected)
            data["session"] = session
            marked = (gone_rejected, session[ra.KEY])
        data["frames"] = frames
        if kept is not None:
            data["ignore_overrides"] = kept
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    return marked


def _rejected(entry) -> bool:
    """Toma analizada y rechazada según su entrada del JSON."""
    if not isinstance(entry, dict) or not entry.get("metrics"):
        return False
    state = entry.get("state")
    return isinstance(state, dict) and state.get("useful") is False


def delete(plan: DeletePlan, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> DeleteReport:
    """Envía a la Papelera lo del plan y actualiza los JSON afectados. Un fallo no detiene los demás."""
    report = DeleteReport()
    owners: dict = {}
    total = len(plan.targets)
    for n, path in enumerate(plan.targets):
        if cancelled():
            break
        progress(n, total, tr("Enviando a la papelera {name}", "Sending to the trash {name}", name=path.name))
        owner = _owner(path, plan.base)
        try:
            fo.send_to_trash(path)
        except Exception as exc:  # noqa: BLE001 - se informa y se sigue
            report.errors.append(f"{path.name}: {exc}")
            report.failed.append(path)
            continue
        report.deleted.append(path)
        if owner is not None:
            owners.setdefault(owner, []).append(path)
    for root, removed in owners.items():
        try:
            marked = _prune_session(root, removed)
            if marked:
                report.reanalyze[root] = marked
            fo.trim_all_journal(root)
        except (OSError, ValueError) as exc:
            report.errors.append(tr("{obj}: no se pudo guardar {f}: {err}", "{obj}: could not save {f}: {err}",
                                    obj=root.name, f=ac.SESSION_FILENAME, err=exc))
    try:
        cat.Catalog(plan.base).remove_paths([p.relative_to(plan.base).as_posix() for p in report.deleted])
    except (OSError, sqlite3.Error) as exc:
        report.errors.append(f"{cat.DB_NAME}: {exc}")
    progress(total, total, "")
    return report
