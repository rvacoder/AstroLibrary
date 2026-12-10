"""
rejection.py
============

Criterios de rechazo en dos capas, **por filtro**. Sin Qt.

1. **Límites del equipo** (absolutos, no dependen de las imágenes): Ecc máxima y
   FWHM máximo en ″ calculados con ``equipment.EquipmentProfile`` (escala, seeing
   típico a la λ del filtro, guiado, difracción, muestreo). Se aplican aunque el
   filtro tenga pocas tomas.
2. **Estadística robusta de la sesión** (≥ ``MIN_GROUP_SIZE`` tomas por filtro):
   mediana y σ = MAD × 1.4826 de FWHM, estrellas, BG Rate, SNR, desviación de
   redondez y ruido del fondo; rechaza lo que se aleja k·σ de la mediana.
   Más la regla "detección sospechosa": FWHM < 0.6 × mediana (nubes / píxeles calientes).
3. **Estrellas dobles** (salto del guiado: toda la toma con cada estrella repetida al mismo
   desplazamiento). Absoluta e igual en TODOS los niveles: una toma así nunca es aceptable.
   Necesita la métrica ``doubles`` (ANALYSIS_VERSION 3); con el caché v2 no se aplica.

Los 5 niveles están calibrados con la sesión IC342:
con ATR2600C + 854 mm + ANTQUAD, Normal = Ecc 0.65 · 2σ · FWHM 5.0″.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
from typing import Iterable, Optional

import numpy as np

from . import field_check as fc
import re
from .i18n import tr
from .equipment import EquipmentProfile, ecc_sampling_allowance
from .filter_names import canonical_filter_name

MIN_GROUP_SIZE = 4
MAD_TO_SIGMA = 1.4826

DEFAULT_LEVEL = 2
user_level = DEFAULT_LEVEL          # nivel de un objeto sin sesión (Configuración → Rechazo)


def level_names() -> list[str]:
    """Nombres de los 5 niveles en el idioma actual (índice 0 = Muy permisivo … 4 = Muy estricto)."""
    return [tr("Muy permisivo", "Very permissive"), tr("Permisivo", "Permissive"), tr("Normal", "Normal"),
            tr("Estricto", "Strict"), tr("Muy estricto", "Very strict")]


def custom_name() -> str:
    return tr("Personalizado", "Custom")


def level_help() -> list[str]:
    return [
        tr("Solo descarta lo claramente malo: nubes, crepúsculo, sin estrellas, guiado muy roto.",
           "Only discards what is clearly bad: clouds, twilight, no stars, badly broken guiding."),
        tr("Tolera estrellas algo alargadas o blandas. Para objetos difíciles con poco tiempo total.",
           "Tolerates slightly elongated or soft stars. For difficult targets with little total time."),
        tr("Equilibrio recomendado: quita la cola de guiado malo y seeing pobre.",
           "Recommended balance: removes the tail of bad guiding and poor seeing."),
        tr("Para integraciones largas donde sobran tomas: prioriza nitidez.",
           "For long integrations with frames to spare: prioritizes sharpness."),
        tr("Solo lo mejor de la sesión. Puede descartar la mitad.",
           "Only the best of the session. May discard half."),
    ]

# Parámetros base de cada nivel (índice 0 = Muy permisivo … 4 = Muy estricto)
_ECC = [0.75, 0.70, 0.65, 0.62, 0.58]
_K = [3.0, 2.5, 2.0, 1.75, 1.5]
# FWHM máx = factor × FWHM esperado del equipo. Con el equipo de IC342 (esperado 3.67″)
# da 6.0 / 5.5 / 5.0 / 4.8 / 4.5″, los valores calibrados.
_FWHM_X_EXPECTED = [1.635, 1.50, 1.362, 1.308, 1.226]
# Sin escala (falta focal o pixel): factor × mediana de la sesión (equivalente en IC342)
_FWHM_X_MEDIAN = [1.40, 1.30, 1.17, 1.13, 1.06]
# BG Rate máx = factor × mediana de la sesión (Luna, nubes iluminadas, crepúsculo)
_BG_X_MEDIAN = [1.60, 1.50, 1.40, 1.30, 1.25]
FWHM_MIN_FACTOR = 0.6
# SNR mínima = factor × mediana, además de mediana − k·σ (hacen falta las dos). La SNR de las
# estrellas brillantes tiene una distribución muy picuda (en IC342 MAD ≈ 6 % de la mediana), así que
# k·σ solo es una caída del 20 %: transparencia o altura algo peores, no nubes. Sin este suelo la regla
# rechazaba un 4–5 % extra en todos los niveles, también en Muy permisivo ("solo lo claramente malo").
# Nubes / velo en IC342: SNR 24–70 frente a ~270 (< 0.3 × mediana).
_SNR_X_MEDIAN = [0.50, 0.55, 0.65, 0.75, 0.85]
# Estrellas dobles: fracción mínima de estrellas brillantes con una copia al mismo desplazamiento
# (batch_analyzer._double_metrics). Fija, no depende del nivel ni se edita en Avanzada: «estrellas dobles
# en toda la toma nunca son aceptables» (Vandrac, 2026-12-08). M_78: tomas buenas ≤ 2.5 %, dobles ≥ 55 %.
DOUBLE_STARS_MIN_FRACTION = 0.25
# Focal corta (< 400 mm o < 1.5 px/FWHM): si el tope absoluto de FWHM″ rechaza más de esta
# fracción de un filtro, se sustituye por el límite relativo (× mediana). Ver evaluate().
SHORT_FOCAL_MAX_CAP_FRACTION = 0.25

# Según el tipo de filtro: margen extra del tope de fondo (banda estrecha: fondo bajo,
# cualquier luz parásita lo sube mucho en proporción) y suelo relativo de σ.
_BG_EXCESS_BY_TYPE = {"sin_filtro": 0.9, "banda_ancha": 0.9, "antipolucion_banda_ancha": 1.0,
                      "multibanda": 1.0, "banda_estrecha": 1.3}
_REL_FLOOR_BY_TYPE = {
    # métrica: (banda ancha / sin filtro, antipolución, multibanda, banda estrecha)
    "fwhm": (0.04, 0.04, 0.04, 0.05),
    "stars": (0.05, 0.06, 0.08, 0.10),
    "bg": (0.10, 0.10, 0.10, 0.15),
    "snr": (0.05, 0.06, 0.08, 0.10),
    "ecc_std": (0.05, 0.05, 0.05, 0.05),
    "bg_noise": (0.05, 0.05, 0.06, 0.08),
}
_TYPE_COL = {"sin_filtro": 0, "banda_ancha": 0, "antipolucion_banda_ancha": 1, "multibanda": 2,
             "banda_estrecha": 3}


@dataclass
class Thresholds:
    """Umbrales de un filtro. Todos editables en la pestaña Avanzada."""
    ecc_max: float = 0.65
    fwhm_max_arcsec: Optional[float] = None     # None = sin escala → se usa fwhm_max_x_median
    fwhm_max_x_median: float = 1.17
    k_fwhm: float = 2.0
    k_stars: float = 2.0
    k_bg: float = 2.0
    bg_max_x_median: float = 1.4
    k_snr: float = 2.5
    snr_min_x_median: float = 0.65
    k_ecc_std: float = 3.0
    k_bg_noise: float = 2.5
    fwhm_min_x_median: float = FWHM_MIN_FACTOR

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def field_names(cls) -> list[str]:
        return [f.name for f in fields(cls)]


def level_thresholds(profile: Optional[EquipmentProfile], level: int) -> Thresholds:
    """Umbrales de un nivel a partir del equipo (no de las imágenes)."""
    i = max(0, min(4, int(level)))
    k = _K[i]
    ftype = profile.filter_type if profile else "banda_ancha"
    t = Thresholds(
        ecc_max=_ECC[i],
        fwhm_max_x_median=_FWHM_X_MEDIAN[i],
        k_fwhm=k, k_stars=k, k_bg=k,
        k_snr=k + 0.5, k_ecc_std=k + 1.0, k_bg_noise=k + 0.5,
        snr_min_x_median=_SNR_X_MEDIAN[i],
    )
    excess = (_BG_X_MEDIAN[i] - 1.0) * _BG_EXCESS_BY_TYPE.get(ftype, 1.0)
    t.bg_max_x_median = round(1.0 + excess, 2)
    if profile is not None:
        t.ecc_max = round(min(0.95, t.ecc_max + ecc_sampling_allowance(profile)), 3)
        if profile.has_scale:
            t.fwhm_max_arcsec = round(_FWHM_X_EXPECTED[i] * profile.expected_fwhm_arcsec, 2)
    return t


def apply_overrides(base: Thresholds, overrides: Optional[dict]) -> Thresholds:
    if not overrides:
        return base
    d = base.to_dict()
    for k, v in overrides.items():
        if k in d:
            d[k] = None if v is None else float(v)
    return Thresholds(**d)


# --------------------------------------------------------------------------- #
# Estadística robusta de la sesión (2ª capa)
# --------------------------------------------------------------------------- #

@dataclass
class Stat:
    median: float
    sigma: float          # MAD × 1.4826 con suelo relativo
    n: int


@dataclass
class SessionStats:
    n_frames: int = 0
    n_analyzed: int = 0
    fwhm: Optional[Stat] = None
    ecc: Optional[Stat] = None
    stars: Optional[Stat] = None
    bg: Optional[Stat] = None
    bg_is_rate: bool = True
    snr: Optional[Stat] = None
    ecc_std: Optional[Stat] = None
    bg_noise: Optional[Stat] = None
    ecc_by_side: dict = None          # {"E": Stat, "W": Stat}

    @property
    def enough(self) -> bool:
        return self.n_analyzed >= MIN_GROUP_SIZE


def _robust(values: Iterable, rel_floor: float, abs_floor: float = 0.0,
            min_n: int = MIN_GROUP_SIZE) -> Optional[Stat]:
    arr = np.asarray([float(v) for v in values if v is not None and np.isfinite(v)], dtype=np.float64)
    if arr.size < min_n:
        return None
    med = float(np.median(arr))
    sigma = float(np.median(np.abs(arr - med))) * MAD_TO_SIGMA
    sigma = max(sigma, abs(med) * rel_floor, abs_floor, 1e-9)
    return Stat(med, sigma, int(arr.size))


def session_stats(frames: list, profile: Optional[EquipmentProfile] = None) -> SessionStats:
    ftype = profile.filter_type if profile else "banda_ancha"
    col = _TYPE_COL.get(ftype, 0)
    floor = {k: v[col] for k, v in _REL_FLOOR_BY_TYPE.items()}
    an = [f for f in frames if f.analyzed]
    st = SessionStats(n_frames=len(frames), n_analyzed=len(an))
    st.fwhm = _robust([f.fwhm for f in an], floor["fwhm"])
    st.ecc = _robust([f.eccentricity for f in an], 0.0)
    st.stars = _robust([f.star_count for f in an if f.star_count], floor["stars"])
    st.bg_is_rate = all(f.bg_rate is not None for f in an)
    st.bg = _robust([(f.bg_rate if st.bg_is_rate else f.background) for f in an], floor["bg"])
    st.snr = _robust([getattr(f, "snr", None) for f in an], floor["snr"])
    st.ecc_std = _robust([getattr(f, "ecc_std", None) for f in an], floor["ecc_std"])
    rn_adu = profile.read_noise_adu if profile else None
    st.bg_noise = _robust([getattr(f, "bg_noise", None) for f in an], floor["bg_noise"],
                          abs_floor=0.5 * rn_adu if rn_adu else 0.0)
    st.ecc_by_side = {}
    for side in ("E", "W"):
        s = _robust([f.eccentricity for f in an if getattr(f, "pierside", None) == side], 0.0)
        if s:
            st.ecc_by_side[side] = s
    return st


# --------------------------------------------------------------------------- #
# Evaluación
# --------------------------------------------------------------------------- #

def frame_reasons(f, t: Thresholds, st: SessionStats, profile: Optional[EquipmentProfile],
                  pierside_ecc: bool = False) -> list[str]:
    """Motivos de rechazo de una toma analizada (lista vacía = aceptada)."""
    reasons: list[str] = []
    scale = profile.scale if profile else None

    # ---- capa 1: equipo (absoluta) ----
    if f.star_count == 0:
        reasons.append(make_reason("no_stars"))
    ecc_lim = t.ecc_max
    side = getattr(f, "pierside", None)
    if pierside_ecc and st.ecc and side in (st.ecc_by_side or {}):
        ecc_lim = t.ecc_max + max(0.0, st.ecc_by_side[side].median - st.ecc.median)
    if f.eccentricity is not None and f.eccentricity > ecc_lim:
        reasons.append(make_reason("ecc", v=f"{f.eccentricity:.2f}", lim=f"{ecc_lim:.2f}"))
    if f.fwhm is not None:
        if scale and t.fwhm_max_arcsec:
            arc = f.fwhm * scale
            if arc > t.fwhm_max_arcsec:
                reasons.append(make_reason("fwhm_arcsec", v=f"{arc:.2f}", lim=f"{t.fwhm_max_arcsec:.2f}"))
        elif st.fwhm and f.fwhm > t.fwhm_max_x_median * st.fwhm.median:
            reasons.append(make_reason("fwhm_x_median", v=f"{f.fwhm:.2f}", k=f"{t.fwhm_max_x_median:.2f}"))
        if profile is not None and scale:
            # Físicamente imposible para el equipo: menos de la mitad del FWHM esperado
            if f.fwhm * scale < 0.45 * profile.expected_fwhm_arcsec:
                reasons.append(make_reason("suspect_equipment", v=f"{f.fwhm * scale:.2f}"))

    dbl = getattr(f, "doubles", None)
    if isinstance(dbl, dict) and (dbl.get("frac") or 0) >= DOUBLE_STARS_MIN_FRACTION:
        if dbl.get("sep_px"):
            reasons.append(make_reason("doubles", pct=f"{100 * dbl['frac']:.0f}", sep=f"{dbl['sep_px']:.0f}"))
        else:
            reasons.append(make_reason("doubles", pct=f"{100 * dbl['frac']:.0f}"))

    # ---- capa 2: estadística robusta de la sesión ----
    if not st.enough:
        return reasons
    if f.fwhm is not None and st.fwhm:
        med, sd = st.fwhm.median, st.fwhm.sigma
        if f.fwhm > med + t.k_fwhm * sd:
            reasons.append(make_reason("fwhm_sigma", v=f"{f.fwhm:.2f}", med=f"{med:.2f}", k=f"{t.k_fwhm:g}"))
        if f.fwhm < t.fwhm_min_x_median * med and not any(reason_code(r) == "suspect_equipment" for r in reasons):
            reasons.append(make_reason("suspect_median", v=f"{f.fwhm:.2f}", k=f"{t.fwhm_min_x_median:g}"))
    if st.stars and f.star_count:
        med, sd = st.stars.median, st.stars.sigma
        if f.star_count < med - t.k_stars * sd:
            reasons.append(make_reason("few_stars", n=f"{f.star_count}", med=f"{med:.0f}"))
    bg_val = f.bg_rate if st.bg_is_rate else f.background
    if st.bg and bg_val is not None:
        med, sd = st.bg.median, st.bg.sigma
        kind = "rate" if st.bg_is_rate else "bg"
        if bg_val > med + t.k_bg * sd:
            reasons.append(make_reason("bg_high", kind=kind, v=f"{bg_val:.2f}", med=f"{med:.2f}"))
        elif t.bg_max_x_median and bg_val > t.bg_max_x_median * med:
            reasons.append(make_reason("bg_x_median", kind=kind, v=f"{bg_val:.2f}", k=f"{t.bg_max_x_median:g}"))
    snr = getattr(f, "snr", None)
    snr_rel = t.snr_min_x_median if t.snr_min_x_median is not None else 1.0
    if (st.snr and snr is not None and snr < st.snr.median - t.k_snr * st.snr.sigma
            and snr < snr_rel * st.snr.median):
        reasons.append(make_reason("snr_low", v=f"{snr:.0f}", med=f"{st.snr.median:.0f}"))
    es = getattr(f, "ecc_std", None)
    if st.ecc_std and es is not None and es > st.ecc_std.median + t.k_ecc_std * st.ecc_std.sigma:
        reasons.append(make_reason("roundness", v=f"{es:.3f}", med=f"{st.ecc_std.median:.3f}"))
    bn = getattr(f, "bg_noise", None)
    if st.bg_noise and bn is not None and bn > st.bg_noise.median + t.k_bg_noise * st.bg_noise.sigma:
        reasons.append(make_reason("bg_noise", v=f"{bn:.1f}", med=f"{st.bg_noise.median:.1f}"))
    return reasons


# --------------------------------------------------------------------------- #
# Motivos de rechazo: código estable + parámetros (se guardan así en el JSON de sesión)
# --------------------------------------------------------------------------- #
# Un motivo es un texto «@código|clave=valor|…» con los números ya formateados, p. ej.
# «@ecc|v=0.72|lim=0.65». Se traduce al mostrarlo (``reason_text``) en el idioma de la interfaz, así un
# JSON guardado en español se lee en inglés y al revés. Los JSON anteriores traían el texto en español:
# ``migrate_reason`` los convierte al leer (los que no reconoce se quedan como texto tal cual).

REASON_PREFIX = "@"

# código: (plantilla es, plantilla en, métrica/columna que lo causó)
# i18n: off  (tabla es/en propia, la traduce reason_text)
_REASONS = {
    "no_stars": ("Sin estrellas detectadas", "No stars detected", "stars"),
    "few_stars": ("Pocas estrellas ({n} vs mediana {med})", "Few stars ({n} vs median {med})", "stars"),
    "ecc": ("Excentricidad {v} > {lim}", "Eccentricity {v} > {lim}", "ecc"),
    "roundness": ("Redondez irregular (desv. {v} vs mediana {med})",
                  "Irregular roundness (std {v} vs median {med})", "ecc"),   # sin columna: la más cercana es Ecc
    "trails": ("Trazas en una dirección (guiado): coherencia {c} en el centro",
               "Trails in one direction (guiding): coherence {c} at the center", "ecc"),
    "doubles": ("Estrellas dobles (salto del guiado): {pct} % de las estrellas repetidas{sep_txt}",
                "Double stars (guiding jump): {pct} % of the stars repeated{sep_txt}", "doubles"),
    "fwhm_arcsec": ("FWHM {v}″ > {lim}″", "FWHM {v}″ > {lim}″", "fwhm"),
    "fwhm_x_median": ("FWHM {v} px > {k} × mediana", "FWHM {v} px > {k} × median", "fwhm"),
    "fwhm_sigma": ("FWHM {v} > mediana {med} + {k}σ", "FWHM {v} > median {med} + {k}σ", "fwhm"),
    "suspect_equipment": ("Detección sospechosa: FWHM {v}″ por debajo del límite del equipo",
                          "Suspicious detection: FWHM {v}″ below the equipment limit", "fwhm"),
    "suspect_median": ("Detección sospechosa: FWHM {v} < {k} × mediana (¿nubes / píxeles calientes?)",
                       "Suspicious detection: FWHM {v} < {k} × median (clouds / hot pixels?)", "fwhm"),
    "snr_low": ("SNR baja ({v} vs mediana {med})", "Low SNR ({v} vs median {med})", "snr"),
    "bg_high": ("{label} alto ({v} vs mediana {med})", "High {label} ({v} vs median {med})", "bg"),
    "bg_x_median": ("{label} {v} > {k} × mediana", "{label} {v} > {k} × median", "bg"),
    "bg_noise": ("Ruido de fondo alto ({v} vs mediana {med} ADU)",
                 "High background noise ({v} vs median {med} ADU)", "bg"),   # sin columna propia: va con BG Rate
    "unreadable": ("Archivo FITS ilegible", "Unreadable FITS file", None),
    "in_rejected": ("En carpeta rejected/", "In rejected/ folder", None),   # solo JSON antiguos
}
# i18n: on
REASON_CODES = tuple(_REASONS)


def make_reason(code: str, **params) -> str:
    """Motivo estable para guardar: ``make_reason("ecc", v="0.72", lim="0.65")`` → ``"@ecc|v=0.72|lim=0.65"``."""
    if code not in _REASONS:
        raise KeyError(code)
    parts = [REASON_PREFIX + code] + [f"{k}={v}" for k, v in params.items() if v is not None]
    return "|".join(parts)


def parse_reason(reason: str) -> tuple[Optional[str], dict]:
    """``(código, parámetros)``; ``(None, {})`` si es un texto libre (motivo antiguo no reconocido)."""
    reason = migrate_reason(reason)
    if not reason.startswith(REASON_PREFIX):
        return None, {}
    code, *rest = reason[len(REASON_PREFIX):].split("|")
    if code not in _REASONS:
        return None, {}
    params = {}
    for item in rest:
        k, _, v = item.partition("=")
        params[k] = v
    return code, params


def reason_code(reason: str) -> Optional[str]:
    return parse_reason(reason)[0]


def reason_text(reason: str) -> str:
    """Motivo guardado → texto en el idioma actual (los textos libres antiguos se muestran tal cual)."""
    code, params = parse_reason(reason)
    if code is None:
        migrated = migrate_reason(reason)     # texto antiguo en español sin pasar por el JSON
        return reason_text(migrated) if migrated != reason and reason_code(migrated) else str(reason)
    es, en, _metric = _REASONS[code]
    if code in ("bg_high", "bg_x_median"):
        params["label"] = "BG Rate" if params.get("kind", "rate") == "rate" else tr("Fondo", "Background")
    if code == "doubles":
        params["sep_txt"] = tr(" a {sep} px", " at {sep} px", sep=params["sep"]) if params.get("sep") else ""
    try:
        return tr(es, en, **params)
    except (KeyError, IndexError, ValueError):
        return str(reason)


def reasons_text(reasons: Iterable[str], sep: str = "; ") -> str:
    return sep.join(reason_text(r) for r in reasons or ())


# Motivos en español de versiones anteriores (JSON de sesión sin códigos) → código. Orden: lo más específico primero.
# i18n: off  (textos antiguos tal como se guardaban: no se traducen)
_NUM = r"(-?[\d.]+)"
_LEGACY = (
    (re.compile(r"^Sin estrellas detectadas$"), "no_stars", ()),
    (re.compile(rf"^Pocas estrellas \({_NUM} vs mediana {_NUM}\)$"), "few_stars", ("n", "med")),
    (re.compile(rf"^Excentricidad {_NUM} > {_NUM}$"), "ecc", ("v", "lim")),
    (re.compile(rf"^Redondez irregular \(desv\. {_NUM} vs mediana {_NUM}\)$"), "roundness", ("v", "med")),
    (re.compile(rf"^Trazas en una dirección \(guiado\): coherencia {_NUM} en el centro$"), "trails", ("c",)),
    (re.compile(rf"^Estrellas dobles \(salto del guiado\): {_NUM} % de las estrellas repetidas a {_NUM} px$"),
     "doubles", ("pct", "sep")),
    (re.compile(rf"^Estrellas dobles \(salto del guiado\): {_NUM} % de las estrellas repetidas$"), "doubles", ("pct",)),
    (re.compile(rf"^FWHM {_NUM}″ > {_NUM}″$"), "fwhm_arcsec", ("v", "lim")),
    (re.compile(rf"^FWHM {_NUM} px > {_NUM} × mediana$"), "fwhm_x_median", ("v", "k")),
    (re.compile(rf"^FWHM {_NUM} > mediana {_NUM} \+ {_NUM}σ$"), "fwhm_sigma", ("v", "med", "k")),
    (re.compile(rf"^Detección sospechosa: FWHM {_NUM}″ por debajo del límite del equipo$"), "suspect_equipment", ("v",)),
    (re.compile(rf"^Detección sospechosa: FWHM {_NUM} < {_NUM} × mediana"), "suspect_median", ("v", "k")),
    (re.compile(rf"^SNR baja \({_NUM} vs mediana {_NUM}\)$"), "snr_low", ("v", "med")),
    (re.compile(rf"^BG Rate alto \({_NUM} vs mediana {_NUM}\)$"), "bg_high", ("v", "med"), {"kind": "rate"}),
    (re.compile(rf"^Fondo alto \({_NUM} vs mediana {_NUM}\)$"), "bg_high", ("v", "med"), {"kind": "bg"}),
    (re.compile(rf"^BG Rate {_NUM} > {_NUM} × mediana$"), "bg_x_median", ("v", "k"), {"kind": "rate"}),
    (re.compile(rf"^Fondo {_NUM} > {_NUM} × mediana$"), "bg_x_median", ("v", "k"), {"kind": "bg"}),
    (re.compile(rf"^Ruido de fondo alto \({_NUM} vs mediana {_NUM} ADU\)$"), "bg_noise", ("v", "med")),
    (re.compile(r"^Archivo FITS ilegible$"), "unreadable", ()),
    (re.compile(r"^En carpeta rejected/$"), "in_rejected", ()),
)
# i18n: on


def migrate_reason(reason) -> str:
    """Motivo de un JSON antiguo (texto en español) → forma estable con código. Lo demás no cambia."""
    reason = str(reason)
    if reason.startswith(REASON_PREFIX):
        return reason
    for item in _LEGACY:
        rx, code, keys = item[0], item[1], item[2]
        extra = item[3] if len(item) > 3 else {}
        m = rx.match(reason)
        if m:
            params = dict(extra)
            params.update(zip(keys, m.groups()))
            # el orden de los parámetros no importa: make_reason los guarda como clave=valor
            return make_reason(code, **params)
    return reason


def reason_metric(reason: str) -> Optional[str]:
    """Clave de la métrica que causó un motivo: fwhm · ecc · stars · snr · bg · doubles, o None (ilegible, carpeta…)."""
    code = reason_code(reason) or reason_code(migrate_reason(reason))
    return _REASONS[code][2] if code else None


def reason_metrics(reasons: Iterable[str]) -> set[str]:
    return {k for k in (reason_metric(r) for r in reasons or ()) if k}


def group_by_filter(frames: list) -> dict[str, list]:
    groups: dict[str, list] = {}
    for f in frames:
        groups.setdefault(f.filter_name, []).append(f)
    return groups


def field_modes(frames: list, profiles: dict[str, EquipmentProfile],
                optics: Optional[fc.OpticsSettings] = None) -> dict[str, fc.FieldMode]:
    """Diagnóstico de campo (coma, curvatura, inclinación, guiado, viñeteo) y modo por filtro."""
    out = {}
    for name, group in group_by_filter(frames).items():
        prof = profiles.get(name)
        out[name] = fc.field_mode(fc.diagnose(name, group, prof), prof, optics)
    return out


def effective_thresholds(t: Thresholds, mode: Optional[fc.FieldMode]) -> Thresholds:
    """Umbrales relajados para un equipo sin corrector con coma (región central)."""
    if mode is None or not mode.relaxed:
        return t
    return replace(t, ecc_max=round(min(0.95, t.ecc_max + fc.RELAXED_ECC_EXTRA), 3), fwhm_max_arcsec=None)


def evaluate(frames: list, thresholds: dict[str, Thresholds], profiles: dict[str, EquipmentProfile],
             pierside_ecc: bool = False, modes: Optional[dict] = None,
             notes: Optional[dict] = None) -> dict[int, list[str]]:
    """``{uid: motivos}`` para cada toma analizada. Filtros sin umbrales usan Normal.

    ``modes`` (``field_modes``): si un filtro tiene coma/curvatura, FWHM, Ecc, SNR y desv.
    redondez se evalúan con las métricas del recorte central (``FrameInfo.regions``).
    ``notes`` (opcional) se rellena con ``{filtro: [avisos]}`` para la UI.
    """
    if modes is None:
        modes = field_modes(frames, profiles)
    out: dict[int, list[str]] = {}
    for name, group in group_by_filter(frames).items():
        prof = profiles.get(name)
        mode = modes.get(name)
        t = effective_thresholds(thresholds.get(name) or level_thresholds(prof, DEFAULT_LEVEL), mode)
        use_view = mode is not None and (mode.central_pct or mode.central_background)
        items = [fc.MetricView(f, mode) if use_view else f for f in group]
        st = session_stats(items, prof)
        nl = list(mode.notes) if mode else []
        # Focal corta / muy submuestreado: si el tope en ″ rechazaría buena parte de la sesión,
        # no mide la calidad de la toma sino la óptica → solo límite relativo a la mediana.
        if prof is not None and prof.short_focal and prof.scale and t.fwhm_max_arcsec and st.fwhm:
            arcs = [v.fwhm * prof.scale for v in items if v.analyzed and v.fwhm is not None]
            over = sum(1 for a in arcs if a > t.fwhm_max_arcsec)
            if arcs and over / len(arcs) > SHORT_FOCAL_MAX_CAP_FRACTION:
                nl.append(tr("Focal corta: el FWHM típico de la sesión ({typ:.1f}″) está cerca o por encima del "
                             "máximo del equipo ({cap:.1f}″, {over} de {n} tomas lo superan): se usa el límite "
                             "relativo ({k:g} × mediana).",
                             "Short focal length: the session's typical FWHM ({typ:.1f}″) is close to or above the "
                             "equipment maximum ({cap:.1f}″, {over} of {n} frames exceed it): the relative limit "
                             "({k:g} × median) is used instead.",
                             typ=st.fwhm.median * prof.scale, cap=t.fwhm_max_arcsec, over=over, n=len(arcs),
                             k=t.fwhm_max_x_median))
                t = replace(t, fwhm_max_arcsec=None)
        guided = mode.diagnosis.guided_uids if mode else {}
        for f, v in zip(group, items):
            if f.analyzed:
                reasons = frame_reasons(v, t, st, prof, pierside_ecc)
                if f.uid in guided:
                    reasons.append(make_reason("trails", c=f"{guided[f.uid]:.2f}"))
                out[f.uid] = reasons
        if notes is not None:
            notes[name] = nl
    return out


def count_by_filter(frames: list, result: dict[int, list[str]]) -> dict[str, tuple[int, int]]:
    """``{filtro: (rechazadas, analizadas)}`` según ``result`` (sin tocar las tomas)."""
    out: dict[str, list[int]] = {}
    for f in frames:
        if f.uid in result:
            c = out.setdefault(f.filter_name, [0, 0])
            c[1] += 1
            if result[f.uid]:
                c[0] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


def apply_labels(frames: list, result: dict[int, list[str]]) -> int:
    """Aplica el resultado: guarda motivos y cambia ``useful`` salvo en marcas manuales."""
    rejected = 0
    for f in frames:
        if f.uid not in result:
            continue
        f.reject_reasons = result[f.uid]
        if not f.manual:
            f.useful = not f.reject_reasons
        if not f.useful:
            rejected += 1
    return rejected


# --------------------------------------------------------------------------- #
# Configuración persistente (fits_organizer_settings.json → "rejection")
# --------------------------------------------------------------------------- #

MANUAL_KEYS = ("focal_mm", "pixel_um", "aperture_mm", "seeing_arcsec", "guide_rms_arcsec")


@dataclass
class RejectionConfig:
    level: int = field(default_factory=lambda: user_level)           # nivel base (0..4)
    custom: bool = False                 # True = "Personalizado" (hay ediciones en Avanzada)
    overrides: dict = None               # {filtro: {campo: valor}} solo lo editado a mano
    manual: dict = None                  # equipo manual (MANUAL_KEYS); None = automático
    pierside_ecc: bool = False           # compensar la Ecc según el lado de la montura

    def __post_init__(self):
        self.overrides = {k: dict(v) for k, v in (self.overrides or {}).items() if isinstance(v, dict)}
        self.manual = {k: (self.manual or {}).get(k) for k in MANUAL_KEYS}

    @property
    def label(self) -> str:
        base = level_names()[self.level]
        return tr("{custom} (base {base})", "{custom} (base {base})", custom=custom_name(), base=base) \
            if self.custom else base

    def set_level(self, level: int) -> None:
        self.level = max(0, min(4, int(level)))
        self.custom = False
        self.overrides = {}

    def set_override(self, filter_name: str, key: str, value) -> None:
        self.overrides.setdefault(filter_name, {})[key] = value
        self.custom = True

    def copy(self) -> "RejectionConfig":
        return RejectionConfig.from_dict(self.to_dict())

    def to_dict(self) -> dict:
        return {"level": self.level, "custom": self.custom, "overrides": self.overrides,
                "manual": self.manual, "pierside_ecc": self.pierside_ecc}

    @classmethod
    def from_dict(cls, d) -> "RejectionConfig":
        if not isinstance(d, dict):
            return cls()
        try:
            lvl = max(0, min(4, int(d.get("level", user_level))))
        except (TypeError, ValueError):
            lvl = user_level
        manual = {}
        for k in MANUAL_KEYS:
            v = (d.get("manual") or {}).get(k)
            try:
                manual[k] = float(v) if v not in (None, "", 0) else None
            except (TypeError, ValueError):
                manual[k] = None
        # Claves por filtro con el nombre canónico (settings antiguos podían tener "Blue" y "B" por separado)
        overrides: dict = {}
        raw_ov = d.get("overrides") if isinstance(d.get("overrides"), dict) else {}
        for name in sorted(raw_ov, key=lambda n: canonical_filter_name(n) != n):   # el canónico gana
            v = raw_ov[name]
            if isinstance(v, dict):
                merged = overrides.setdefault(canonical_filter_name(name), {})
                for k, val in v.items():
                    merged.setdefault(k, val)
        cfg = cls(level=lvl, custom=bool(d.get("custom")), overrides=overrides,
                  manual=manual, pierside_ecc=bool(d.get("pierside_ecc")))
        if not cfg.overrides:
            cfg.custom = False
        return cfg


def resolve(frames: list, cfg: RejectionConfig, db=None, level: Optional[int] = None,
            with_overrides: bool = True) -> tuple[dict, dict]:
    """Perfiles de equipo y umbrales por filtro para una configuración.

    ``level`` permite previsualizar otro nivel sin tocar ``cfg``.
    """
    from .equipment import build_profile
    profiles, thresholds = {}, {}
    lvl = cfg.level if level is None else level
    for name, group in group_by_filter(frames).items():
        prof = build_profile(name, group, cfg.manual, db)
        profiles[name] = prof
        t = level_thresholds(prof, lvl)
        if with_overrides:
            t = apply_overrides(t, cfg.overrides.get(name))
        thresholds[name] = t
    return profiles, thresholds


def run(frames: list, cfg: RejectionConfig, level: Optional[int] = None,
        with_overrides: bool = True, modes_out: Optional[dict] = None,
        notes: Optional[dict] = None) -> dict[int, list[str]]:
    """Evalúa todas las tomas. ``modes_out`` recibe el ``FieldMode`` de cada filtro."""
    profiles, thresholds = resolve(frames, cfg, level=level, with_overrides=with_overrides)
    modes = field_modes(frames, profiles)
    if modes_out is not None:
        modes_out.update(modes)
    return evaluate(frames, thresholds, profiles, cfg.pierside_ecc, modes=modes, notes=notes)
