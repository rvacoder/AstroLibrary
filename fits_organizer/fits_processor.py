"""
fits_processor.py
=================

Lectura de archivos FITS, detección de filtro / OSC, debayer rápido y
Screen Transfer Function (STF) tipo PixInsight para la visualización.

Este módulo NO depende de Qt: se puede usar (y testear) de forma aislada.
"""

from __future__ import annotations

import itertools
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from astropy.io import fits

from .i18n import ERR_HEADER, tr
from .filter_names import OSC_FILTER_NAME, canonical_filter_name  # nombre único del filtro
from .stack_detect import score_headers                            # apilados / masters / procesados

# --------------------------------------------------------------------------- #
# Constantes
# --------------------------------------------------------------------------- #

FITS_EXTENSIONS = {".fits", ".fit", ".fts"}

_VALID_BAYER = {"RGGB", "BGGR", "GRBG", "GBRG"}

_uid_counter = itertools.count(1)
_uid_lock = threading.Lock()


def _next_uid() -> int:
    with _uid_lock:
        return next(_uid_counter)


# --------------------------------------------------------------------------- #
# Modelo de datos de una toma
# --------------------------------------------------------------------------- #

# Origen de una marca fija (FrameInfo.manual_source)
MANUAL_USER = "user"        # ✋ aceptada / rechazada a mano por el usuario (override persistente)
# 📁 Solo en JSON de sesión escritos antes del 2026-12-08, cuando la app deducía el estado de la subcarpeta
# (rejected/ → Rechazada, organized/ o all/ → Aceptada). Ya no se genera: la subcarpeta no decide nada.
MANUAL_FOLDER = "folder"
REASON_IN_REJECTED = "@in_rejected"          # motivo antiguo (JSON anteriores); ya no se añade
# Mismo motivo tal como lo guardaban los JSON en español (antes de los códigos de rejection.make_reason)
REASONS_IN_REJECTED = (REASON_IN_REJECTED, "En carpeta rejected/")   # i18n: ok
REASON_UNREADABLE = "@unreadable"            # = rejection.make_reason("unreadable") (sin importar rejection)


@dataclass
class FrameInfo:
    """Toda la información que la aplicación guarda de una toma FITS."""

    path: Path
    filter_name: str = OSC_FILTER_NAME
    bayer_pattern: Optional[str] = None      # RGGB/BGGR/GRBG/GBRG o None (mono)
    exptime: Optional[float] = None          # segundos
    temperature: Optional[float] = None      # ºC
    width: int = 0
    height: int = 0

    # Equipo (headers). None = no viene en el FITS.
    instrume: Optional[str] = None           # INSTRUME (cámara)
    telescope: Optional[str] = None          # TELESCOP / HIERARCH TELESCOPE
    filter_raw: Optional[str] = None         # FILTER sin sanear (para buscar en filters.json)
    focal_mm: Optional[float] = None         # FOCALLEN / FOCAL
    aperture_mm: Optional[float] = None      # APTDIA / APERTURE (o FOCALLEN / FOCRATIO)
    pixel_um: Optional[float] = None         # tamaño de pixel de la imagen tal como viene
    pixel_key: Optional[str] = None          # clave de la que salió pixel_um
    binning: int = 1                         # XBINNING / CCDXBIN / BINNING
    gain_setting: Optional[float] = None     # GAIN (ajuste de la cámara, no e-/ADU)
    egain: Optional[float] = None            # EGAIN (e-/ADU) si el software lo escribe
    pierside: Optional[str] = None           # "E" / "W" (PIERSIDE)

    # Estado de curación
    useful: bool = True
    manual: bool = False                     # True si el estado está fijado (el auto-etiquetado no lo cambia)
    # Origen de la marca fija: MANUAL_USER (✋ el usuario lo aceptó/rechazó a mano: override persistente)
    # · MANUAL_FOLDER (📁 solo en JSON antiguos) · None (automático)
    manual_source: Optional[str] = None
    reject_reasons: list[str] = field(default_factory=list)

    # Métricas (None = no analizada aún)
    fwhm: Optional[float] = None
    eccentricity: Optional[float] = None
    background: Optional[float] = None
    bg_rate: Optional[float] = None
    star_count: Optional[int] = None
    snr: Optional[float] = None              # mediana de SNR de las estrellas más brillantes
    ecc_std: Optional[float] = None          # desviación estándar de la Ecc entre estrellas
    bg_noise: Optional[float] = None         # ruido del fondo: MAD × 1.4826 (ADU)
    # v2 (ANALYSIS_VERSION 2): métricas de los recortes centrales {"40"|"50"|"60": {...}} y del
    # campo (zonas, orientación, viñeteo); las usa field_check.py para la coma. None = sin medir.
    regions: Optional[dict] = None
    zones: Optional[dict] = None
    # v3: estrellas dobles (salto del guiado) {"frac", "dx", "dy", "sep_px", "flux_ratio", "n"}; ver
    # batch_analyzer._double_metrics. None = sin medir (caché v2) → la regla de dobles no se aplica.
    doubles: Optional[dict] = None
    analyzed: bool = False

    # Errores de lectura / análisis
    error: Optional[str] = None

    # Caché de análisis (analysis_cache.py): huella del archivo y origen de las métricas.
    # Claves: size, mtime, qhash, version, e_per_adu, analyzed_at, source ("cache" | "analysis").
    cache_meta: dict = field(default_factory=dict)

    # Detección de apilados / no-tomas (stack_detect.Detection). None = no se pudo puntuar.
    # ``no_image`` = FITS válido sin ninguna imagen 2D (se ignora, no es una toma ilegible).
    detection: Optional[object] = None
    no_image: bool = False

    date_obs: str = ""                   # DATE-OBS tal cual (UTC); la Biblioteca saca de aquí la noche
    folder_filter: Optional[str] = None  # carpeta extra dentro de un filtro: manda sobre FILTER (file_organizer)

    uid: int = field(default_factory=_next_uid)

    @property
    def is_osc(self) -> bool:
        return self.bayer_pattern is not None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def user_manual(self) -> bool:
        """True si el usuario fijó el estado a mano (✋ override: manda sobre análisis, nivel y carpeta)."""
        return self.manual and self.manual_source == MANUAL_USER

    def set_manual(self, useful: bool, source: str = MANUAL_USER) -> None:
        """Fija el estado (Aceptada / Rechazada) con una marca manual del origen indicado."""
        self.useful = bool(useful)
        self.manual = True
        self.manual_source = source
        if useful:
            # «En carpeta rejected/» deja de ser un motivo vigente; los motivos del análisis se conservan
            self.reject_reasons = [r for r in self.reject_reasons if r not in REASONS_IN_REJECTED]

    def clear_manual(self) -> None:
        """Quita la marca: el estado vuelve a decidirlo el criterio automático (``relabel``)."""
        self.manual = False
        self.manual_source = None

    def back_to_automatic(self) -> None:
        """Quitar la marca manual. Sin métricas no hay motivos de rechazo: Aceptada, salvo FITS ilegible o error
        de análisis; con métricas, quien llama vuelve a aplicar el criterio (``rejection.apply_labels``)."""
        self.clear_manual()
        if not self.analyzed:
            self.reject_reasons = [r for r in self.reject_reasons if r not in REASONS_IN_REJECTED]
            self.useful = not self.error

    @property
    def pixel_includes_binning(self) -> bool:
        """XPIXSZ (N.I.N.A., StellaVita, SGP…) ya viene multiplicado por el binning."""
        return self.pixel_key in ("XPIXSZ", "YPIXSZ")


# --------------------------------------------------------------------------- #
# Utilidades de header
# --------------------------------------------------------------------------- #

def is_fits_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in FITS_EXTENSIONS and not path.name.startswith("._")


def _safe_float(value) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return f


def sanitize_filter_name(raw) -> str:
    """Nombre de grupo/carpeta del filtro: delega en ``filter_names.canonical_filter_name``.

    Limpia el texto (nombre de carpeta válido; ``OSC`` si no hay filtro) y unifica alias
    («Blue» → B, «Hydrogen-alpha» → Ha, «Sulfur» → SII…). Se mantiene por compatibilidad.
    """
    return canonical_filter_name(raw)


def _header_get(headers: list[fits.Header], *keys):
    """Busca la primera clave existente en una lista de headers."""
    for key in keys:
        for h in headers:
            if key in h:
                val = h.get(key)
                if val is not None and str(val).strip() != "":
                    return val
    return None


def _bayer_from_headers(headers: list[fits.Header]) -> Optional[str]:
    raw = _header_get(headers, "BAYERPAT", "COLORTYP", "CFAPAT")
    if raw is None:
        return None
    pat = str(raw).strip().upper().replace(" ", "")
    if pat not in _VALID_BAYER:
        return None
    # Ajuste por offsets de Bayer (si la cámara/software los escribe)
    xoff = _safe_float(_header_get(headers, "XBAYROFF", "BAYOFFX")) or 0
    yoff = _safe_float(_header_get(headers, "YBAYROFF", "BAYOFFY")) or 0
    if int(xoff) % 2:
        pat = pat[1] + pat[0] + pat[3] + pat[2]
    if int(yoff) % 2:
        pat = pat[2:] + pat[:2]
    return pat


def _pierside(raw) -> Optional[str]:
    """Normaliza PIERSIDE: StellaVita escribe 0 = Este, 1 = Oeste; otros 'EAST'/'WEST'."""
    if raw is None:
        return None
    t = str(raw).strip().upper()
    if t in ("0", "E", "EAST", "ESTE", "PIERSIDEEAST"):
        return "E"
    if t in ("1", "W", "WEST", "OESTE", "PIERSIDEWEST"):
        return "W"
    return None


def _read_equipment(info: "FrameInfo", headers: list[fits.Header]) -> None:
    raw_filter = _header_get(headers, "FILTER", "FILTNAME", "FILTER1")
    info.filter_raw = str(raw_filter).strip() if raw_filter is not None else None
    inst = _header_get(headers, "INSTRUME", "CAMERA")
    info.instrume = str(inst).strip() if inst is not None else None
    tel = _header_get(headers, "TELESCOP", "TELESCOPE")
    info.telescope = str(tel).strip() if tel is not None else None
    info.focal_mm = _safe_float(_header_get(headers, "FOCALLEN", "FOCAL"))
    if info.focal_mm is not None and info.focal_mm <= 0:
        info.focal_mm = None
    for key in ("XPIXSZ", "PIXSIZE1", "PIXSIZE", "XPIXELSZ"):
        v = _safe_float(_header_get(headers, key))
        if v and v > 0:
            info.pixel_um, info.pixel_key = v, key
            break
    b = _safe_float(_header_get(headers, "XBINNING", "CCDXBIN", "BINNING"))
    info.binning = int(b) if b and b >= 1 else 1
    info.gain_setting = _safe_float(_header_get(headers, "GAIN"))
    eg = _safe_float(_header_get(headers, "EGAIN"))
    info.egain = eg if eg and eg > 0 else None
    ap = _safe_float(_header_get(headers, "APTDIA", "APERTURE", "APTDIAM"))
    if ap and ap > 0:
        info.aperture_mm = ap * 1000.0 if ap < 2 else ap      # algunos lo escriben en metros
    elif info.focal_mm:
        fr = _safe_float(_header_get(headers, "FOCRATIO", "FRATIO"))
        if fr and fr > 0:
            info.aperture_mm = info.focal_mm / fr
    info.pierside = _pierside(_header_get(headers, "PIERSIDE"))


class NoImageError(ValueError):
    """FITS legible pero sin ninguna imagen 2D (tabla, espectro…)."""


def _find_image_hdu(hdul: fits.HDUList) -> int:
    """Índice del primer HDU con datos de imagen."""
    for i, hdu in enumerate(hdul):
        if str(hdu.header.get("XTENSION", "")).strip().upper() in ("BINTABLE", "TABLE", "A3DTABLE"):
            continue            # una tabla también trae NAXIS1/NAXIS2: no es una imagen
        naxis = hdu.header.get("NAXIS", 0)
        if naxis and naxis >= 2 and hdu.header.get("NAXIS1", 0) and hdu.header.get("NAXIS2", 0):
            return i
    raise NoImageError(tr("El archivo no contiene ninguna imagen", "The file contains no image"))


MAX_HEADER_BLOCKS = 2048          # ~5,9 MB: muy por encima de cualquier encabezado real (HISTORY incluido)
_PRINTABLE = bytes(range(32, 127)) + b"\t\n\r"


class CorruptHeaderError(ValueError):
    """El encabezado no termina (falta ``END``): archivo dañado o a medio escribir."""


def check_header(path: Path) -> None:
    """Comprueba, leyendo solo el principio del archivo, que el encabezado primario tiene su ``END``.

    Sin él, astropy sigue leyendo la imagen como si fuera encabezado y tarda indefinidamente (la app parecía
    colgada). Se llama antes de abrir cualquier FITS. Los comprimidos (gzip, zip) se dejan a astropy.
    """
    with open(path, "rb") as fh:
        block = fh.read(2880)
        if block[:2] in (b"\x1f\x8b", b"PK"):
            return
        for _ in range(MAX_HEADER_BLOCKS):
            if any(block[i:i + 8] == b"END     " for i in range(0, len(block), 80)):
                return
            # más de un 10 % de bytes no imprimibles: ya es la imagen (o basura), no encabezado
            if len(block) < 2880 or len(block.translate(None, _PRINTABLE)) > 288:
                break
            block = fh.read(2880)
    raise CorruptHeaderError(tr("Encabezado FITS dañado o incompleto (sin END)",
                                "Damaged or incomplete FITS header (no END)"))


def read_frame_info(path: Path, root: Optional[Path] = None) -> FrameInfo:
    """Lee SOLO los headers y construye un ``FrameInfo``.

    También puntúa si el archivo es un apilado / master / procesado (``info.detection``, ver
    ``stack_detect.score_headers``; ``root`` sirve para mirar los nombres de carpeta relativos).
    Nunca lanza excepción: si falla, devuelve un FrameInfo con ``error``.
    """
    info = FrameInfo(path=Path(path))
    try:
        check_header(info.path)
        # memmap=False: no dejar el archivo abierto (en Windows impediría moverlo)
        with fits.open(path, memmap=False, lazy_load_hdus=True,
                       ignore_missing_end=True, ignore_missing_simple=True) as hdul:
            idx = _find_image_hdu(hdul)
            headers = [hdul[idx].header]
            if idx != 0:
                headers.append(hdul[0].header)

            info.filter_name = sanitize_filter_name(_header_get(headers, "FILTER", "FILTNAME", "FILTER1"))
            info.bayer_pattern = _bayer_from_headers(headers)
            info.exptime = _safe_float(_header_get(headers, "EXPTIME", "EXPOSURE", "EXP_TIME"))
            info.temperature = _safe_float(_header_get(headers, "CCD-TEMP", "SET-TEMP", "CCD_TEMP",
                                                       "SENSOR-TEMP", "TEMPERAT"))
            info.width = int(headers[0].get("NAXIS1", 0) or 0)
            info.height = int(headers[0].get("NAXIS2", 0) or 0)
            _read_equipment(info, headers)
            info.detection = score_headers(headers, info.path, root)
            info.date_obs = str(_header_get(headers, "DATE-OBS") or "")
    except NoImageError as exc:
        info.no_image = True
        info.error = f"{ERR_HEADER}: {exc}"
    except Exception as exc:  # noqa: BLE001 - queremos capturar cualquier FITS corrupto
        info.error = f"{ERR_HEADER}: {exc}"
    return info


# --------------------------------------------------------------------------- #
# Lectura de datos
# --------------------------------------------------------------------------- #

def load_image_data(path: Path) -> np.ndarray:
    """Carga la imagen como ``float32`` en orden de bytes nativo.

    Devuelve 2D (H, W) para mono/CFA o 3D (H, W, 3) si el FITS ya es RGB.
    """
    check_header(path)
    with fits.open(path, memmap=False, ignore_missing_end=True, ignore_missing_simple=True) as hdul:
        idx = _find_image_hdu(hdul)
        data = hdul[idx].data
        if data is None:
            raise ValueError(tr("HDU sin datos", "HDU without data"))
        data = np.asarray(data)

    if data.ndim == 3:
        if data.shape[0] == 3:                 # (3, H, W) -> (H, W, 3)
            data = np.moveaxis(data, 0, -1)
        elif data.shape[-1] != 3:              # cubo desconocido: primer plano
            data = data[0]
    elif data.ndim > 3:
        data = data.reshape((-1,) + data.shape[-2:])[0]

    data = np.ascontiguousarray(data, dtype=np.float32)   # también arregla big-endian
    np.nan_to_num(data, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    return data


# --------------------------------------------------------------------------- #
# Debayer
# --------------------------------------------------------------------------- #

def _bayer_offsets(pattern: str) -> dict[str, list[tuple[int, int]]]:
    pos = {"R": [], "G": [], "B": []}
    for i, ch in enumerate(pattern):
        pos[ch].append((i // 2, i % 2))
    return pos


def debayer_superpixel(cfa: np.ndarray, pattern: str) -> np.ndarray:
    """Debayer "superpixel": rápido y sin artefactos, resultado a mitad de resolución.

    Cada bloque 2x2 del sensor produce un píxel RGB. Ideal para Blink.
    """
    pattern = (pattern or "RGGB").upper()
    if pattern not in _VALID_BAYER:
        pattern = "RGGB"
    h, w = cfa.shape[:2]
    cfa = cfa[: h - h % 2, : w - w % 2]
    pos = _bayer_offsets(pattern)
    (ry, rx), = pos["R"]
    (by, bx), = pos["B"]
    (g1y, g1x), (g2y, g2x) = pos["G"]
    r = cfa[ry::2, rx::2]
    b = cfa[by::2, bx::2]
    g = 0.5 * (cfa[g1y::2, g1x::2] + cfa[g2y::2, g2x::2])
    return np.stack([r, g, b], axis=-1).astype(np.float32, copy=False)


def cfa_luminance(cfa: np.ndarray) -> np.ndarray:
    """Luminancia 2x2 (media del bloque Bayer). Mitad de resolución, sin patrón."""
    h, w = cfa.shape[:2]
    cfa = cfa[: h - h % 2, : w - w % 2]
    return (0.25 * (cfa[0::2, 0::2] + cfa[0::2, 1::2] + cfa[1::2, 0::2] + cfa[1::2, 1::2])).astype(np.float32)


# --------------------------------------------------------------------------- #
# STF (Screen Transfer Function) estilo PixInsight
# --------------------------------------------------------------------------- #

STF_SHADOWS_CLIP = -2.8      # en unidades de MAD normalizada
STF_TARGET_BG = 0.25         # fondo objetivo tras el estiramiento
_MAD_TO_SIGMA = 1.4826


def _subsample(img: np.ndarray, max_pixels: int = 400_000) -> np.ndarray:
    n = img.shape[0] * img.shape[1]
    step = max(1, int(np.sqrt(n / max_pixels)))
    return img[::step, ::step]


def _normalization_scale(img: np.ndarray) -> float:
    """Escala para llevar los ADU a [0, 1] según la profundidad aparente."""
    mx = float(np.max(_subsample(img, 2_000_000)))
    if mx <= 1.0:
        return 1.0
    if mx <= 255.0:
        return 255.0
    if mx <= 65535.0:
        return 65535.0
    return mx


def mtf(m: float, x: np.ndarray) -> np.ndarray:
    """Midtones Transfer Function de PixInsight."""
    x = np.asarray(x, dtype=np.float32)
    if m <= 0:
        return np.ones_like(x)
    if m >= 1:
        return np.zeros_like(x)
    denom = (2.0 * m - 1.0) * x - m
    with np.errstate(divide="ignore", invalid="ignore"):
        out = ((m - 1.0) * x) / denom
    return np.nan_to_num(out, nan=0.0, posinf=1.0, neginf=0.0)


def stf_params(channel: np.ndarray) -> tuple[float, float]:
    """Calcula (shadows, midtones) a partir de Mediana y MAD sobre una muestra."""
    sample = _subsample(channel)
    med = float(np.median(sample))
    mad = float(np.median(np.abs(sample - med))) * _MAD_TO_SIGMA
    shadows = min(max(med + STF_SHADOWS_CLIP * mad, 0.0), 1.0)
    if mad == 0:
        shadows = 0.0
    x = med - shadows
    midtones = float(mtf(STF_TARGET_BG, np.float32(x))) if x > 0 else 0.5
    return shadows, midtones


def _apply_stf_channel(ch: np.ndarray) -> np.ndarray:
    shadows, midtones = stf_params(ch)
    scale = 1.0 - shadows if shadows < 1.0 else 1.0
    x = np.clip((ch - shadows) / scale, 0.0, 1.0)
    return mtf(midtones, x)


def auto_stretch(img: np.ndarray) -> np.ndarray:
    """Estiramiento automático (STF). Entrada en ADU, salida float32 en [0, 1].

    Para imágenes RGB se aplica por canal (unlinked), lo que neutraliza el
    tinte de color típico de OSC sin calibrar.
    """
    norm = img / np.float32(_normalization_scale(img))
    if norm.ndim == 3:
        return np.stack([_apply_stf_channel(norm[..., c]) for c in range(norm.shape[-1])], axis=-1)
    return _apply_stf_channel(norm)


def linear_stretch(img: np.ndarray) -> np.ndarray:
    """Visualización lineal (sin STF): min/max de la imagen -> [0, 1]."""
    sample = _subsample(img, 2_000_000)
    lo, hi = float(np.min(sample)), float(np.max(sample))
    if hi <= lo:
        return np.zeros_like(img, dtype=np.float32)
    return np.clip((img - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


# --------------------------------------------------------------------------- #
# Imagen lista para mostrar
# --------------------------------------------------------------------------- #

MAX_DISPLAY_SIDE = 3000   # por encima de esto se reduce para que el Blink sea fluido


def _bin_for_display(img: np.ndarray) -> np.ndarray:
    side = max(img.shape[0], img.shape[1])
    factor = int(np.ceil(side / MAX_DISPLAY_SIDE))
    if factor <= 1:
        return img
    h = img.shape[0] - img.shape[0] % factor
    w = img.shape[1] - img.shape[1] % factor
    img = img[:h, :w]
    if img.ndim == 2:
        return img.reshape(h // factor, factor, w // factor, factor).mean(axis=(1, 3), dtype=np.float32)
    c = img.shape[2]
    return img.reshape(h // factor, factor, w // factor, factor, c).mean(axis=(1, 3), dtype=np.float32)


def prepare_display_image(frame: FrameInfo, stretch: bool = True,
                          check: Callable[[], None] = lambda: None) -> np.ndarray:
    """Carga, debayeriza (si OSC), reduce y estira una toma.

    Devuelve ``uint8`` (H, W) o (H, W, 3) listo para pyqtgraph. ``check`` se llama entre paso y paso: si lanza
    una excepción, la carga se abandona ahí (ya no hace falta la imagen).
    """
    data = load_display_data(frame, check)
    check()
    return stretch_to_display(data, stretch)


def load_display_data(frame: FrameInfo, check: Callable[[], None] = lambda: None) -> np.ndarray:
    """Los datos, sin estirar, con la geometría con que se muestran (debayerizados y reducidos)."""
    check()
    data = load_image_data(frame.path)
    check()
    if data.ndim == 2 and frame.bayer_pattern:
        data = debayer_superpixel(data, frame.bayer_pattern)
        check()
    return _bin_for_display(data)


def stretch_to_display(data: np.ndarray, stretch: bool = True) -> np.ndarray:
    out = auto_stretch(data) if stretch else linear_stretch(data)
    return (np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
