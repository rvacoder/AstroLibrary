"""
frame_score.py
==============

Puntuación de calidad de una toma frente a las demás de su filtro, para elegir «la mejor». Sin Qt.

100 = una toma típica (la mediana de las aceptadas de su filtro). Cada métrica entra como su cociente respecto
a esa mediana (invertido en las que son mejores cuanto más bajas), con el peso de ``WEIGHTS``; el resultado es
la media geométrica ponderada. Solo se usa para comparar: no cambia ningún estado.
"""

from __future__ import annotations

import math
from statistics import median
from typing import Callable, Optional

# (métrica, peso, True si cuanto más alta mejor)
WEIGHTS = (("fwhm", 0.35, False), ("snr", 0.25, True), ("eccentricity", 0.20, False),
           ("star_count", 0.10, True), ("background", 0.10, False))
RATIO_LIMIT = 4.0       # una métrica disparatada no decide sola


def _value(frame, key: str, value: Callable) -> Optional[float]:
    if key == "background" and frame.bg_rate is not None:
        key = "bg_rate"
    out = value(frame, key)
    return float(out) if out is not None and out > 0 else None


def scores(frames: list, value: Callable = getattr) -> dict[int, float]:
    """``uid → puntuación`` de las tomas analizadas. ``value(frame, clave)`` da la métrica (p. ej. la del centro
    en campos con coma). La referencia de cada filtro son sus tomas aceptadas (o todas si no hay ninguna)."""
    groups: dict[str, list] = {}
    for frame in frames:
        if frame.analyzed and not frame.error and _value(frame, "fwhm", value) is not None:
            groups.setdefault(frame.filter_name, []).append(frame)
    out: dict[int, float] = {}
    for group in groups.values():
        reference = [f for f in group if f.useful] or group
        medians = {}
        for key, _weight, _higher in WEIGHTS:
            values = [v for f in reference if (v := _value(f, key, value)) is not None]
            if values:
                medians[key] = median(values)
        for frame in group:
            total = weights = 0.0
            for key, weight, higher in WEIGHTS:
                v = _value(frame, key, value)
                if v is None or key not in medians:
                    continue
                ratio = v / medians[key] if higher else medians[key] / v
                total += weight * math.log(min(max(ratio, 1.0 / RATIO_LIMIT), RATIO_LIMIT))
                weights += weight
            if weights:
                out[frame.uid] = 100.0 * math.exp(total / weights)
    return out


def best_frame(frames: list, filter_name: str, value: Callable = getattr,
               table: Optional[dict] = None) -> Optional[object]:
    """La toma **aceptada** de mayor puntuación del filtro, o ``None``."""
    table = scores(frames, value) if table is None else table
    group = [f for f in frames if f.filter_name == filter_name and f.useful and f.uid in table]
    return max(group, key=lambda f: table[f.uid], default=None)
