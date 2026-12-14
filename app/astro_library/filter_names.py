"""Nombre canónico del filtro de una toma (núcleo, sin Qt).

**Única** función que decide con qué nombre se agrupa una toma por filtro:
``canonical_filter_name(FILTER)``. De ella salen ``FrameInfo.filter_name`` y, por tanto,
la tabla resumen, el desplegable de filtros, los conteos, las carpetas ``organized/<FILTRO>/``,
los grupos y umbrales por filtro del panel de rechazo y el caché. No dupliques esta lógica:
si algo agrupa por filtro, que use ``filter_name`` (o llame a esta función).

Reglas (comparando con ``equipment.normalize``: mayúsculas, sin acentos/espacios/guiones/puntos):

1. Vacío o "sin filtro" → ``OSC``.
2. Asignación confirmada por el usuario (``FilterSettings``) a un filtro genérico de canal →
   su nombre corto; a un filtro del usuario → el nombre de ese filtro.
3. Alias exacto de un filtro del usuario (``data/user_filters.json``) → su primer alias limpio
   (así sus variantes se agrupan juntas).
4. Alias exacto de un **producto** de ``filters.json`` (L-eXtreme, ZWO Ha 7nm, ANTQUAD…) → se queda como
   está (limpio). Nunca se funde un multibanda o un producto concreto con un genérico.
5. Alias exacto de un **genérico de canal** → nombre corto estándar: L, R, G, B, Ha, OIII, SII, Hb, NII
   ("Blue" → B, "Hydrogen-alpha" → Ha, "Sulphur II" → SII, "O3" → OIII, "Luminance" → L…).
6. Si no, el nombre limpio tal cual (pasa por el diálogo de confirmación si el perfil del filtro está activo).

Solo coincidencias **exactas** de alias: "L-eXtreme", "L-Pro" o "Ha 7nm" nunca se convierten en L o Ha.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from .i18n import ERR_HEADER

OSC_FILTER_NAME = "OSC"

# Id de filtros.json (genéricos de canal) → nombre corto canónico
CANONICAL_BY_ID = {
    "lum": "L", "rgb_r": "R", "rgb_g": "G", "rgb_b": "B",
    "nb_ha": "Ha", "nb_oiii": "OIII", "nb_sii": "SII", "nb_hb": "Hb", "nb_nii": "NII",
}
CANONICAL_NAMES = frozenset(CANONICAL_BY_ID.values())

# Valores de FILTER que se consideran "sin filtro" -> OSC
NO_FILTER_VALUES = {
    "", "none", "nofilter", "no filter", "no_filter", "no-filter",
    "n/a", "na", "null", "unknown", "empty",
}

# Caracteres no válidos para nombres de carpeta en Windows / macOS
_INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean_filter_name(raw) -> str:
    """Limpia el valor de FILTER para que sea un nombre de carpeta válido (sin unificar alias)."""
    if raw is None:
        return OSC_FILTER_NAME
    text = str(raw).strip().strip("'\"").strip()
    if text.lower() in NO_FILTER_VALUES:
        return OSC_FILTER_NAME
    text = _INVALID_FS_CHARS.sub("-", text)
    text = re.sub(r"\s+", "_", text)          # espacios internos -> _
    text = re.sub(r"[-_]{2,}", "-", text)
    text = text.strip(" ._-")                  # Windows no admite punto/espacio final
    if not text or text.lower() in NO_FILTER_VALUES:
        return OSC_FILTER_NAME
    return text[:64]


class _AliasIndex:
    """Índice ``clave normalizada → nombre`` construido de la base de filtros (se rehace si cambia)."""

    def __init__(self, db):
        from .equipment import normalize
        self.source = db.filters                 # lista que EquipmentDB rehace al añadir filtros del usuario
        self.user: dict[str, str] = {}
        self.product: set[str] = set()
        self.generic: dict[str, str] = {}
        self.by_id: dict[str, str] = {}
        for f in db.filters:
            aliases = [a for a in f.get("aliases", []) if normalize(a)]
            fid = f.get("id")
            if f.get("user"):
                name = clean_filter_name(aliases[0] if aliases else f.get("name"))
                self.by_id[fid] = name
                for a in aliases:
                    self.user.setdefault(normalize(a), name)
            elif f.get("generic"):
                canon = CANONICAL_BY_ID.get(fid)
                if canon is None:
                    continue
                self.by_id[fid] = canon
                for a in aliases:
                    self.generic.setdefault(normalize(a), canon)
            else:
                self.product.update(normalize(a) for a in aliases)
        # Los nombres cortos siempre se reconocen a sí mismos aunque falte filters.json
        for canon in CANONICAL_NAMES:
            self.generic.setdefault(normalize(canon), canon)


_INDEX: Optional[_AliasIndex] = None


def _index() -> Optional[_AliasIndex]:
    global _INDEX
    try:
        from .equipment import get_db
        db = get_db()
    except Exception:  # noqa: BLE001 - sin base de datos se usa solo el nombre limpio
        return None
    if _INDEX is None or _INDEX.source is not db.filters:
        _INDEX = _AliasIndex(db)
    return _INDEX


def canonical_filter_name(raw, filter_settings=None) -> str:
    """Nombre con el que se agrupa una toma por filtro (ver docstring del módulo)."""
    clean = clean_filter_name(raw)
    if clean == OSC_FILTER_NAME:
        return clean
    idx = _index()
    if idx is None:
        return clean
    from .equipment import normalize, get_filter_settings
    key = normalize(raw)
    fs = filter_settings if filter_settings is not None else get_filter_settings()
    try:
        assigned = fs.assigned_id(raw)
    except Exception:  # noqa: BLE001
        assigned = None
    if assigned and assigned in idx.by_id:
        return idx.by_id[assigned]
    if key in idx.user:
        return idx.user[key]
    if key in idx.product:
        return clean
    return idx.generic.get(key, clean)


def refresh_filter_names(frames: Iterable) -> dict[str, str]:
    """Recalcula ``filter_name`` de las tomas (tras confirmar o crear filtros).

    Devuelve ``{nombre anterior: nombre nuevo}`` de lo que cambió. No toca las tomas con
    error de lectura del header.
    """
    changed: dict[str, str] = {}
    for f in frames:
        if (getattr(f, "error", None) or "").startswith(ERR_HEADER):
            continue
        new = canonical_filter_name(getattr(f, "folder_filter", None) or getattr(f, "filter_raw", None))
        if new != f.filter_name:
            changed[f.filter_name] = new
            f.filter_name = new
    return changed


def canonical_key_map(names: Iterable[str]) -> dict[str, str]:
    """``{nombre guardado: nombre canónico}`` para migrar claves por filtro (overrides de umbrales)."""
    return {n: canonical_filter_name(n) for n in names}
