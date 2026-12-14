"""
window_state.py
===============

Recuerda cómo deja el usuario la pantalla principal: posición y tamaño de la ventana, si la usa maximizada, a pantalla
completa o como ventana, y el ancho de los paneles que haya movido. Se guarda en el archivo de ajustes
(``library_window``) y, si lo guardado ya no cabe en los monitores de ahora, se ajusta para que se vea.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication

SETTING = "library_window"
MAXIMIZED, FULLSCREEN, NORMAL = "maximized", "fullscreen", "normal"
TITLE_BAR = 32                      # hueco para la barra de título: la geometría de Qt no la incluye


def _positive(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load(settings: dict) -> dict:
    """Lo guardado, solo con los valores que se pueden usar (``state``, ``geometry``, ``tree``, ``center``, ``summary``)."""
    raw = settings.get(SETTING)
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    if raw.get("state") in (MAXIMIZED, FULLSCREEN, NORMAL):
        out["state"] = raw["state"]
    geom = raw.get("geometry")
    if isinstance(geom, list) and len(geom) == 4 and all(isinstance(v, int) for v in geom) \
            and _positive(geom[2]) and _positive(geom[3]):
        out["geometry"] = geom
    out.update({key: raw[key] for key in ("tree", "center", "summary") if _positive(raw.get(key))})
    return out


def fit_rect(rect: QRect, screens: list) -> QRect:
    """``rect`` dentro del monitor con el que más coincide (el primero, si ya no coincide con ninguno)."""
    def overlap(area: QRect) -> int:
        common = area.intersected(rect)
        return 0 if common.isEmpty() else common.width() * common.height()

    if not screens:
        return rect
    area = max(screens, key=overlap).adjusted(0, TITLE_BAR, 0, 0)
    w, h = min(rect.width(), area.width()), min(rect.height(), area.height())
    x = min(max(rect.x(), area.x()), area.x() + area.width() - w)
    y = min(max(rect.y(), area.y()), area.y() + area.height() - h)
    return QRect(x, y, w, h)


def screen_areas() -> list:
    """Zonas útiles de los monitores, el principal primero."""
    primary = QGuiApplication.primaryScreen()
    others = [s for s in QGuiApplication.screens() if s is not primary]
    return [s.availableGeometry() for s in ([primary] if primary else []) + others]


def apply_geometry(window, state: dict) -> None:
    if "geometry" in state:
        window.setGeometry(fit_rect(QRect(*state["geometry"]), screen_areas()))


def current(window) -> dict:
    """Estado y geometría de la ventana (la de «modo ventana», también si ahora está maximizada)."""
    flags = window.windowState()
    mode = FULLSCREEN if flags & Qt.WindowFullScreen else MAXIMIZED if flags & Qt.WindowMaximized else NORMAL
    rect = window.geometry() if mode == NORMAL and not flags & Qt.WindowMinimized else window.normalGeometry()
    out = {"state": mode}
    if rect.width() > 0 and rect.height() > 0:
        out["geometry"] = [rect.x(), rect.y(), rect.width(), rect.height()]
    return out


def show(window, state: dict) -> None:
    """Muestra la ventana como se dejó; la primera vez, maximizada."""
    mode = state.get("state", MAXIMIZED)
    {MAXIMIZED: window.showMaximized, FULLSCREEN: window.showFullScreen, NORMAL: window.show}[mode]()
