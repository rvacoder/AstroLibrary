"""
sessions.py
===========

A qué sesión de la librería va cada noche importada. Lógica pura, sin disco ni Qt.

Una **sesión** es la misma cámara con el mismo telescopio / lente sin cambios: las noches seguidas con ese equipo
comparten carpeta (y flats). El reductor no cuenta (solo queda en el nombre de las sesiones que ya lo tenían). Una noche se une a una sesión si está a ``GAP_DAYS`` o menos de ella y
en medio no se usó esa cámara con otro tren. Los ángulos de rotación de la cámara no intervienen.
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
    """Un grupo de noches importadas que van a la misma carpeta de sesión."""
    camera: str
    telescope: str
    reducer: Optional[str]
    first: str                             # primera noche (existente o importada)
    last: str
    path: Optional[Path] = None            # carpeta existente; None = sesión nueva
    nights: set = field(default_factory=set)         # noches importadas
    calib_only: set = field(default_factory=set)     # noches de flats añadidas a una sesión anterior y lejana
    sid: str = ""                          # identificador estable para recordar la elección del usuario

    @property
    def train(self) -> str:
        return self.telescope


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _distance(seg: Segment, night: str) -> int:
    if night < seg.first:
        return _days(night, seg.first)
    if night > seg.last:
        return _days(seg.last, night)
    return 0


def _interrupted(seg: Segment, night: str, segments: list) -> bool:
    """¿Se usó la cámara con otro tren entre la sesión y esa noche?"""
    if seg.first <= night <= seg.last:
        return False
    low, high = (night, seg.first) if night < seg.first else (seg.last, night)
    return any(o.camera == seg.camera and o.train != seg.train and o.first < high and o.last > low for o in segments)


def assign(lights: list, calib: list, existing: list, choices: Optional[dict] = None,
           gap: int = GAP_DAYS) -> tuple[dict, list]:
    """Reparte las noches importadas.

    ``lights`` / ``calib``: ``[(cámara, tubo, reductor, noche)]`` de lights y de flats/darkflats.
    ``existing``: ``catalog.Session``. ``choices``: ``{sid: NEW | ruta}``.
    Devuelve ``({(cámara, tubo, reductor, noche): Segment}, [segmentos que reciben algo])``.
    """
    segments = [Segment(s.camera, s.telescope, s.reducer, s.first_night, s.last_night, path=s.path)
                for s in existing]
    where: dict = {}

    def near(key: tuple) -> Optional[Segment]:
        camera, tel, red, night = key
        found = [s for s in segments if s.camera == camera and s.train == tel
                 and _distance(s, night) <= gap and not _interrupted(s, night, segments)]
        return min(found, key=lambda s: (_distance(s, night), -date.fromisoformat(s.last).toordinal())) \
            if found else None

    def put(seg: Segment, key: tuple) -> None:
        night = key[3]
        seg.first, seg.last = min(seg.first, night), max(seg.last, night)
        seg.nights.add(night)
        where[key] = seg

    def new(key: tuple) -> Segment:
        camera, tel, red, night = key
        segments.append(Segment(camera, tel, red, night, night))
        return segments[-1]

    for key in sorted(set(lights), key=lambda k: (k[3], k[0], k[1], k[2] or "")):
        put(near(key) or new(key), key)
    for key in sorted(set(calib), key=lambda k: (k[3], k[0], k[1], k[2] or "")):
        if key in where:
            continue
        seg = near(key)
        if seg is None:                      # flats lejos de todo: a la sesión anterior del mismo tren, avisando
            before = [s for s in segments if s.camera == key[0] and s.train == key[1] and s.last < key[3]]
            if before:
                seg = max(before, key=lambda s: s.last)
                seg.nights.add(key[3])
                seg.calib_only.add(key[3])
                where[key] = seg
                continue
            seg = new(key)
        put(seg, key)

    used = [s for s in segments if s.nights]
    for seg in used:
        seg.sid = "|".join((seg.camera, seg.telescope, seg.reducer or "", min(seg.nights)))
    for seg in used:
        choice = (choices or {}).get(seg.sid)
        if choice is None:
            continue
        if choice == NEW:
            seg.path, seg.reducer = None, None
            seg.first, seg.last = min(seg.nights), max(seg.nights)
            seg.calib_only.clear()
        else:
            target = next((s for s in existing if str(s.path) == str(choice)), None)
            if target is not None:
                seg.reducer = target.reducer
                seg.path, seg.first = target.path, min(target.first_night, min(seg.nights))
                seg.last = max(target.last_night, max(seg.nights))
                seg.calib_only.clear()
    return where, used
