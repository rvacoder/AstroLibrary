"""
equipment.py
============

Datos del equipo para el panel de rechazo. Sin Qt.

* Carga ``data/filters.json`` y ``data/cameras.json`` (estáticos, sin internet).
* Resuelve FILTER / INSTRUME contra esas tablas.
* Construye un ``EquipmentProfile`` por filtro con todo lo que se puede deducir
  del equipo: escala ″/px, muestreo, longitud de onda efectiva, FWHM esperado
  (seeing + guiado + difracción + pixel), ruido de lectura y ganancia.
* Filtros del usuario en ``data/user_filters.json`` (creados desde el diálogo de
  confirmación; ``filters.json`` nunca se modifica) y ``FilterSettings``: si el
  perfil del filtro se usa (opcional, desactivado por defecto) y las asignaciones
  FILTER del header → filtro confirmadas por el usuario.

Prioridad de cada dato: **manual (Avanzada) > header > tabla > valor por defecto**.
Cada valor guarda su origen para mostrarlo en la UI.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import RESOURCE_DIR, USER_DIR, i18n
from .i18n import join_and, tr

DATA_DIR = RESOURCE_DIR / "data"
FILTERS_PATH = DATA_DIR / "filters.json"
CAMERAS_PATH = DATA_DIR / "cameras.json"
TELESCOPES_PATH = DATA_DIR / "telescopes.json"
USER_FILTERS_PATH = USER_DIR / "data" / "user_filters.json"

# Asignación especial: "Omitir / usar valores genéricos" (el filtro no aporta datos)
GENERIC_FILTER_ID = "__generic__"

ARCSEC_PER_RAD = 206264.8

# Valores por defecto (editables en la pestaña Avanzada)
DEFAULT_SEEING_ARCSEC = 3.0      # FWHM del seeing típico a 500 nm (sitio amateur medio)
DEFAULT_GUIDE_RMS_ARCSEC = 0.8   # error de guiado/seguimiento típico (RMS total)
MEASURE_FLOOR_PX = 2.0         # FWHM mínimo medible (2×HFR) en px del análisis; ver measure_floor_arcsec
SHORT_FOCAL_MM = 400.0         # por debajo: objetivo / focal corta (el FWHM lo marca la óptica)
SEEING_REF_NM = 500.0

# Longitud de onda efectiva por canal / tipo cuando el filtro no da bandas
_CHANNEL_NM = {"L": 550.0, "R": 640.0, "G": 530.0, "B": 450.0, "Ha": 656.3, "OIII": 500.7,
               "SII": 672.0, "Hb": 486.1, "NII": 658.3}
_DEFAULT_NM = 550.0

FILTER_TYPES = ("sin_filtro", "banda_ancha", "antipolucion_banda_ancha", "multibanda", "banda_estrecha")


def filter_display_name(entry: dict) -> str:
    """Nombre visible de un filtro de la base: ``name_en`` en inglés si existe (genéricos), si no ``name``."""
    if i18n.is_english() and entry.get("name_en"):
        return entry["name_en"]
    return entry.get("name") or entry.get("id") or ""


def filter_type_labels() -> dict[str, str]:
    """Nombre visible de cada tipo de filtro (claves = valores de ``type`` en filters.json)."""
    return {
        "sin_filtro": tr("Sin filtro", "No filter"),
        "banda_ancha": tr("Banda ancha", "Broadband"),
        "antipolucion_banda_ancha": tr("Antipolución", "Light pollution"),
        "multibanda": tr("Multibanda", "Multiband"),
        "banda_estrecha": tr("Banda estrecha", "Narrowband"),
    }


def verification_labels() -> dict[str, str]:
    return {
        "verificado": tr("verificado", "verified"),
        "parcial": tr("parcial", "partial"),
        "por_verificar": tr("⚠ por verificar", "⚠ to be verified"),
        "regla": tr("genérico", "generic"),
        "usuario": tr("creado por ti", "created by you"),
    }


# --------------------------------------------------------------------------- #
# Base de datos
# --------------------------------------------------------------------------- #

_GREEK = {"α": "ALPHA", "β": "BETA", "Α": "ALPHA", "Β": "BETA"}


def normalize(text) -> str:
    """Mayúsculas, sin acentos, sin espacios / guiones / guiones bajos / puntos.

    «Hidrógeno-alfa» → ``HIDROGENOALFA``, «Hα» → ``HALPHA``. Es la clave única con la que se comparan
    los nombres FILTER (alias de ``filters.json``, asignaciones confirmadas y ``filter_names``).
    """
    if text is None:
        return ""
    t = str(text)
    for k, v in _GREEK.items():
        t = t.replace(k, v)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).upper()
    return re.sub(r"[\s\-_./]+", "", t)


def _normalize_instrume(text) -> str:
    t = str(text or "")
    t = re.sub(r"\(.*?\)", "", t)                        # "(ASCOM)"
    t = re.sub(r"\bcamera\b", "", t, flags=re.IGNORECASE)
    return normalize(t)


class EquipmentDB:
    """Tablas de filtros y cámaras. Si faltan los JSON la app sigue funcionando."""

    def __init__(self, filters_path: Path = FILTERS_PATH, cameras_path: Path = CAMERAS_PATH,
                 user_filters_path: Optional[Path] = USER_FILTERS_PATH):
        self.errors: list[str] = []
        self.filters_doc = self._load(filters_path)
        self.cameras_doc = self._load(cameras_path)
        self.user_filters_path = Path(user_filters_path) if user_filters_path else None
        self.builtin_filters: list[dict] = list(self.filters_doc.get("filters", []))
        self.user_filters: list[dict] = self._load_user_filters()
        self.cameras: list[dict] = list(self.cameras_doc.get("cameras", []))
        self._camera_by_id = {c.get("id"): c for c in self.cameras}
        self._rebuild_filters()

    def _load(self, path: Path) -> dict:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as exc:
            self.errors.append(tr("No se pudo leer {name}: {exc}", "Could not read {name}: {exc}", name=Path(path).name, exc=exc))
            return {}

    # ---------------------------------------------------- filtros del usuario #
    def _load_user_filters(self) -> list[dict]:
        """``data/user_filters.json`` (opcional; si no existe no es un error)."""
        p = self.user_filters_path
        if p is None or not p.exists():
            return []
        doc = self._load(p)
        out = []
        for e in doc.get("filters", []):
            if isinstance(e, dict) and e.get("id"):
                e = dict(e)
                e["user"] = True
                e["generic"] = False
                e.setdefault("verification", "usuario")
                out.append(e)
        return out

    def _rebuild_filters(self) -> None:
        # Los del usuario van primero: sus alias ganan a los de la tabla
        self.filters: list[dict] = self.user_filters + self.builtin_filters
        self._filter_by_id = {f.get("id"): f for f in self.filters}

    def add_user_filter(self, entry: dict) -> dict:
        """Añade (o reemplaza por id) un filtro del usuario y lo guarda en ``user_filters.json``.

        Devuelve la entrada guardada. Lanza ``OSError`` si no se puede escribir.
        """
        e = dict(entry)
        base = "user_" + (re.sub(r"[^a-z0-9]+", "_", str(e.get("name") or "filtro").lower()).strip("_") or "filtro")
        fid = e.get("id") or base
        taken = {f.get("id") for f in self.builtin_filters} | {f.get("id") for f in self.user_filters
                                                               if f.get("id") != e.get("id")}
        n = 2
        while fid in taken:
            fid = f"{base}_{n}"
            n += 1
        e.update(id=fid, user=True, generic=False, manufacturer=e.get("manufacturer") or None)
        e.setdefault("verification", "usuario")
        bands = e.get("bands") or []
        widths = [b.get("fwhm_nm") for b in bands]
        e["total_bandwidth_nm"] = (round(sum(widths), 2) if bands and all(w for w in widths) else None)
        users = [f for f in self.user_filters if f.get("id") != fid] + [e]
        self._write_user_filters(users)
        self.user_filters = users
        self._rebuild_filters()
        return e

    def _write_user_filters(self, entries: list[dict]) -> None:
        if self.user_filters_path is None:
            raise OSError(tr("Sin ruta para user_filters.json", "No path for user_filters.json"))
        clean = [{k: v for k, v in f.items() if k not in ("user", "generic")} for f in entries]
        doc = {"schema_version": "1.0",
               # i18n: off  (dato del archivo, no de la interfaz)
               "description": "Filtros creados por el usuario en Astro Library (mismo esquema que filters.json). "
                              "filters.json no se modifica.",
               # i18n: on
               "filters": clean}
        self.user_filters_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.user_filters_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.user_filters_path)

    def filter_by_id(self, fid: Optional[str]) -> Optional[dict]:
        return self._filter_by_id.get(fid)

    def camera_by_id(self, cid: Optional[str]) -> Optional[dict]:
        return self._camera_by_id.get(cid)

    # ------------------------------------------------------------ matching #
    @staticmethod
    def _best(entries: list[dict], key: str, alias_lists) -> Optional[dict]:
        """Coincidencia exacta de alias; si no, el alias más largo (≥3) contenido en ``key``."""
        if not key:
            return None
        for e, aliases in zip(entries, alias_lists):
            if key in aliases:
                return e
        best, best_len = None, 0
        for e, aliases in zip(entries, alias_lists):
            for a in aliases:
                if len(a) >= 3 and a in key and len(a) > best_len:
                    best, best_len = e, len(a)
        return best

    def match_filter(self, raw: Optional[str], instrume: Optional[str] = None) -> tuple[Optional[dict], str]:
        """Devuelve (entrada, cómo se encontró)."""
        key = normalize(raw)
        if not key:
            return self.filter_by_id("none"), tr("FILTER vacío → sin filtro", "empty FILTER → no filter")
        inst = _normalize_instrume(instrume)
        if "SEESTAR" in inst:
            if key in ("LP",):
                return self.filter_by_id("seestar_lp"), tr("regla Seestar", "Seestar rule")
            if key in ("IRCUT", "IR", "UVIRCUT"):
                return self.filter_by_id("seestar_ircut"), tr("regla Seestar", "Seestar rule")
        products = [f for f in self.filters if not f.get("generic")]
        generics = [f for f in self.filters if f.get("generic")]
        for group, how in ((products, tr("producto", "product")), (generics, tr("genérico", "generic"))):
            e = self._best(group, key, [[normalize(a) for a in f.get("aliases", [])] for f in group])
            if e is not None:
                return e, tr("alias ({how})", "alias ({how})", how=how)
        return None, tr("sin coincidencia", "no match")

    def exact_filter(self, raw: Optional[str]) -> Optional[dict]:
        """Entrada cuyo alias normalizado coincide exactamente con ``raw`` (productos antes que genéricos)."""
        key = normalize(raw)
        if not key:
            return None
        for group in ([f for f in self.filters if not f.get("generic")], [f for f in self.filters if f.get("generic")]):
            for f in group:
                if key in (normalize(a) for a in f.get("aliases", [])):
                    return f
        return None

    def match_camera(self, instrume: Optional[str], is_osc: Optional[bool] = None) -> tuple[Optional[dict], str]:
        key = _normalize_instrume(instrume)
        if not key:
            return None, tr("sin INSTRUME", "no INSTRUME")
        alias_lists = [[_normalize_instrume(a) for a in c.get("aliases", []) + c.get("aliases_seen_in_headers", [])]
                       for c in self.cameras]
        exact = [c for c, al in zip(self.cameras, alias_lists) if key in al]
        if exact:
            if len(exact) > 1 and is_osc is not None:   # Atik mono/color: desempatar con BAYERPAT
                want = "osc" if is_osc else "mono"
                exact = [c for c in exact if c.get("color") == want] or exact
            return exact[0], tr("alias exacto", "exact alias")
        e = self._best(self.cameras, key, alias_lists)
        if e is not None:
            return e, tr("alias contenido", "contained alias")
        return None, tr("sin coincidencia", "no match")


def telescope_catalog(path: Path = TELESCOPES_PATH) -> list[tuple[str, Optional[float]]]:
    """``[(«Marca – Modelo», focal en mm | None)]`` de ``data/telescopes.json``; lista vacía si falta o está mal."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))["telescopes"]
        return [(f"{r['brand']} – {r['model']}", r.get("focal_mm")) for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def short_name(name: str, brands: Optional[list] = None) -> str:
    """Nombre del telescopio / lente abreviado, para proponerlo en la carpeta de una sesión nueva:
    ``William Optics – RedCat 51`` → ``WORedCat51``. La marca de varias palabras queda en sus iniciales, la de una se
    conserva (sin guiones: ``SkyWatcher``) y el modelo va sin espacios ni signos (el punto decimal se queda:
    ``0.8x``) ni las aclaraciones entre paréntesis. Sin «–», la marca solo se reconoce si está en el catálogo."""
    text = re.sub(r"\([^()]*\)?", " ", str(name or "")).strip()
    parts = re.split(r"\s*[–—]\s*|\s+-\s+", text, maxsplit=1)
    brand, model = parts if len(parts) == 2 else ("", text)
    if len(parts) != 2:
        if brands is None:
            brands = {label.split(" – ")[0] for label, _focal in telescope_catalog()}
        for known in sorted(brands, key=len, reverse=True):
            words = r"[\s\-]+".join(map(re.escape, re.split(r"[\s\-]+", known)))
            match = re.match(words + r"(?=\s|$)", text, re.IGNORECASE)
            if match and text[match.end():].strip():
                brand, model = known, text[match.end():]
                break
    def clean(part: str) -> str:
        plain = unicodedata.normalize("NFKD", part).encode("ascii", "ignore").decode()
        return re.sub(r"[^A-Za-z0-9.]+", "", re.sub(r"(?<!\d)\.|\.(?!\d)", "", plain))

    words = brand.split()
    brand = "".join(w[0].upper() for w in words) if len(words) > 1 else brand
    model = re.sub(r"\bf/(?=\d)", "f", model)
    model = "-".join(map(clean, model.split("/")))                 # «II / III» → «II-III»
    return (clean(brand) + model).strip(".-")[:48]


_DB: Optional[EquipmentDB] = None


def get_db() -> EquipmentDB:
    global _DB
    if _DB is None:
        _DB = EquipmentDB()
    return _DB


# --------------------------------------------------------------------------- #
# Uso del perfil del filtro y asignaciones confirmadas por el usuario
# --------------------------------------------------------------------------- #

@dataclass
class FilterSettings:
    """Se guarda en ``astro_library_settings.json`` → ``"filter_profile"``.

    * ``use_filter``: si los límites usan el perfil del filtro (λ, ancho de banda,
      tipo → fondo esperado). **Desactivado por defecto**: valores genéricos.
    * ``assignments``: ``{FILTER normalizado: {"id": id de filtro | GENERIC_FILTER_ID, "raw": texto}}``.
    """
    use_filter: bool = False
    assignments: dict = field(default_factory=dict)

    @staticmethod
    def key(raw) -> str:
        return normalize(raw)

    def assigned_id(self, raw) -> Optional[str]:
        a = self.assignments.get(self.key(raw))
        return a.get("id") if isinstance(a, dict) else None

    def assign(self, raw, filter_id: str) -> None:
        self.assignments[self.key(raw)] = {"id": filter_id, "raw": "" if raw is None else str(raw)}

    def to_dict(self) -> dict:
        return {"enabled": bool(self.use_filter), "assignments": self.assignments}

    @classmethod
    def from_dict(cls, d) -> "FilterSettings":
        if not isinstance(d, dict):
            return cls()
        asg = {}
        for k, v in (d.get("assignments") or {}).items():
            if isinstance(v, dict) and v.get("id"):
                raw = str(v.get("raw", k))
                asg[cls.key(raw) or str(k)] = {"id": str(v["id"]), "raw": raw}
            elif isinstance(v, str) and v:
                asg[cls.key(k) or str(k)] = {"id": v, "raw": str(k)}
        return cls(use_filter=bool(d.get("enabled", False)), assignments=asg)


_FILTER_SETTINGS = FilterSettings()


def get_filter_settings() -> FilterSettings:
    """Configuración global (una por app; la UI la carga al arrancar y la guarda al cambiar)."""
    return _FILTER_SETTINGS


def set_filter_settings(fs: FilterSettings) -> None:
    global _FILTER_SETTINGS
    _FILTER_SETTINGS = fs


# --------------------------------------------------------------------------- #
# Perfil del equipo por filtro
# --------------------------------------------------------------------------- #

@dataclass
class Value:
    """Un dato del equipo con su origen (header / tabla / manual / defecto / calculado)."""
    value: Optional[float]
    origin: str = ""

    def __bool__(self) -> bool:
        return self.value is not None


@dataclass
class EquipmentProfile:
    filter_name: str
    n_frames: int = 0
    filter_raw: Optional[str] = None
    filter_entry: Optional[dict] = None
    filter_how: str = ""
    filter_used: bool = True              # False = análisis por filtro desactivado u omitido (genérico)
    camera_entry: Optional[dict] = None
    camera_how: str = ""
    instrume: Optional[str] = None
    telescope: Optional[str] = None
    is_osc: bool = False
    binning: int = 1
    focal_mm: Value = field(default_factory=lambda: Value(None))
    pixel_um: Value = field(default_factory=lambda: Value(None))       # pixel efectivo de la imagen
    aperture_mm: Value = field(default_factory=lambda: Value(None))
    e_per_adu: Value = field(default_factory=lambda: Value(None))
    read_noise_e: Value = field(default_factory=lambda: Value(None))
    full_well_e: Value = field(default_factory=lambda: Value(None))
    gain_setting: Optional[float] = None
    seeing_arcsec: float = DEFAULT_SEEING_ARCSEC
    guide_rms_arcsec: float = DEFAULT_GUIDE_RMS_ARCSEC
    wavelength_nm: Value = field(default_factory=lambda: Value(_DEFAULT_NM))
    warnings: list[str] = field(default_factory=list)
    scale_warning: Optional[str] = None     # aviso «Falta focal / pixel» (también en warnings)
    filter_skipped: bool = False            # el usuario eligió «valores genéricos» para este FILTER

    # ----------------------------------------------------------- derivados #
    @property
    def filter_type(self) -> str:
        return (self.filter_entry or {}).get("type") or ("sin_filtro" if self.is_osc else "banda_ancha")

    @property
    def filter_type_label(self) -> str:
        return filter_type_labels().get(self.filter_type, self.filter_type)

    @property
    def bandwidth_nm(self) -> Optional[float]:
        bw = (self.filter_entry or {}).get("total_bandwidth_nm")
        return float(bw) if bw else None

    @property
    def scale(self) -> Optional[float]:
        """″ por pixel del sensor (con el binning de la imagen)."""
        if self.focal_mm.value and self.pixel_um.value:
            return ARCSEC_PER_RAD * self.pixel_um.value * 1e-3 / self.focal_mm.value
        return None

    @property
    def analysis_px_factor(self) -> float:
        """El análisis de OSC se hace en superpíxeles 2×2."""
        return 2.0 if self.is_osc else 1.0

    @property
    def seeing_at_lambda(self) -> float:
        """El seeing escala con λ^-0.2 (Kolmogorov)."""
        lam = self.wavelength_nm.value or _DEFAULT_NM
        return self.seeing_arcsec * (lam / SEEING_REF_NM) ** -0.2

    @property
    def diffraction_arcsec(self) -> Optional[float]:
        """FWHM del disco de Airy: 1.025 λ / D."""
        if not self.aperture_mm.value:
            return None
        lam = self.wavelength_nm.value or _DEFAULT_NM
        return 1.025 * lam * 1e-9 / (self.aperture_mm.value * 1e-3) * ARCSEC_PER_RAD

    @property
    def f_ratio(self) -> Optional[float]:
        if self.focal_mm.value and self.aperture_mm.value:
            return self.focal_mm.value / self.aperture_mm.value
        return None

    def fwhm_terms(self) -> dict[str, float]:
        """Contribuciones (en ″) al FWHM esperado, sumadas en cuadratura."""
        terms = {"seeing": self.seeing_at_lambda,
                 tr("guiado", "guiding"): 2.3548 * self.guide_rms_arcsec}
        d = self.diffraction_arcsec
        if d:
            terms[tr("difracción", "diffraction")] = d
        if self.scale:
            # Un pixel de ancho p añade una varianza p²/12 → 0.68·p en FWHM
            terms["pixel"] = 0.68 * self.scale * self.analysis_px_factor
        return terms

    @property
    def physical_fwhm_arcsec(self) -> float:
        """FWHM físico esperado: seeing, guiado, difracción y pixel en cuadratura."""
        return math.sqrt(sum(v * v for v in self.fwhm_terms().values()))

    @property
    def measure_floor_arcsec(self) -> Optional[float]:
        """FWHM mínimo que puede **medir** el análisis (2×HFR de estrellas pixeladas).

        Con focales cortas (objetivos fotográficos, 4-7″/px) el FWHM físico cae por
        debajo de 2 px y la medida no baja de ~2 px: sin este suelo el límite en ″
        rechazaba todas las tomas (M 50: 7.33″ frente a ~12″ medidos en el centro).
        En equipos bien muestreados (IC342: 3.63″ frente a 3.67″) no cambia nada.
        """
        if not self.scale:
            return None
        return MEASURE_FLOOR_PX * self.scale * self.analysis_px_factor

    @property
    def expected_fwhm_arcsec(self) -> float:
        """FWHM esperado para los límites: el físico, o el suelo de medida si es mayor."""
        phys = self.physical_fwhm_arcsec
        floor = self.measure_floor_arcsec
        return max(phys, floor) if floor else phys

    @property
    def floor_applies(self) -> bool:
        floor = self.measure_floor_arcsec
        return bool(floor and floor > self.physical_fwhm_arcsec)

    @property
    def expected_fwhm_px(self) -> Optional[float]:
        """En píxeles del sensor (mismas unidades que FrameInfo.fwhm)."""
        return self.expected_fwhm_arcsec / self.scale if self.scale else None

    @property
    def px_per_fwhm(self) -> Optional[float]:
        """Muestreo **físico** en las unidades del análisis (superpíxeles en OSC)."""
        if not self.scale:
            return None
        return self.physical_fwhm_arcsec / self.scale / self.analysis_px_factor

    @property
    def short_focal(self) -> bool:
        """Objetivo / focal corta o muy submuestreado: el FWHM real lo marca la óptica."""
        f = self.focal_mm.value
        n = self.px_per_fwhm
        return bool((f and f < SHORT_FOCAL_MM) or (n is not None and n < 1.5))

    @property
    def sampling_label(self) -> str:
        n = self.px_per_fwhm
        if n is None:
            return tr("desconocido (falta focal o pixel)", "unknown (focal length or pixel size missing)")
        if n < 1.5:
            return tr("{n:.1f} px/FWHM · submuestreado", "{n:.1f} px/FWHM · undersampled", n=n)
        if n > 3.5:
            return tr("{n:.1f} px/FWHM · sobremuestreado", "{n:.1f} px/FWHM · oversampled", n=n)
        return tr("{n:.1f} px/FWHM · correcto", "{n:.1f} px/FWHM · correct", n=n)

    @property
    def read_noise_adu(self) -> Optional[float]:
        if self.read_noise_e.value and self.e_per_adu.value:
            return self.read_noise_e.value / self.e_per_adu.value
        return None

    @property
    def has_scale(self) -> bool:
        return self.scale is not None


def _most_common(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return Counter(vals).most_common(1)[0][0]


def _wavelength(entry: Optional[dict], is_osc: bool) -> Value:
    if not entry:
        return Value(_DEFAULT_NM, tr("por defecto (filtro desconocido)", "default (unknown filter)"))
    pts, weights = [], []
    for b in entry.get("bands", []):
        cwl = b.get("cwl_nm")
        rng = b.get("range_nm")
        if cwl is None and rng:
            cwl = 0.5 * (rng[0] + rng[1])
        if cwl is None:
            continue
        pts.append(float(cwl))
        weights.append(float(b.get("fwhm_nm") or 1.0))
    if pts:
        lam = sum(p * w for p, w in zip(pts, weights)) / sum(weights)
        return Value(round(lam, 1), tr("bandas de filters.json", "bands from filters.json"))
    ch = entry.get("channel")
    if ch in _CHANNEL_NM:
        return Value(_CHANNEL_NM[ch], tr("canal {ch}", "channel {ch}", ch=ch))
    return Value(_DEFAULT_NM, tr("banda ancha (550 nm)", "broadband (550 nm)"))


def build_profile(filter_name: str, frames: list, manual: Optional[dict] = None,
                  db: Optional[EquipmentDB] = None,
                  filter_settings: Optional[FilterSettings] = None) -> EquipmentProfile:
    """Perfil de equipo del grupo de tomas de un filtro.

    ``manual``: ``{"focal_mm", "pixel_um", "aperture_mm", "seeing_arcsec", "guide_rms_arcsec"}``
    (None = no fijado). El pixel manual es el **físico del sensor sin binning**.
    ``filter_settings`` (por defecto la global): si el perfil del filtro no se usa,
    el filtro no aporta nada (λ 550 nm, tipo genérico según OSC/mono).
    """
    db = db or get_db()
    fs = filter_settings or get_filter_settings()
    manual = manual or {}
    p = EquipmentProfile(filter_name=filter_name, n_frames=len(frames))
    p.seeing_arcsec = float(manual.get("seeing_arcsec") or DEFAULT_SEEING_ARCSEC)
    g = manual.get("guide_rms_arcsec")
    p.guide_rms_arcsec = float(g) if g is not None else DEFAULT_GUIDE_RMS_ARCSEC

    p.filter_raw = _most_common(getattr(f, "filter_raw", None) for f in frames)
    p.instrume = _most_common(getattr(f, "instrume", None) for f in frames)
    p.telescope = _most_common(getattr(f, "telescope", None) for f in frames)
    p.is_osc = bool(_most_common(f.bayer_pattern is not None for f in frames))
    p.binning = int(_most_common(getattr(f, "binning", 1) for f in frames) or 1)
    p.gain_setting = _most_common(getattr(f, "gain_setting", None) for f in frames)

    raw_for_match = p.filter_raw if p.filter_raw is not None else filter_name
    if not fs.use_filter:
        p.filter_used = False
        p.filter_entry, p.filter_how = None, tr("no usado (análisis por filtro desactivado)",
                                                "not used (per-filter analysis disabled)")
        p.wavelength_nm = Value(_DEFAULT_NM, tr("genérico (análisis por filtro desactivado)",
                                                "generic (per-filter analysis disabled)"))
    else:
        assigned = fs.assigned_id(raw_for_match)
        if assigned == GENERIC_FILTER_ID:
            p.filter_used = False
            p.filter_skipped = True
            p.filter_entry, p.filter_how = None, tr("omitido por ti (valores genéricos)", "skipped by you (generic values)")
        elif assigned and db.filter_by_id(assigned) is not None:
            p.filter_entry, p.filter_how = db.filter_by_id(assigned), tr("asignado por ti", "assigned by you")
        else:
            p.filter_entry, p.filter_how = db.match_filter(raw_for_match, p.instrume)
            if p.filter_entry is not None and p.filter_entry.get("user"):
                p.filter_how = tr("alias de tu filtro (user_filters.json)", "alias of your filter (user_filters.json)")
        p.wavelength_nm = (_wavelength(p.filter_entry, p.is_osc) if p.filter_used
                           else Value(_DEFAULT_NM, tr("genérico (filtro omitido)", "generic (filter skipped)")))
    p.camera_entry, p.camera_how = db.match_camera(p.instrume, p.is_osc)
    cam = p.camera_entry or {}

    # Focal
    focal_h = _most_common(getattr(f, "focal_mm", None) for f in frames)
    if manual.get("focal_mm"):
        p.focal_mm = Value(float(manual["focal_mm"]), "manual")
    elif focal_h:
        p.focal_mm = Value(focal_h, "header FOCALLEN")
    elif cam.get("integrated_focal_mm"):
        p.focal_mm = Value(float(cam["integrated_focal_mm"]), tr("cameras.json (focal integrada)", "cameras.json (built-in focal length)"))

    # Pixel efectivo (con binning)
    pix_h = _most_common(getattr(f, "pixel_um", None) for f in frames)
    pix_key = _most_common(getattr(f, "pixel_key", None) for f in frames)
    b = p.binning
    if manual.get("pixel_um"):
        p.pixel_um = Value(float(manual["pixel_um"]) * b, f"manual × bin {b}")   # i18n: ok (igual en inglés)
    elif pix_h and pix_key in ("XPIXSZ", "YPIXSZ"):
        p.pixel_um = Value(pix_h, tr("header XPIXSZ (ya incluye binning)", "header XPIXSZ (binning already included)"))
    elif pix_h:
        p.pixel_um = Value(pix_h * b, f"header {pix_key} × bin {b}")
    elif cam.get("pixel_um"):
        p.pixel_um = Value(float(cam["pixel_um"]) * b, f"cameras.json × bin {b}")

    # Apertura
    ap_h = _most_common(getattr(f, "aperture_mm", None) for f in frames)
    if manual.get("aperture_mm"):
        p.aperture_mm = Value(float(manual["aperture_mm"]), "manual")
    elif ap_h:
        p.aperture_mm = Value(ap_h, "header")

    # Ganancia y ruido de lectura
    egain = _most_common(getattr(f, "egain", None) for f in frames)
    ref = cam.get("reference_gain") or {}
    ref_match = (ref.get("gain") is not None and p.gain_setting is not None
                 and abs(float(ref["gain"]) - float(p.gain_setting)) < 0.5)
    if egain:
        p.e_per_adu = Value(egain, "header EGAIN")
    elif ref_match and ref.get("e_per_adu"):
        p.e_per_adu = Value(float(ref["e_per_adu"]), tr("cameras.json ({mode} ganancia {gain})", "cameras.json ({mode} gain {gain})",
                                                         mode=ref.get('mode', ''), gain=ref['gain']))
    rn = cam.get("read_noise_e") or {}
    if ref_match and ref.get("read_noise_e"):
        p.read_noise_e = Value(float(ref["read_noise_e"]), tr("cameras.json ({mode} ganancia {gain})", "cameras.json ({mode} gain {gain})",
                                                               mode=ref.get('mode', ''), gain=ref['gain']))
    elif rn.get("min") is not None:
        p.read_noise_e = Value(float(rn["min"]), tr("cameras.json (mínimo publicado)", "cameras.json (published minimum)"))
    if ref_match and ref.get("full_well_e"):
        p.full_well_e = Value(float(ref["full_well_e"]), tr("cameras.json (ganancia de referencia)", "cameras.json (reference gain)"))
    elif cam.get("full_well_e"):
        p.full_well_e = Value(float(cam["full_well_e"]), "cameras.json")

    # Avisos visibles
    if not p.has_scale:
        miss = [n for n, v in ((tr("focal", "focal length"), p.focal_mm),
                               (tr("tamaño de pixel", "pixel size"), p.pixel_um)) if not v]
        p.scale_warning = tr("Falta {what}: los límites de FWHM se evalúan en píxeles (relativos a la mediana). "
                             "Introdúcelos en Avanzada para trabajar en ″.",
                             "Missing {what}: FWHM limits are evaluated in pixels (relative to the median). "
                             "Enter them in Advanced to work in ″.", what=join_and(miss))
        p.warnings.append(p.scale_warning)
    if p.camera_entry is None and p.instrume:
        p.warnings.append(tr("Cámara '{cam}' no está en cameras.json.", "Camera '{cam}' is not in cameras.json.", cam=p.instrume))
    if p.filter_entry is None and p.filter_used:
        p.warnings.append(tr("Filtro '{f}' no está en filters.json ni asignado: se trata como banda ancha. "
                             "Asígnalo en Revisar filtros.",
                             "Filter '{f}' is not in filters.json nor assigned: treated as broadband. "
                             "Assign it in Review filters.", f=p.filter_raw or filter_name))
    n = p.px_per_fwhm
    if n is not None and n < 1.5:
        p.warnings.append(tr("Submuestreado: la excentricidad medida es más ruidosa; se tolera algo más.",
                             "Undersampled: the measured eccentricity is noisier; a bit more is tolerated."))
    if p.floor_applies:
        p.warnings.append(tr("FWHM esperado elevado al mínimo medible ({px:g} px = {floor:.1f}″): con esta escala "
                             "las estrellas no se pueden medir más finas que eso (físico {phys:.1f}″).",
                             "Expected FWHM raised to the measurable minimum ({px:g} px = {floor:.1f}″): at this "
                             "scale stars cannot be measured any finer (physical {phys:.1f}″).",
                             px=MEASURE_FLOOR_PX, floor=p.measure_floor_arcsec, phys=p.physical_fwhm_arcsec))
    return p


def ecc_sampling_allowance(profile: EquipmentProfile) -> float:
    """Excentricidad extra tolerada cuando hay pocos píxeles por FWHM.

    Con < 2 px/FWHM las estrellas se pixelan y la Ecc medida sube aunque sean
    redondas. Hasta +0.08 con 1 px/FWHM.
    """
    n = profile.px_per_fwhm
    if n is None:
        return 0.0
    return 0.08 * min(max((2.0 - n) / 1.0, 0.0), 1.0)
