"""
structure.py
============

Nombres y rutas de la **librería**. Sin Qt ni disco (salvo comprobar si una carpeta es de cámara).

    <librería>/
        _catalog/library.db, backups/                 catálogo (``catalog.py``) y respaldos
        <CÁMARA>/
            00_MASTER_CALIBRATION/<AAAA-MM>/{Bias,Darks}/
            <AAAA>/Session_<MMDD>_<NOMBRE>/
                Flats/  DarkFlats/
                <OBJETO>/{light/<FILTRO>,all,rejected,stacked,processed}/
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Optional

MASTER_DIR = "00_MASTER_CALIBRATION"
LEGACY_MASTER_DIR = "00_CALIBRACION_MAESTRA"      # nombre anterior: disk_names lo renombra  # i18n: ok
MASTER_DIRS = (MASTER_DIR, LEGACY_MASTER_DIR)
BIAS_DIR, DARKS_DIR = "Bias", "Darks"
FLATS_DIR, DARKFLATS_DIR = "Flats", "DarkFlats"
SESSION_CALIB_DIRS = (FLATS_DIR, DARKFLATS_DIR)
SESSION_PREFIX = "Session_"
STACKED_DIR, PROCESSED_DIR = "stacked", "processed"
# Carpetas de resultados que el usuario guarde en la sesión: no son objetos
SESSION_RESULT_DIRS = (STACKED_DIR, PROCESSED_DIR, "procesados")   # i18n: ok
OBJECT_SUBDIRS = ("light", "all", "rejected", STACKED_DIR, PROCESSED_DIR)

# ``Session_MMDD_<nombre>``: el año es el de la carpeta que la contiene (el de la primera noche). Las de versiones
# anteriores, con el año en el nombre (``AAAA-MM-DD`` o ``AAAAMMDD``), siguen valiendo.
_SESSION_RE = re.compile(r"^Session_(?:(?P<y>\d{4})(?P<sep>-?)(?P<m>\d{2})(?P=sep)(?P<d>\d{2})"
                         r"|(?P<sm>0[1-9]|1[0-2])(?P<sd>0[1-9]|[12]\d|3[01]))_(?P<name>[^_]+)(?:_(?P<red>[^_]+))?$")
_YEAR_RE = re.compile(r"^\d{4}$")
_VENDOR_WORDS = {"zwo", "touptek", "pro", "camera", "ccd", "cmos"}


def slug(text: str) -> str:
    """Nombre corto para carpetas: sin acentos, espacios ni ``_`` (que separa los campos de ``Session_``)."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    plain = plain.replace("/", "-")                     # «II / III» → «II-III»
    return re.sub(r"[^A-Za-z0-9.\-]+", "", plain).strip(".-")[:48]


def master_dir(camera: Path) -> Path:
    """Calibración maestra de la cámara (la de nombre antiguo solo si no se pudo renombrar)."""
    old = Path(camera) / LEGACY_MASTER_DIR
    return old if old.is_dir() and not (Path(camera) / MASTER_DIR).exists() else Path(camera) / MASTER_DIR


def camera_slug(instrume: str, bayer: str = "") -> str:
    """``ZWO ASI2600MM Pro`` → ``ASI2600MM``. Si el nombre acaba en el número del modelo, la matriz de Bayer
    decide entre color (``C``) y mono (``M``): la resolución no los distingue."""
    words = [w for w in re.split(r"[\s_]+", str(instrume or "").strip()) if w.lower() not in _VENDOR_WORDS]
    name = slug("".join(words))
    if not name:
        return "Camera-OSC" if bayer else "Camera-Mono"
    if name[-1].isdigit():
        name += "C" if bayer else "M"
    return name


def session_prefix(date: str) -> str:
    """``2024-01-04`` → ``Session_0104_``: la parte fija; detrás va el nombre que elija el usuario."""
    return SESSION_PREFIX + date[5:].replace("-", "") + "_"


def session_name(date: str, suffix: str, reducer: Optional[str] = None) -> str:
    return session_prefix(date) + suffix + ("_" + reducer if reducer else "")


def with_year(name: str, year: str) -> str:
    """``Session_0104_RC8 (2026)``: para donde no se ve la carpeta del año."""
    return f"{name} ({year})" if year else name


def session_title(folder: Path) -> str:
    """Lo mismo a partir de la carpeta ``…/<año>/Session_…``."""
    folder = Path(folder)
    return with_year(folder.name, folder.parent.name)


def is_long_session(name: str) -> bool:
    """¿Sesión con el año en el nombre (formato anterior)?"""
    m = _SESSION_RE.match(name)
    return bool(m and m["y"])


def parse_session_name(name: str, year: str = "") -> Optional[tuple[str, str, Optional[str]]]:
    """``(fecha de inicio «AAAA-MM-DD», nombre o tubo, reductor | None)`` o ``None``. ``year``: el de la carpeta que
    la contiene (las que llevan el año en el nombre usan el suyo)."""
    m = _SESSION_RE.match(name)
    if not m:
        return None
    month, day = m["m"] or m["sm"], m["d"] or m["sd"]
    return f"{m['y'] or year or '0000'}-{month}-{day}", m["name"], m["red"]


def is_year(name: str) -> bool:
    return bool(_YEAR_RE.match(name))


def is_camera_dir(path: Path) -> bool:
    """¿Es una carpeta de cámara de la librería? (calibración maestra o algún ``<año>/Session_…``)"""
    path = Path(path)
    try:
        for child in path.iterdir():
            if not child.is_dir():
                continue
            if child.name in MASTER_DIRS:
                return True
            if is_year(child.name) and any(s.is_dir() and parse_session_name(s.name) for s in child.iterdir()):
                return True
    except OSError:
        return False
    return False


def folder_dialog_start(folder) -> str:
    """Carpeta en la que se abre un diálogo de carpeta: **dentro** de la elegida o recordada.

    Si ya no existe (disco desconectado, renombrada), el ancestro existente más cercano; si no hay ninguno, la
    carpeta de usuario.
    """
    if folder:
        p = Path(folder)
        for cand in (p, *p.parents):
            try:
                if cand.is_dir():
                    return str(cand)
            except OSError:
                continue
    return str(Path.home())
