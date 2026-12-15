"""
object_names.py
===============

**Nombre de catálogo de un objeto** (``M33`` → ``M33 [Galaxia del Triángulo]`` / ``M33 [Triangulum Galaxy]``). Sin Qt.

El catálogo (``data/deep_sky_catalog.json``: Messier y Caldwell completos más NGC, IC, Sharpless, Barnard… con nombre
popular, 344 objetos) viene de Astro Gallery y va dentro de la app, sin descarga. Cada objeto trae su nombre en español
y en inglés; el que se usa es el del idioma de la interfaz.

Es un **alias** más (``aliases.py``): al importar, la carpeta nueva de un objeto de catálogo lleva ese nombre, y al
Actualizar la app ofrece renombrar las carpetas que aún se llaman solo ``M33`` (o que llevan el nombre en el otro
idioma). Un alias escrito por el usuario nunca se toca. Se desactiva con el ajuste ``object_names``
(activado si no está guardado).
"""

from __future__ import annotations

import json
import re
from typing import Optional

from . import RESOURCE_DIR, i18n

SETTING = "object_names"
CATALOG_PATH = RESOURCE_DIR / "data" / "deep_sky_catalog.json"
ENABLED = True                      # lo fija ``main.apply_preferences`` desde el ajuste
LANGUAGES = ("es", "en")
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_KEY_JUNK = re.compile(r"[\s_\-\.]+")

_index: Optional[dict] = None


def enabled(settings: dict) -> bool:
    return bool(settings.get(SETTING, True))


def _key(code: str) -> str:
    return _KEY_JUNK.sub("", str(code)).casefold()


def _load() -> dict:
    """Índice ``designación sin espacios ni mayúsculas → entrada`` (código principal y otras designaciones)."""
    global _index
    if _index is None:
        index: dict = {}
        try:
            entries = json.loads(CATALOG_PATH.read_text(encoding="utf-8")).get("objects", [])
        except (OSError, ValueError):
            entries = []
        for entry in entries:
            for code in (entry.get("code"), *entry.get("aliases", [])):
                if code:
                    index.setdefault(_key(code), entry)
        _index = index
    return _index


def lookup(ident: Optional[str]) -> Optional[dict]:
    """La entrada de catálogo de un ID de objeto (``M33``, ``NGC7000``, ``Sh2-101``, ``C20``…), o ``None``."""
    return _load().get(_key(ident)) if ident else None


def catalog_name(ident: Optional[str], lang: Optional[str] = None) -> Optional[str]:
    entry = lookup(ident)
    if entry is None:
        return None
    return entry.get(lang or i18n.language()) or entry.get("en")


def _folder_safe(text: str) -> str:
    return re.sub(r"\s+", " ", _INVALID.sub("'", text)).strip()


def display_name(ident: Optional[str], lang: Optional[str] = None) -> Optional[str]:
    """``M33 [Triangulum Galaxy]`` (nombre válido de carpeta); ``None`` si el objeto no está en el catálogo."""
    name = catalog_name(ident, lang)
    if not name or not ident:
        return None
    text = f"{ident} [{_folder_safe(name)}]"
    return text if len(text) <= 80 else None


def auto_name(ident: Optional[str]) -> Optional[str]:
    """El nombre que la app pone sola a la carpeta de ``ident`` (idioma actual), o ``None`` si el ajuste está apagado."""
    return display_name(ident) if ENABLED else None


def is_auto(ident: Optional[str], name: Optional[str]) -> bool:
    """¿``name`` es un nombre puesto por la app (en cualquiera de los dos idiomas) para ``ident``?"""
    if not ident or not name:
        return False
    low = name.casefold()
    return any((display_name(ident, lang) or "").casefold() == low for lang in LANGUAGES)
