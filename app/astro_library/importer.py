"""
importer.py
===========

Importar tomas nuevas (USB del ASIAIR / Stellavita, tarjeta o cualquier carpeta) a la **librería**.

Destino (ver ``structure.py``)::

    <librería>/<CÁMARA>/<AAAA>/Session_<MMDD>_<NOMBRE>/<OBJETO>/light/<FILTRO>/          lights
    <librería>/<CÁMARA>/<AAAA>/Session_…/{Flats,DarkFlats}/                                    flats de la sesión
    <librería>/<CÁMARA>/00_MASTER_CALIBRATION/<AAAA-MM>/{Darks,Bias}/                         darks y bias

La cámara sale de INSTRUME (y BAYERPAT); el tubo y el reductor, de FOCALLEN y el catálogo de la librería, siempre
confirmables antes de importar; la sesión, de ``sessions.assign``.

Reglas de seguridad:
- Solo se escribe dentro de la librería; de la fuente solo se borra (modo mover) lo verificado en destino.
- Nunca se sobrescribe: mismo archivo (nombre, tamaño y huella) ya presente en esa cámara → se salta; mismo nombre y
  otro contenido en la carpeta de destino → sufijo ``_1``, ``_2``…
- Mover dentro del mismo disco es un renombrado (sin copiar). Entre discos, o al copiar:
- Copia a ``nombre.part``, se verifica (tamaño y encabezado legible) y solo entonces se renombra.
- Se rechazan los enlaces simbólicos que escapen de la carpeta de origen y los nombres con ``..``.

Además de las tomas se importan **resultados**: FITS apilados (``stack_detect``) a ``<OBJETO>/stacked/``, y FITS
procesados / intermedios e imágenes (PNG, TIFF, JPG) a ``<OBJETO>/processed/``. No se analizan. Las vistas previas de
una toma (ASIAIR…) siguen sin importarse y los masters de calibración no son resultados de un objeto.

Este módulo no depende de Qt. Las funciones largas reciben ``progress`` y ``cancelled``.
"""

from __future__ import annotations

import filecmp
import os
import re
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from . import sessions as ss
from . import stack_detect as sd
from . import disk_names as dn
from . import object_names
from . import structure as st
from .drive_types import external_drives
from .fits_processor import FITS_EXTENSIONS
from .i18n import plural, tr
from .name_parser import parse_name, strip_meta

KIND_LIGHT, KIND_DARK, KIND_FLAT, KIND_BIAS = "Light", "Dark", "Flat", "Bias"
KIND_DARKFLAT = "DarkFlat"
KIND_STACKED, KIND_PROCESSED = "Stacked", "Processed"          # resultados: no son tomas
RESULT_KINDS = (KIND_STACKED, KIND_PROCESSED)
CALIB_FRAME_KINDS = (KIND_DARK, KIND_FLAT, KIND_DARKFLAT, KIND_BIAS)
KINDS = (KIND_LIGHT, *CALIB_FRAME_KINDS, *RESULT_KINDS)
# Imágenes que se dan por procesadas
PICTURE_EXTENSIONS = (".png", ".tif", ".tiff", ".jpg", ".jpeg")
_THUMBNAIL = re.compile(r"[_\-. ](?:thn|thumb|thumbnail)$", re.IGNORECASE)      # miniaturas sin su toma al lado
_MASTER_CALIB = re.compile(r"master[\s_\-]*(dark|flat|bias|offset)|(dark|flat|bias|offset)[\s_\-]*master", re.IGNORECASE)
CALIB_DIR = dn.CALIB                # calibración de la disposición anterior (solo se lee)
LIGHT_DIR = "light"
PART_SUFFIX = ".part"
NO_FILTER = "NoFilter"              # carpeta de flats sin FILTER en el encabezado

SRC_ASIAIR, SRC_STELLAVITA, SRC_GENERIC = "asiair", "stellavita", "generic"

ACTION_COPY, ACTION_MOVE = "copy", "move"
A_COPY, A_SKIP, A_RENAME = "copy", "skip", "rename"

_KIND_WORDS = {
    "light": KIND_LIGHT, "lights": KIND_LIGHT,
    "dark": KIND_DARK, "darks": KIND_DARK,
    "flat": KIND_FLAT, "flats": KIND_FLAT,
    "bias": KIND_BIAS, "biases": KIND_BIAS, "offset": KIND_BIAS, "offsets": KIND_BIAS,
    # «Dark Flat», «Dark_Flats», «Flat-Dark»… se buscan aquí sin espacios ni guiones (``_word_kind``)
    "darkflat": KIND_DARKFLAT, "darkflats": KIND_DARKFLAT, "flatdark": KIND_DARKFLAT, "flatdarks": KIND_DARKFLAT,
}
# Carpetas que no se importan nunca (vistas previas, vídeo, registros, miniaturas, residuos del sistema)
IGNORED_DIRS = {"live", "preview", "previews", "video", "videos", "log", "logs", "thin", "livestack",
                "system volume information", "$recycle.bin", "recycler", "lost+found", ".trashes", ".spotlight-v100",
                ".fseventsd", ".temporaryitems", ".documentrevisions-v100", ".trash"}
# Nombres de carpeta que NO son un objeto
GENERIC_DIRS = {"light", "lights", "dark", "darks", "flat", "flats", "bias", "biases", "offset", "offsets",
                "darkflat", "darkflats", "flatdark", "flatdarks",
                "autorun", "plan", "sequence", "flatassistant", "image", "images", "asiair", "stellavita",
                "dcim", "data", "fits", "raw", "capture", "captures", "astro", "new", "nuevas"}
# Carpetas del origen que nunca se borran al limpiar carpetas vacías tras mover
PROTECTED_DIRS = set(_KIND_WORDS) | {"autorun", "plan", "sequence", "flatassistant", "asiair", "stellavita",
                                     "image", "thin", "log", "live", "preview", "video"}

ProgressCb = Callable[["ImportProgress"], None]
CancelCb = Callable[[], bool]


def _never() -> bool:
    return False


def _noop(_p) -> None:
    pass


# --------------------------------------------------------------------------- #
# Encabezado FITS mínimo (rápido, sin astropy: solo los bloques de 2880 bytes del encabezado)
# --------------------------------------------------------------------------- #

def read_header(path, max_blocks: int = 64) -> Optional[dict]:
    """Encabezado primario como dict ``{clave: valor}`` o ``None`` si el archivo no es un FITS legible."""
    out: dict = {}
    try:
        with open(path, "rb") as fh:
            first = True
            for _ in range(max_blocks):
                block = fh.read(2880)
                if len(block) < 2880:
                    return None if first else out
                for i in range(0, 2880, 80):
                    card = block[i:i + 80].decode("latin-1")
                    key = card[:8].strip()
                    if first and i == 0 and not (key == "SIMPLE" and card[10:30].strip().startswith("T")):
                        return None
                    if key == "END":
                        return out
                    if key in ("HISTORY", "COMMENT"):          # delatan apilados / procesados
                        out.setdefault(key, []).append(card[8:].strip())
                        continue
                    if card[8:10] != "= " or not key:
                        continue
                    out.setdefault(key, _parse_value(card[10:]))
                first = False
    except OSError:
        return None
    return out


def _parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        text, i = [], 1
        while i < len(raw):
            c = raw[i]
            if c == "'":
                if raw[i + 1:i + 2] == "'":
                    text.append("'")
                    i += 2
                    continue
                break
            text.append(c)
            i += 1
        return "".join(text).strip()
    val = raw.split("/")[0].strip()
    if val in ("T", "F"):
        return val == "T"
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val.replace("D", "E"))
    except ValueError:
        return val


def _num(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _positive(value) -> Optional[float]:
    number = _num(value)
    return number if number and number > 0 else None


_DARKFLAT = re.compile(r"dark[\s_\-]*flat|flat[\s_\-]*dark")


def _word_kind(word: str) -> Optional[str]:
    """Tipo que indica el nombre de una carpeta (``Darks``, ``Dark Flats``, ``flat_dark``…) o ``None``."""
    word = word.lower()
    if _DARKFLAT.fullmatch(word.rstrip("s")):
        return KIND_DARKFLAT
    return _KIND_WORDS.get(word)


def kind_from_imagetyp(value) -> Optional[str]:
    """``IMAGETYP`` («Light Frame», «DARK», «Flat Field», «Dark Flat», «Bias»…) → Light/Dark/Flat/DarkFlat/Bias;
    masters → ``None``."""
    text = str(value or "").lower()
    if not text or "master" in text:
        return None
    if _DARKFLAT.search(text):             # antes que «dark» y «flat»
        return KIND_DARKFLAT
    for word, kind in (("light", KIND_LIGHT), ("dark", KIND_DARK), ("flat", KIND_FLAT),
                       ("bias", KIND_BIAS), ("offset", KIND_BIAS)):
        if word in text:
            return kind
    return None


# --------------------------------------------------------------------------- #
# Nombres de objeto
# --------------------------------------------------------------------------- #

_CATALOGS = {
    "M": "M", "MESSIER": "M", "NGC": "NGC", "IC": "IC", "C": "C", "CALDWELL": "C",
    "SH2": "Sh2-", "SH": "Sh2-", "LDN": "LDN", "LBN": "LBN", "B": "B", "BARNARD": "B",
    "ABELL": "Abell", "ARP": "Arp", "CR": "Cr", "COLLINDER": "Cr", "MEL": "Mel", "MELOTTE": "Mel",
    "UGC": "UGC", "PGC": "PGC", "VDB": "vdB",
}
_CATALOG_RE = re.compile(r"^(" + "|".join(sorted(_CATALOGS, key=len, reverse=True)) +
                         r")[\s_\-\.]*0*(\d+)([A-Za-z]?)$", re.IGNORECASE)
_INVALID_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(text: str) -> str:
    """Nombre válido de carpeta/archivo (sin separadores ni ``..``); cadena vacía si no queda nada."""
    out = _INVALID_FS.sub("_", str(text or "")).strip().strip(".").strip()
    return "" if out in ("", ".", "..") else out[:80]


# ángulo de rotación de la cámara que algunos programas añaden al nombre (``_87deg``, ``_-12.5deg``)
_ANGLE_TOKEN = re.compile(r"(?:^|[_\s]+)[-+]?\d+(?:[.,]\d+)?deg(?=$|[_\s])", re.IGNORECASE)


def strip_angle(text: str) -> str:
    """Quita los tokens de ángulo de rotación ``<número>deg``: nunca forman parte del nombre del objeto."""
    return _ANGLE_TOKEN.sub("", text).strip(" _")


def normalize_object(name: Optional[str]) -> Optional[str]:
    """Nombre de objeto normalizado: ``IC342 = IC_342 = IC 342 → IC342``; ``M_74 = M 74 → M74``.

    Catálogos (M, NGC, IC, C, Sh2, LDN…) + número; el resto de nombres se conserva (solo se sanea).
    El ángulo de rotación se descarta (``M 41_87deg → M41``).
    """
    if name is None:
        return None
    text = strip_angle(str(name).strip())
    m = _CATALOG_RE.match(text)
    if m:
        return _CATALOGS[m.group(1).upper()] + str(int(m.group(2))) + m.group(3).upper()
    clean = safe_name(re.sub(r"[\s_]+", " ", text))
    return clean or None


def resolve_object_dir(base: Path, obj: str, book=None) -> Optional[Path]:
    """Carpeta del objeto dentro de la base: reutiliza una existente con el mismo nombre normalizado
    (``IC 342``, ``ic342``…) para no duplicar objetos; si no, ``<base>/<obj>``.
    No reutiliza carpetas con un ángulo en el nombre (``M 41_87deg``).

    Con ``book`` (``aliases.Book``) cada carpeta es del objeto que él diga y una nueva lleva su alias. ``None`` si el
    nombre que le toca ya lo tiene en esa sesión la carpeta de otro objeto."""
    base = Path(base)
    owner = book.id_of if book is not None else (lambda p: normalize_object(p.name))
    alias = (book.names.get(obj) or object_names.auto_name(obj)) if book is not None else None
    existing: dict = {}                      # nombre sin mayúsculas → ¿es de este objeto?
    mine: list = []
    try:
        with os.scandir(base) as it:
            for e in sorted(it, key=lambda x: x.name):
                if e.is_dir(follow_symlinks=False) and not e.name.startswith(("_", ".")):
                    own = strip_angle(e.name) == e.name and owner(base / e.name) == obj
                    existing[e.name.casefold()] = own
                    if own:
                        mine.append(e.name)
    except OSError:
        pass
    if mine:
        return base / (alias if alias in mine else mine[0])
    for name in (alias, obj):
        if name and existing.get(name.casefold()) is not False:
            return base / name
    return None


def _object_folder(plan: "ImportPlan", session: Path, obj: str, book) -> Optional[Path]:
    """``resolve_object_dir`` dentro de un plan: si dos objetos acabarían en la misma carpeta, bloquea."""
    folder = resolve_object_dir(session, obj, book)
    if folder is not None and plan.idents.setdefault(folder, obj) == obj:
        return folder
    text = tr("En la sesión {s} la carpeta que le toca a {o} es de otro objeto con ese nombre: cambia el alias "
              "antes de importar.",
              "In session {s} the folder for {o} belongs to another object with that name: change the alias "
              "before importing.", s=st.session_title(session), o=obj)
    if text not in plan.blockers:
        plan.blockers.append(text)
    return None


# --------------------------------------------------------------------------- #
# Noche de captura
# --------------------------------------------------------------------------- #

_NAME_TIME = re.compile(r"(?<!\d)(\d{4})-?(\d{2})-?(\d{2})[T_\- ]?(\d{2})[:\-]?(\d{2})(?:[:\-]?(\d{2}))?(?!\d)")


def parse_date_obs(value) -> Optional[datetime]:
    """``DATE-OBS`` (UTC; sin zona = UTC) → datetime con zona horaria UTC."""
    if not value:
        return None
    text = str(value).strip().replace(" ", "T").rstrip("Zz")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def night_of(date_obs, filename: str = "", mtime: Optional[float] = None, tz: Optional[tzinfo] = None) -> str:
    """Noche de captura ``AAAA-MM-DD``: ``DATE-OBS`` (UTC) a la zona horaria del PC, noche = fecha(local − 12 h).

    Sin ``DATE-OBS`` usa la fecha y hora del nombre (hora local); si tampoco, la fecha de modificación.
    """
    dt = parse_date_obs(date_obs)
    if dt is not None:
        local = dt.astimezone(tz)
    else:
        local = None
        m = _NAME_TIME.search(filename or "")
        if m:
            try:
                local = datetime(*(int(x or 0) for x in m.groups()))
            except ValueError:
                local = None
            if local is not None and not 1990 <= local.year <= 2100:
                local = None
        if local is None:
            local = datetime.fromtimestamp(mtime if mtime is not None else time.time(), tz)
    return (local - timedelta(hours=12)).date().isoformat()


# --------------------------------------------------------------------------- #
# Clasificación por carpetas / nombre
# --------------------------------------------------------------------------- #

_FILE_OBJ = re.compile(r"^(?:Light|Lights)_(?P<o>.+?)_(?:\d{8}_\d{6}|\d+(?:\.\d+)?s_)", re.IGNORECASE)
_FILE_KIND = re.compile(r"^(light|dark[\s_\-]*flat|flat[\s_\-]*dark|dark|flat|bias|offset)s?[_\-\s]", re.IGNORECASE)


_DATE_DIR = re.compile(r"^\d{4}-?\d{2}-?\d{2}")


def _object_dir(name: str) -> bool:
    """¿Puede ser un objeto? No lo son las carpetas genéricas, las de fecha ni las de filtro."""
    low = name.lower()
    return low not in GENERIC_DIRS and low not in _FILTER_TOKENS and not _DATE_DIR.match(name)


def classify_path(dirs: Sequence[str], filename: str) -> tuple[Optional[str], Optional[str]]:
    """(tipo, objeto) a partir de las carpetas que contienen el archivo (de la raíz del disco hacia dentro) y su nombre.

    ASIAIR: ``…/Light/<Objeto>/x.fit``, ``…/{Dark,Flat,Bias}/x.fit`` (el nombre del plan no es un objeto).
    Stellavita: ``sequence/<Objeto>/Light/x.fits``, ``sequence/{Darks,Bias}/…``, ``flatassistant/<sesión>/Flat_….fits``.
    El tipo definitivo lo decide ``IMAGETYP`` si existe; esto es el respaldo y la fuente del objeto.
    """
    low = [d.lower() for d in dirs]
    kind = obj = None
    named = _FILE_KIND.match(filename)
    named_kind = None
    if named:
        word = named.group(1).lower()
        named_kind = KIND_DARKFLAT if _DARKFLAT.fullmatch(word) else _KIND_WORDS[word]
    idx = max((i for i, d in enumerate(low) if _word_kind(d)), default=None)
    if idx is not None:
        kind = _word_kind(low[idx])
        if kind == KIND_LIGHT:
            if idx + 1 < len(dirs) and _object_dir(dirs[idx + 1]):         # ASIAIR: Light/<Objeto>/
                obj = dirs[idx + 1]
            elif idx >= 1 and (low[idx - 2:idx - 1] == ["sequence"]       # Stellavita: sequence/<Objeto>/Light/
                               or not {"plan", "autorun"} & set(low)):
                before = idx - 1
                while before > 0 and _DATE_DIR.match(dirs[before]):        # N.I.N.A.: <Objeto>/<fecha>/LIGHT/
                    before -= 1
                obj = dirs[before]
            if obj is not None and not _object_dir(obj):
                obj = None
    else:
        if named_kind:
            kind = named_kind
        elif "flatassistant" in low:
            kind = KIND_FLAT
    # un «DarkFlat_…» guardado en Dark/, Flat/ o flatassistant/ sigue siendo un dark de flats
    if named_kind == KIND_DARKFLAT and kind != KIND_LIGHT:
        kind = KIND_DARKFLAT
    if kind == KIND_LIGHT and obj is None:
        m = _FILE_OBJ.match(filename)
        if m:
            obj = m.group("o")
    return kind, normalize_object(obj) if obj else None


_NAME_SPLIT = re.compile(r"[_\-\s\.#]+")
_TECH_TOKEN = re.compile(
    r"^(?:\d+(?:[.,]\d+)?(?:s|ms|sec|secs)?|\d{4}-?\d{2}-?\d{2}(?:[t_]\d+)?|g(?:ain)?\d+|-?\d+(?:[.,]\d+)?c|bin\d|"
    r"\d+x\d+|#?\d+|exp\d+|t\d+|e\d+|iso\d+|f\d+(?:\.\d+)?|[a-z]?\d{6})$", re.IGNORECASE)
_FILTER_TOKENS = {"l", "r", "g", "b", "lum", "luminance", "red", "green", "blue", "ha", "halpha", "oiii", "o3", "sii",
                  "s2", "nii", "lrgb", "rgb", "sho", "hoo", "uv", "ir", "uvir", "cut", "lpro", "lextreme", "lenhance",
                  "duoband", "dualband", "nofilter", "nofilt", "clear", "ultimate", "antrgb", "uhc", "cls", "antquad", "lquad", "optq"}
_NAME_STOP = _KIND_WORDS.keys() | {"img", "image", "images", "frame", "frames", "capture", "captures", "dsc", "dscn", "file",
                                   "untitled", "test", "sample", "seq", "sequence", "master", "stack", "stacked", "raw",
                                   "fit", "fits", "fts", "target", "session", "light", "autosave", "new", "obs", "object", "mono", "osc"}


def object_from_filename(filename: str, catalog_only: bool = False) -> Optional[str]:
    """Nombre de objeto sacado del nombre de archivo (``Light_M31_300s_…`` → ``M31``; ``IC_342_Ha_…`` → ``IC342``).

    1) el primer catálogo (M, NGC, IC, C, Sh2, LDN…) + número entre los primeros trozos del nombre;
    2) si no hay, los trozos iniciales hasta el primero «técnico» (exposición, fecha, ganancia, filtro, contador).
    ``None`` si no se deduce nada razonable.
    """
    stem = strip_meta(strip_angle(Path(filename).stem))
    tokens = [t for t in _NAME_SPLIT.split(stem) if t]
    while tokens and tokens[0].lower() in _NAME_STOP:
        tokens.pop(0)
    if not tokens:
        return None
    for i, tok in enumerate(tokens[:8]):
        for width in (2, 1):
            cand = "".join(tokens[i:i + width])
            if width == 2 and (len(tokens) < i + 2 or not re.fullmatch(r"[A-Za-z]+[0-9]?", tokens[i]) or not tokens[i + 1].isdigit()
                               or (len(tokens[i + 1]) >= 3 and tokens[i + 1].startswith("0"))):   # «B_001» = contador
                continue
            m = _CATALOG_RE.match(cand)
            if m:
                return normalize_object(cand)
    if catalog_only:
        return None
    words = []
    for tok in tokens:
        low = tok.lower()
        if _TECH_TOKEN.match(tok) or low in _FILTER_TOKENS or low in _NAME_STOP                 or low.rstrip("0123456789") in _NAME_STOP:
            break
        words.append(tok)
    if not words or len(" ".join(words)) < 2:
        return None
    return normalize_object(" ".join(words))


def object_from_folders(dirs: Sequence[str]) -> Optional[str]:
    """Objeto por el nombre de una carpeta contenedora (de la más interna hacia fuera) que sea de catálogo
    (``NGC 7000``, ``IC_342``, ``M31``…); las carpetas genéricas (Light, DCIM…) no cuentan."""
    for d in reversed(list(dirs)):
        if d.lower() in GENERIC_DIRS:
            continue
        if _CATALOG_RE.match(strip_angle(d.strip())):
            return normalize_object(d)
        for tag in re.findall(r"\[([^\]]+)\]", d):         # «[IC1805] Melote 15»
            if _CATALOG_RE.match(strip_angle(tag.strip())):
                return normalize_object(tag)
    return None


# --------------------------------------------------------------------------- #
# Resultados (apilados, procesados, imágenes)
# --------------------------------------------------------------------------- #

def is_picture_name(name: str) -> bool:
    return Path(name).suffix.lower() in PICTURE_EXTENSIONS and not name.startswith(".")


def _result_folder(name: str) -> Optional[str]:
    """Tipo que indica una carpeta ``stacked/`` o ``processed/``."""
    low = name.lower()
    if low == st.STACKED_DIR:
        return KIND_STACKED
    return KIND_PROCESSED if low in (st.PROCESSED_DIR, "procesados") else None       # i18n: ok


def result_kind(hdr: dict, path: Path, root: Path, kind: Optional[str], dirs: Sequence[str]) -> Optional[str]:
    """``KIND_STACKED`` / ``KIND_PROCESSED`` si el FITS es un resultado y no una toma; ``None`` si lo es (o es
    calibración, que sigue su camino). ``kind``: lo que dicen IMAGETYP, carpetas y nombre."""
    imagetyp = str(hdr.get("IMAGETYP") or hdr.get("FRAME") or "")
    if sd.CALIB_TYPES.search(imagetyp) or _MASTER_CALIB.search(path.stem) \
            or any(_word_kind(d) in CALIB_FRAME_KINDS for d in dirs):
        return None
    det = sd.score_headers([hdr], path, root)
    if det.kind == sd.KIND_STACK:
        return KIND_STACKED
    if det.kind == sd.KIND_PROCESSED:
        return KIND_PROCESSED
    if kind is None and not imagetyp:
        # sin tipo ninguno: una carpeta de resultados o datos en coma flotante (las cámaras guardan enteros)
        named = next((k for k in map(_result_folder, reversed(list(dirs))) if k), None)
        return named or (KIND_PROCESSED if hdr.get("BITPIX") in (-32, -64) else None)
    return None


def _fill_result_objects(pending: list, items: list) -> None:
    """Objeto de los resultados que no lo traen en el nombre. ``pending``: ``[(toma, carpetas, OBJECT)]``.
    Por orden: las lights de la misma carpeta o de más arriba (hasta la raíz escaneada) si son de un solo objeto,
    una carpeta de catálogo, ``OBJECT`` y la carpeta que contiene a ``stacked/`` / ``processed/``."""
    lights = [i for i in items if i.kind == KIND_LIGHT and i.obj]
    for item, dirs, header_object in pending:
        folder, found = item.path.parent, None
        while True:
            objs = {i.obj for i in lights if folder == i.path.parent or folder in i.path.parents}
            if objs:
                found = objs.pop() if len(objs) == 1 else None
                break
            if folder == item.root or folder == folder.parent:
                break
            folder = folder.parent
        found = found or object_from_folders(dirs) or normalize_object(header_object)
        if not found:
            found = next((normalize_object(dirs[i - 1]) for i in range(len(dirs) - 1, 0, -1)
                          if _result_folder(dirs[i]) and _object_dir(dirs[i - 1])), None)
        item.obj = found


# --------------------------------------------------------------------------- #
# Unidades y reconocimiento de ASIAIR / Stellavita
# --------------------------------------------------------------------------- #

def detect_drives() -> list[Path]:
    """Unidades candidatas del modo Automático: **solo las externas** (USB, SD…), según ``drive_types``."""
    return external_drives()


def drive_label(path: Path) -> str:
    """Nombre del volumen (Windows: etiqueta; otros: nombre de la carpeta)."""
    path = Path(path)
    if sys.platform.startswith("win"):
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(261)
            ok = ctypes.windll.kernel32.GetVolumeInformationW(   # type: ignore[attr-defined]
                str(path.anchor or path), buf, 261, None, None, None, None, 0)
            if ok and buf.value:
                return buf.value
        except Exception:  # noqa: BLE001
            pass
        return ""
    return path.name


@dataclass
class SourceInfo:
    kind: str                       # SRC_ASIAIR / SRC_STELLAVITA
    drive: Path                     # raíz de la unidad
    root: Path                      # carpeta ASIAIR/ o StellaVita/
    scan_dirs: list = field(default_factory=list)

    @property
    def name(self) -> str:
        if self.kind == SRC_GENERIC:
            return tr("USB / disco externo", "USB / external disk")
        return "ASIAIR" if self.kind == SRC_ASIAIR else "Stellavita"

    @property
    def expected_creator(self) -> str:
        """Fabricante esperado en CREATOR; vacío = no se comprueba (unidad sin formato conocido)."""
        return {SRC_ASIAIR: "asiair", SRC_STELLAVITA: "stellavita"}.get(self.kind, "")


def _children(path: Path) -> dict[str, Path]:
    try:
        with os.scandir(path) as it:
            return {e.name.lower(): Path(e.path) for e in it if e.is_dir(follow_symlinks=False)}
    except OSError:
        return {}


def has_fits(root: Path, max_seconds: float = 3.0, cancelled: CancelCb = _never, if_timeout: bool = True) -> bool:
    """¿Hay algún FITS bajo ``root``? Sondeo acotado: se detiene al primero y, si tarda más de ``max_seconds``
    (disco grande y lento), devuelve ``if_timeout`` (``True``: la unidad se ofrece igualmente)."""
    t0 = time.monotonic()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in IGNORED_DIRS]
        if any(is_fits_name(n) for n in filenames):
            return True
        if cancelled() or time.monotonic() - t0 > max_seconds:
            return if_timeout and not cancelled()
    return False


def recognize_source(drive: Path, cancelled: CancelCb = _never, probe_seconds: float = 3.0,
                     if_timeout: bool = True) -> list[SourceInfo]:
    """Reconoce por contenido: ASIAIR = ``ASIAIR/`` con alguna de Autorun/, Plan/, log/; Stellavita = ``StellaVita/``
    con sequence/ o flatassistant/. Una unidad puede traer las dos. Si no es ninguna de las dos pero contiene FITS
    (en cualquier carpeta), se ofrece como unidad genérica (``SRC_GENERIC``) que se recorre entera."""
    out: list[SourceInfo] = []
    top = _children(Path(drive))
    root = top.get("asiair")
    if root is not None:
        sub = _children(root)
        if sub.keys() & {"autorun", "plan", "log"}:
            out.append(SourceInfo(SRC_ASIAIR, Path(drive), root, [sub[k] for k in ("autorun", "plan") if k in sub]))
    root = top.get("stellavita")
    if root is not None:
        sub = _children(root)
        if sub.keys() & {"sequence", "flatassistant"}:
            out.append(SourceInfo(SRC_STELLAVITA, Path(drive), root,
                                  [sub[k] for k in ("sequence", "flatassistant") if k in sub]))
    if not out and has_fits(Path(drive), probe_seconds, cancelled, if_timeout):
        out.append(SourceInfo(SRC_GENERIC, Path(drive), Path(drive), [Path(drive)]))
    return out


# --------------------------------------------------------------------------- #
# Escaneo
# --------------------------------------------------------------------------- #

@dataclass
class ImportItem:
    path: Path
    size: int
    kind: Optional[str]
    obj: Optional[str]              # solo lights (normalizado); None = sin objeto
    night: str
    filter: str = ""
    exp: Optional[float] = None
    gain: Optional[float] = None
    temp: Optional[float] = None
    naxis: Optional[tuple] = None
    creator: str = ""
    root: Optional[Path] = None     # raíz de escaneo: de ahí nunca se sale ni se borra
    instrume: str = ""
    bayer: str = ""
    focal: Optional[float] = None   # FOCALLEN en mm

    @property
    def camera(self) -> str:
        return st.camera_slug(self.instrume, self.bayer)

    @property
    def name(self) -> str:
        return self.path.name


def _fmt_num(value: Optional[float], decimals: int = 2) -> str:
    if value is None:
        return ""
    text = f"{value:.{decimals}f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def calib_folder(item: ImportItem, library_filter: Optional[str] = None) -> str:
    """Nombre de la carpeta de un lote de calibración: ``AAAA-MM-DD_300s_g100_-10C`` (dark/darkflat/bias) o
    ``AAAA-MM-DD_<filtro>`` (flat)."""
    if item.kind == KIND_FLAT:
        filt = safe_name(library_filter if library_filter is not None else item.filter) or NO_FILTER
        return f"{item.night}_{filt}"
    parts = [item.night]
    if item.exp is not None:
        parts.append(_fmt_num(item.exp, 3) + "s")
    if item.gain is not None:
        parts.append("g" + _fmt_num(item.gain, 0))
    if item.temp is not None:
        parts.append(f"{round(item.temp):d}C")
    return "_".join(parts)


def group_key(item: ImportItem) -> tuple:
    """Clave de selección en el diálogo: (Light, objeto) o (tipo, carpeta del lote)."""
    if item.kind == KIND_LIGHT or item.kind in RESULT_KINDS:
        return (item.kind, item.obj)
    return (item.kind, calib_folder(item))


@dataclass
class ScanResult:
    items: list = field(default_factory=list)
    unreadable: list = field(default_factory=list)     # (ruta, motivo) sin encabezado FITS legible
    unclassified: list = field(default_factory=list)    # rutas sin tipo (ni carpeta, ni nombre, ni IMAGETYP)
    unsafe: list = field(default_factory=list)          # rutas rechazadas (enlace simbólico que escapa, '..')
    xisf: list = field(default_factory=list)            # XISF (PixInsight): formato no soportado, no se importan
    previews: list = field(default_factory=list)        # vistas previas de una toma: no se importan
    creators: Counter = field(default_factory=Counter)

    def extend(self, other: "ScanResult") -> None:
        self.items += other.items
        self.unreadable += other.unreadable
        self.unclassified += other.unclassified
        self.unsafe += other.unsafe
        self.xisf += other.xisf
        self.previews += other.previews
        self.creators.update(other.creators)


def _inside(child: Path, parent: Path) -> bool:
    try:
        child, parent = Path(os.path.realpath(child)), Path(os.path.realpath(parent))
        return child == parent or parent in child.parents
    except OSError:
        return False


def is_fits_name(name: str) -> bool:
    return Path(name).suffix.lower() in FITS_EXTENSIONS and not name.startswith("._")


def list_fits(root: Path, unsafe: Optional[list] = None, cancelled: CancelCb = _never,
              found_cb: Optional[Callable[[int, str], None]] = None,
              xisf: Optional[list] = None, pictures: Optional[list] = None) -> list[Path]:
    """FITS bajo ``root`` sin seguir enlaces ni entrar en carpetas ignoradas/ocultas; los enlaces que escapan se anotan.
    ``found_cb(n, carpeta)`` avisa del avance (discos grandes) y ``cancelled`` corta el recorrido."""
    root = Path(root)
    found: list[Path] = []
    if root.is_file():
        if xisf is not None and root.suffix.lower() == ".xisf":
            xisf.append(root)
        if pictures is not None and is_picture_name(root.name):
            pictures.append(root)
        return [root] if is_fits_name(root.name) else []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if cancelled():
            break
        if found_cb:
            found_cb(len(found), dirpath)
        keep = []
        for d in sorted(dirnames):
            full = Path(dirpath) / d
            if d.startswith(".") or d.lower() in IGNORED_DIRS:
                continue
            if full.is_symlink():
                if unsafe is not None and not _inside(full, root):
                    unsafe.append(full)
                continue
            keep.append(d)
        dirnames[:] = keep
        for n in sorted(filenames):
            if not is_fits_name(n):
                if xisf is not None and n.lower().endswith(".xisf") and not n.startswith("._"):
                    xisf.append(Path(dirpath) / n)
                if pictures is not None and is_picture_name(n):
                    full = Path(dirpath) / n
                    if not full.is_symlink():
                        pictures.append(full)
                    elif unsafe is not None and not _inside(full, root):
                        unsafe.append(full)
                continue
            full = Path(dirpath) / n
            if full.is_symlink():
                if unsafe is not None and not _inside(full, root):
                    unsafe.append(full)
                continue
            found.append(full)
    return found


def scan_paths(paths: Iterable, *, tz: Optional[tzinfo] = None, progress: Callable = None,
               cancelled: CancelCb = _never, guess_from_name: bool = True, pictures: bool = True) -> ScanResult:
    """Lee los encabezados de todos los FITS bajo ``paths`` (carpetas y/o archivos) y los clasifica; con
    ``pictures``, las imágenes (PNG, TIFF, JPG) entran como procesadas.

    Objeto de las lights: carpetas → (``guess_from_name``) nombre del archivo → ``OBJECT`` del encabezado.
    ``progress(hechos, total, nombre)``: con ``total == 0`` es la fase de búsqueda (``hechos`` = FITS encontrados)."""
    result = ScanResult()
    files: list[tuple[Path, Path]] = []
    images: list[tuple[Path, Path]] = []
    pending: list = []                              # resultados sin objeto en el nombre
    for p in paths:
        if ".." in Path(str(p)).parts:
            result.unsafe.append(Path(p))
            continue
        p = Path(os.path.abspath(p))
        root = p if p.is_dir() else p.parent
        cb = (lambda n, d: progress(n, 0, d)) if progress else None
        found: Optional[list] = [] if pictures else None
        files += [(f, root) for f in list_fits(p, result.unsafe, cancelled, cb, result.xisf, found)]
        images += [(f, root) for f in found or []]
    total = len(files)
    for n, (f, root) in enumerate(files, 1):
        if cancelled():
            break
        if progress and (n % 20 == 0 or n == total):
            progress(n, total, f.name)
        try:
            size = f.stat().st_size
        except OSError as exc:
            result.unreadable.append((f, str(exc)))
            continue
        hdr = read_header(f)
        if hdr is None:
            result.unreadable.append((f, "header"))
            continue
        ctx = [d for d in Path(os.path.abspath(f.parent)).parts[1:]]
        path_kind, obj = classify_path(ctx, f.name)
        named = parse_name(f.name)                     # respaldo cuando el encabezado no lo dice
        imagetyp = hdr.get("IMAGETYP") or hdr.get("FRAME")
        kind = kind_from_imagetyp(imagetyp) or path_kind
        if kind is None and not imagetyp:              # N.I.N.A.: tipo a mitad del nombre, o «M16_Ha_600sec»
            kind = named.kind or (KIND_LIGHT if named.exp is not None
                                  and object_from_filename(f.name, catalog_only=True) else None)
        # N.I.N.A. escribe en OBJECT el nombre del objetivo: es más fiable que su plantilla de carpetas y nombres
        nina = "n.i.n.a" in str(hdr.get("SWCREATE") or "").lower()
        if kind == KIND_LIGHT and nina:
            obj = normalize_object(hdr.get("OBJECT")) or obj
        # muchas cámaras escriben IMAGETYP «Dark» (o «Flat») también en los darks de flats: ahí mandan carpeta y nombre
        if path_kind == KIND_DARKFLAT and kind in (KIND_DARK, KIND_FLAT):
            kind = KIND_DARKFLAT
        done = result_kind(hdr, f, root, kind, ctx)
        if done:
            kind, obj = done, object_from_filename(f.name, catalog_only=True)
        if kind is None:
            result.unclassified.append(f)
            continue
        if kind == KIND_LIGHT and obj is None and guess_from_name:
            obj = object_from_filename(f.name, catalog_only=True) or object_from_folders(ctx)                 or object_from_filename(f.name)
        if kind == KIND_LIGHT and obj is None:
            obj = normalize_object(hdr.get("OBJECT"))
        naxis = (int(hdr["NAXIS1"]), int(hdr["NAXIS2"])) if isinstance(hdr.get("NAXIS1"), int) \
            and isinstance(hdr.get("NAXIS2"), int) else None
        creator = str(hdr.get("CREATOR") or "").strip()
        exp, gain, temp = _num(hdr.get("EXPTIME", hdr.get("EXPOSURE"))), _num(hdr.get("GAIN")), \
            _num(hdr.get("CCD-TEMP"))
        if creator:
            result.creators[creator] += 1
        result.items.append(ImportItem(
            path=f, size=size, kind=kind, obj=obj if kind == KIND_LIGHT or done else None,
            night=night_of(hdr.get("DATE-OBS"), f.name, f.stat().st_mtime, tz),
            filter=str(hdr.get("FILTER") or "").strip() or ("" if kind in (KIND_DARK, KIND_BIAS) else named.filter),
            exp=named.exp if exp is None else exp, gain=named.gain if gain is None else gain,
            temp=named.temp if temp is None else temp, naxis=naxis, creator=creator, root=root,
            instrume=str(hdr.get("INSTRUME") or "").strip(),
            bayer=str(hdr.get("BAYERPAT") or hdr.get("COLORTYP") or "").strip(),
            focal=_positive(hdr.get("FOCALLEN", hdr.get("FOCAL")))))
        if done and obj is None:
            pending.append((result.items[-1], ctx, hdr.get("OBJECT")))
    _add_pictures(result, images, pending, tz, cancelled)
    _fill_result_objects(pending, result.items)
    return result


def _add_pictures(result: ScanResult, images: list, pending: list, tz, cancelled: CancelCb) -> None:
    """Imágenes como procesadas, salvo las vistas previas de una toma (mismo nombre base y mucho más pequeñas)."""
    captures = {i.path.stem.lower(): (i.name, i.size) for i in result.items if i.kind not in RESULT_KINDS}
    for f, root in images:
        if cancelled():
            break
        try:
            info = f.stat()
        except OSError as exc:
            result.unreadable.append((f, str(exc)))
            continue
        if sd.match_preview(f, info.st_size, captures) \
                or (_THUMBNAIL.search(f.stem) and info.st_size <= sd.PREVIEW_MAX_BYTES):
            result.previews.append(f)
            continue
        ctx = list(Path(os.path.abspath(f.parent)).parts[1:])
        obj = object_from_filename(f.name, catalog_only=True)
        item = ImportItem(path=f, size=info.st_size, kind=KIND_PROCESSED, obj=obj,
                          night=night_of(None, f.name, info.st_mtime, tz), root=root)
        result.items.append(item)
        if obj is None:
            pending.append((item, ctx, None))


def scan_source(src: SourceInfo, *, tz: Optional[tzinfo] = None, progress: Callable = None,
                cancelled: CancelCb = _never) -> ScanResult:
    return scan_paths(src.scan_dirs, tz=tz, progress=progress, cancelled=cancelled,
                      guess_from_name=src.kind == SRC_GENERIC, pictures=False)     # en un USB serían vistas previas


def creator_mismatch(src: SourceInfo, creators: Counter) -> Optional[str]:
    """Texto del CREATOR encontrado si no coincide con el fabricante esperado (solo aviso); ``None`` si todo cuadra."""
    if not creators or not src.expected_creator:
        return None
    if any(src.expected_creator in c.lower() for c in creators):
        return None
    return ", ".join(sorted(creators))


# --------------------------------------------------------------------------- #
# Agrupación para mostrar y seleccionar
# --------------------------------------------------------------------------- #

@dataclass
class Group:
    key: tuple
    kind: str
    title: Optional[str]            # objeto o carpeta del lote
    files: int = 0
    bytes: int = 0
    nights: list = field(default_factory=list)
    filters: Counter = field(default_factory=Counter)
    naxis: set = field(default_factory=set)
    cameras: Counter = field(default_factory=Counter)   # cámara → nº de archivos (apilados y procesadas: ninguna)
    headers: Counter = field(default_factory=Counter)   # (cámara, INSTRUME, BAYERPAT) → nº: de dónde sale la cámara

    @property
    def selectable(self) -> bool:
        return not ((self.kind == KIND_LIGHT or self.kind in RESULT_KINDS) and self.title is None)


def summarize(items: Iterable[ImportItem]) -> list[Group]:
    groups: dict[tuple, Group] = {}
    for it in items:
        key = group_key(it)
        g = groups.get(key)
        if g is None:
            g = groups[key] = Group(key, it.kind, key[1])
        g.files += 1
        g.bytes += it.size
        if it.night not in g.nights:
            g.nights.append(it.night)
        g.filters[it.filter or NO_FILTER] += 1
        if it.naxis:
            g.naxis.add(it.naxis)
        if it.kind not in RESULT_KINDS:
            g.cameras[it.camera] += 1
            g.headers[(it.camera, it.instrume, it.bayer)] += 1
    for g in groups.values():
        g.nights.sort()
    order = {k: i for i, k in enumerate(KINDS)}
    return sorted(groups.values(), key=lambda g: (order[g.kind], str(g.title or "~").lower()))


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# --------------------------------------------------------------------------- #
# Plan (qué se hará, antes de hacerlo)
# --------------------------------------------------------------------------- #

@dataclass
class PlanEntry:
    item: ImportItem
    dest: Path
    action: str                     # A_COPY / A_SKIP / A_RENAME
    existing: bool = False          # SKIP: el destino ya existe (si no, es un duplicado dentro de la propia fuente)


@dataclass
class PlanWarning:
    code: str
    params: dict = field(default_factory=dict)

    def text(self) -> str:
        p = self.params
        if self.code == "missing_flats":
            return tr("{s}: faltan flats del filtro {f}.", "{s}: no flats for filter {f}.", s=p["session"], f=p["filter"])
        if self.code == "verify_repeated":
            return plural(p["n"], "{n} archivo repetido ({size}): se compara byte a byte con el que se queda antes de "
                                  "borrarlo del origen. Esto sí tarda.",
                          "{n} archivos repetidos ({size}): se comparan byte a byte con los que se quedan antes de "
                          "borrarlos del origen. Esto sí tarda.",
                          "{n} repeated file ({size}): it is compared byte by byte with the one that stays before it is "
                          "deleted from the source. This does take a while.",
                          "{n} repeated files ({size}): they are compared byte by byte with the ones that stay before "
                          "they are deleted from the source. This does take a while.", size=p["size"])
        if self.code == "mixed_focal":
            return tr("{c}: hay tomas con focales distintas ({f} mm) y van a la misma sesión. Si son equipos distintos, "
                      "impórtalas por separado.", "{c}: frames with different focal lengths ({f} mm) go to the same "
                      "session. If they are different equipment, import them separately.", c=p["camera"], f=p["focal"])
        if self.code == "results_no_session":
            return tr("Los apilados / procesadas de {o} no se importan: no hay sesión con ese objeto.",
                      "The stacks / processed images of {o} are not imported: no session has that target.", o=p["obj"])
        if self.code == "naxis":
            return tr("Los {k} «{g}» miden {a} px y las lights {b} px: no son del mismo sensor o modo.",
                      "The {k} “{g}” are {a} px and the lights {b} px: not the same sensor or mode.",
                      k=p["kind"], g=p["group"], a=p["a"], b=p["b"])
        if self.code == "renamed":
            return plural(p["n"], "{n} archivo tiene el mismo nombre que uno existente pero otro tamaño: se copia con sufijo (_1, _2…).",
                          "{n} archivos tienen el mismo nombre que uno existente pero otro tamaño: se copian con sufijo (_1, _2…).",
                          "{n} file has the same name as an existing one but a different size: copied with a suffix (_1, _2…).",
                          "{n} files have the same name as existing ones but a different size: copied with a suffix (_1, _2…).")
        if self.code == "creator":
            return tr("El encabezado dice CREATOR = {c}, que no coincide con {s}.",
                      "The header says CREATOR = {c}, which does not match {s}.", c=p["creator"], s=p["source"])
        if self.code == "unreadable":
            return plural(p["n"], "{n} archivo sin encabezado FITS legible: se omite.",
                          "{n} archivos sin encabezado FITS legible: se omiten.",
                          "{n} file without a readable FITS header: skipped.",
                          "{n} files without a readable FITS header: skipped.")
        if self.code == "session_focal":
            return tr("La focal de las tomas ({focal} mm) no coincide con la de la sesión ({session} mm).",
                      "The focal length of the frames ({focal} mm) does not match the session ({session} mm).",
                      focal=p["focal"], session=p["session"])
        if self.code == "session_nights":
            return tr("Hay noches a más de {days} días de la sesión: {nights}.",
                      "Some nights are more than {days} days away from the session: {nights}.",
                      nights=p["nights"], days=p["days"])
        if self.code == "unclassified":
            return plural(p["n"], "{n} archivo sin tipo (ni carpeta, ni nombre, ni IMAGETYP): se omite.",
                          "{n} archivos sin tipo (ni carpeta, ni nombre, ni IMAGETYP): se omiten.",
                          "{n} file of unknown type (no folder, name or IMAGETYP): skipped.",
                          "{n} files of unknown type (no folder, name or IMAGETYP): skipped.")
        if self.code == "xisf":
            return plural(p["n"], "{n} archivo .xisf: formato no soportado, no se importa.",
                          "{n} archivos .xisf: formato no soportado, no se importan.",
                          "{n} .xisf file: unsupported format, not imported.",
                          "{n} .xisf files: unsupported format, not imported.")
        if self.code == "unsafe":
            return plural(p["n"], "{n} ruta rechazada por seguridad (enlace simbólico fuera del origen o '..').",
                          "{n} rutas rechazadas por seguridad (enlace simbólico fuera del origen o '..').",
                          "{n} path rejected for safety (symbolic link outside the source or '..').",
                          "{n} paths rejected for safety (symbolic links outside the source or '..').")
        if self.code == "no_object":
            return plural(p["n"], "{n} archivo sin nombre de objeto: no se importa (renombra su carpeta o archivo).",
                          "{n} archivos sin nombre de objeto: no se importan (renombra su carpeta o archivo).",
                          "{n} file without an object name: not imported (rename its folder or file).",
                          "{n} files without an object name: not imported (rename their folder or file).")
        return self.code


@dataclass
class ResultGroup:
    """Resultados (apilados / procesadas) de un objeto y la sesión que les toca."""
    obj: str
    files: int = 0
    choice: Optional[Path] = None


@dataclass
class ImportPlan:
    base: Path
    move: bool
    entries: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    blockers: list = field(default_factory=list)      # textos: impiden ejecutar
    free_bytes: int = 0
    objects: dict = field(default_factory=dict)       # objeto (u «objeto · sesión») → carpeta del objeto
    no_object: int = 0
    trains: list = field(default_factory=list)        # TrainGroup: tubo y reductor a confirmar
    segments: list = field(default_factory=list)      # sessions.Segment que reciben algo
    results: list = field(default_factory=list)       # ResultGroup: sesión de los apilados / procesadas
    target: Optional[Path] = None                     # «Importar a esta sesión»: destino fijo
    sessions: list = field(default_factory=list)      # catalog.Session que ya existían (de esas cámaras)
    idents: dict = field(default_factory=dict)        # carpeta de objeto → ID

    @property
    def trees(self) -> list:
        """Carpetas de primer nivel de la librería en las que se escribe."""
        return sorted({e.dest.relative_to(self.base).parts[0] for e in self.entries})

    @property
    def object_dirs(self) -> list:
        return sorted(set(self.objects.values()))

    def session_dir(self, seg) -> Path:
        if seg.path is not None:
            return seg.path
        return self.base / seg.camera / seg.first[:4] / st.session_name(seg.first, seg.suffix)

    @property
    def to_write(self) -> list:
        return [e for e in self.entries if e.action != A_SKIP]

    @property
    def skipped(self) -> list:
        return [e for e in self.entries if e.action == A_SKIP]

    @property
    def renamed(self) -> list:
        return [e for e in self.entries if e.action == A_RENAME]

    @property
    def bytes_to_write(self) -> int:
        return sum(e.item.size for e in self.to_write)

    @property
    def bytes_skipped(self) -> int:
        return sum(e.item.size for e in self.skipped)

    @property
    def ok(self) -> bool:
        return not self.blockers and bool(self.entries)

    def rows(self) -> list[Group]:
        """Resumen por objeto / lote de calibración de lo que se importará (copiar + saltar)."""
        return summarize(e.item for e in self.entries)

    def nights(self) -> list[str]:
        return sorted({e.item.night for e in self.entries})


def free_space(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def _names_index(folder: Path) -> dict[str, list]:
    """nombre en minúsculas → [(ruta, tamaño)] de todos los archivos bajo ``folder`` (sin seguir enlaces)."""
    idx: dict[str, list] = {}
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for n in filenames:
            if n.endswith(PART_SUFFIX):
                continue
            full = Path(dirpath) / n
            try:
                idx.setdefault(n.lower(), []).append((full, full.stat().st_size))
            except OSError:
                continue
    return idx


def filter_folder(raw: str) -> str:
    """Carpeta ``light/<FILTRO>``: el mismo nombre canónico que usa la app al organizar."""
    from .filter_names import canonical_filter_name
    return safe_name(canonical_filter_name(raw or None)) or NO_FILTER


@dataclass
class TrainGroup:
    """Tomas de una cámara con la misma focal: necesitan un telescopio / lente."""
    key: str
    camera: str
    focal: Optional[float]
    frames: int = 0
    candidates: list = field(default_factory=list)       # [(tubo, reductor | None)] que casan por focal
    choice: Optional[tuple] = None                        # (tubo, reductor | None) elegido
    remembered: bool = False


def _train_groups(items: list) -> tuple[list, dict]:
    """Agrupa por cámara y focal (±2 %) lights, flats y darkflats. Devuelve (grupos, {id(item): grupo})."""
    wanted = [i for i in items if i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT)]
    groups: dict = {}
    of: dict = {}
    for it in sorted((i for i in wanted if i.focal), key=lambda i: (i.camera, i.focal)):
        same = [g for g in groups.values() if g.camera == it.camera and g.focal
                and abs(g.focal - it.focal) / it.focal <= 0.02]
        key = f"{it.camera}|{round(it.focal)}"
        group = same[0] if same else groups.setdefault(key, TrainGroup(key, it.camera, round(it.focal)))
        group.frames += 1
        of[id(it)] = group
    for it in (i for i in wanted if not i.focal):
        known = [g for g in groups.values() if g.camera == it.camera and g.focal]
        if it.kind != KIND_LIGHT and len(known) == 1:        # flats sin FOCALLEN: el único tren del lote
            group = known[0]
        else:
            key = f"{it.camera}|?"
            group = groups.setdefault(key, TrainGroup(key, it.camera, None))
        group.frames += 1
        of[id(it)] = group
    return sorted(groups.values(), key=lambda g: g.key), of


def _master_months(items: list, gap: int = ss.GAP_DAYS) -> dict:
    """{id(item): «AAAA-MM»} de darks y bias: el mes del primer frame de cada lote (misma cámara, tipo, exposición,
    ganancia y temperatura en noches cercanas)."""
    lots: dict = {}
    for it in items:
        if it.kind in (KIND_DARK, KIND_BIAS):
            key = (it.camera, it.kind, it.exp, it.gain, None if it.temp is None else round(it.temp))
            lots.setdefault(key, []).append(it)
    out: dict = {}
    for lot in lots.values():
        start = previous = None
        for it in sorted(lot, key=lambda i: i.night):
            if previous is None or ss._days(previous, it.night) > gap:
                start = it.night
            previous = it.night
            out[id(it)] = start[:7]
    return out


def session_limits(items: Iterable[ImportItem]) -> dict:
    """Arguments for ``catalog.find_sessions`` that limit which existing sessions are read: the newest
    ``RECENT_SESSIONS`` of each camera plus the ones near the imported nights. Stacked / processed results need every
    session (they go where their object already is), so then nothing is limited."""
    items = list(items)
    if any(i.kind in RESULT_KINDS for i in items):
        return {}
    from . import catalog
    nights = sorted({i.night for i in items if i.night and i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT)})
    return {"recent": catalog.RECENT_SESSIONS, "nights": nights, "gap": WARN_GAP_DAYS}


def build_plan(items: Iterable[ImportItem], base: Path, move: bool, *, scan: Optional[ScanResult] = None,
               source: Optional[SourceInfo] = None, trains: Optional[dict] = None,
               choices: Optional[dict] = None, sessions: Optional[list] = None, target=None,
               names: Optional[dict] = None, progress: Optional[Callable] = None) -> ImportPlan:
    """Plan de importación de ``items`` (ya filtrados por el usuario) a la librería ``base``. No escribe nada.

    ``trains`` = ``{TrainGroup.key: (tubo, reductor | None)}`` confirmados; lo que no venga se resuelve con lo
    recordado o con la única combinación que case por focal. Cada cámara forma **una** sesión: ``choices`` =
    ``{cámara: sessions.NEW | ruta}`` y ``names`` = ``{cámara: nombre escrito}``. Sin elegir se bloquea, salvo que no
    haya ninguna de esa cámara y año (entonces es nueva). El telescopio solo hace falta para las nuevas.

    ``target`` (``catalog.Session``): todo va a esa sesión; no se pregunta equipo ni sesión. Los darks y bias siguen
    yendo a la calibración maestra de la cámara.

    Los resultados (apilados / procesadas) no traen cámara ni fecha fiables: van a la sesión de las lights de su objeto
    (de esta importación o, si no, la más reciente que lo tenga).

    ``progress(fase, hechos, total)``: ``"library"`` (tomas de la librería que se van leyendo, sin total),
    ``"compare"`` y ``"plan"``. Si lanza una excepción, el plan se interrumpe (así se cancela)."""
    from .catalog import Catalog, find_sessions
    report = progress or (lambda _phase, _done, _total: None)
    read = [0]

    def on_file() -> None:
        read[0] += 1
        report("library", read[0], 0)

    base = Path(base)
    plan = ImportPlan(base=base, move=move)
    items = list(items)
    if not base.is_dir():
        plan.blockers.append(tr("La carpeta de la librería no existe.", "The library folder does not exist."))
        return plan
    if not os.access(base, os.W_OK):
        plan.blockers.append(tr("No se puede escribir en la librería.", "The library is not writable."))
        return plan
    plan.free_bytes = free_space(base)

    base_real = Path(os.path.realpath(base))
    usable, inside = [], 0
    for it in items:
        if (it.kind == KIND_LIGHT or it.kind in RESULT_KINDS) and not it.obj:
            plan.no_object += 1
        elif _inside(it.path, base_real):
            inside += 1
        else:
            usable.append(it)

    catalog = Catalog(base)
    from .aliases import load as load_aliases
    book = load_aliases(base)
    if target is not None:
        usable = _for_session(plan, usable, target)
    plan.trains, group_of = ([], {}) if target is not None else _train_groups(usable)
    telescopes = {t.slug for t in catalog.telescopes()}
    reducers = {r.slug for r in catalog.reducers()}
    for g in plan.trains:
        # al crear sesiones no hay reductor: la cámara y el telescopio / lente bastan
        g.candidates = [c for c in catalog.candidates(g.focal) if not c[1]]
        known = catalog.remembered(g.camera, g.focal)
        known = (known[0], None) if known else None
        choice = (trains or {}).get(g.key)
        if choice is None and known:
            choice, g.remembered = known, True
        if choice is None and len(g.candidates) == 1:
            choice = g.candidates[0]
        if choice and choice[0] in telescopes and (not choice[1] or choice[1] in reducers):
            g.choice = (choice[0], choice[1] or None)
    if target is not None:
        plan.target, plan.sessions = target.path, [target]
    else:
        cameras = None if any(i.kind in RESULT_KINDS for i in usable) else {i.camera for i in usable}
        plan.sessions = sessions if sessions is not None else find_sessions(
            base, cameras, on_file, **session_limits(usable))
    indexes: dict = {}                            # cámara → nombres que ya hay
    # Lo que ya está en la librería no cuenta para las noches ni el nombre de la sesión (una tarjeta acumula noches)
    present: dict = {}                            # id(toma) → archivo idéntico que ya hay
    if target is None:
        compare = [i for i in usable if i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT)]
        for n, it in enumerate(compare, 1):
            report("compare", n, len(compare))
            if it.camera not in indexes:
                indexes[it.camera] = _names_index(base / it.camera) if (base / it.camera).is_dir() else {}
            found = next((p for p, _s in indexes[it.camera].get(it.name.lower(), []) if _same_file(it, p)), None)
            if found is not None:
                present[id(it)] = found
    tied = [i for i in usable if i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT) and id(i) not in present]
    segments = ss.assign([(i.camera, i.night) for i in tied]) if target is None else {}
    plan.segments = [segments[c] for c in sorted(segments)]
    for seg in plan.segments:
        chosen = [g for g in plan.trains if g.camera == seg.camera and g.choice]
        seg.telescope = max(chosen, key=lambda g: g.frames).choice[0] if chosen else ""
        _resolve_session(plan, seg, choices or {}, names or {})
    months = _master_months(usable)

    planned: dict = {}                            # destino (minúsculas) → toma, para repetidos dentro de la fuente
    labels: dict = {}
    originals = [i for i in usable if i.kind not in RESULT_KINDS]
    for n, it in enumerate(originals, 1):
        report("plan", n, len(originals))
        camera = it.camera
        if target is not None and not it.instrume:
            camera = target.camera                # sin INSTRUME no se puede saber: la de la sesión
        if id(it) in present:
            plan.entries.append(PlanEntry(it, present[id(it)], A_SKIP, existing=True))
            continue
        if it.kind in (KIND_DARK, KIND_BIAS):
            dest_dir = st.master_dir(base / camera) / months[id(it)] \
                / (st.DARKS_DIR if it.kind == KIND_DARK else st.BIAS_DIR)
        else:
            if target is None and not segments[it.camera].ready:
                continue                          # falta elegir su sesión
            session = target.path if target is not None else plan.session_dir(segments[it.camera])
            if it.kind == KIND_LIGHT:
                objdir = _object_folder(plan, session, it.obj, book)
                if objdir is None:
                    continue
                dest_dir = objdir / LIGHT_DIR / filter_folder(it.filter)
                labels[objdir] = objdir.name if it.obj in book.names or objdir.name != it.obj else it.obj
            else:
                dest_dir = session / (st.FLATS_DIR if it.kind == KIND_FLAT else st.DARKFLATS_DIR)
        if camera not in indexes:
            indexes[camera] = _names_index(base / camera) if (base / camera).is_dir() else {}
        plan.entries.append(_decide(it, dest_dir, indexes[camera], planned))
    _plan_results(plan, [i for i in usable if i.kind in RESULT_KINDS], indexes, planned)
    for objdir, obj in sorted(labels.items()):
        label = obj if list(labels.values()).count(obj) == 1 else \
            f"{obj} · {objdir.parents[2].name} · {st.session_title(objdir.parent)}"
        plan.objects[label] = objdir

    if inside:
        plan.blockers.append(plural(
            inside, "{n} archivo del origen ya está dentro de la librería: elige otro origen.",
            "{n} archivos del origen ya están dentro de la librería: elige otro origen.",
            "{n} source file is already inside the library: pick another source.",
            "{n} source files are already inside the library: pick another source."))
    # Mover dentro del mismo disco solo renombra: no ocupa espacio
    needed = sum(e.item.size for e in plan.to_write
                 if not (move and _same_volume(e.item.path, e.dest.parent)))
    if needed > plan.free_bytes:
        plan.blockers.append(tr("No hay espacio suficiente en el destino: se necesitan {need} y quedan {free}.",
                                "Not enough free space at the destination: {need} needed, {free} free.",
                                need=human_size(needed), free=human_size(plan.free_bytes)))
    if move and plan.skipped:
        plan.warnings.append(PlanWarning("verify_repeated", {
            "n": len(plan.skipped), "size": human_size(sum(e.item.size for e in plan.skipped))}))
    if plan.renamed:
        plan.warnings.append(PlanWarning("renamed", {"n": len(plan.renamed)}))
    if plan.no_object:
        plan.warnings.append(PlanWarning("no_object", {"n": plan.no_object}))
    if scan is not None:
        for code, lst in (("unreadable", scan.unreadable), ("unclassified", scan.unclassified), ("unsafe", scan.unsafe),
                          ("xisf", scan.xisf)):
            if lst:
                plan.warnings.append(PlanWarning(code, {"n": len(lst)}))
        if source is not None:
            bad = creator_mismatch(source, scan.creators)
            if bad:
                plan.warnings.append(PlanWarning("creator", {"creator": bad, "source": source.name}))
    plan.warnings += calibration_warnings(plan)
    plan.warnings += _session_warnings(plan, tied)
    return plan


def session_exists(base: Path, camera: str, year: str, name: str) -> Optional[Path]:
    """La carpeta de ese año y cámara que ya se llama ``name`` (sin distinguir mayúsculas, ni si su fecha lleva
    guiones)."""
    def key(text: str):
        parsed = st.parse_session_name(text, year)
        return tuple((p or "").casefold() for p in parsed) if parsed else text.casefold()

    try:
        return next((p for p in (Path(base) / camera / year).iterdir() if key(p.name) == key(name)), None)
    except OSError:
        return None


def sessions_for(plan: ImportPlan, seg) -> list:
    """Sesiones que se ofrecen a ``seg``, la más reciente primero: las de su cámara y año. Si lo importado empieza en
    enero, también la que empezó en diciembre del año anterior (una sesión queda en el año en que empieza)."""
    def fits(s) -> bool:
        if s.camera != seg.camera:
            return False
        if s.year == seg.year:
            return True
        return (seg.first[5:7] == "01" and s.year == str(int(seg.year) - 1)
                and (s.date[5:7] == "12" or s.last_night[:4] == seg.year))
    return sorted((s for s in plan.sessions if fits(s)),
                  key=lambda s: (s.last_night, s.date, str(s.path).lower()), reverse=True)


def _resolve_session(plan: ImportPlan, seg, choices: dict, names: dict) -> None:
    """Destino de ``seg``: la sesión elegida (de su cámara y año), una nueva, o lo que falta para decidirlo. Si no hay
    ninguna de esa cámara y año, es nueva sin preguntar."""
    typed = names.get(seg.sid)
    if typed is not None:
        seg.suffix, seg.typed = st.slug(typed), True
    else:
        from .catalog import Catalog
        from .equipment import short_name
        known = {t.slug: t.name for t in Catalog(plan.base).telescopes()}
        seg.suffix = short_name(known.get(seg.telescope, seg.telescope)) if seg.telescope else ""
        seg.typed = False
    choice = choices.get(seg.sid)
    mine = {str(s.path): s for s in sessions_for(plan, seg)}
    if choice and str(choice) in mine and not mine[str(choice)].loaded:
        from .catalog import read_session        # outside the read limit: now it is the chosen one, read it for real
        full = read_session(mine[str(choice)].path)
        plan.sessions[:] = [full if s is mine[str(choice)] else s for s in plan.sessions]
        mine[str(choice)] = full
    if choice and str(choice) in mine:
        seg.path, seg.ready = mine[str(choice)].path, True
        return
    if choice != ss.NEW and mine:
        plan.blockers.append(tr("Elige una sesión existente o crea una nueva para {c}.",
                                "Choose an existing session or create a new one for {c}.", c=seg.camera))
        return
    seg.new = True
    name = st.session_name(seg.first, seg.suffix)
    if not seg.telescope:
        plan.blockers.append(tr("Elige el telescopio / lente de la sesión nueva de {c}.",
                                "Choose the telescope / lens of the new {c} session.", c=seg.camera))
    elif not seg.suffix:
        plan.blockers.append(tr("Escribe el nombre de la sesión de {c}.", "Type the name of the {c} session.", c=seg.camera))
    elif session_exists(plan.base, seg.camera, seg.year, name) is not None:
        plan.blockers.append(tr("Ya existe la sesión {s} en {c} {y}: elige otro nombre o selecciónala.",
                                "Session {s} already exists in {c} {y}: choose another name or select it.",
                                s=name, c=seg.camera, y=seg.year))
    else:
        seg.ready = True


def _session_warnings(plan: ImportPlan, items: list) -> list:
    """Equipos mezclados en una cámara y, al añadir a una sesión existente, otra focal o noches lejanas (solo avisan)."""
    out: list = []
    known = {s.path: s for s in plan.sessions}
    for seg in plan.segments:
        focals = [g.focal for g in plan.trains if g.camera == seg.camera and g.focal]
        if len(focals) > 1:
            out.append(PlanWarning("mixed_focal", {"camera": seg.camera, "focal": ", ".join(map(str, sorted(focals)))}))
        session = known.get(seg.path)
        if session is None:
            continue
        checked = ImportPlan(base=plan.base, move=plan.move)
        _for_session(checked, [i for i in items if i.camera == seg.camera], session)
        out += [w for w in checked.warnings if w.code in ("session_focal", "session_nights")]
    return out


def _plan_results(plan: ImportPlan, items: list, indexes: dict, planned: dict) -> None:
    """Apilados y procesadas → ``<sesión>/<OBJETO>/stacked|processed/``, sin preguntar."""
    from .aliases import load as load_aliases
    base = plan.base
    book = load_aliases(base)
    lights: dict = {}                          # objeto → sesiones que reciben sus lights de esta vez
    for e in plan.entries:
        if e.item.kind == KIND_LIGHT:
            session = base.joinpath(*e.dest.relative_to(base).parts[:3])
            lights.setdefault(e.item.obj, {})[session] = e.item.night
    by_obj: dict = {}
    for it in items:
        by_obj.setdefault(it.obj, []).append(it)
    for obj, lot in sorted(by_obj.items()):
        if plan.target is not None:
            session = plan.target
        else:
            own = lights.get(obj, {})
            has = sorted((s for s in plan.sessions if any(book.id_of(s.path / n) == obj for n in s.objects)),
                         key=lambda s: s.last_night)
            only = [plan.session_dir(s) for s in plan.segments if s.ready] if len(plan.segments) == 1 else []
            session = max(own, key=own.get) if own else has[-1].path if has else only[0] if only else None
            plan.results.append(ResultGroup(obj, len(lot), session))
            if session is None:
                if all(s.ready for s in plan.segments):       # si falta elegir sesión, aún no se sabe
                    plan.warnings.append(PlanWarning("results_no_session", {"obj": obj}))
                continue
        camera = session.relative_to(base).parts[0]
        if camera not in indexes:
            indexes[camera] = _names_index(base / camera) if (base / camera).is_dir() else {}
        objdir = _object_folder(plan, session, obj, book)
        if objdir is None:
            continue
        for it in lot:
            folder = st.STACKED_DIR if it.kind == KIND_STACKED else st.PROCESSED_DIR
            plan.entries.append(_decide(it, objdir / folder, indexes[camera], planned))


# Márgenes de los avisos al importar a una sesión ya elegida (Configuración → Importar)
WARN_GAP_DAYS = ss.GAP_DAYS
WARN_FOCAL = 0.03


def _for_session(plan: ImportPlan, items: list, target) -> list:
    """Comprueba que las tomas encajan en la sesión elegida: otra cámara bloquea; otra focal o noches lejanas
    solo avisan."""
    tied = [i for i in items if i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT)]
    other = sorted({i.camera for i in tied if i.instrume and i.camera.lower() != target.camera.lower()})
    if other:
        plan.blockers.append(tr("Hay tomas de otra cámara ({other}) y la sesión es de {camera}: desmárcalas.",
                                "Some frames come from another camera ({other}) and the session belongs to {camera}: "
                                "uncheck them.", other=", ".join(other), camera=target.camera))
        items = [i for i in items if i not in tied or not i.instrume or i.camera.lower() == target.camera.lower()]
    if target.focal:
        odd = sorted({round(i.focal) for i in tied if i.focal and abs(i.focal - target.focal) / target.focal > WARN_FOCAL})
        if odd:
            plan.warnings.append(PlanWarning("session_focal", {
                "focal": ", ".join(map(str, odd)), "session": round(target.focal)}))
    far = sorted({i.night for i in tied
                  if ss._days(i.night, target.first_night) > WARN_GAP_DAYS
                  or ss._days(target.last_night, i.night) > WARN_GAP_DAYS})
    if far:
        plan.warnings.append(PlanWarning("session_nights", {
            "nights": ", ".join(far[:6]) + ("…" if len(far) > 6 else ""), "days": WARN_GAP_DAYS}))
    return items


def foreign_cameras(items: Iterable[ImportItem], camera: str) -> dict:
    """``{cámara: nº de archivos}`` de las lights y flats que no pueden ir a una sesión de ``camera``."""
    return dict(Counter(i.camera for i in items if i.kind in (KIND_LIGHT, KIND_FLAT, KIND_DARKFLAT)
                        and i.instrume and i.camera.lower() != camera.lower()))


def _same_file(item: ImportItem, other: Path) -> bool:
    """Mismo tamaño y misma huella (primer y último MB): es la misma toma."""
    from .analysis_cache import quick_hash
    try:
        return other.stat().st_size == item.size and quick_hash(other, item.size) == quick_hash(item.path, item.size)
    except OSError:
        return False


def _decide(it: ImportItem, dest_dir: Path, index: dict, planned: dict) -> PlanEntry:
    for path, _size in index.get(it.name.lower(), []):
        if _same_file(it, path):
            return PlanEntry(it, path, A_SKIP, existing=True)
    stem, suffix = Path(it.name).stem, Path(it.name).suffix
    k = 0
    while True:
        cand = it.name if k == 0 else f"{stem}_{k}{suffix}"
        dest = dest_dir / cand
        key = str(dest).lower()
        if key in planned:
            if _same_file(it, planned[key].path):
                return PlanEntry(it, dest, A_SKIP, existing=False)
        elif dest.exists():
            if _same_file(it, dest):
                return PlanEntry(it, dest, A_SKIP, existing=True)
        else:
            planned[key] = it
            return PlanEntry(it, dest, A_COPY if k == 0 else A_RENAME)
        k += 1


def calibration_warnings(plan: ImportPlan) -> list[PlanWarning]:
    """Avisos (no bloquean): sesiones sin flats de algún filtro, flats unidos a una sesión anterior y medidas
    distintas entre lights y calibración."""
    out: list[PlanWarning] = []
    lights: dict = {}                    # carpeta de sesión → filtros de sus lights
    flats: dict = {}
    for e in plan.to_write:
        if e.item.kind == KIND_LIGHT:
            lights.setdefault(e.dest.parents[3], set()).add(filter_folder(e.item.filter))   # <obj>/light/<f>/x
        elif e.item.kind == KIND_FLAT:
            flats.setdefault(e.dest.parents[1], set()).add(filter_folder(e.item.filter))
    for session, filters in sorted(lights.items()):
        have = set(flats.get(session, set()))
        existing = session / st.FLATS_DIR
        if existing.is_dir():
            for f in existing.iterdir():
                header = read_header(f) if is_fits_name(f.name) else None
                if header is not None:
                    have.add(filter_folder(str(header.get("FILTER") or "").strip()))
        for filt in sorted(filters - have, key=str.lower):
            out.append(PlanWarning("missing_flats", {"filter": filt,
                                                     "session": f"{session.parent.parent.name} / {st.session_title(session)}"}))
    light_sizes = {e.item.naxis for e in plan.entries if e.item.kind == KIND_LIGHT and e.item.naxis}
    if light_sizes:
        seen = set()
        for e in plan.entries:
            it = e.item
            if it.kind == KIND_LIGHT or it.kind in RESULT_KINDS or not it.naxis or it.naxis in light_sizes:
                continue
            g = group_key(it)
            if g in seen:
                continue
            seen.add(g)
            out.append(PlanWarning("naxis", {
                "kind": it.kind, "group": g[1], "a": "×".join(map(str, it.naxis)),
                "b": " / ".join("×".join(map(str, x)) for x in sorted(light_sizes))}))
    return out


# --------------------------------------------------------------------------- #
# Ejecución
# --------------------------------------------------------------------------- #

@dataclass
class ImportProgress:
    done_files: int = 0
    total_files: int = 0
    done_bytes: int = 0
    total_bytes: int = 0
    current: str = ""
    elapsed: float = 0.0
    verifying: bool = False             # comparando un repetido antes de borrarlo del origen (mover)

    @property
    def speed(self) -> float:
        return self.done_bytes / self.elapsed if self.elapsed > 0 else 0.0

    @property
    def eta(self) -> Optional[float]:
        s = self.speed
        return (self.total_bytes - self.done_bytes) / s if s > 0 else None


@dataclass
class ImportReport:
    copied: int = 0
    renamed: int = 0
    skipped: int = 0
    bytes_copied: int = 0
    moved: int = 0                      # movidos renombrando, sin copiar (mismo disco); van también en copied/deleted
    deleted: int = 0                    # ya no están en el origen (mover)
    kept: int = 0                       # se quedan en el origen (mover) porque no se pudo verificar / borrar
    dirs_removed: int = 0
    errors: list = field(default_factory=list)     # (ruta, texto)
    cancelled: bool = False
    elapsed: float = 0.0
    objects: dict = field(default_factory=dict)    # objeto → carpeta del objeto (solo con archivos nuevos)
    new_paths: list = field(default_factory=list)
    removed_paths: list = field(default_factory=list)  # orígenes borrados (mover); pueden estar en la librería
    skipped_paths: list = field(default_factory=list)  # destinos de los saltados: ya estaban en la librería

    def lines(self) -> list[str]:
        out = []
        if self.moved:
            out.append(plural(self.moved, "{n} archivo movido sin copiar (mismo disco)",
                              "{n} archivos movidos sin copiar (mismo disco)",
                              "{n} file moved without copying (same drive)",
                              "{n} files moved without copying (same drive)"))
        copied, deleted = self.copied - self.moved, self.deleted - self.moved
        if copied or not self.moved:
            out.append(plural(copied, "{n} archivo copiado", "{n} archivos copiados",
                              "{n} file copied", "{n} files copied") + f" ({human_size(self.bytes_copied)})")
        if self.renamed:
            out.append(plural(self.renamed, "{n} con sufijo por nombre repetido", "{n} con sufijo por nombre repetido",
                              "{n} renamed with a suffix (same name)", "{n} renamed with a suffix (same name)"))
        if self.skipped:
            out.append(plural(self.skipped, "{n} saltado (ya estaba en destino, mismo nombre y tamaño)",
                              "{n} saltados (ya estaban en destino, mismo nombre y tamaño)",
                              "{n} skipped (already at the destination, same name and size)",
                              "{n} skipped (already at the destination, same name and size)"))
        if deleted:
            out.append(plural(deleted, "{n} borrado del origen tras verificarlo",
                              "{n} borrados del origen tras verificarlos",
                              "{n} deleted from the source after verification",
                              "{n} deleted from the source after verification"))
        if self.kept:
            out.append(plural(self.kept, "{n} se queda en el origen", "{n} se quedan en el origen",
                              "{n} left on the source", "{n} left on the source"))
        if self.dirs_removed:
            out.append(plural(self.dirs_removed, "{n} carpeta vacía del origen eliminada",
                              "{n} carpetas vacías del origen eliminadas",
                              "{n} empty source folder removed", "{n} empty source folders removed"))
        if self.errors:
            out.append(plural(len(self.errors), "{n} error", "{n} errores", "{n} error", "{n} errors"))
        if self.cancelled:
            out.append(tr("Importación cancelada: lo ya importado queda completo; lo demás no se tocó.",
                          "Import cancelled: what was already imported is complete; the rest was not touched."))
        return out


class _Cancel(Exception):
    pass


def _same_volume(src: Path, folder: Path) -> bool:
    """¿Se puede mover ``src`` a ``folder`` (exista o no todavía) solo renombrando?"""
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        return not src.is_symlink() and src.stat().st_dev == folder.stat().st_dev
    except OSError:
        return False


def _same_content(a: Path, b: Path, cancelled: CancelCb, on_bytes: Callable[[int], None]) -> bool:
    """Comparación byte a byte, con avance y cancelable (``filecmp`` no ofrece ninguna de las dos cosas)."""
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            if cancelled():
                raise _Cancel()
            chunk = fa.read(4 * 1024 * 1024)
            if chunk != fb.read(4 * 1024 * 1024):
                return False
            if not chunk:
                return True
            on_bytes(len(chunk))


def _rename_move(src: Path, dest: Path) -> Optional[Path]:
    """Mueve ``src`` renombrándolo (instantáneo, sin copiar) y devuelve el destino final. ``None`` si no se puede
    (otro disco, enlace simbólico, archivo en uso…): entonces se copia, se verifica y se borra. No sobrescribe nunca."""
    if src.is_symlink():                # se movería el enlace y no la toma
        return None
    final, k = dest, 0
    while os.path.lexists(final):
        k += 1
        final = dest.with_name(f"{dest.stem}_{k}{dest.suffix}")
    try:
        os.rename(src, final)
    except OSError:
        return None
    return final


def _copy_verified(src: Path, dest: Path, size: int, cancelled: CancelCb, on_bytes: Callable[[int], None]) -> Path:
    """Copia ``src`` a ``dest.part``, verifica y renombra. Devuelve el destino final (puede cambiar si apareció
    otro archivo con el mismo nombre mientras tanto). No sobrescribe nunca."""
    part = dest.with_name(dest.name + PART_SUFFIX)
    copied = 0
    try:
        with open(src, "rb") as fi, open(part, "wb") as fo:
            while True:
                chunk = fi.read(4 * 1024 * 1024)
                if not chunk:
                    break
                if cancelled():
                    raise _Cancel()
                fo.write(chunk)
                copied += len(chunk)
                on_bytes(len(chunk))
            fo.flush()
            os.fsync(fo.fileno())
        if copied != size or part.stat().st_size != size:
            raise OSError(tr("el tamaño copiado ({a}) no coincide con el del origen ({b})",
                             "copied size ({a}) does not match the source ({b})", a=copied, b=size))
        if is_fits_name(dest.name):
            if read_header(part) is None:
                raise OSError(tr("el encabezado FITS de la copia no se puede leer", "the copy's FITS header cannot be read"))
        elif not filecmp.cmp(src, part, shallow=False):          # una imagen no tiene encabezado que comprobar
            raise OSError(tr("la copia no coincide con el original", "the copy does not match the original"))
        final = dest
        k = 0
        while final.exists():
            if final.stat().st_size == size:          # apareció una copia idéntica: se descarta la nuestra
                os.remove(part)
                return final
            k += 1
            final = dest.with_name(f"{dest.stem}_{k}{dest.suffix}")
        os.replace(part, final)
        return final
    except BaseException:
        try:
            if part.exists():
                os.remove(part)
        except OSError:
            pass
        raise


def _clean_empty_dirs(dirs: set, scan_roots: set) -> int:
    removed = 0
    for start in sorted(dirs, key=lambda p: -len(p.parts)):
        p = start
        while True:
            if p in scan_roots or p.name.lower() in PROTECTED_DIRS or p == p.parent:
                break
            try:
                os.rmdir(p)           # solo si está vacía
            except OSError:
                break
            removed += 1
            p = p.parent
    return removed


def execute_plan(plan: ImportPlan, progress: ProgressCb = _noop, cancelled: CancelCb = _never) -> ImportReport:
    """Ejecuta el plan. Escribe solo bajo ``plan.base``; en modo mover borra del origen solo lo verificado."""
    rep = ImportReport()
    if not plan.ok:
        rep.errors.append((str(plan.base), "; ".join(plan.blockers) or "plan"))
        return rep
    base_real = Path(os.path.realpath(plan.base))
    t0 = time.monotonic()
    # Los bytes del avance son solo los que hay que leer (copiar o comprobar): renombrar es instantáneo y, si contara,
    # falsearía la velocidad y el tiempo restante
    renames = {id(e) for e in plan.to_write if plan.move and _same_volume(e.item.path, e.dest.parent)}
    prog = ImportProgress(total_files=len(plan.entries),
                          total_bytes=sum(e.item.size for e in plan.to_write if id(e) not in renames)
                          + (sum(e.item.size for e in plan.skipped) if plan.move else 0))
    deleted_dirs: set[Path] = set()
    roots: set[Path] = set()

    def tick(current: str = "") -> None:
        prog.elapsed = time.monotonic() - t0
        if current:
            prog.current = current
        progress(prog)

    def on_bytes(n: int) -> None:
        prog.done_bytes += n
        if time.monotonic() - t0 - prog.elapsed > 0.2:
            tick()

    try:
        for entry in plan.entries:
            if cancelled():
                raise _Cancel()
            it = entry.item
            src = it.path
            if it.root is not None:
                roots.add(Path(os.path.abspath(it.root)))
            prog.verifying = plan.move and entry.action == A_SKIP
            tick(it.name)
            try:
                verified = moved = False
                final = entry.dest
                if entry.action == A_SKIP:
                    # Verificado idéntico en destino; en modo mover, byte a byte antes de borrar el origen
                    verified = entry.dest.is_file() and entry.dest.stat().st_size == src.stat().st_size == it.size \
                        and (not plan.move or _same_content(src, entry.dest, cancelled, on_bytes))
                    rep.skipped += 1
                    rep.skipped_paths.append(entry.dest)
                else:
                    if not _inside(entry.dest.parent, base_real) or ".." in entry.dest.parts:
                        raise OSError(tr("destino fuera de la librería", "destination outside the library"))
                    entry.dest.parent.mkdir(parents=True, exist_ok=True)
                    if not _inside(entry.dest.parent, base_real):
                        raise OSError(tr("destino fuera de la librería", "destination outside the library"))
                    if src.stat().st_size != it.size:
                        raise OSError(tr("el archivo de origen cambió desde el escaneo", "the source file changed since the scan"))
                    renamed_to = _rename_move(src, entry.dest) if plan.move else None
                    if renamed_to is not None:
                        final, moved = renamed_to, True
                        rep.moved += 1
                        rep.deleted += 1
                        rep.removed_paths.append(src)
                        deleted_dirs.add(src.parent)
                        if id(entry) not in renames:
                            prog.total_bytes -= it.size
                    else:
                        if id(entry) in renames:                  # no se pudo renombrar: hay que copiarlo
                            prog.total_bytes += it.size
                        final = _copy_verified(src, entry.dest, it.size, cancelled, on_bytes)
                        rep.bytes_copied += it.size
                    verified = True
                    rep.copied += 1
                    rep.new_paths.append(final)
                    if entry.action == A_RENAME or final != entry.dest:
                        rep.renamed += 1
                    if it.kind == KIND_LIGHT and it.obj:
                        objdir = final.parents[2]                  # <objeto>/light/<filtro>/x
                        for sub in st.OBJECT_SUBDIRS:
                            (objdir / sub).mkdir(exist_ok=True)
                        rep.objects[next((k for k, v in plan.objects.items() if v == objdir), it.obj)] = objdir
                    elif it.kind in RESULT_KINDS:
                        for sub in st.OBJECT_SUBDIRS:              # <objeto>/stacked|processed/x
                            (final.parents[1] / sub).mkdir(exist_ok=True)
                if plan.move and not moved:
                    if verified:
                        try:
                            os.remove(src)
                            rep.deleted += 1
                            rep.removed_paths.append(src)
                            deleted_dirs.add(src.parent)
                        except OSError as exc:
                            rep.kept += 1
                            rep.errors.append((str(src), tr("no se pudo borrar del origen: {e}",
                                                            "could not delete from the source: {e}", e=exc)))
                    else:
                        rep.kept += 1
            except _Cancel:
                raise
            except OSError as exc:
                rep.errors.append((str(src), str(exc)))
                if plan.move and not moved:
                    rep.kept += 1
            prog.done_files += 1
            tick()
    except _Cancel:
        rep.cancelled = True
    if plan.move and deleted_dirs:
        rep.dirs_removed = _clean_empty_dirs(deleted_dirs, roots)
    if rep.copied or rep.skipped:
        _update_catalog(plan, rep)
    rep.elapsed = time.monotonic() - t0
    prog.elapsed = rep.elapsed
    progress(prog)
    return rep


def _update_catalog(plan: ImportPlan, rep: ImportReport) -> None:
    """Recuerda el tubo/reductor confirmados y pone al día el índice de la librería (nunca es imprescindible).

    Solo se releen las sesiones tocadas; la librería entera, únicamente si todavía no había índice."""
    import sqlite3
    from .catalog import Catalog, session_folder
    catalog = Catalog(plan.base)
    indexed = catalog.exists
    try:
        names, noted = catalog.aliases(), {p.casefold() for p in catalog.alias_folders()}
        for folder, ident in plan.idents.items():          # de qué objeto es cada carpeta con alias
            if not folder.is_dir():
                continue
            rel = folder.relative_to(plan.base).as_posix()
            if ident not in names and object_names.is_auto(ident, folder.name):
                catalog.set_alias(ident, folder.name)          # nombre de catálogo: se recuerda como alias
                names[ident] = folder.name
            aliased = names.get(ident, "").casefold() == folder.name.casefold()
            if aliased or rel.casefold() in noted:
                catalog.set_alias_folder(rel, ident if aliased else None)
        created = {s.camera for s in plan.segments if s.new}
        for camera in list(created):                          # dos focales con el mismo tubo: no se recuerda
            mine = [g for g in plan.trains if g.camera == camera and g.focal]
            if len(mine) > 1 and len({g.choice for g in mine}) == 1:
                created.discard(camera)
        for g in plan.trains:
            if g.choice and g.camera in created:              # en una existente no se preguntó el equipo
                catalog.remember(g.camera, g.focal, *g.choice)
        for seg in plan.segments:
            folder = plan.session_dir(seg)
            if seg.new and folder.is_dir():                   # el nombre es libre: se apunta el telescopio
                catalog.set_session_scope(folder.relative_to(plan.base).as_posix(), seg.telescope)
        if indexed:
            touched = {session_folder(plan.base, p) for p in rep.new_paths + rep.removed_paths}
            catalog.update_sessions(sorted(touched - {None}))
        else:
            catalog.refresh()
    except (OSError, sqlite3.Error) as exc:
        rep.errors.append((str(catalog.path), str(exc)))
