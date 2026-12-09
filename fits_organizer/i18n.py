"""
i18n.py
=======

Idiomas de la interfaz: español (``es``) e inglés (``en``). Sin Qt (lo usa también el núcleo).

Cada texto visible se escribe **en los dos idiomas en el mismo sitio** del código:

    tr("Abrir Carpeta Raíz", "Open Root Folder")
    tr("{n} tomas cargadas", "{n} frames loaded", n=len(frames))
    plural(n, "{n} toma", "{n} tomas", "{n} frame", "{n} frames")

Así no hay catálogos aparte que se desincronicen y no se puede olvidar la traducción (la firma
la exige). ``tests/test_i18n.py`` busca literales en español que no pasen por ``tr``.

Reglas:
- El idioma se fija al arrancar (``main.main``: ajuste ``language`` de ``fits_organizer_settings.json``
  o, la primera vez, el idioma del sistema; si no es es/en, inglés) y al cambiarlo en el selector.
- Nada traducido a nivel de módulo (se evaluaría una sola vez al importar): funciones o ``tr`` al usar.
- Lo que se guarda en disco (motivos de rechazo, errores) se guarda en forma estable y se traduce
  al mostrar (``rejection.reason_text``, ``error_text``).
"""

from __future__ import annotations

from typing import Optional

LANGUAGES = {"es": "Español", "en": "English"}   # cada idioma con su propio nombre (selector)
DEFAULT_LANGUAGE = "en"          # sistema en otro idioma → inglés
SOURCE_LANGUAGE = "es"           # idioma del código y de los datos antiguos

_lang = SOURCE_LANGUAGE


def language() -> str:
    return _lang


def set_language(code: Optional[str]) -> str:
    """Fija el idioma (``es`` / ``en``; otro valor → inglés). Devuelve el idioma aplicado."""
    global _lang
    _lang = normalize_language(code) or DEFAULT_LANGUAGE
    return _lang


def normalize_language(code: Optional[str]) -> Optional[str]:
    """``"es_ES"``, ``"es-419"``, ``"ES"`` → ``"es"``; ``None`` si no es un idioma de la app."""
    if not code:
        return None
    base = str(code).replace("-", "_").split("_")[0].strip().lower()
    return base if base in LANGUAGES else None


def language_for_system(system_name: Optional[str]) -> str:
    """Idioma del primer arranque según el del sistema (``QLocale.system().name()``): es/en, si no inglés."""
    return normalize_language(system_name) or DEFAULT_LANGUAGE


def is_english() -> bool:
    return _lang == "en"


def tr(es: str, en: str, **kw) -> str:
    """Texto en el idioma actual. Con argumentos, ``str.format`` después de elegir el idioma."""
    s = en if _lang == "en" else es
    return s.format(**kw) if kw else s


def plural(n: int, es_one: str, es_many: str, en_one: str, en_many: str, **kw) -> str:
    """Singular / plural según ``n`` (``{n}`` disponible en las plantillas)."""
    one = n == 1
    return tr(es_one if one else es_many, en_one if one else en_many, n=n, **kw)


def join_and(parts: list) -> str:
    """«a, b y c» / «a, b and c»."""
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + tr(" y ", " and ") + parts[-1]


# --------------------------------------------------------------------------- #
# Errores guardados (FrameInfo.error / JSON de sesión): prefijo estable en español
# --------------------------------------------------------------------------- #

ERR_HEADER = "Error leyendo header"        # no cambiar: se compara con startswith y está en JSON antiguos
ERR_ANALYSIS = "Error de análisis"
_ERROR_PREFIXES = {ERR_HEADER: "Error reading header", ERR_ANALYSIS: "Analysis error"}


def error_text(err: Optional[str]) -> str:
    """Error guardado → texto para mostrar (solo traduce el prefijo; el resto es el de la excepción)."""
    if not err:
        return ""
    if _lang == "en":
        for es, en in _ERROR_PREFIXES.items():
            if err.startswith(es):
                return en + err[len(es):]
    return err
