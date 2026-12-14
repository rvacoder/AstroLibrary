"""
themes.py
=========

Temas de color (todos oscuros). Sin Qt.

Cada tema da los colores de la interfaz y los de las carpetas especiales del árbol. El usuario puede además
cambiar el color principal y el de cada carpeta (``CUSTOM_KEYS``). **«Rechazada» y ``rejected`` van siempre en
rojo**: no forma parte de ningún tema.
"""

from __future__ import annotations

import re

from .i18n import tr

DEFAULT = "default"
FOLDER_KEYS = ("flats", "stacked", "processed")
CUSTOM_KEYS = ("accent", *FOLDER_KEYS)
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

THEMES: dict = {
    DEFAULT: {                          # los colores de siempre
        "bg": "#121418", "panel": "#1a1d23", "panel2": "#22262e", "border": "#2e333d", "text": "#d6d9de",
        "muted": "#8a909b", "accent": "#4c8dff", "selection": "#2d4a80", "alt": "#1e2128", "pressed": "#2b3140",
        "disabled_text": "#555b66", "disabled_border": "#24282f", "primary_off": "#2a3550",
        "primary_off_text": "#7f8aa3", "drop": "#2f5d9e",
        "flats": "#7cc4ff", "stacked": "#a0a8ff", "processed": "#c9a6ff",
    },
    "forest": {                         # verdes y cafés
        "bg": "#151310", "panel": "#1f1c17", "panel2": "#2a251d", "border": "#3d3527", "text": "#e0dccf",
        "muted": "#9c937f", "accent": "#5f8f3e", "selection": "#44592c", "alt": "#24201a", "pressed": "#352f23",
        "disabled_text": "#655d4c", "disabled_border": "#2e291f", "primary_off": "#34422a",
        "primary_off_text": "#909a80", "drop": "#566f35",
        "flats": "#e0c068", "stacked": "#97c274", "processed": "#d09a6c",
    },
    "ocean": {                          # azul petróleo y turquesa
        "bg": "#0e1517", "panel": "#142023", "panel2": "#1b2b2f", "border": "#294045", "text": "#d5e2e4",
        "muted": "#85999d", "accent": "#148f88", "selection": "#1d5658", "alt": "#17262a", "pressed": "#23373c",
        "disabled_text": "#52666a", "disabled_border": "#1f3034", "primary_off": "#1b3f40",
        "primary_off_text": "#7a9a9a", "drop": "#1f6f70",
        "flats": "#6fd0ff", "stacked": "#58dcc0", "processed": "#f0a6ca",
    },
}


def names() -> dict:
    return {DEFAULT: tr("Azul (por defecto)", "Blue (default)"),
            "forest": tr("Bosque (verdes y cafés)", "Forest (greens and browns)"),
            "ocean": tr("Océano (turquesa)", "Ocean (teal)")}


def theme_id(settings: dict) -> str:
    value = settings.get("theme")
    return value if value in THEMES else DEFAULT


def custom_colors(settings: dict) -> dict:
    """Colores cambiados a mano (solo los válidos)."""
    raw = settings.get("theme_colors")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if k in CUSTOM_KEYS and isinstance(v, str) and _HEX.match(v)}


def colors(settings: dict) -> dict:
    """Colores con los que se pinta la app: el tema elegido más los cambios del usuario."""
    out = dict(THEMES[theme_id(settings)])
    out.update(custom_colors(settings))
    return out
