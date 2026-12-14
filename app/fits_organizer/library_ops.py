"""
library_ops.py
==============

Organización de archivos desde la **Biblioteca**, sobre uno o varios objetos a la vez. Sin Qt.

El escaneo (``library.py``) sigue siendo de solo lectura; **todo lo que escribe o mueve** pasa por aquí y solo
después de que el usuario confirme el resumen
(salvo las marcas manuales, ``mark_frames``, que colocan la toma al momento). Cada objeto es una Carpeta Raíz con su propio
``fits_organizer_session.json`` (nivel de rechazo, perfil del filtro, óptica, disposición, estados y marcas).

Qué mueve cada acción (``file_organizer.apply_layout``):

* **ORGANIZE FILES**: aceptadas → ``light/<FILTRO>/``; rechazadas → ``rejected/``. **No exige análisis**: una toma sin
  veredicto (sin métricas ni marca manual) cuenta como aceptada y solo se ordena por filtro. Con análisis o marcas,
  además se separan las rechazadas. Un FITS ilegible va a ``rejected/``. Lleva también las vistas previas JPG/PNG a
  ``previews/``.
* **PREPARE FOR STACKING**: aceptadas → ``all/`` (temporal, anotando de dónde salió cada una); rechazadas → ``rejected/``.
* **RESTORE FROM ALL** (``restore_objects``): lo de ``all/`` vuelve a ``light/<FILTRO>/``.
Todas actúan sobre la carpeta elegida **hacia abajo** (``scopes``): el objeto entero o solo una de sus
subcarpetas (un filtro, una carpeta extra). Las rechazadas se envían a la Papelera desde el Analizador.

Los darks, flats y bias sueltos dentro de un objeto no son tomas del objeto: no se mueven (tampoco cuentan en las
cifras de la Biblioteca).
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import analysis_cache as ac
from . import equipment as eq
from . import field_check as fc
from . import file_organizer as fo
from . import importer as im
from . import reanalysis as ra
from . import rejection as rj
from .filter_names import refresh_filter_names
from .i18n import tr

# Claves de configuración que versiones antiguas guardaban en los ajustes de la app (solo para migrar)
LEGACY_SESSION_KEYS = ("rejection", "filter_profile", "optics")
_CALIB_KINDS = (im.KIND_DARK, im.KIND_DARKFLAT, im.KIND_FLAT, im.KIND_BIAS)

ProgressCb = Callable[[int, int, str], None]
CancelCb = Callable[[], bool]


def _noop(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


def is_calibration(frame) -> bool:
    return im.kind_from_imagetyp(getattr(frame.detection, "imagetyp", "")) in _CALIB_KINDS


def resolve_session(cache: "ac.AnalysisCache", frames: list, root: Path, legacy: Optional[dict]) -> tuple[dict, bool]:
    """Bloque ``session`` con el que se trabaja una carpeta: el de su JSON.

    Un JSON antiguo (``fits_analysis.json``) toma la configuración que la app guardaba en sus preferencias
    (``legacy``) y la disposición de dónde están sus tomas. Devuelve ``(sesión, se_usó_legacy)``.
    """
    session = dict(cache.session or {})
    legacy_used = False
    if cache.legacy and cache.entries:
        if isinstance(legacy, dict):
            for key in LEGACY_SESSION_KEYS:
                if key not in session and key in legacy:
                    session[key] = legacy[key]
                    legacy_used = True
        if "layout" not in session:
            session["layout"] = fo.detect_mode(root, frames)
    return session, legacy_used


@dataclass
class ObjectState:
    """Un objeto cargado tal como lo vería la ventana de revisión (estados ya etiquetados)."""
    name: str
    root: Path
    frames: list = field(default_factory=list)       # todas las tomas leídas (se guardan en el JSON)
    ignored: list = field(default_factory=list)
    cache: Optional["ac.AnalysisCache"] = None
    session: dict = field(default_factory=dict)
    mode: str = fo.MODE_NONE
    level: str = ""
    error: str = ""                                  # no se toca nada de este objeto
    scope: list = field(default_factory=list)        # carpetas elegidas dentro del objeto; vacío = todo

    def in_scope(self, path: Path) -> bool:
        return not self.scope or fo.is_within(path, self.scope)

    @property
    def subs(self) -> list:
        """Tomas del objeto (sin calibración suelta) dentro de la carpeta elegida: lo único que se mueve."""
        return [f for f in self.frames if not is_calibration(f) and self.in_scope(f.path)]


def _nested_objects(root: Path) -> list[str]:
    """Subcarpetas que son a su vez un objeto (tienen su JSON): la carpeta elegida agrupa varios objetos."""
    found = []
    try:
        with os.scandir(root) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False) and entry.name.lower() not in fo.MANAGED_DIRS:
                    path = Path(entry.path)
                    if (path / ac.SESSION_FILENAME).is_file() or (path / ac.LEGACY_FILENAME).is_file():
                        found.append(entry.name)
    except OSError:
        return []
    return sorted(found)


def load_object(root: Path, legacy: Optional[dict] = None, progress: ProgressCb = _noop,
                cancelled: CancelCb = _never, include_results: bool = False) -> ObjectState:
    """Lee un objeto y etiqueta sus tomas con **su** configuración. No mueve nada.

    Usa la configuración global de filtros y óptica (como la ventana de revisión): no cargar dos a la vez.
    """
    root = Path(root)
    state = ObjectState(root.name, root)
    nested = _nested_objects(root)
    if nested:
        state.error = tr("contiene otros objetos ({n}); elige cada uno por separado",
                         "contains other objects ({n}); select each one separately", n=", ".join(nested[:3]))
        return state
    frames, cache, report = ac.load_project_cached(root, progress, cancelled, include_results)
    if cancelled():
        return state
    if report.corrupt:
        state.error = tr("su {f} no se puede leer: no se toca", "its {f} cannot be read: left untouched",
                         f=ac.SESSION_FILENAME)
        return state
    session, _used = resolve_session(cache, frames, root, legacy)
    settings = eq.FilterSettings.from_dict(session.get("filter_profile"))
    eq.set_filter_settings(settings)
    optics = fc.OpticsSettings.from_dict(session.get("optics"))
    fc.set_optics_settings(optics)
    config = rj.RejectionConfig.from_dict(session.get("rejection"))
    refresh_filter_names(frames)
    rounds = ra.clean(session.get(ra.KEY))
    if any(f.analyzed for f in frames) and not ra.is_pending(rounds):   # pendiente: valen los estados guardados
        rj.apply_labels(frames, rj.run(frames, config, modes_out={}, notes={}))
    layout = session.get("layout")
    state.frames, state.cache, state.ignored = frames, cache, list(report.ignored)
    state.mode = layout if layout in (fo.MODE_ORGANIZED, fo.MODE_ALL) else fo.MODE_NONE
    state.session = {"rejection": config.to_dict(), "filter_profile": settings.to_dict(),
                     "optics": optics.to_dict(), "layout": state.mode, **({ra.KEY: rounds} if rounds else {})}
    state.level = config.label
    return state


def load_objects(roots: list, legacy: Optional[dict] = None, scopes: Optional[dict] = None,
                 progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> list[ObjectState]:
    states = []
    for root in roots:
        if cancelled():
            break
        name = Path(root).name

        def inner(done: int, total: int, msg: str, name=name) -> None:
            progress(done, total, f"{name} · {msg}")

        try:
            states.append(load_object(root, legacy, inner, cancelled))
        except Exception as exc:  # noqa: BLE001 - un objeto raro no detiene a los demás
            states.append(ObjectState(name, Path(root), error=f"{type(exc).__name__}: {exc}"))
        states[-1].scope = [Path(p) for p in (scopes or {}).get(str(root)) or []]
    return states


def mark_frames(root: Path, paths: list, useful: Optional[bool], legacy: Optional[dict] = None,
                progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> RunReport:
    """Aceptar (``True``) o rechazar (``False``) a mano las tomas ``paths`` de un objeto, o quitarles la marca
    (``None``), igual que en el Analizador, y **colocarlas al momento**: rechazadas → ``rejected/``; aceptadas →
    ``light/<FILTRO>/`` (o ``all/`` si el objeto está preparado para apilar). Solo mueve las tomas marcadas y las que
    cambien de estado al quitar la marca; el resto del objeto se queda donde esté. Nunca sobrescribe."""
    report = RunReport()
    state = load_object(root, legacy, progress, cancelled)
    if state.error:
        report.errors.append(f"{state.name}: {state.error}")
        return report
    if cancelled() or state.cache is None:
        report.cancelled = True
        return report
    wanted = {os.path.normcase(os.path.abspath(p)) for p in paths}
    frames = [f for f in state.subs if os.path.normcase(os.path.abspath(f.path)) in wanted]
    if not frames:
        return report
    before = {f.uid: f.useful for f in state.frames}
    for f in frames:
        if useful is None:
            f.back_to_automatic()
        else:
            f.set_manual(useful)
    if useful is None and any(f.analyzed for f in state.frames):
        config = rj.RejectionConfig.from_dict(state.session.get("rejection"))
        rj.apply_labels(state.frames, rj.run(state.frames, config, modes_out={}, notes={}))
    _save(state, report)                                      # la marca queda aunque falle el movimiento
    report.objects, report.marked = 1, len(frames)
    if report.errors:                                         # sin JSON no se mueve nada
        return report
    marked = {f.uid for f in frames}
    movers = [f for f in state.subs if f.uid in marked or f.useful != before[f.uid]]
    mode = fo.MODE_ALL if fo.is_prepared(state.root) else fo.MODE_ORGANIZED
    try:
        res = fo.apply_layout(movers, state.root, mode, progress, cancelled)
    except OSError as exc:
        report.errors.append(f"{state.name}: {exc}")
        return report
    state.mode = mode
    _save(state, report)                                      # rutas nuevas
    report.moved, report.cancelled = res.moved, res.cancelled
    report.errors.extend(f"{state.name}: {e}" for e in res.errors)
    return report


# --------------------------------------------------------------------------- #
# Resumen previo
# --------------------------------------------------------------------------- #

@dataclass
class ObjectPlan:
    """Qué haría una acción sobre un objeto (para el resumen que se confirma)."""
    accepted_moves: int = 0           # aceptadas que cambian de sitio
    rejected_moves: int = 0           # rechazadas que van a rejected/
    in_place: int = 0
    unjudged: int = 0                 # sin análisis ni marca: se ordenan por filtro
    leave_rejected: int = 0           # aceptadas que salen de rejected/
    previews: int = 0
    calibration: int = 0              # calibración suelta que no se mueve
    rejected: int = 0                 # total de rechazadas (se muevan o no)
    filters: dict = field(default_factory=dict)      # filtro → aceptadas que se mueven

    @property
    def moves(self) -> int:
        return self.accepted_moves + self.rejected_moves + self.previews


def _unjudged(frame) -> bool:
    return not (frame.analyzed or frame.manual or frame.error)


def plan_object(state: ObjectState, mode: str, previews: bool = False) -> ObjectPlan:
    plan = ObjectPlan(calibration=sum(1 for f in state.frames if is_calibration(f) and state.in_scope(f.path)))
    filters: Counter = Counter()
    for f in state.subs:
        plan.unjudged += _unjudged(f)
        if not f.useful:
            plan.rejected += 1
        dest = fo.target_dir_for(f, state.root, mode)
        if os.path.normcase(str(f.path.parent)) == os.path.normcase(str(dest)):
            plan.in_place += 1
            continue
        if f.useful:
            plan.accepted_moves += 1
            filters[f.filter_name] += 1
            plan.leave_rejected += fo.location_of(f.path, state.root) == fo.LOC_REJECTED
        else:
            plan.rejected_moves += 1
    if previews:
        plan.previews = len(_previews(state))
    plan.filters = dict(sorted(filters.items(), key=lambda kv: kv[0].lower()))
    return plan


# --------------------------------------------------------------------------- #
# Ejecución
# --------------------------------------------------------------------------- #

@dataclass
class RunReport:
    objects: int = 0
    moved: int = 0
    marked: int = 0                   # tomas marcadas a mano (``mark_frames``)
    previews: int = 0
    errors: list = field(default_factory=list)
    cancelled: bool = False


def _save(state: ObjectState, report: RunReport) -> None:
    state.session["layout"] = state.mode
    state.cache.session = state.session
    if not state.cache.save(state.frames):
        report.errors.append(tr("{obj}: no se pudo guardar {f}: {err}", "{obj}: could not save {f}: {err}",
                                obj=state.name, f=ac.SESSION_FILENAME, err=state.cache.last_error))


def _prefixed(progress: ProgressCb, name: str) -> ProgressCb:
    return lambda done, total, msg: progress(done, total, f"{name} · {msg}")


def _previews(state: ObjectState) -> list:
    return [it for it in state.ignored if getattr(it, "to_move", False) and state.in_scope(it.path)]


def move_objects(states: list, mode: str, previews: bool = False, progress: ProgressCb = _noop,
                 cancelled: CancelCb = _never) -> RunReport:
    """ORGANIZE FILES (``previews=True``), REORGANIZE y SEND TO SINGLE FOLDER sobre objetos ya cargados."""
    report = RunReport()
    for state in states:
        if cancelled():
            report.cancelled = True
            break
        if state.error:
            continue
        inner = _prefixed(progress, state.name)
        try:
            res = fo.apply_layout(state.subs, state.root, mode, inner, cancelled)
            if previews and not res.cancelled and _previews(state):
                prev = fo.move_previews(_previews(state), state.root, inner, cancelled)
                report.previews += prev.moved
                res.errors.extend(prev.errors)
                res.cancelled = prev.cancelled
        except OSError as exc:
            report.errors.append(f"{state.name}: {exc}")
            continue
        # moviendo solo una parte, lo que siga en all/ manda: el objeto sigue preparado para apilar
        state.mode = fo.MODE_ALL if state.scope and fo.is_prepared(state.root) else mode
        _save(state, report)
        report.objects += 1
        report.moved += res.moved
        report.errors.extend(f"{state.name}: {e}" for e in res.errors)
        report.cancelled = res.cancelled
        if res.cancelled:
            break
    return report


def restore_objects(roots: list, scopes: Optional[dict] = None, progress: ProgressCb = _noop,
                    cancelled: CancelCb = _never) -> RunReport:
    """Devuelve a ``light/<FILTRO>/`` las tomas que estén en ``all/``. No necesita cargar el objeto."""
    report = RunReport()
    for root in roots:
        if cancelled():
            report.cancelled = True
            break
        name = Path(root).name
        try:
            res = fo.restore_all(root, _prefixed(progress, name), cancelled,
                                 scope=[Path(p) for p in (scopes or {}).get(str(root)) or []])
        except OSError as exc:
            report.errors.append(f"{name}: {exc}")
            continue
        report.objects += 1
        report.moved += res.moved
        report.errors.extend(f"{name}: {e}" for e in res.errors)
        report.cancelled = res.cancelled
        if res.cancelled:
            break
    return report
