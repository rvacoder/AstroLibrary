"""
repair.py
=========

«Reescanear y organizar» un objeto: el usuario movió archivos a mano y hay que devolver cada uno a su sitio.
Sin Qt. ``plan_repair`` solo lee; ``run_repair`` mueve, y solo se llama tras confirmar el resumen. Nunca
sobrescribe (si el nombre ya existe, añade número) ni borra.

Se relee **todo el objeto**, incluidas ``stacked/`` y ``processed/`` (que el escaneo normal no recorre):

* tomas: como ORGANIZE FILES (aceptadas → ``light/<FILTRO>/``, rechazadas → ``rejected/``; ``all/`` si el objeto
  está preparado para apilar). El estado y las marcas salen del JSON de sesión, que reconoce las tomas movidas;
* apilados → ``stacked/`` y procesadas → ``processed/``;
* calibración suelta (solo en objetos de una sesión): flats y darks de flats a la sesión, darks y bias a la
  calibración maestra de la cámara;
* una toma cuyo ``OBJECT`` es de **otro** objeto no se mueve: se informa.
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from astropy.io import fits

from . import aliases
from . import catalog as cat
from . import file_organizer as fo
from . import importer as im
from . import library_ops as ops
from . import stack_detect as sd
from . import structure as st
from .i18n import tr

GROUP_LIGHT, GROUP_REJECTED, GROUP_STACK, GROUP_PROCESSED, GROUP_CALIB, GROUP_PREVIEW = (
    "light", "rejected", "stack", "processed", "calib", "preview")


@dataclass
class Move:
    source: Path
    folder: Path            # carpeta de destino
    group: str


@dataclass
class RepairPlan:
    root: Path
    base: Optional[Path]
    state: ops.ObjectState
    mode: str = fo.MODE_ORGANIZED
    moves: list = field(default_factory=list)
    foreign: list = field(default_factory=list)      # [(ruta, objeto según su encabezado)]
    calibration_left: int = 0                        # calibración que no se sabe dónde llevar
    in_place: int = 0

    @property
    def error(self) -> str:
        return self.state.error

    def counts(self) -> Counter:
        return Counter(m.group for m in self.moves)


def _noop(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


def _header(path: Path) -> dict:
    """Los encabezados que hacen falta (OBJECT, DATE-OBS), o ``{}``."""
    try:
        return im.read_header(path) or {}
    except (OSError, ValueError, fits.VerifyError):
        return {}


def _object_ids(text) -> set:
    """Nombres de objeto que puede querer decir un ``OBJECT`` («M 31», «M31 panel 1»…)."""
    out = {im.normalize_object(text), im.object_from_filename(str(text), catalog_only=True) if text else None}
    return {name.casefold() for name in out if name}


def _foreign(frames: list, root: Path, base: Optional[Path], headers: dict) -> list:
    """Tomas cuyo ``OBJECT`` dice que son de otro objeto. Si ninguna toma usa el nombre de la carpeta (el programa
    de captura escribe otra cosa, p. ej. «Andromeda»), vale como propio el ``OBJECT`` más repetido."""
    names = {root.name, aliases.load(base).id_of(root) if base is not None else root.name}
    accepted = set().union(*(_object_ids(n) for n in names))
    found = {f.uid: _object_ids(headers[f.uid].get("OBJECT")) for f in frames}
    if not any(ids & accepted for ids in found.values()):
        common = Counter(im.normalize_object(headers[f.uid].get("OBJECT")) for f in frames if found[f.uid])
        if common:
            accepted = _object_ids(common.most_common(1)[0][0])
    return [(f.path, str(headers[f.uid].get("OBJECT")).strip()) for f in frames
            if found[f.uid] and not found[f.uid] & accepted]


def _calibration_folder(kind: str, path: Path, root: Path, base: Optional[Path]) -> Optional[Path]:
    session = cat.session_folder(base, root) if base is not None else None
    if session is None:
        return None
    if kind == im.KIND_FLAT:
        return session / st.FLATS_DIR
    if kind == im.KIND_DARKFLAT:
        return session / st.DARKFLATS_DIR
    camera = Path(base) / session.relative_to(Path(os.path.abspath(base))).parts[0]
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    month = im.night_of(_header(path).get("DATE-OBS"), path.name, mtime)[:7]
    return st.master_dir(camera) / month / (st.DARKS_DIR if kind == im.KIND_DARK else st.BIAS_DIR)


def plan_repair(root: Path, base: Optional[Path] = None, legacy: Optional[dict] = None,
                progress: Callable = _noop, cancelled: Callable = _never) -> RepairPlan:
    """Qué hay que mover en el objeto ``root``. No mueve ni escribe nada."""
    root = Path(root)
    state = ops.load_object(root, legacy, progress, cancelled, include_results=True)
    plan = RepairPlan(root, Path(base) if base is not None else None, state)
    if state.error or cancelled():
        return plan
    plan.mode = fo.MODE_ALL if fo.is_prepared(root) else fo.MODE_ORGANIZED
    lights = [f for f in state.frames if not ops.is_calibration(f)]
    headers = {f.uid: _header(f.path) for f in lights}
    plan.foreign = _foreign(lights, root, plan.base, headers)
    foreign = {path for path, _name in plan.foreign}
    for f in lights:
        if f.path in foreign:
            continue
        folder = fo.target_dir_for(f, root, plan.mode)
        if os.path.normcase(str(f.path.parent)) == os.path.normcase(str(folder)):
            plan.in_place += 1
        else:
            plan.moves.append(Move(f.path, folder, GROUP_LIGHT if f.useful else GROUP_REJECTED))

    calibration = [(f.path, im.kind_from_imagetyp(getattr(f.detection, "imagetyp", "")))
                   for f in state.frames if ops.is_calibration(f)]
    for path, kind in calibration:
        folder = _calibration_folder(kind, path, root, plan.base)
        if folder is None:
            plan.calibration_left += 1
        else:
            plan.moves.append(Move(path, folder, GROUP_CALIB))

    results = {sd.KIND_STACK: (st.STACKED_DIR, GROUP_STACK), sd.KIND_PROCESSED: (st.PROCESSED_DIR, GROUP_PROCESSED)}
    for item in state.ignored:
        if item.kind in results and item.override != sd.OVERRIDE_FRAME:
            name, group = results[item.kind]
            if not fo.in_results(item.path, root):     # lo que ya está en stacked/ o processed/ se respeta
                plan.moves.append(Move(item.path, root / name, group))
        elif item.kind == sd.KIND_MASTER:
            plan.calibration_left += 1
        elif getattr(item, "to_move", False):
            plan.moves.append(Move(item.path, root / fo.PREVIEWS_DIR, GROUP_PREVIEW))
    return plan


def run_repair(plan: RepairPlan, progress: Callable = _noop, cancelled: Callable = _never) -> ops.RunReport:
    """Hace los movimientos del plan y guarda el JSON del objeto. ``report.paths``: dónde quedó cada archivo."""
    report = ops.RunReport()
    state = plan.state
    report.paths = []
    if state.error:
        report.errors.append(f"{state.name}: {state.error}")
        return report
    lights = {m.source for m in plan.moves if m.group in (GROUP_LIGHT, GROUP_REJECTED)}
    frames = [f for f in state.frames if f.path in lights]
    others = [m for m in plan.moves if m.group not in (GROUP_LIGHT, GROUP_REJECTED)]
    try:
        if frames:
            res = fo.apply_layout(frames, plan.root, plan.mode, progress, cancelled)
            report.moved += res.moved
            report.errors.extend(res.errors)
            report.cancelled = res.cancelled
            report.paths += [f.path for f in frames]
        for n, move in enumerate(others):
            if report.cancelled or cancelled():
                report.cancelled = True
                break
            progress(n, len(others), tr("Moviendo {name}", "Moving {name}", name=move.source.name))
            try:
                if not move.source.exists():
                    raise FileNotFoundError(str(move.source))
                report.paths.append(fo._move(move.source, move.folder))
                report.moved += 1
            except OSError as exc:
                report.errors.append(f"{move.source.name}: {exc}")
    except OSError as exc:
        report.errors.append(f"{state.name}: {exc}")
        return report
    # la calibración que salió del objeto ya no se guarda en su JSON
    gone = {m.source for m in others if m.group == GROUP_CALIB and not m.source.exists()}
    state.frames = [f for f in state.frames if f.path not in gone]
    if report.moved:
        state.mode = plan.mode
        ops._save(state, report)
        report.objects = 1
    return report
