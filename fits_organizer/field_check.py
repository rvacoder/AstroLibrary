"""
field_check.py
==============

Diagnóstico del **campo** por sesión y filtro (coma / curvatura de campo, inclinación
del sensor, guiado, viñeteo) y ajustes del **tren óptico** (¿lleva corrector o
reductor?). Sin Qt.

Las métricas por toma (``FrameInfo.zones`` y ``FrameInfo.regions``) las mide
``batch_analyzer.analyze_path`` en la misma pasada de ``sep`` (ANALYSIS_VERSION 2).
Aquí solo se combinan con medianas de una **muestra** de tomas por filtro: la coma
es del equipo, no de la toma, así que se decide por sesión y no toma a toma.

Regla (calibrada con la sesión M50), con la mediana de la muestra:

- **Coma de campo**: ΔEcc (borde − centro) ≥ 0.10 **y** FWHM borde/centro ≥ 1.5 **y**
  |alineación radial| ≥ 0.25 **y** coherencia del centro < 0.6.
  Alineación negativa = elongación tangencial (curvatura / astigmatismo).
- **Curvatura** (sin orientación): FWHM borde/centro ≥ 1.5 y coherencia < 0.6.
- **Guiado** (toda la sesión): coherencia mediana ≥ 0.6 → no es coma.
- **Inclinación (tilt)**: FWHM exterior izq/der o sup/inf ≥ 1.15 → aviso con el lado peor.
- **Viñeteo fuerte**: caída del fondo del cielo centro → esquinas ≥ 10 %.

Toma a toma (con o sin coma): coherencia ≥ 0.6 y Ecc del centro claramente por
encima de la mediana → motivo "Trazas en una dirección (guiado)".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .i18n import tr

COMA_DECC = 0.10
COMA_FWHM_RATIO = 1.5
COMA_RADIAL = 0.25
GUIDING_COHERENCE = 0.6
GUIDING_ECC_EXCESS = 0.10       # toma con trazas: Ecc centro ≥ mediana + esto
TILT_ASYM = 1.15
VIGNETTING_STRONG = 0.10
SAMPLE_MAX = 15                 # tomas de muestra por filtro (repartidas por la sesión)
MIN_SAMPLE = 3

CENTRAL_CHOICES = (40, 50, 60)  # % del ancho y del alto (medidos en cada toma)
DEFAULT_CENTRAL = 50
RELAXED_ECC_EXTRA = 0.05        # sin corrector: Ecc máx + 0.05 en la región central

def status_labels() -> dict[str, str]:
    """Nombre visible de cada estado del diagnóstico de campo (claves internas estables)."""
    return {
        "coma": tr("Coma de campo", "Field coma"),
        "curvatura": tr("Curvatura de campo", "Field curvature"),
        "plano": tr("Campo plano", "Flat field"),
        "guiado": tr("Elongación en una dirección (guiado)", "Elongation in one direction (guiding)"),
        "sin_datos": tr("Sin datos de campo", "No field data"),
    }


def status_short(status: str) -> str:
    """Una palabra en minúsculas: «coma», «curvatura»… (para frases como «coma → centro 50 %»)."""
    return {"coma": tr("coma", "coma"), "curvatura": tr("curvatura", "curvature"),
            "plano": tr("plano", "flat"), "guiado": tr("guiado", "guiding"),
            "sin_datos": tr("sin datos", "no data")}.get(status, status)


# --------------------------------------------------------------------------- #
# Tren óptico y ajustes (fits_organizer_settings.json → "optics")
# --------------------------------------------------------------------------- #

def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).upper()


def train_key(profile) -> str:
    """Clave del tren óptico: focal + cámara (INSTRUME) + TELESCOP."""
    focal = profile.focal_mm.value if profile is not None else None
    f = f"{focal:.0f}mm" if focal else "?mm"
    return f"{f}|{_norm(getattr(profile, 'instrume', None))}|{_norm(getattr(profile, 'telescope', None))}"


def train_label(profile) -> str:
    focal = profile.focal_mm.value if profile is not None else None
    parts = [f"{focal:.0f} mm" if focal else tr("focal desconocida", "unknown focal length")]
    if getattr(profile, "instrume", None):
        parts.append(str(profile.instrume))
    if getattr(profile, "telescope", None):
        parts.append(f"TELESCOP {profile.telescope}")
    return " · ".join(parts)


@dataclass
class OpticsSettings:
    """Respuestas «¿lleva corrector o reductor?» por tren óptico y región central."""
    trains: dict = field(default_factory=dict)     # {clave: {"label": str, "corrector": bool}}
    central_pct: int = DEFAULT_CENTRAL

    def corrector(self, key: str) -> Optional[bool]:
        v = (self.trains.get(key) or {}).get("corrector")
        return None if v is None else bool(v)

    def set_corrector(self, key: str, value: Optional[bool], label: str = "") -> None:
        if value is None:
            self.trains.pop(key, None)
            return
        e = self.trains.setdefault(key, {})
        e["corrector"] = bool(value)
        if label:
            e["label"] = label

    def to_dict(self) -> dict:
        return {"trains": {k: dict(v) for k, v in self.trains.items()}, "central_pct": self.central_pct}

    @classmethod
    def from_dict(cls, d) -> "OpticsSettings":
        if not isinstance(d, dict):
            return cls()
        trains = {str(k): dict(v) for k, v in (d.get("trains") or {}).items()
                  if isinstance(v, dict) and v.get("corrector") is not None}
        try:
            pct = int(d.get("central_pct", DEFAULT_CENTRAL))
        except (TypeError, ValueError):
            pct = DEFAULT_CENTRAL
        if pct not in CENTRAL_CHOICES:
            pct = DEFAULT_CENTRAL
        return cls(trains=trains, central_pct=pct)

    def copy(self) -> "OpticsSettings":
        return OpticsSettings.from_dict(self.to_dict())


_OPTICS = OpticsSettings()


def get_optics_settings() -> OpticsSettings:
    return _OPTICS


def set_optics_settings(o: OpticsSettings) -> None:
    global _OPTICS
    _OPTICS = o


# --------------------------------------------------------------------------- #
# Diagnóstico por filtro
# --------------------------------------------------------------------------- #

@dataclass
class FieldDiagnosis:
    filter_name: str
    status: str = "sin_datos"
    n_sample: int = 0
    n_with_zones: int = 0
    d_ecc: Optional[float] = None
    fwhm_ratio: Optional[float] = None
    radial: Optional[float] = None
    coherence: Optional[float] = None
    ecc_center: Optional[float] = None
    asym_lr: Optional[float] = None
    asym_tb: Optional[float] = None
    worse_side: Optional[str] = None
    vignetting: Optional[float] = None
    guided_uids: dict = field(default_factory=dict)     # {uid: coherencia}

    @property
    def aberration(self) -> bool:
        """Hay que medir en la región central (coma o curvatura)."""
        return self.status in ("coma", "curvatura")

    @property
    def tilt(self) -> bool:
        return max(self.asym_lr or 0.0, self.asym_tb or 0.0) >= TILT_ASYM

    @property
    def vignetting_strong(self) -> bool:
        return (self.vignetting or 0.0) >= VIGNETTING_STRONG

    @property
    def orientation(self) -> str:
        if self.radial is None:
            return ""
        if self.radial >= COMA_RADIAL:
            return tr("radial", "radial")
        if self.radial <= -COMA_RADIAL:
            return tr("tangencial", "tangential")
        return tr("sin orientación", "no orientation")

    def describe(self) -> str:
        """Una línea para tooltips y el panel."""
        if self.status == "sin_datos":
            return tr("Sin datos de campo (analiza con la versión actual)", "No field data (analyze with the current version)")
        txt = status_labels()[self.status]
        bits = []
        if self.d_ecc is not None:
            bits.append(tr("ΔEcc borde−centro {v:+.2f}", "ΔEcc edge−center {v:+.2f}", v=self.d_ecc))
        if self.fwhm_ratio is not None:
            bits.append(tr("FWHM borde/centro ×{v:.2f}", "FWHM edge/center ×{v:.2f}", v=self.fwhm_ratio))
        if self.radial is not None:
            bits.append(tr("alineación {v:+.2f} ({o})", "alignment {v:+.2f} ({o})", v=self.radial, o=self.orientation))
        if self.coherence is not None:
            bits.append(tr("coherencia {v:.2f}", "coherence {v:.2f}", v=self.coherence))
        txt += tr(" · muestra {n} tomas: ", " · sample {n} frames: ", n=self.n_sample) + ", ".join(bits)
        if self.tilt:
            txt += tr(" · posible inclinación (lado {side} peor, ×{v:.2f})", " · possible tilt ({side} side worse, ×{v:.2f})",
                      side=self.worse_side, v=max(self.asym_lr or 0, self.asym_tb or 0))
        if self.vignetting is not None:
            txt += tr(" · viñeteo {v:.0f} %", " · vignetting {v:.0f} %", v=self.vignetting * 100)
        return txt


def _med(values) -> Optional[float]:
    arr = [float(v) for v in values if v is not None and np.isfinite(v)]
    return float(np.median(arr)) if arr else None


def _sample(frames: list) -> list:
    """Hasta SAMPLE_MAX tomas repartidas por la sesión (orden de nombre = orden temporal)."""
    fr = sorted(frames, key=lambda f: f.name)
    if len(fr) <= SAMPLE_MAX:
        return fr
    idx = np.linspace(0, len(fr) - 1, SAMPLE_MAX).round().astype(int)
    return [fr[i] for i in sorted(set(idx))]


def _sky_vignetting(z: dict, bg_noise: Optional[float], e_per_adu: Optional[float],
                    read_noise_e: Optional[float]) -> Optional[float]:
    """Caída del fondo del **cielo** centro → esquinas (sin el pedestal de la cámara).

    El mapa de fondo incluye el pedestal (offset), que diluye el viñeteo. Si se conoce
    la ganancia, el cielo en ADU se estima por el ruido: σ² = cielo/g + (RN/g)².
    """
    c, k = z.get("bg_center"), z.get("bg_corner")
    if c is None or k is None or c <= 0:
        return None
    drop = c - k
    if bg_noise and e_per_adu:
        rn_adu = (read_noise_e or 0.0) / e_per_adu
        sky = max(bg_noise ** 2 - rn_adu ** 2, 0.0) * e_per_adu
        if sky > 0 and sky <= c:
            return drop / sky
    return z.get("vignetting")


def diagnose(name: str, frames: list, profile=None) -> FieldDiagnosis:
    """Diagnóstico del campo de las tomas de un filtro."""
    d = FieldDiagnosis(filter_name=name)
    an = [f for f in frames if f.analyzed and isinstance(getattr(f, "zones", None), dict)]
    d.n_with_zones = len(an)
    if len(an) < MIN_SAMPLE:
        return d

    # Tomas con trazas (dirección única en el centro): fuera de la muestra
    coh_all = {f.uid: f.zones.get("coherence") for f in an}
    clean = [f for f in an if (coh_all[f.uid] or 0.0) < GUIDING_COHERENCE]
    coh_session = _med(coh_all.values())
    if len(clean) < MIN_SAMPLE or (coh_session is not None and coh_session >= GUIDING_COHERENCE):
        # La mayoría con dirección única: rasgo de la SESIÓN (guiado, viento, PIERSIDE…), no de la
        # óptica ni de tomas sueltas. Se decide con TODAS las tomas: la muestra "limpia" (coherencia
        # < 0.6) tiene por construcción coherencia < 0.6 y en IC342 eran sobre todo las tomas con nubes
        # (Ecc ≈ 0.16), lo que hacía que el 92 % de la sesión saliera como "trazas" (regresión v2).
        # La Ecc máxima del nivel ya rechaza las tomas realmente alargadas.
        d.status = "guiado"
        d.n_sample = len(an)
        d.coherence = coh_session
        d.ecc_center = _med(f.zones.get("ecc_center") for f in an)
        return d
    sample = _sample(clean)
    d.n_sample = len(sample)
    z = [f.zones for f in sample]
    ec, ee = _med(x.get("ecc_center") for x in z), _med(x.get("ecc_edge") for x in z)
    fc, fe = _med(x.get("fwhm_center") for x in z), _med(x.get("fwhm_edge") for x in z)
    d.ecc_center = ec
    d.d_ecc = ee - ec if ec is not None and ee is not None else None
    d.fwhm_ratio = fe / fc if fc and fe else None
    d.radial = _med(x.get("radial") for x in z)
    d.coherence = _med(x.get("coherence") for x in z)
    fl, fr_ = _med(x.get("fwhm_left") for x in z), _med(x.get("fwhm_right") for x in z)
    ft, fb = _med(x.get("fwhm_top") for x in z), _med(x.get("fwhm_bottom") for x in z)
    if fl and fr_:
        d.asym_lr = max(fl, fr_) / min(fl, fr_)
    if ft and fb:
        d.asym_tb = max(ft, fb) / min(ft, fb)
    if d.asym_lr or d.asym_tb:
        if (d.asym_lr or 0) >= (d.asym_tb or 0):
            d.worse_side = "izquierdo" if fl > fr_ else "derecho"
        else:
            d.worse_side = "superior" if ft > fb else "inferior"
    epa = profile.e_per_adu.value if profile is not None else None
    rne = profile.read_noise_e.value if profile is not None else None
    d.vignetting = _med(_sky_vignetting(f.zones, f.bg_noise, epa, rne) for f in sample)

    coherent = d.coherence is not None and d.coherence >= GUIDING_COHERENCE
    big_ratio = d.fwhm_ratio is not None and d.fwhm_ratio >= COMA_FWHM_RATIO
    if coherent:
        d.status = "guiado"
    elif (big_ratio and d.d_ecc is not None and d.d_ecc >= COMA_DECC
          and d.radial is not None and abs(d.radial) >= COMA_RADIAL):
        d.status = "coma"
    elif big_ratio:
        d.status = "curvatura"
    else:
        d.status = "plano"

    # Tomas sueltas con trazas (la sesión no es "guiado"). Referencia = mediana de Ecc del centro de
    # TODAS las tomas: la de la muestra limpia está sesgada a la baja (excluye justo las coherentes e
    # incluye detecciones sospechosas casi redondas).
    ec_ref = _med(f.zones.get("ecc_center") for f in an)
    if d.status != "guiado" and ec_ref is not None:
        for f in an:
            c = coh_all[f.uid]
            e = f.zones.get("ecc_center")
            if c is not None and c >= GUIDING_COHERENCE and e is not None and e >= ec_ref + GUIDING_ECC_EXCESS:
                d.guided_uids[f.uid] = c
    return d


# --------------------------------------------------------------------------- #
# Modo de evaluación de un filtro
# --------------------------------------------------------------------------- #

@dataclass
class FieldMode:
    """Cómo se evalúa un filtro según el diagnóstico y la respuesta del usuario."""
    diagnosis: FieldDiagnosis
    train_key: str = ""
    train_label: str = ""
    corrector: Optional[bool] = None      # respuesta guardada (None = sin respuesta)
    central_pct: Optional[int] = None     # None = toda la imagen
    relaxed: bool = False                 # límites del equipo relajados (sin corrector)
    central_background: bool = False      # fondo / ruido del recorte (viñeteo fuerte)
    notes: list = field(default_factory=list)

    @property
    def needs_question(self) -> bool:
        return self.diagnosis.status == "coma" and self.corrector is None

    @property
    def short(self) -> str:
        """Texto corto para la UI (resumen, barra de estado)."""
        if self.central_pct:
            return tr("{what} → centro {pct} %", "{what} → center {pct} %",
                      what=status_short(self.diagnosis.status).capitalize(), pct=self.central_pct)
        if self.diagnosis.status == "guiado":
            return tr("elongación en una dirección", "elongation in one direction")
        return ""


def field_mode(diag: FieldDiagnosis, profile, optics: Optional[OpticsSettings] = None) -> FieldMode:
    optics = optics or get_optics_settings()
    key = train_key(profile) if profile is not None else ""
    m = FieldMode(diagnosis=diag, train_key=key, train_label=train_label(profile) if profile is not None else "",
                  corrector=optics.corrector(key) if key else None)
    if diag.aberration:
        m.central_pct = optics.central_pct
        what = status_labels()[diag.status].lower()
        if m.corrector is True:
            m.notes.append(tr("Se detectó {what} aunque indicaste que el equipo lleva corrector/reductor: revisa el "
                              "espaciado (backfocus) o la inclinación del sensor. Se mide en el {pct} % central para "
                              "no rechazar por ello.",
                              "{what} detected although you said the setup has a corrector/reducer: check the "
                              "spacing (backfocus) or the sensor tilt. The central {pct} % is measured so frames "
                              "are not rejected for it.", what=what, pct=m.central_pct))
        elif m.corrector is False:
            m.relaxed = True
            m.notes.append(tr("Sin corrector: {what}; FWHM, Ecc, SNR y desv. redondez se miden en el {pct} % central "
                              "y los límites del equipo se relajan.",
                              "No corrector: {what}; FWHM, Ecc, SNR and roundness std are measured in the central "
                              "{pct} % and the equipment limits are relaxed.", what=what, pct=m.central_pct))
        else:
            m.relaxed = True
            m.notes.append(tr("{what} detectada: se mide en el {pct} % central (falta confirmar si el equipo lleva "
                              "corrector).",
                              "{what} detected: the central {pct} % is measured (it is not yet confirmed whether "
                              "the setup has a corrector).", what=status_labels()[diag.status], pct=m.central_pct))
    if diag.tilt and diag.status != "sin_datos":
        m.notes.append(tr("Posible inclinación del sensor o descentrado: el lado {side} tiene estrellas ×{v:.2f} más "
                          "gordas (aviso, no rechaza).",
                          "Possible sensor tilt or decentering: the {side} side has stars ×{v:.2f} fatter "
                          "(warning only, does not reject).",
                          side=diag.worse_side, v=max(diag.asym_lr or 0, diag.asym_tb or 0)))
    if diag.status == "guiado":
        m.notes.append(tr("Casi todas las tomas tienen las estrellas alargadas en la misma dirección también en el "
                          "centro: es seguimiento/guiado (o viento), no coma.",
                          "Almost every frame has stars elongated in the same direction, also at the center: "
                          "it is tracking/guiding (or wind), not coma."))
    if diag.vignetting_strong and diag.status != "sin_datos":
        m.central_background = True
        m.notes.append(tr("Viñeteo fuerte (~{v:.0f} % de caída del cielo en las esquinas): fondo, BG Rate y ruido se "
                          "comparan en la región central.",
                          "Strong vignetting (~{v:.0f} % sky drop in the corners): background, BG Rate and noise "
                          "are compared in the central region.", v=diag.vignetting * 100))
    return m


class MetricView:
    """Vista de una toma con las métricas de la región elegida (no copia ni modifica la toma)."""

    _REGION_KEYS = ("fwhm", "eccentricity", "snr", "ecc_std")
    _BG_KEYS = ("background", "bg_noise")

    def __init__(self, frame, mode: FieldMode):
        self._f = frame
        self._over = {}
        reg = (getattr(frame, "regions", None) or {}).get(str(mode.central_pct)) if mode.central_pct else None
        if reg:
            for k in self._REGION_KEYS:
                if reg.get(k) is not None:
                    self._over[k] = reg[k]
        pct = mode.central_pct or DEFAULT_CENTRAL
        regb = (getattr(frame, "regions", None) or {}).get(str(pct))
        if mode.central_background and regb:
            for k in self._BG_KEYS:
                if regb.get(k) is not None:
                    self._over[k] = regb[k]
            if regb.get("background") is not None and frame.exptime:
                self._over["bg_rate"] = regb["background"] / frame.exptime

    def __getattr__(self, name):
        over = self.__dict__.get("_over", {})
        if name in over:
            return over[name]
        return getattr(self.__dict__["_f"], name)
