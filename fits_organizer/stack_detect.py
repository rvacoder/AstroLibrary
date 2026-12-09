"""
stack_detect.py
===============

Detección de archivos que **no son tomas de captura** dentro de la Carpeta Raíz, para que la app
no los analice, no los muestre, no los cuente y no los mueva nunca:

* **Apilados** (stacking / integración) de Astro Pixel Processor, PixInsight (WBPP / ImageIntegration),
  Siril, DeepSkyStacker, Sequator, ASIAIR live stack…
* **Intermedios procesados** (calibrados / registrados: ``pp_``, ``r_pp_``…).
* **Masters de calibración** (dark / flat / bias apilados).
* **FITS sin imagen** (tablas u otros datos).

Los archivos que no son FITS ni siquiera llegan aquí (``fits_processor.is_fits_file``).

La decisión es por **puntuación de varias señales** para no excluir tomas legítimas: hace falta
``IGNORE_THRESHOLD`` puntos **y** al menos una señal fuerte (peso ≥ 2). Una toma de captura normal
puntúa 0; un apilado de APP real (IC 1805) puntúa 12.

El usuario puede forzar por archivo «Tratar como toma» o «Ignorar»; se guarda en ``fits_organizer_session.json``
(``ignore_overrides``, ver ``analysis_cache.py``).

Sin Qt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .i18n import join_and, plural, tr

# Puntos necesarios para ignorar (y al menos una señal de peso >= STRONG_WEIGHT)
IGNORE_THRESHOLD = 3
STRONG_WEIGHT = 2

# Tipos de archivo ignorado (clave → texto de la UI)
KIND_STACK = "stack"
KIND_PROCESSED = "processed"
KIND_MASTER = "master"
KIND_NO_IMAGE = "no_image"
KIND_NOT_FITS = "not_fits"
KIND_FORCED = "forced"          # el usuario eligió «Ignorar»
KIND_PREVIEW = "preview"        # JPG/PNG de vista previa de una toma (ASIAIR…): ORGANIZE FILES lo lleva a previews/

def kind_labels() -> dict[str, str]:
    return {
        KIND_STACK: tr("Apilado", "Stack"),
        KIND_PROCESSED: tr("Procesado (calibrado / registrado)", "Processed (calibrated / registered)"),
        KIND_MASTER: tr("Master de calibración", "Calibration master"),
        KIND_NO_IMAGE: tr("FITS sin imagen", "FITS without image"),
        KIND_NOT_FITS: tr("No es FITS", "Not FITS"),
        KIND_FORCED: tr("Ignorado a mano", "Ignored by hand"),
        KIND_PREVIEW: tr("Preview (vista previa)", "Preview"),
    }

# Decisiones manuales guardadas por archivo
OVERRIDE_FRAME = "frame"        # tratar como toma aunque parezca apilado
OVERRIDE_IGNORE = "ignore"      # ignorar aunque parezca toma

# Claves con el nº de tomas combinadas (APP NUMFRAME, PixInsight/IRAF NCOMBINE, Siril STACKCNT…)
STACK_COUNT_KEYS = ("NCOMBINE", "STACKCNT", "NUMFRAME", "NFRAMES", "STACKNUM", "NSTACK", "NUMSTACK",
                    "NSUBS", "NUMSUBS", "SUBCOUNT", "STACKED", "NUMIMAGES", "NIMAGES")
# Claves que solo escribe un integrador
INTEGRATION_KEYS = ("INTEGRAT", "INT-METH", "OUTL-REJ", "SESSNUM", "FILTNUM", "STACKMTH", "STACKTYP",
                    "REJECTIO", "COMBMETH", "COMBTYPE")
# Software de procesado (no de captura)
PROCESSING_SOFTWARE = re.compile(   # i18n: ok (patrón)
    r"astro\s*pixel\s*processor|pixinsight|siril|deep\s*sky\s*stacker|\bdss\b|sequator|astroart|"
    r"maxim\s*dl.*(stack|combine)|nebulosity.*stack|graxpert|starnet|affinity|photoshop|"
    r"regim\b", re.I)
SOFTWARE_KEYS = ("SOFTWARE", "PROGRAM", "CREATOR", "ORIGIN", "SWCREATE", "SWMODIFY", "CREATOR2", "PROCSOFT")
# Texto de HISTORY / COMMENT que delata integración
HISTORY_STACK = re.compile(
    r"imageintegration|integration\b|integrated|stack(ed|ing)?\b|drizzle|deepskystacker|sequator|"
    r"combined\s+\d+|master\s*(light|dark|flat|bias)", re.I)
HISTORY_PROCESSED = re.compile(r"calibrat|registrat|debayer|imagecalibration|staralignment|"
                               r"cosmetic|background\s*extraction", re.I)
CALIB_TYPES = re.compile(r"dark|flat|bias|offset", re.I)

# Nombres de archivo / carpeta característicos (por tokens, sin distinguir mayúsculas)
NAME_STACK = re.compile(
    r"(^|[^a-z])(master|masterlight|integration|integrated|stack|stacked|stacking|drizzle|drizzled|"
    r"result|autosave|combined|final)([^a-z]|$)|(^|[_-])session_\d+($|[^0-9])", re.I)
NAME_PROCESSED = re.compile(r"^(r_)?pp_|^r_|_c_d_r|_c_cc|_registered|_calibrated|_cal_", re.I)
DIR_HINT = re.compile(r"^(stack(ed|s)?|integration|masters?|process(ed|ing)?|results?|output|"
                      r"registered|calibrated|lights?_?stacked|fastintegration)$", re.I)


@dataclass
class Detection:
    """Resultado del análisis de un header (sin leer los datos)."""
    score: int = 0
    kind: Optional[str] = None                     # None = toma normal
    reasons: list[str] = field(default_factory=list)
    strong: bool = False                           # alguna señal de peso >= STRONG_WEIGHT
    stack_like: bool = False                       # alguna señal específica de apilado
    combined: Optional[int] = None                 # nº de tomas combinadas si viene en el header
    imagetyp: str = ""
    name_master: bool = False

    def add(self, weight: int, reason: str, stack_like: bool = False) -> None:
        self.score += weight
        self.reasons.append(f"{reason} (+{weight})")
        if weight >= STRONG_WEIGHT:
            self.strong = True
        if stack_like:
            self.stack_like = True

    @property
    def ignored(self) -> bool:
        return self.kind is not None

    def finalize(self) -> None:
        """Decide ``kind`` con la puntuación acumulada."""
        imagetyp, name_master = self.imagetyp, self.name_master
        calib = bool(CALIB_TYPES.search(imagetyp or ""))
        if calib and ("master" in (imagetyp or "").lower() or name_master
                      or (self.score >= IGNORE_THRESHOLD and self.strong)):
            self.kind = KIND_MASTER
            return
        if self.score >= IGNORE_THRESHOLD and self.strong:
            self.kind = KIND_STACK if self.stack_like else KIND_PROCESSED
        else:
            self.kind = None

    def summary(self) -> str:
        return "; ".join(self.reasons)


def _get(headers, key):
    for h in headers:
        if key in h:
            v = h.get(key)
            if v is not None and str(v).strip() != "":
                return v
    return None


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _cards_text(headers, key: str) -> str:
    out = []
    for h in headers:
        try:
            out += [str(c) for c in h.get(key, [])] if key in h else []
        except Exception:  # noqa: BLE001
            pass
    return " ".join(out)


def score_headers(headers: list, path: Path, root: Optional[Path] = None) -> Detection:
    """Puntúa los headers + nombre/carpeta de un FITS. Nunca lanza."""
    d = Detection()
    path = Path(path)
    try:
        h0 = headers[0]
        imagetyp = str(_get(headers, "IMAGETYP") or _get(headers, "FRAME") or "").strip()

        # 1. Nº de tomas combinadas
        for key in STACK_COUNT_KEYS:
            v = _get(headers, key)
            if v is None:
                continue
            if isinstance(v, bool):
                if v and key == "STACKED":
                    d.add(3, "STACKED = T", stack_like=True)
                    break
                continue
            n = _num(v)
            if n is not None and n > 1:
                d.combined = int(n)
                d.add(3, tr("{key} = {n} tomas combinadas", "{key} = {n} frames combined", key=key, n=int(n)), stack_like=True)
                break

        # 2. Claves exclusivas de un integrador
        found = [k for k in INTEGRATION_KEYS if any(k in h for h in headers)]
        if found:
            d.add(3, tr("claves de integración: {keys}", "integration keys: {keys}", keys=", ".join(found[:3])), stack_like=True)
        if imagetyp and re.search(r"master|integrat|stack", imagetyp, re.I):
            d.add(3, f"IMAGETYP = '{imagetyp}'", stack_like=True)

        # 3. HISTORY / COMMENT
        hist = _cards_text(headers, "HISTORY") + " " + _cards_text(headers, "COMMENT")
        m = HISTORY_STACK.search(hist)
        if m:
            d.add(3, tr("HISTORY/COMMENT menciona «{w}»", "HISTORY/COMMENT mentions “{w}”", w=m.group(0)), stack_like=True)
        else:
            m2 = HISTORY_PROCESSED.search(hist)
            if m2:
                d.add(2, tr("HISTORY/COMMENT menciona «{w}»", "HISTORY/COMMENT mentions “{w}”", w=m2.group(0)))

        # 4. Software de procesado
        for key in SOFTWARE_KEYS:
            v = _get(headers, key)
            if v is not None and PROCESSING_SOFTWARE.search(str(v)):
                d.add(2, f"{key} = '{str(v).strip()[:40]}'")
                break
        else:
            m3 = PROCESSING_SOFTWARE.search(hist)
            if m3:
                d.add(2, tr("software de procesado en HISTORY: «{w}»", "processing software in HISTORY: “{w}”", w=m3.group(0)))

        # 5. Exposición total muy superior a la de una toma
        exptime, exposure = _num(_get(headers, "EXPTIME")), _num(_get(headers, "EXPOSURE"))
        livetime = _num(_get(headers, "LIVETIME")) or _num(_get(headers, "TOTALEXP"))
        if exptime and exposure and exptime >= 1.9 * exposure:
            d.add(2, f"EXPTIME {exptime:g} s ≫ EXPOSURE {exposure:g} s", stack_like=True)
        elif livetime and (exptime or exposure) and livetime >= 1.9 * (exposure or exptime):
            d.add(2, tr("LIVETIME {lt:g} s ≫ exposición {e:g} s", "LIVETIME {lt:g} s ≫ exposure {e:g} s",
                       lt=livetime, e=exposure or exptime), stack_like=True)

        # 6. Datos en coma flotante (las cámaras guardan enteros)
        bitpix = h0.get("BITPIX")
        if bitpix in (-32, -64):
            d.add(1, tr("BITPIX {b} (coma flotante)", "BITPIX {b} (floating point)", b=bitpix))

        # 7. Dimensiones de la imagen distintas del sensor declarado (lienzo registrado)
        iw, ih = _num(_get(headers, "IMAGEW")), _num(_get(headers, "IMAGEH"))
        nw, nh = h0.get("NAXIS1"), h0.get("NAXIS2")
        if iw and ih and nw and nh and (int(iw), int(ih)) != (int(nw), int(nh)) \
                and abs(nw - iw) > 2 and abs(nh - ih) > 2:
            d.add(1, tr("tamaño {w}×{h} ≠ IMAGEW/IMAGEH {iw}×{ih}", "size {w}×{h} ≠ IMAGEW/IMAGEH {iw}×{ih}",
                       w=nw, h=nh, iw=int(iw), ih=int(ih)))

        # 8. Sin claves de captura
        if not any(_get(headers, k) is not None for k in ("DATE-OBS", "GAIN", "CCD-TEMP", "SET-TEMP",
                                                          "EXPTIME", "EXPOSURE")):
            d.add(1, tr("sin claves de captura (DATE-OBS, GAIN, CCD-TEMP, EXPTIME)",
                       "no capture keys (DATE-OBS, GAIN, CCD-TEMP, EXPTIME)"))

        # 9. Nombre del archivo y carpeta
        stem = path.stem
        name_master = bool(re.search(r"master", stem, re.I))
        mn = NAME_STACK.search(stem)
        if mn:
            d.add(1, tr("nombre «…{w}…»", "name “…{w}…”", w=mn.group(0).strip('_- ')), stack_like=True)
        elif NAME_PROCESSED.search(stem):
            d.add(1, tr("nombre de intermedio procesado (pp_ / r_ …)", "processed intermediate name (pp_ / r_ …)"))
        parents = path.parent.parts
        if root is not None:
            try:
                parents = path.parent.relative_to(root).parts
            except ValueError:
                pass
        hint = next((p for p in parents if DIR_HINT.match(p)), None)
        if hint:
            d.add(1, tr("carpeta «{w}»", "folder “{w}”", w=hint), stack_like=bool(re.search(r"stack|integrat|master", hint, re.I)))

        d.imagetyp, d.name_master = imagetyp, name_master
        d.finalize()
    except Exception as exc:  # noqa: BLE001 - la detección nunca debe impedir cargar una toma
        d.reasons.append(tr("detección no disponible: {exc}", "detection not available: {exc}", exc=exc))
        d.kind = None
    return d


def apply_folder_context(dets: Iterable[tuple[Detection, int, int, str]]) -> None:
    """Segunda pasada: +1 si las dimensiones no coinciden con las de la mayoría de tomas de su carpeta.

    ``dets`` = (detección, ancho, alto, carpeta). Solo suma a los dudosos (puntuación > 0 sin ignorar);
    nunca convierte en apilado una toma sin otra señal fuerte.
    """
    items = list(dets)
    by_dir: dict[str, dict[tuple[int, int], int]] = {}
    for d, w, h, folder in items:
        if not d.ignored and w and h:
            by_dir.setdefault(folder, {}).setdefault((w, h), 0)
            by_dir[folder][(w, h)] += 1
    for d, w, h, folder in items:
        if d.ignored or d.score == 0 or not w:
            continue
        counts = by_dir.get(folder) or {}
        if not counts:
            continue
        (mw, mh), n = max(counts.items(), key=lambda kv: kv[1])
        if n >= 3 and (w, h) != (mw, mh):
            d.add(1, tr("tamaño {w}×{h} distinto de la mayoría de la carpeta ({mw}×{mh})",
                         "size {w}×{h} differs from most of the folder ({mw}×{mh})", w=w, h=h, mw=mw, mh=mh))
            d.finalize()


# --------------------------------------------------------------------------- #
# Archivos ignorados (para la lista de la UI)
# --------------------------------------------------------------------------- #

# Archivos propios de la app o del sistema que no se listan como «ignorados»
APP_FILES = re.compile(r"^(fits_organizer_session|fits_organizer_all|fits_analysis)(\.corrupt-[\d-]+)?\.json(\.tmp|\.migrated)?$|"
                       r"^thumbs\.db$|^desktop\.ini$|"
                       r"^\.ds_store$", re.I)


@dataclass
class IgnoredFile:
    path: Path
    rel_path: str
    kind: str
    reasons: list[str] = field(default_factory=list)
    score: int = 0
    size: Optional[int] = None
    detected_kind: Optional[str] = None     # lo que diría la detección automática (si se forzó)
    override: Optional[str] = None          # OVERRIDE_* si el usuario decidió a mano
    in_previews: bool = False               # KIND_PREVIEW ya dentro de previews/ (no se mueve más)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def label(self) -> str:
        return kind_labels().get(self.kind, self.kind)

    @property
    def is_fits(self) -> bool:
        return self.kind not in (KIND_NOT_FITS, KIND_PREVIEW)

    @property
    def to_move(self) -> bool:
        """Preview que ORGANIZE FILES moverá a previews/."""
        return self.kind == KIND_PREVIEW and not self.in_previews

    def reason_text(self) -> str:
        return "; ".join(self.reasons)


def count_by_kind(items: Iterable[IgnoredFile]) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        out[it.kind] = out.get(it.kind, 0) + 1
    return out


def summary_text(items: list[IgnoredFile]) -> str:
    """«6 apilados, 1 master de calibración y 2 no FITS» (vacío si no hay)."""
    c = count_by_kind(items)
    def n(kind: str) -> str:
        k = c.get(kind, 0)
        if not k:
            return ""
        return {
            KIND_STACK: lambda: plural(k, "{n} apilado", "{n} apilados", "{n} stack", "{n} stacks"),
            KIND_PROCESSED: lambda: plural(k, "{n} procesado", "{n} procesados", "{n} processed", "{n} processed"),
            KIND_MASTER: lambda: plural(k, "{n} master de calibración", "{n} masters de calibración",
                                        "{n} calibration master", "{n} calibration masters"),
            KIND_NO_IMAGE: lambda: plural(k, "{n} FITS sin imagen", "{n} FITS sin imagen", "{n} FITS without image",
                                          "{n} FITS without image"),
            KIND_FORCED: lambda: plural(k, "{n} ignorado a mano", "{n} ignorados a mano", "{n} ignored by hand",
                                        "{n} ignored by hand"),
            KIND_PREVIEW: lambda: plural(k, "{n} preview", "{n} previews", "{n} preview", "{n} previews"),
            KIND_NOT_FITS: lambda: plural(k, "{n} no FITS", "{n} no FITS", "{n} non-FITS", "{n} non-FITS"),
        }[kind]()
    return join_and([n(k) for k in (KIND_STACK, KIND_PROCESSED, KIND_MASTER, KIND_NO_IMAGE, KIND_FORCED,
                                    KIND_PREVIEW, KIND_NOT_FITS)])


# --------------------------------------------------------------------------- #
# Previews (vistas previas JPG/PNG que guarda el software de captura junto al FITS)
# --------------------------------------------------------------------------- #

PREVIEW_EXTENSIONS = (".jpg", ".jpeg", ".png", ".thumb")
# Sufijos de miniatura tras el nombre base de la toma: ASIAIR «…_0001_thn.jpg», «…_thumb», «…-preview»
PREVIEW_SUFFIX = re.compile(r"[_\-. ](?:thn|thumb|thumbnail|preview|prev)$", re.I)
PREVIEW_MAX_FRACTION = 0.2          # el preview pesa menos del 20 % de su FITS…
PREVIEW_MAX_BYTES = 8 * 1024 * 1024  # …y menos de 8 MB


def preview_key(path: Path) -> Optional[str]:
    """Nombre base (minúsculas) que debe tener la toma de un posible preview; None si la extensión no vale."""
    name = path.name
    low = name.lower()
    ext = next((e for e in PREVIEW_EXTENSIONS if low.endswith(e)), None)
    if ext is None:
        return None
    stem = name[: -len(ext)]
    # «toma.fit.jpg» → «toma»; «toma_thn.jpg» → «toma»
    for fe in (".fits", ".fit", ".fts"):
        if stem.lower().endswith(fe):
            stem = stem[: -len(fe)]
            break
    stem = PREVIEW_SUFFIX.sub("", stem)
    return stem.lower() or None


def match_preview(path: Path, size: Optional[int], fits_sizes: dict) -> Optional[str]:
    """Motivo si ``path`` es el preview de una toma (``fits_sizes`` = {nombre base en minúsculas: (nombre, tamaño)}).

    Solo cuenta si hay un FITS con el mismo nombre base en la Carpeta Raíz **y** el archivo es pequeño
    (< 20 % del FITS y < 8 MB). Un JPG grande o sin FITS hermano no es un preview (se queda donde está).
    """
    key = preview_key(path)
    if key is None or size is None:
        return None
    hit = fits_sizes.get(key)
    if hit is None:
        return None
    fits_name, fits_size = hit
    if size > PREVIEW_MAX_BYTES or not fits_size or size > PREVIEW_MAX_FRACTION * fits_size:
        return None
    return tr("vista previa de «{name}» ({pct:.1f} % de su tamaño)", "preview of “{name}” ({pct:.1f} % of its size)",
              name=fits_name, pct=size / fits_size * 100)
