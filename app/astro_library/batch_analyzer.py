"""
batch_analyzer.py
=================

Métricas por toma con ``sep`` (Source Extractor) y detección de outliers
agrupada por filtro.

Métricas (todas robustas):
    FWHM          mediana de 2 x HFR (radio de media luz) de las estrellas, en píxeles del sensor
    Eccentricity  mediana de sqrt(1 - (b/a)^2)
    Ecc std       desviación estándar de la excentricidad entre estrellas (consistencia)
    SNR           mediana de la SNR de las 100 estrellas más brillantes
    Background    mediana del cielo en ADU
    BG noise      ruido del fondo = MAD x 1.4826 del cielo sin estrellas (ADU)
    BG Rate       Background / EXPTIME (ADU/s)
    Star Count    estrellas válidas detectadas (conteo)
    Doubles       (v3) fracción de estrellas brillantes con una copia al MISMO desplazamiento
                  (doble imagen por un salto del guiado), ver ``_double_metrics``

Los criterios de rechazo viven en ``rejection.py``.

Las funciones de este módulo no dependen de Qt y son "picklables", por lo que
se pueden ejecutar en un ``ProcessPoolExecutor``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import sep

from .i18n import ERR_ANALYSIS
from .fits_processor import FrameInfo, cfa_luminance, load_image_data

# --------------------------------------------------------------------------- #
# Parámetros de detección
# --------------------------------------------------------------------------- #

DETECT_THRESH_SIGMA = 5.0      # umbral de detección (x RMS del fondo)
MIN_AREA = 5                   # píxeles mínimos por estrella
MAX_STARS_FOR_FWHM = 1500      # estrellas más brillantes usadas para FWHM/Ecc
EDGE_MARGIN = 16               # descartar estrellas pegadas al borde
SATURATION_FRACTION = 0.92     # descartar estrellas con pico cerca del máximo
SNR_TOP_N = 100                # SNR: mediana de las N más brillantes (no depende del conteo)

# Versión del algoritmo de medición. Se guarda en el JSON de sesión fits_organizer_session.json
# (analysis_cache.py): SÚBELA cuando cambie qué se mide o cómo (parámetros de
# arriba, fórmulas de analyze_path, nuevas métricas). Las tomas medidas con otra
# versión se reanalizan al pulsar Analizar. Cambiar umbrales de rechazo NO la cambia.
ANALYSIS_VERSION = 3
# Historial: v2 = recortes centrales + zonas (coma); v3 = métrica de estrellas dobles (``doubles``).
# v3 no cambia ninguna métrica anterior: las tomas v2 conservan sus valores y solo les falta ``doubles``.

# Campo (coma / curvatura / inclinación / viñeteo), calibrado con la sesión M50.
# Radio normalizado a la semidiagonal: centro < 0.25, anillo medio 0.25-0.55,
# borde 0.55-0.8, esquinas >= 0.8.
ZONE_CENTER_R = 0.25
ZONE_MID_R = (0.25, 0.55)
ZONE_EDGE_R = (0.55, 0.80)
ZONE_CORNER_R = 0.80
THETA_MIN_ECC = 0.35            # el ángulo solo es fiable en estrellas alargadas
MIN_ZONE_STARS = 15             # menos estrellas en una zona = métrica de zona None
# Recortes centrales medidos en cada toma (fracción del ancho y del alto). El
# usuario elige cuál usar (50 % por defecto) sin tener que reanalizar.
CENTRAL_FRACTIONS = (0.4, 0.5, 0.6)

# Estrellas dobles (salto del guiado durante la exposición: cada estrella aparece dos veces con el mismo
# desplazamiento). Se toman las DOUBLE_PRIMARIES fuentes más brillantes y se buscan vecinas entre
# DOUBLE_MIN_SEP y DOUBLE_MAX_SEP px (píxeles de la imagen medida). El vector más repetido (pico del
# histograma 2D) y la fracción de brillantes que tienen una vecina a ≤ DOUBLE_TOL px de ese vector.
# Medido en M_78 (2026-12-08): tomas buenas 1–2.5 %; dobles 55–97 %.
DOUBLE_PRIMARIES = 300
DOUBLE_MIN_SEP = 2.5
DOUBLE_MAX_SEP = 60.0
DOUBLE_TOL = 1.5
DOUBLE_MIN_SOURCES = 30

sep.set_extract_pixstack(3_000_000)
sep.set_sub_object_limit(4096)


@dataclass
class FrameMetrics:
    fwhm: Optional[float] = None
    eccentricity: Optional[float] = None
    background: Optional[float] = None
    bg_rate: Optional[float] = None
    star_count: Optional[int] = None
    snr: Optional[float] = None
    ecc_std: Optional[float] = None
    bg_noise: Optional[float] = None
    # v2: métricas del recorte central {"40"|"50"|"60": {fwhm, eccentricity, star_count, snr,
    # ecc_std, background, bg_noise}} y del campo (zonas, orientación, viñeteo), ver _zone_metrics
    regions: Optional[dict] = None
    zones: Optional[dict] = None
    # v3: estrellas dobles {"frac", "dx", "dy", "sep_px", "flux_ratio", "n"} (ver _double_metrics)
    doubles: Optional[dict] = None
    error: Optional[str] = None
    # No es una métrica: huella del archivo (tamaño, mtime, hash rápido) que
    # rellena analysis_cache.analyze_with_fingerprint para el caché.
    fingerprint: Optional[dict] = None


MAX_STARS_TOTAL = 20000       # tope de estrellas a las que se mide el HFR (zonas y recortes)


class _StarCtx:
    """Estrellas de una toma ya medidas (Ecc, HFR) para calcular métricas por región."""

    def __init__(self, stars, ecc, hfr, hfr_ok, rms, g, scale):
        self.stars, self.ecc, self.hfr, self.hfr_ok = stars, ecc, hfr, hfr_ok
        self.rms, self.g, self.scale = rms, g, scale

    def measure(self, sel: np.ndarray) -> dict:
        """FWHM, Ecc, desv. Ecc y SNR de las estrellas ``sel`` (ya ordenadas por brillo).

        Igual que la medida de toda la imagen: las MAX_STARS_FOR_FWHM más brillantes.
        """
        idx = np.flatnonzero(sel)[:MAX_STARS_FOR_FWHM]
        out = {"fwhm": None, "eccentricity": None, "ecc_std": None, "snr": None}
        if idx.size == 0:
            return out
        e = self.ecc[idx]
        out["eccentricity"] = float(np.median(e))
        if idx.size >= 2:
            out["ecc_std"] = float(np.std(e))
        top = self.stars[idx[:SNR_TOP_N]]
        flux = np.clip(top["flux"], 0.0, None)
        noise2 = top["npix"] * (self.rms ** 2)
        if self.g:
            noise2 = noise2 + flux / self.g
        snr = flux / np.sqrt(np.maximum(noise2, 1e-12))
        out["snr"] = float(np.median(snr))
        ok = self.hfr_ok[idx]
        if np.any(ok):
            # Para un perfil gaussiano FWHM = 2 x HFR
            out["fwhm"] = float(np.median(self.hfr[idx][ok])) * 2.0 * self.scale
        else:
            st = self.stars[idx]
            sigma = np.sqrt((st["a"] ** 2 + st["b"] ** 2) / 2.0)
            out["fwhm"] = float(np.median(sigma)) * 2.3548 * self.scale
        return out


def _r(v, nd=4):
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


def _zone_metrics(ctx: _StarCtx, back: np.ndarray, w: int, h: int, step: int) -> dict:
    """Métricas de campo de una toma (coma, curvatura, inclinación, guiado, viñeteo).

    - ``ecc_center`` / ``ecc_edge``, ``fwhm_center`` / ``fwhm_edge``: medianas por zona.
    - ``radial``: media de cos 2(θ − φ) en el anillo medio (estrellas con Ecc > 0.35);
      +1 = elongación radial (coma), −1 = tangencial, 0 = sin patrón.
    - ``coherence``: |media de e^{2iθ}| en el centro; → 1 = todas en la misma dirección (guiado).
    - ``fwhm_left/right/top/bottom``: FWHM de la parte exterior (r ≥ 0.55) por lado (inclinación).
    - ``vignetting``: 1 − fondo esquinas / fondo centro (mapa de fondo de sep, ADU con pedestal).
    """
    st = ctx.stars
    cx, cy = w / 2.0, h / 2.0
    dx, dy = st["x"] - cx, st["y"] - cy
    r = np.hypot(dx, dy) / np.hypot(cx, cy)
    out: dict = {}

    def zone(sel, key):
        if np.count_nonzero(sel) < MIN_ZONE_STARS:
            out[f"fwhm_{key}"] = out[f"ecc_{key}"] = None
            return
        m = ctx.measure(sel)
        out[f"fwhm_{key}"] = _r(m["fwhm"])
        out[f"ecc_{key}"] = _r(m["eccentricity"])

    zone(r < ZONE_CENTER_R, "center")
    zone((r >= ZONE_MID_R[0]) & (r < ZONE_MID_R[1]), "mid")
    zone((r >= ZONE_EDGE_R[0]) & (r < ZONE_EDGE_R[1]), "edge")
    zone(r >= ZONE_CORNER_R, "corner")
    outer = r >= ZONE_EDGE_R[0]
    zone(outer & (dx < 0), "left")
    zone(outer & (dx >= 0), "right")
    zone(outer & (dy < 0), "top")          # fila 0 del FITS
    zone(outer & (dy >= 0), "bottom")
    for k in ("ecc_left", "ecc_right", "ecc_top", "ecc_bottom"):
        out.pop(k, None)

    theta = st["theta"]
    elong = ctx.ecc > THETA_MIN_ECC
    mid = elong & (r >= ZONE_MID_R[0]) & (r < ZONE_MID_R[1])
    if np.count_nonzero(mid) >= MIN_ZONE_STARS:
        phi = np.arctan2(dy[mid], dx[mid])
        out["radial"] = _r(np.mean(np.cos(2.0 * (theta[mid] - phi))))
    else:
        out["radial"] = None
    cen = elong & (r < ZONE_CENTER_R)
    out["n_center_elong"] = int(np.count_nonzero(cen))
    if np.count_nonzero(cen) >= MIN_ZONE_STARS:
        out["coherence"] = _r(np.abs(np.mean(np.exp(2j * theta[cen]))))
        out["direction_deg"] = _r(np.degrees(0.5 * np.angle(np.mean(np.exp(2j * theta[cen])))), 1)
    else:
        out["coherence"] = out["direction_deg"] = None

    # Viñeteo: mapa de fondo de sep (suave) en el centro y en las esquinas
    bs = back[::step * 4, ::step * 4]
    yy, xx = np.mgrid[0:bs.shape[0], 0:bs.shape[1]]
    by = (yy * step * 4 - cy) / np.hypot(cx, cy)
    bx = (xx * step * 4 - cx) / np.hypot(cx, cy)
    br = np.hypot(bx, by)
    c = bs[br < ZONE_CENTER_R]
    k = bs[br >= ZONE_CORNER_R]
    if c.size and k.size and float(np.median(c)) > 0:
        out["bg_center"] = _r(float(np.median(c)), 2)
        out["bg_corner"] = _r(float(np.median(k)), 2)
        out["vignetting"] = _r(1.0 - float(np.median(k)) / float(np.median(c)))
    return out


def _double_metrics(objects, w: int, h: int, scale: float = 1.0) -> Optional[dict]:
    """Estrellas dobles: ¿tienen las brillantes una «copia» con el mismo desplazamiento?

    Usa TODAS las fuentes de ``sep`` (también las separadas por *deblending*, que llevan flag ≠ 0 y no
    entran en las demás métricas): en una toma doble cada estrella son dos fuentes. Devuelve
    ``frac`` (fracción de las brillantes con copia), el vector ``dx``/``dy`` y ``sep_px`` en píxeles
    del sensor, ``flux_ratio`` (mediana copia / original) y ``n`` (brillantes usadas); None si hay
    menos de DOUBLE_MIN_SOURCES fuentes.

    Una estrella doble real o un campo denso dan vecinas en direcciones al azar (fracción ≈ 1–3 %); la
    coma o las trazas dan vectores radiales o de longitud variable, no un pico tan concentrado.
    """
    names = objects.dtype.names or ()
    if len(objects) < DOUBLE_MIN_SOURCES or "flux" not in names:
        return None
    o = objects[(objects["x"] > EDGE_MARGIN) & (objects["x"] < w - EDGE_MARGIN)
                & (objects["y"] > EDGE_MARGIN) & (objects["y"] < h - EDGE_MARGIN)
                & (objects["npix"] >= MIN_AREA)]
    if len(o) < DOUBLE_MIN_SOURCES:
        return None
    o = o[np.argsort(o["flux"])[::-1]]
    p = o[:DOUBLE_PRIMARIES]
    dx = o["x"][None, :] - p["x"][:, None]
    dy = o["y"][None, :] - p["y"][:, None]
    r = np.hypot(dx, dy)
    pi, ni = np.nonzero((r >= DOUBLE_MIN_SEP) & (r <= DOUBLE_MAX_SEP))
    if pi.size == 0:
        return {"frac": 0.0, "dx": None, "dy": None, "sep_px": None, "flux_ratio": None, "n": int(len(p))}
    vx, vy = dx[pi, ni], dy[pi, ni]
    flip = (vx < 0) | ((vx == 0) & (vy < 0))       # el par A→B es el mismo que B→A
    vx = np.where(flip, -vx, vx)
    vy = np.where(flip, -vy, vy)
    nb = int(DOUBLE_MAX_SEP)
    hist, xe, ye = np.histogram2d(vx, vy, bins=[nb, 2 * nb], range=[[0, DOUBLE_MAX_SEP],
                                                                  [-DOUBLE_MAX_SEP, DOUBLE_MAX_SEP]])
    hs = sum(np.roll(np.roll(hist, a, 0), b, 1) for a in (-1, 0, 1) for b in (-1, 0, 1))
    i, j = np.unravel_index(int(np.argmax(hs)), hs.shape)
    px, py = xe[i] + 0.5, ye[j] + 0.5
    near = np.hypot(vx - px, vy - py) < 3.0
    if np.any(near):
        px, py = float(np.median(vx[near])), float(np.median(vy[near]))
    hit = np.hypot(vx - px, vy - py) <= DOUBLE_TOL
    frac = len(np.unique(pi[hit])) / len(p)
    ratio = o["flux"][ni[hit]] / np.maximum(p["flux"][pi[hit]], 1e-9)
    # la copia es la más débil del par: cociente ≤ 1
    ratio = np.where(ratio > 1.0, 1.0 / np.maximum(ratio, 1e-9), ratio)
    return {"frac": _r(frac), "dx": _r(px * scale, 2), "dy": _r(py * scale, 2),
            "sep_px": _r(float(np.hypot(px, py)) * scale, 2),
            "flux_ratio": _r(float(np.median(ratio)), 3) if ratio.size else None, "n": int(len(p))}


# --------------------------------------------------------------------------- #
# Análisis de una toma
# --------------------------------------------------------------------------- #

def _extract(data_sub: np.ndarray, rms: float):
    """sep.extract con reintentos si se desborda el buffer de píxeles."""
    thresh = DETECT_THRESH_SIGMA
    for _ in range(4):
        try:
            return sep.extract(data_sub, thresh, err=rms, minarea=MIN_AREA, deblend_cont=0.005)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            if "pixel buffer" in msg or "object deblending" in msg or "internal pixel" in msg:   # i18n: ok (sep)
                thresh *= 2.0
                continue
            raise
    return np.zeros(0, dtype=[("x", float)])


def analyze_path(path: str, bayer_pattern: Optional[str], exptime: Optional[float],
                 e_per_adu: Optional[float] = None) -> FrameMetrics:
    """Analiza una toma. Diseñada para ejecutarse en un proceso aparte.

    ``e_per_adu`` (si se conoce por EGAIN o cameras.json) añade el ruido de
    Poisson de la estrella a la SNR; sin él la SNR es la limitada por el fondo.

    Nunca lanza excepción: los errores se devuelven en ``FrameMetrics.error``.
    """
    try:
        data = load_image_data(Path(path))
        scale = 1.0
        if data.ndim == 3:                    # FITS ya en RGB
            data = data.mean(axis=-1, dtype=np.float32)
        elif bayer_pattern:                   # CFA: luminancia 2x2 para no detectar el patrón
            data = cfa_luminance(data)
            scale = 2.0
        data = np.ascontiguousarray(data, dtype=np.float32)

        # Fondo: mediana del cielo (sobre una muestra para ir rápido)
        step = max(1, int(np.sqrt(data.size / 2_000_000)))
        background = float(np.median(data[::step, ::step]))

        bkg = sep.Background(data, bw=64, bh=64, fw=3, fh=3)
        rms = float(bkg.globalrms)
        sub = data - bkg.back()

        # Ruido del fondo: desviación robusta (MAD) del cielo ya sin gradiente.
        # Las estrellas ocupan muy pocos píxeles, la MAD las ignora.
        sample = sub[::step, ::step]
        med_s = float(np.median(sample))
        bg_noise = float(np.median(np.abs(sample - med_s))) * 1.4826

        objects = _extract(sub, rms)
        metrics = FrameMetrics(background=background, bg_noise=bg_noise)
        if exptime and exptime > 0:
            metrics.bg_rate = background / exptime

        if len(objects) == 0 or "a" not in objects.dtype.names:
            metrics.star_count = 0
            return metrics

        h, w = data.shape
        metrics.doubles = _double_metrics(objects, w, h, scale)
        sat_level = float(np.max(data)) * SATURATION_FRACTION
        good = (
            (objects["flag"] == 0)
            & (objects["a"] > 0.3) & (objects["b"] > 0.3)
            & (objects["a"] < 25)
            & (objects["x"] > EDGE_MARGIN) & (objects["x"] < w - EDGE_MARGIN)
            & (objects["y"] > EDGE_MARGIN) & (objects["y"] < h - EDGE_MARGIN)
            & (objects["peak"] + bkg.globalback < sat_level)
            & (objects["npix"] >= MIN_AREA)
        )
        stars = objects[good]
        metrics.star_count = int(len(stars))
        if len(stars) == 0:
            return metrics

        # Las más brillantes primero (mejor S/N para FWHM). Se mide el HFR de todas una
        # sola vez (hasta MAX_STARS_TOTAL) y cada región elige sus estrellas.
        stars = stars[np.argsort(stars["flux"])[::-1][:MAX_STARS_TOTAL]]
        ratio = np.clip(stars["b"] / stars["a"], 0.0, 1.0)
        ecc = np.sqrt(1.0 - ratio ** 2)
        rmax = np.clip(6.0 * stars["a"], 4.0, 40.0)
        hfr, flags = sep.flux_radius(sub, stars["x"], stars["y"], rmax, 0.5,
                                     normflux=stars["flux"], subpix=5)
        hfr_ok = (flags == 0) & np.isfinite(hfr) & (hfr > 0)
        g = e_per_adu * (4.0 if scale == 2.0 else 1.0) if e_per_adu and e_per_adu > 0 else None
        ctx = _StarCtx(stars, ecc, hfr, hfr_ok, rms, g, scale)

        full = ctx.measure(np.ones(len(stars), dtype=bool))
        metrics.eccentricity = full["eccentricity"]
        metrics.ecc_std = full["ecc_std"]
        metrics.snr = full["snr"]
        metrics.fwhm = full["fwhm"]

        # Recortes centrales (para sesiones con coma / curvatura de campo)
        back = bkg.back()
        regions = {}
        for frac in CENTRAL_FRACTIONS:
            x0, x1 = w * (1 - frac) / 2, w * (1 + frac) / 2
            y0, y1 = h * (1 - frac) / 2, h * (1 + frac) / 2
            sel = (stars["x"] >= x0) & (stars["x"] < x1) & (stars["y"] >= y0) & (stars["y"] < y1)
            reg = ctx.measure(sel)
            reg["star_count"] = int(np.count_nonzero(sel))
            iy0, iy1, ix0, ix1 = int(y0), int(np.ceil(y1)), int(x0), int(np.ceil(x1))
            crop = data[iy0:iy1:step, ix0:ix1:step]
            reg["background"] = float(np.median(crop))
            cs = sub[iy0:iy1:step, ix0:ix1:step]
            reg["bg_noise"] = float(np.median(np.abs(cs - np.median(cs)))) * 1.4826
            regions[str(int(round(frac * 100)))] = reg
        metrics.regions = regions
        metrics.zones = _zone_metrics(ctx, back, w, h, step)
        return metrics
    except Exception as exc:  # noqa: BLE001
        return FrameMetrics(error=f"{ERR_ANALYSIS}: {exc}")


def apply_metrics(frame: FrameInfo, m: FrameMetrics) -> None:
    frame.fwhm = m.fwhm
    frame.eccentricity = m.eccentricity
    frame.background = m.background
    frame.bg_rate = m.bg_rate
    frame.star_count = m.star_count
    frame.snr = m.snr
    frame.ecc_std = m.ecc_std
    frame.bg_noise = m.bg_noise
    frame.regions = m.regions
    frame.zones = m.zones
    frame.doubles = m.doubles
    frame.analyzed = m.error is None
    if m.error:
        frame.error = m.error
