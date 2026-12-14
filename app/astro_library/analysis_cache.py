"""
analysis_cache.py
=================

Sesión de cada objeto: un único JSON ``fits_organizer_session.json`` en la
Carpeta Raíz. Es la **única fuente de verdad** de todo lo que la app sabe de esa
carpeta:

* una entrada por toma (métricas, datos de header usados, estado Aceptada /
  Rechazada, motivos y si fue manual ✋);
* ``session``: nivel de rechazo y configuración Avanzada, perfil del filtro y
  asignaciones FILTER → filtro, óptica (corrector/reductor por tren, región
  central) y la disposición actual (organized / all / ninguna);
* ``ignore_overrides``: «Tratar como toma» / «Ignorar» por archivo.

La app no guarda nada de los objetos en su propia carpeta y **no deduce nada de
las subcarpetas** ``rejected/`` / ``organized/`` / ``all/``: si se borra este
JSON, al reabrir todas las tomas salen como nuevas, sin analizar, con la
configuración por defecto (estén donde estén).

Migración: una carpeta con el antiguo ``fits_analysis.json`` (y sin el nuevo)
lo renombra a ``fits_organizer_session.json`` al abrirse; su contenido se lee
igual y se reescribe en el formato nuevo al guardar.

Identificación de una toma (sin checksum completo):

1. misma ruta relativa + tamaño + fecha de modificación;
2. mismo nombre + tamaño + fecha en otra ruta (movida por ORGANIZE FILES,
   SEND TO SINGLE FOLDER, REORGANIZE);
3. hash rápido = SHA-1 de (tamaño + primer MB + último MB) entre las entradas
   del mismo tamaño (renombrada ``_1``, copiada, "tocada" sin cambiar datos);
4. si nada coincide y en esa ruta había una entrada, el archivo cambió:
   se reanaliza solo esa toma.

Las métricas no dependen de los umbrales de rechazo: el nivel, el filtro y la
configuración se aplican encima del caché sin invalidarlo. Las entradas llevan
``algo_version`` (``batch_analyzer.ANALYSIS_VERSION``) y la e-/ADU usada para
la SNR; si no coinciden, esas tomas se reanalizan al pulsar Analizar.

Guardado atómico (``.tmp`` + ``os.replace``). Un JSON corrupto o ilegible se
ignora con aviso y, antes de escribir uno nuevo, se conserva renombrado
(``fits_organizer_session.corrupt-AAAAMMDD-HHMMSS.json``): nunca se pierde nada.

Este módulo no depende de Qt y no modifica nunca los FITS.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import file_organizer as fo
from .i18n import ERR_ANALYSIS, ERR_HEADER, join_and, plural, tr
from .rejection import migrate_reason
from .batch_analyzer import ANALYSIS_VERSION, FrameMetrics, analyze_path
from .fits_processor import MANUAL_FOLDER, MANUAL_USER, REASONS_IN_REJECTED, FrameInfo

SESSION_FILENAME = "fits_organizer_session.json"
CACHE_FILENAME = SESSION_FILENAME            # nombre histórico de la constante (mismo archivo)
LEGACY_FILENAME = "fits_analysis.json"       # nombre hasta 2026-12-08: se migra al abrir la carpeta
SESSION_FORMAT = "fits-organizer-session"
LEGACY_FORMAT = "fits-organizer-analysis-cache"
CACHE_FORMAT = SESSION_FORMAT
SCHEMA_VERSION = 2
SESSION_KEYS = ("rejection", "filter_profile", "optics", "layout", "reanalysis")

QUICK_HASH_CHUNK = 1024 * 1024        # 1 MB al principio y 1 MB al final
MTIME_TOLERANCE_S = 0.001

METRIC_FIELDS = ("fwhm", "eccentricity", "background", "bg_rate", "star_count",
                 "snr", "ecc_std", "bg_noise", "regions", "zones", "doubles")
HEADER_FIELDS = ("filter_name", "filter_raw", "bayer_pattern", "exptime", "temperature", "width", "height",
                 "instrume", "telescope", "focal_mm", "aperture_mm", "pixel_um", "pixel_key", "binning",
                 "gain_setting", "egain", "pierside")

ProgressCb = Callable[[int, int, str], None]
CancelCb = Callable[[], bool]


def _noop_progress(_d: int, _t: int, _m: str) -> None:
    pass


def _never() -> bool:
    return False


# --------------------------------------------------------------------------- #
# Huella de un archivo
# --------------------------------------------------------------------------- #

def quick_hash(path: Path, size: Optional[int] = None) -> Optional[str]:
    """SHA-1 de tamaño + primer MB + último MB. None si no se puede leer."""
    try:
        path = Path(path)
        if size is None:
            size = path.stat().st_size
        h = hashlib.sha1(str(size).encode("ascii"))
        with open(path, "rb") as fh:
            h.update(fh.read(QUICK_HASH_CHUNK))
            if size > QUICK_HASH_CHUNK:
                fh.seek(max(QUICK_HASH_CHUNK, size - QUICK_HASH_CHUNK))
                h.update(fh.read(QUICK_HASH_CHUNK))
        return h.hexdigest()
    except OSError:
        return None


def stat_of(path: Path) -> Optional[tuple[int, float]]:
    try:
        st = Path(path).stat()
        return st.st_size, st.st_mtime
    except OSError:
        return None


def fingerprint(path: Path) -> Optional[dict]:
    st = stat_of(path)
    if st is None:
        return None
    size, mtime = st
    return {"size": size, "mtime": mtime, "qhash": quick_hash(path, size)}


def analyze_with_fingerprint(path: str, bayer_pattern: Optional[str], exptime: Optional[float],
                             e_per_adu: Optional[float] = None) -> FrameMetrics:
    """``analyze_path`` + huella del archivo (va al ProcessPoolExecutor: picklable)."""
    fp_before = stat_of(Path(path))
    metrics = analyze_path(path, bayer_pattern, exptime, e_per_adu)
    fp = fingerprint(Path(path))
    # Si el archivo cambió mientras se medía, no se puede fiar la huella
    if fp is not None and fp_before is not None and (fp["size"], fp["mtime"]) == fp_before:
        metrics.fingerprint = fp
    return metrics


def _same_mtime(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= MTIME_TOLERANCE_S
    except (TypeError, ValueError):
        return False


def _same_gain(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a)))
    except (TypeError, ValueError):
        return False


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def file_unchanged(frame: FrameInfo) -> Optional[bool]:
    """¿El archivo sigue siendo el que se midió? None si no se sabe (sin huella).

    Primero tamaño + fecha (barato); si no coinciden, hash rápido.
    Actualiza ``cache_meta`` si el contenido es el mismo (p. ej. fecha tocada).
    """
    meta = frame.cache_meta
    if not meta or meta.get("size") is None:
        return None
    st = stat_of(frame.path)
    if st is None:
        return False
    size, mtime = st
    if size != meta.get("size"):
        return False
    if _same_mtime(mtime, meta.get("mtime")):
        return True
    if not meta.get("qhash"):
        return False
    if quick_hash(frame.path, size) == meta["qhash"]:
        meta["mtime"] = mtime
        return True
    return False


# --------------------------------------------------------------------------- #
# Sesión de caché de una carpeta
# --------------------------------------------------------------------------- #

def manual_source_of(state: dict) -> str:
    """Origen de una marca manual guardada: ``state["source"]``.

    ``folder`` (📁) solo aparece en JSON escritos antes del 2026-12-08, cuando la app deducía el estado de
    la subcarpeta; se respeta tal cual porque ya está en el JSON. Sin ``source`` → ✋ del usuario.
    La ubicación física de la toma no se consulta nunca.
    """
    src = state.get("source")
    return src if src in (MANUAL_USER, MANUAL_FOLDER) else MANUAL_USER


@dataclass
class LoadReport:
    """Qué pasó al cruzar los archivos del disco con el JSON."""
    total: int = 0                 # tomas encontradas en disco
    restored: int = 0              # con métricas (o marca) recuperadas del caché
    with_metrics: int = 0          # de ellas, con métricas
    moved: int = 0                 # encontradas en otra ruta (nombre+tamaño+fecha o hash)
    modified: int = 0              # el archivo cambió: hay que reanalizarlas
    new: int = 0                   # sin entrada en el caché
    outdated: int = 0              # métricas de otra versión del algoritmo
    missing: int = 0               # entradas cuyo archivo ya no está (borradas o sacadas de la carpeta)
    changed_uids: set = field(default_factory=set)  # uid de las tomas nuevas o modificadas (sin entrada válida)
    # Tomas cuyo estado del JSON no coincide con la subcarpeta donde están (Aceptada en rejected/,
    # Rechazada en organized/ o all/). Manda siempre el JSON; solo se avisa y la toma va a su sitio con el
    # próximo ORGANIZE FILES / SEND TO SINGLE FOLDER / REORGANIZE. {uid: "accepted"|"rejected"}
    misplaced: dict = field(default_factory=dict)
    file_found: bool = False
    migrated_from: Optional[str] = None   # "fits_analysis.json" si se migró el nombre antiguo
    corrupt: Optional[str] = None  # motivo si el JSON no se pudo leer
    versions: set = field(default_factory=set)   # versiones de algoritmo distintas de la actual

    def counter_text(self) -> str:
        return tr("{a} de {n} tomas desde el caché", "{a} of {n} frames from the cache",
                  a=self.with_metrics, n=self.total)

    def changes_text(self) -> str:
        """«3 tomas nuevas, 1 modificada y 2 borradas» (vacío si no hubo cambios de archivos)."""
        parts = []
        if self.new:
            parts.append(plural(self.new, "{n} toma nueva", "{n} tomas nuevas", "{n} new frame", "{n} new frames"))
        if self.modified:
            parts.append(plural(self.modified, "{n} modificada", "{n} modificadas", "{n} modified", "{n} modified")
                         if parts else plural(self.modified, "{n} toma modificada", "{n} tomas modificadas",
                                              "{n} modified frame", "{n} modified frames"))
        if self.missing:
            parts.append(plural(self.missing, "{n} borrada", "{n} borradas", "{n} deleted", "{n} deleted")
                         if parts else plural(self.missing, "{n} toma borrada", "{n} tomas borradas",
                                              "{n} deleted frame", "{n} deleted frames"))
        return join_and(parts)


class AnalysisCache:
    """Sesión ``fits_organizer_session.json`` de una Carpeta Raíz (métricas + estados + configuración)."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / SESSION_FILENAME
        self.read_path = self.path          # de dónde se leyó (el antiguo si no se pudo renombrar)
        self.legacy = False                 # el JSON leído es del formato antiguo (sin bloque «session»)
        self.migrated_from: Optional[str] = None
        # Configuración de la sesión: {"rejection", "filter_profile", "optics", "layout"}. None = el JSON no
        # la trae (no existe, o es del formato antiguo): la app usa los valores por defecto.
        self.session: Optional[dict] = None
        self.entries: list[dict] = []
        self.corrupt: Optional[str] = None
        self.preserved: list[dict] = []   # entradas no cruzadas cuyo archivo sigue existiendo
        self.last_error: Optional[str] = None
        # Decisiones del usuario sobre apilados / no-tomas: {rel_path: {"action": "frame"|"ignore",
        # "name", "size", "at"}} (ver stack_detect y file_organizer.load_project)
        self.overrides: dict[str, dict] = {}
        self.ignored_rels: set[str] = set()   # archivos ignorados en esta carga: nunca entran como tomas
        self.purged_ignored: int = 0          # entradas de tomas antiguas que resultaron ser ignoradas

    # ------------------------------------------------------------ leer #
    def _migrate_legacy_name(self) -> None:
        """``fits_analysis.json`` → ``fits_organizer_session.json`` si solo existe el antiguo.

        Es un renombrado (nunca se borra nada). Si la carpeta no admite escritura se lee el antiguo en su
        sitio; al guardar se escribe el nuevo y se intenta renombrar el antiguo a ``.migrated``.
        """
        self.read_path = self.path
        legacy = self.root / LEGACY_FILENAME
        if self.path.exists() or not legacy.is_file():
            return
        self.migrated_from = LEGACY_FILENAME
        try:
            os.replace(legacy, self.path)
        except OSError:
            self.read_path = legacy

    def read(self, migrate: bool = True) -> bool:
        """Lee el JSON (migrando el nombre antiguo). Devuelve True si existía. Nunca lanza.

        ``migrate=False`` (Biblioteca, solo lectura): el antiguo se lee en su sitio, sin renombrar nada."""
        self.entries, self.corrupt = [], None
        self.overrides = {}
        self.session, self.legacy = None, False
        if migrate:
            self._migrate_legacy_name()
        else:
            legacy = self.root / LEGACY_FILENAME
            self.read_path = legacy if not self.path.exists() and legacy.is_file() else self.path
        if not self.read_path.exists():
            return False
        try:
            data = json.loads(self.read_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") not in (SESSION_FORMAT, LEGACY_FORMAT):
                raise ValueError(tr("no es una sesión de Astro Library", "not a Astro Library session"))
            frames = data.get("frames")
            if not isinstance(frames, list):
                raise ValueError(tr("falta la lista 'frames'", "the 'frames' list is missing"))
            self.entries = [e for e in frames if isinstance(e, dict) and isinstance(e.get("rel_path"), str)]
            ov = data.get("ignore_overrides")
            if isinstance(ov, dict):
                self.overrides = {k: v for k, v in ov.items() if isinstance(k, str) and isinstance(v, dict)}
            sess = data.get("session")
            if isinstance(sess, dict):
                self.session = {k: sess[k] for k in SESSION_KEYS if k in sess}
            self.legacy = data.get("format") == LEGACY_FORMAT or not isinstance(sess, dict)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            self.corrupt = f"{type(exc).__name__}: {exc}"
            self.entries = []
        return True

    # ---------------------------------------------------- cruzar y restaurar #
    def match_and_restore(self, frames: list[FrameInfo], progress: ProgressCb = _noop_progress,
                          cancelled: CancelCb = _never) -> LoadReport:
        rep = LoadReport(total=len(frames), file_found=self.read_path.exists(), corrupt=self.corrupt,
                         migrated_from=self.migrated_from)
        if self.ignored_rels:
            # Entradas de archivos que ahora se ignoran (apilados analizados con una versión anterior):
            # se descartan, no cuentan como borradas y no se vuelven a guardar.
            n0 = len(self.entries)
            self.entries = [e for e in self.entries if e["rel_path"] not in self.ignored_rels]
            self.purged_ignored = n0 - len(self.entries)
        if not self.entries:
            rep.new = len(frames)
            return rep
        by_rel = {e["rel_path"]: e for e in self.entries}
        by_nsm: dict[tuple, list[dict]] = {}
        by_size: dict[int, list[dict]] = {}
        for e in self.entries:
            by_nsm.setdefault((e.get("name"), e.get("size")), []).append(e)
            if e.get("qhash"):
                by_size.setdefault(e.get("size"), []).append(e)
        claimed: set[int] = set()
        matches: dict[int, tuple[dict, bool]] = {}     # uid -> (entrada, movida)
        stats: dict[int, tuple[int, float]] = {}
        pending: list[FrameInfo] = []

        # Pasada 1: ruta relativa o nombre + tamaño + fecha (sin leer los archivos)
        for f in frames:
            st = stat_of(f.path)
            if st is None:
                continue
            stats[f.uid] = st
            size, mtime = st
            rel = _rel(f.path, self.root)
            e = by_rel.get(rel)
            if e is not None and id(e) not in claimed and e.get("size") == size and _same_mtime(e.get("mtime"), mtime):
                claimed.add(id(e))
                matches[f.uid] = (e, False)
                continue
            cand = next((c for c in by_nsm.get((f.name, size), [])
                         if id(c) not in claimed and _same_mtime(c.get("mtime"), mtime)), None)
            if cand is not None:
                claimed.add(id(cand))
                matches[f.uid] = (cand, True)
                continue
            pending.append(f)

        # Pasada 2: hash rápido solo donde hay entradas libres del mismo tamaño
        n = len(pending)
        for i, f in enumerate(pending):
            if cancelled():
                break
            size, mtime = stats[f.uid]
            free = [c for c in by_size.get(size, []) if id(c) not in claimed]
            rel = _rel(f.path, self.root)
            if free:
                progress(i, n, tr("Comprobando {name} (hash rápido)", "Checking {name} (quick hash)", name=f.name))
                qh = quick_hash(f.path, size)
                cand = next((c for c in free if c.get("qhash") == qh), None) if qh else None
                if cand is not None:
                    claimed.add(id(cand))
                    cand = dict(cand, mtime=mtime)     # mismo contenido: fecha nueva
                    matches[f.uid] = (cand, cand.get("rel_path") != rel)
                    continue
            if rel in by_rel:
                rep.modified += 1
            else:
                rep.new += 1
            rep.changed_uids.add(f.uid)

        for f in frames:
            m = matches.get(f.uid)
            if m is None:
                continue
            e, moved = m
            rep.moved += int(moved)
            self._restore(f, e, rep)

        # Entradas sin cruzar cuyo archivo sigue ahí (p. ej. carga cancelada): se conservan
        frame_rels = {_rel(f.path, self.root) for f in frames}
        self.preserved = [e for e in self.entries if id(e) not in claimed
                          and e["rel_path"] not in frame_rels
                          and (self.root / e["rel_path"]).is_file()]
        # Borradas = entradas sin cruzar cuyo archivo ya no está. Las de una toma modificada (misma ruta,
        # otro contenido) no cuentan: esa toma sigue ahí y ya va en ``modified``.
        rep.missing = sum(1 for e in self.entries if id(e) not in claimed
                          and e["rel_path"] not in frame_rels) - len(self.preserved)
        return rep

    def _restore(self, f: FrameInfo, e: dict, rep: LoadReport) -> None:
        if (f.error or "").startswith(ERR_HEADER):
            return
        rep.restored += 1
        version = e.get("algo_version")
        m = e.get("metrics") if isinstance(e.get("metrics"), dict) else {}
        has_metrics = any(m.get(k) is not None for k in METRIC_FIELDS) or bool(m.get("error"))
        if has_metrics:
            for k in METRIC_FIELDS:
                setattr(f, k, m.get(k))
            if f.star_count is not None:
                f.star_count = int(f.star_count)
            err = m.get("error")
            f.analyzed = not err
            if err:
                f.error = err
            rep.with_metrics += 1
            if version != ANALYSIS_VERSION:
                rep.outdated += 1
                rep.versions.add(version)
        f.cache_meta = {"size": e.get("size"), "mtime": e.get("mtime"), "qhash": e.get("qhash"),
                        "version": version if has_metrics else None, "e_per_adu": e.get("e_per_adu"),
                        "analyzed_at": e.get("analyzed_at"), "source": "cache" if has_metrics else None}

        # Estado: siempre el del JSON (única fuente). La subcarpeta donde esté la toma no decide nada:
        # si no coincide solo se avisa, y ORGANIZE FILES / REORGANIZE la pondrá en su sitio.
        st = e.get("state") if isinstance(e.get("state"), dict) else {}
        if "useful" not in st:
            return
        useful, manual = bool(st.get("useful")), bool(st.get("manual"))
        source = manual_source_of(st) if manual else None
        if f.error and not f.analyzed and not (f.error or "").startswith(ERR_ANALYSIS):
            return              # FITS ilegible: lo decide load_project
        reasons = st.get("reasons")
        loc = fo.location_of(f.path, self.root)
        if (useful and loc == fo.LOC_REJECTED) or (not useful and loc in (fo.LOC_ORGANIZED, fo.LOC_ALL)):
            rep.misplaced[f.uid] = "accepted" if useful else "rejected"
        f.useful, f.manual, f.manual_source = useful, manual, source
        if isinstance(reasons, list):
            f.reject_reasons = [migrate_reason(r) for r in reasons]   # JSON antiguos: texto → código
        if useful:
            f.reject_reasons = [r for r in f.reject_reasons if r not in REASONS_IN_REJECTED]

    # ------------------------------------------------------------ guardar #
    def entry_for(self, f: FrameInfo) -> Optional[dict]:
        """Entrada JSON de una toma, o None si no hay nada que guardar."""
        meta = f.cache_meta or {}
        has_metrics = f.analyzed or (f.error or "").startswith(ERR_ANALYSIS)
        if not has_metrics and not f.manual:
            return None
        st = stat_of(f.path)
        if st is None:
            return None
        size, mtime = st
        qhash = meta.get("qhash")
        if meta.get("size") != size or not _same_mtime(meta.get("mtime"), mtime):
            # La huella guardada no es de este archivo (o no hay): sin hash (no bloquear la UI)
            qhash = None
            if has_metrics and meta.get("size") is not None:
                return None     # métricas de un archivo que ya cambió: no guardarlas
        e = {
            "rel_path": _rel(f.path, self.root),
            "name": f.name,
            "size": size,
            "mtime": mtime,
            "qhash": qhash,
            "algo_version": meta.get("version") if has_metrics else None,
            "analyzed_at": meta.get("analyzed_at") if has_metrics else None,
            "e_per_adu": meta.get("e_per_adu") if has_metrics else None,
            "metrics": ({k: getattr(f, k) for k in METRIC_FIELDS}
                        | {"error": f.error if (f.error or "").startswith(ERR_ANALYSIS) else None})
            if has_metrics else None,
            "header": {k: getattr(f, k) for k in HEADER_FIELDS},
            "state": {"useful": bool(f.useful), "manual": bool(f.manual),
                      "source": (f.manual_source or MANUAL_USER) if f.manual else None,
                      "reasons": list(f.reject_reasons or [])},
        }
        return e

    def save(self, frames: Iterable[FrameInfo]) -> bool:
        """Escribe el JSON de forma atómica. Devuelve False (y ``last_error``) si falla.

        ``self.session`` (la configuración que la app puso antes de guardar) va en el bloque ``session``.
        """
        entries = []
        seen = set()
        for f in frames:
            e = self.entry_for(f)
            if e is not None:
                entries.append(e)
                seen.add(e["rel_path"])
        entries += [e for e in self.preserved if e["rel_path"] not in seen
                    and e["rel_path"] not in self.ignored_rels
                    and (self.root / e["rel_path"]).is_file()]
        session = {k: v for k, v in (self.session or {}).items() if k in SESSION_KEYS}
        if not entries and not self.overrides and not session_has_choices(session) \
                and not self.read_path.exists():
            self.last_error = None
            return True             # nada que guardar: no crear el archivo
        data = {
            "format": SESSION_FORMAT,
            "schema": SCHEMA_VERSION,
            "algo_version": ANALYSIS_VERSION,
            "app": "Astro Library",
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "note": tr("Sesión de Astro Library: única fuente del análisis, los estados Aceptada/Rechazada, "
                       "las marcas manuales y la configuración de este objeto. Si se borra, la app trata "
                       "todas las tomas como nuevas y sin analizar (no se deduce nada de las subcarpetas).",
                       "Astro Library session: the only source of the analysis, the Accepted/Rejected states, "
                       "the manual marks and the settings of this target. If it is deleted, the app treats "
                       "every frame as new and unanalyzed (nothing is inferred from the subfolders)."),
            "session": session,
            "ignore_overrides": self.overrides,
            "frames": entries,
        }
        tmp = self.path.with_name(SESSION_FILENAME + ".tmp")
        try:
            if self.corrupt and self.read_path.exists():
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                self.read_path.replace(self.read_path.with_name(f"{self.read_path.stem}.corrupt-{stamp}.json"))
                self.corrupt = None
            # Una entrada por línea: legible y ligero (≈1 KB por toma)
            body = ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":"), default=str) for e in entries)
            head = json.dumps({k: v for k, v in data.items() if k != "frames"}, ensure_ascii=False, indent=1)
            text = head[:-2] + ',\n "frames": [\n' + body + "\n ]\n}\n"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            if self.read_path != self.path:
                # El antiguo no se pudo renombrar al abrir: ahora que existe el nuevo, apartarlo (sin borrar)
                try:
                    os.replace(self.read_path, self.read_path.with_name(LEGACY_FILENAME + ".migrated"))
                except OSError:
                    pass
                self.read_path = self.path
            self.legacy = False
            self.last_error = None
            return True
        except OSError as exc:
            self.last_error = str(exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False


def session_has_choices(session: Optional[dict]) -> bool:
    """¿La configuración tiene algo que no sea el valor por defecto? (para no crear JSON vacíos)."""
    if not session:
        return False
    rej = session.get("rejection") or {}
    if rej and (rej.get("custom") or rej.get("overrides") or rej.get("pierside_ecc")
                or any(v is not None for v in (rej.get("manual") or {}).values())
                or rej.get("level") not in (None, _default_level())):
        return True
    fp = session.get("filter_profile") or {}
    if fp.get("enabled") or fp.get("assignments"):
        return True
    if session.get("reanalysis"):
        return True
    op = session.get("optics") or {}
    if op.get("trains") or op.get("central_pct") not in (None, _default_central()):
        return True
    return session.get("layout") not in (None, fo.MODE_NONE)


def _default_level():
    from . import rejection
    return rejection.user_level


def _default_central():
    from .field_check import DEFAULT_CENTRAL
    return DEFAULT_CENTRAL


def mark_analyzed(f: FrameInfo, metrics: FrameMetrics, e_per_adu: Optional[float]) -> None:
    """Anota en ``cache_meta`` la huella y la versión tras medir una toma."""
    fp = metrics.fingerprint or {}
    f.cache_meta = {"size": fp.get("size"), "mtime": fp.get("mtime"), "qhash": fp.get("qhash"),
                    "version": ANALYSIS_VERSION, "e_per_adu": e_per_adu,
                    "analyzed_at": datetime.now().isoformat(timespec="seconds"), "source": "analysis"}


def reusable(f: FrameInfo, e_per_adu: Optional[float]) -> Optional[str]:
    """None si las métricas de la toma se pueden reutilizar; si no, el motivo (código interno, no se muestra)."""
    # i18n: off
    meta = f.cache_meta or {}
    if not f.analyzed or meta.get("version") is None:
        return "sin analizar"
    if meta.get("version") != ANALYSIS_VERSION:
        return "versión"
    if not _same_gain(meta.get("e_per_adu"), e_per_adu):
        return "ganancia"
    ok = file_unchanged(f)
    if ok is None:
        return "sin huella"
    if not ok:
        return "modificado"
    return None
    # i18n: on


def load_project_cached(root: Path, progress: ProgressCb = _noop_progress,
                        cancelled: CancelCb = _never, include_results: bool = False):
    """``file_organizer.load_project`` + restaurar del caché. Para ``TaskWorker``.

    Devuelve ``(frames, cache, report)``.
    """
    t0 = time.monotonic()
    cache = AnalysisCache(root)
    cache.read()                                   # antes de leer: trae las decisiones de «ignorar»
    ignored: list = []
    frames = fo.load_project(root, progress=progress, cancelled=cancelled,
                             overrides=cache.overrides, ignored_out=ignored, include_results=include_results)
    if include_results:                            # de stacked/ y processed/ solo cuentan las tomas seguras
        frames = [f for f in frames if not fo.in_results(f.path, root) or fo.is_surely_light(f)]
    frame_paths = {f.path for f in frames}
    cache.ignored_rels = {it.rel_path for it in ignored if it.path not in frame_paths}
    progress(0, 0, tr("Recuperando análisis guardado…", "Restoring saved analysis…"))
    report = cache.match_and_restore(frames, progress=progress, cancelled=cancelled)
    report_time = time.monotonic() - t0
    report.load_seconds = report_time      # type: ignore[attr-defined]
    report.ignored = ignored               # type: ignore[attr-defined]  # list[stack_detect.IgnoredFile]
    report.purged_ignored = cache.purged_ignored   # type: ignore[attr-defined]
    return frames, cache, report
