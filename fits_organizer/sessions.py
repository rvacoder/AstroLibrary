"""
sessions.py
===========

A qué sesión de la librería va lo importado. Lógica pura, sin disco ni Qt.

Una **sesión** es un grupo de flats: una cámara, aunque abarque varias noches. Todo lo que se importa de una cámara va
a una sola sesión: una existente de ese año que elija el usuario, o una nueva (abrir otra cuando se hacen flats nuevos
es cosa suya).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

GAP_DAYS = 7
NEW = "new"                   # elección del usuario: abrir una sesión nueva


@dataclass
class Segment:
    """Lo importado de una cámara: va a una sola carpeta de sesión."""
    camera: str
    first: str                             # primera noche importada (su año es el de la carpeta)
    last: str
    telescope: str = ""                    # solo hace falta para crear una sesión nueva
    path: Optional[Path] = None            # carpeta existente elegida
    new: bool = False                      # se creará una sesión
    ready: bool = False                    # el destino está decidido y es válido
    nights: set = field(default_factory=set)         # noches importadas
    suffix: str = ""                       # sesión nueva: lo que va detrás de Session_MMDD_
    typed: bool = False                    # ese nombre lo ha escrito el usuario

    @property
    def sid(self) -> str:
        return self.camera

    @property
    def year(self) -> str:
        return self.first[:4]


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def assign(frames: list) -> dict:
    """``frames``: ``[(cámara, noche)]`` de lights, flats y darkflats. Devuelve ``{cámara: Segment}``."""
    segments: dict = {}
    for camera, night in sorted(frames, key=lambda f: (f[1], f[0])):
        seg = segments.get(camera)
        if seg is None:
            seg = segments[camera] = Segment(camera, night, night)
        seg.first, seg.last = min(seg.first, night), max(seg.last, night)
        seg.nights.add(night)
    return segments
