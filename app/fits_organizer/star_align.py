"""
star_align.py
=============

Alineación de dos tomas por sus estrellas, para el comparador. Sin Qt.

1. ``detect_stars``: las estrellas más brillantes (con ``sep``, como el análisis).
2. ``match_stars``: triángulos de estrellas vecinas. La proporción de sus lados no cambia al girar, escalar,
   mover ni voltear, así que dos triángulos con la misma forma proponen qué estrella es cuál. De las propuestas
   gana la transformación que pone más estrellas de una toma sobre las de la otra, y se afina con todas ellas.

Si no coinciden al menos ``MIN_INLIERS`` estrellas no hay alineación (``None``): no se intenta nada más.
Las transformaciones son matrices 3×3 en píxeles que llevan la toma comparada sobre la de referencia.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import sep

from .batch_analyzer import MIN_AREA, _extract

MAX_STARS = 120
MIN_INLIERS = 12
NEIGHBORS = 5               # triángulos con las vecinas más cercanas de cada estrella
SHAPE_TOLERANCE = 0.015     # diferencia máxima de proporciones entre triángulos «iguales»
POSITION_TOLERANCE = 0.004  # distancia máxima, en fracción del ancho, para dar dos estrellas por la misma
MAX_HYPOTHESES = 4000
SCALE_RANGE = (0.2, 5.0)    # fuera de aquí no es la misma zona del cielo
MIN_SEPARATION = 5.0        # px: una estrella grande puede dar varias detecciones


@dataclass
class Match:
    matrix: np.ndarray      # 3×3: píxeles de la toma comparada → píxeles de la referencia
    inliers: int

    @property
    def rotation_deg(self) -> float:
        return float(np.degrees(np.arctan2(self.matrix[1, 0], self.matrix[0, 0])))


def detect_stars(image: np.ndarray, max_stars: int = MAX_STARS) -> np.ndarray:
    """Centros (x, y) de las estrellas más brillantes de ``image`` (2D o RGB), con el centro del píxel en +0.5."""
    data = image.mean(axis=-1) if image.ndim == 3 else image
    data = np.ascontiguousarray(data, dtype=np.float32)
    if min(data.shape) < 32:
        return np.zeros((0, 2))
    bkg = sep.Background(data, bw=64, bh=64, fw=3, fh=3)
    objects = _extract(data - bkg.back(), float(bkg.globalrms))
    if len(objects) == 0 or "a" not in objects.dtype.names:
        return np.zeros((0, 2))
    good = objects[(objects["a"] < 25) & (objects["npix"] >= MIN_AREA)]
    good = good[np.argsort(good["flux"])[::-1]]
    found: list = []
    for x, y in zip(good["x"], good["y"]):
        if len(found) >= max_stars:
            break
        if all((x - a) ** 2 + (y - b) ** 2 >= MIN_SEPARATION ** 2 for a, b in found):
            found.append((float(x), float(y)))
    return np.array(found).reshape(-1, 2) + 0.5


def _triangles(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(vértices ordenados por el lado opuesto, forma [corto/largo, medio/largo]) de los triángulos vecinos."""
    vertices, shapes, seen = [], [], set()
    distances = np.linalg.norm(points[:, None] - points[None], axis=-1)
    for i in range(len(points)):
        near = [j for j in np.argsort(distances[i], kind="stable") if j != i][:NEIGHBORS]
        for a in range(len(near)):
            for b in range(a + 1, len(near)):
                ids = tuple(sorted((i, int(near[a]), int(near[b]))))
                if ids in seen:
                    continue
                seen.add(ids)
                p, q, r = ids
                opposite = np.array([distances[q, r], distances[p, r], distances[p, q]])
                order = np.argsort(opposite, kind="stable")
                short, middle, long = opposite[order]
                if long < 1e-3 or short / long < 0.1:      # casi una línea: forma poco fiable
                    continue
                vertices.append([ids[k] for k in order])
                shapes.append((short / long, middle / long))
    return np.array(vertices, dtype=int).reshape(-1, 3), np.array(shapes).reshape(-1, 2)


def fit_similarity(source: np.ndarray, target: np.ndarray, mirror: bool = False) -> Optional[np.ndarray]:
    """Semejanza (escala, giro, desplazamiento y, con ``mirror``, volteo) que lleva ``source`` a ``target``."""
    if len(source) < 2 or len(source) != len(target):
        return None
    flip = np.array([-1.0 if mirror else 1.0, 1.0])
    p = source * flip
    pc, qc = p.mean(axis=0), target.mean(axis=0)
    u, v = p - pc, target - qc
    norm = float((u ** 2).sum())
    if norm < 1e-9:
        return None
    a = float((u * v).sum()) / norm
    b = float((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()) / norm
    linear = np.array([[a, -b], [b, a]])
    matrix = np.eye(3)
    matrix[:2, :2] = linear * flip              # primero el volteo
    matrix[:2, 2] = qc - linear @ pc
    return matrix


def apply(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    return points @ matrix[:2, :2].T + matrix[:2, 2]


def _pairs(matrix, base, moving, tolerance) -> list[tuple[int, int]]:
    """Parejas (referencia, comparada) que la transformación deja juntas; cada estrella de la referencia, una vez."""
    distances = np.linalg.norm(base[None] - apply(matrix, moving)[:, None], axis=-1)
    best = distances.argmin(axis=1)
    close = distances[np.arange(len(moving)), best] < tolerance
    used, pairs = set(), []
    for j in np.nonzero(close)[0]:
        i = int(best[j])
        if i not in used:
            used.add(i)
            pairs.append((i, int(j)))
    return pairs


def match_stars(base: np.ndarray, moving: np.ndarray, width: float,
                min_inliers: int = MIN_INLIERS) -> Optional[Match]:
    """Alineación de las estrellas ``moving`` sobre ``base`` (píxeles). ``width``: ancho de la referencia."""
    if len(base) < min_inliers or len(moving) < min_inliers:
        return None
    tolerance = POSITION_TOLERANCE * width
    va, sa = _triangles(base)
    vb, sb = _triangles(moving)
    if not len(va) or not len(vb):
        return None
    similar = (np.abs(sa[:, None] - sb[None]) <= SHAPE_TOLERANCE).all(axis=-1)
    best: dict[bool, tuple[int, np.ndarray]] = {}
    for ia, ib in zip(*(index[:MAX_HYPOTHESES] for index in np.nonzero(similar))):
        target, source = base[va[ia]], moving[vb[ib]]
        for mirror in (False, True):
            matrix = fit_similarity(source, target, mirror)
            if matrix is None:
                continue
            scale = float(np.hypot(matrix[0, 0], matrix[1, 0]))
            if not SCALE_RANGE[0] <= scale <= SCALE_RANGE[1]:
                continue
            if (np.linalg.norm(apply(matrix, source) - target, axis=1) > tolerance).any():
                continue
            count = len(_pairs(matrix, base, moving, tolerance))
            if mirror not in best or count > best[mirror][0]:
                best[mirror] = (count, matrix)
    plain, mirrored = best.get(False), best.get(True)
    # Una toma volteada es rara: el espejo solo gana si es claramente mejor
    mirror = mirrored is not None and mirrored[0] >= 1.5 * (plain[0] if plain else 0)
    found = mirrored if mirror else plain
    if found is None or found[0] < min_inliers:
        return None
    count, matrix = found
    pairs = _pairs(matrix, base, moving, tolerance)
    refined = fit_similarity(moving[[j for _i, j in pairs]], base[[i for i, _j in pairs]], mirror)
    if refined is not None:
        n = len(_pairs(refined, base, moving, tolerance))
        if n >= count:
            return Match(refined, n)
    return Match(matrix, count)


def align(base_image: np.ndarray, moving_image: np.ndarray) -> Optional[Match]:
    """Alineación de ``moving_image`` sobre ``base_image`` o ``None`` si no hay estrellas que coincidan."""
    return match_stars(detect_stars(base_image), detect_stars(moving_image), float(base_image.shape[1]))
