"""
filter_match.py
===============

Identifica el filtro probable de cada nombre distinto del header ``FILTER`` y
decide si hay que pedir confirmación al usuario. Sin Qt.

Orden de las sugerencias (``suggest``):

1. Alias exacto (normalizado) en ``filters.json`` / ``user_filters.json`` → 100 %.
2. Reglas de contexto de ``EquipmentDB.match_filter`` (Seestar, FILTER vacío) → 100 %.
3. Alias contenido en el texto (alias más largo ≥ 3) → 85 %.
4. Patrones: Ha / OIII / SII / Hb / NII / L / R / G / B, duo / tri / quad,
   antipolución (LP, CLS, UHC), UV/IR, longitudes de onda (p. ej. "656") → 55–75 %.
5. Similitud de texto (``difflib``) con alias y nombres → hasta 80 % × similitud.

Estado de cada nombre (``DetectedFilter.status``):
``confirmado`` (el usuario ya lo asignó) · ``reconocido`` (casos 1–2: no se pregunta) ·
``sugerido`` / ``sin coincidencia`` (se pregunta en el diálogo).
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .i18n import tr
from .equipment import (GENERIC_FILTER_ID, EquipmentDB, FilterSettings, get_db, get_filter_settings,
                       normalize)

# i18n: off  (claves internas; el texto visible está en filter_dialog.status_style)
STATUS_CONFIRMED = "confirmado"
STATUS_RECOGNIZED = "reconocido"
STATUS_SUGGESTED = "sugerido"
STATUS_UNKNOWN = "sin coincidencia"
# i18n: on
PENDING_STATUSES = (STATUS_SUGGESTED, STATUS_UNKNOWN)

# Líneas de emisión (nm, aire) para reconocer números en el nombre ("656", "OIII500")
_LINES_NM = {"Ha": 656.3, "OIII": 500.7, "SII": 671.6, "Hb": 486.1, "NII": 658.3}
_LINE_GENERIC = {"Ha": "nb_ha", "OIII": "nb_oiii", "SII": "nb_sii", "Hb": "nb_hb", "NII": "nb_nii"}


@dataclass
class Candidate:
    entry: dict
    score: float            # 0..1
    reason: str

    @property
    def id(self) -> str:
        return self.entry.get("id", "")


@dataclass
class DetectedFilter:
    name: str                       # nombre del grupo (FrameInfo.filter_name, carpeta)
    raw: str                        # texto FILTER del header (el más común del grupo)
    n_frames: int
    instrume: Optional[str] = None
    status: str = STATUS_UNKNOWN
    current_id: Optional[str] = None        # asignación confirmada o mejor coincidencia
    candidates: list = field(default_factory=list)

    @property
    def key(self) -> str:
        return normalize(self.raw)

    @property
    def pending(self) -> bool:
        return self.status in PENDING_STATUSES


# --------------------------------------------------------------------------- #
# Patrones
# --------------------------------------------------------------------------- #

def _tokens(raw: str) -> list[str]:
    """Trozos alfanuméricos en mayúsculas; separa también letras de números ("HA7NM" → HA, 7, NM)."""
    out = []
    for t in re.split(r"[^A-Za-z0-9]+", str(raw or "")):
        if t:
            out += [x.upper() for x in re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?", t)]
    return out


def _pattern_hits(raw: str) -> list[tuple[str, float, str]]:
    """``[(criterio, puntuación, motivo)]``. Criterio: 'id:<id>' o 'bands:<n>' o 'type:<tipo>'."""
    toks = _tokens(raw)
    tokset = set(toks)
    key = normalize(raw)
    hits: list[tuple[str, float, str]] = []

    def has(*words, min_sub=3) -> bool:
        return any(w in tokset or (len(w) >= min_sub and w in key) for w in words)

    if has("HA", "HALPHA", "HALFA", "HYDROGEN"):
        hits.append(("id:nb_ha", 0.7, tr("patrón Ha", "Ha pattern")))
    if has("OIII", "O3", "OXYGEN", "OXIGENO"):
        hits.append(("id:nb_oiii", 0.7, tr("patrón OIII", "OIII pattern")))
    if has("SII", "S2", "SULFUR", "SULPHUR", "AZUFRE"):
        hits.append(("id:nb_sii", 0.7, tr("patrón SII", "SII pattern")))
    if has("HB", "HBETA"):
        hits.append(("id:nb_hb", 0.65, tr("patrón Hβ", "Hβ pattern")))
    if has("NII", "N2"):
        hits.append(("id:nb_nii", 0.65, tr("patrón NII", "NII pattern")))
    if has("L", "LUM", "LUMINANCE", "LUMINANCIA", "LUMA"):
        hits.append(("id:lum", 0.6, tr("patrón L", "L pattern")))
    for ch, gid, words in (("R", "rgb_r", ("R", "RED", "ROJO")), ("G", "rgb_g", ("G", "GREEN", "VERDE")),
                           ("B", "rgb_b", ("B", "BLUE", "AZUL"))):
        if has(*words, min_sub=4):
            hits.append((f"id:{gid}", 0.6, tr("patrón {ch}", "{ch} pattern", ch=ch)))
    if has("DUO", "DUAL", "DB", "2BAND", "DUALBAND", "BIBANDA", "DOBLE"):
        hits.append(("bands:2", 0.65, tr("patrón dual-band", "dual-band pattern")))
    if has("TRI", "TRIBAND", "3BAND", "TRIBANDA"):
        hits.append(("bands:3", 0.65, tr("patrón tri-band", "tri-band pattern")))
    if has("QUAD", "QUADBAND", "4BAND", "CUATRIBANDA", "MULTI", "MULTIBAND"):
        hits.append(("bands:4", 0.65, tr("patrón quad/multibanda", "quad/multiband pattern")))
    if has("LP", "LPR", "LPS", "CLS", "UHC", "LPRO", "POLLUTION", "ANTIPOLUCION", "CITY"):
        hits.append(("type:antipolucion_banda_ancha", 0.6, tr("patrón antipolución", "light pollution pattern")))
    if has("UVIR", "IRCUT", "UVIRCUT"):
        hits.append(("id:uvir", 0.7, tr("patrón UV/IR cut", "UV/IR cut pattern")))
    if has("NONE", "NOFILTER", "OPEN", "SINFILTRO", "EMPTY"):
        hits.append(("id:none", 0.7, tr("patrón sin filtro", "no filter pattern")))
    if has("CLEAR", "CLR"):
        hits.append(("id:clear", 0.65, tr("patrón clear", "clear pattern")))
    # Números que parecen longitudes de onda de una línea de emisión
    for t in toks:
        try:
            v = float(t)
        except ValueError:
            continue
        if 380 <= v <= 1000:
            line = min(_LINES_NM, key=lambda k: abs(_LINES_NM[k] - v))
            if abs(_LINES_NM[line] - v) <= 6:
                hits.append((f"id:{_LINE_GENERIC[line]}", 0.6, f"{t} nm ≈ {line}"))
    return hits


def _n_bands(e: dict) -> int:
    return len(e.get("bands") or [])


# --------------------------------------------------------------------------- #
# Sugerencias
# --------------------------------------------------------------------------- #

def suggest(raw: Optional[str], instrume: Optional[str] = None, db: Optional[EquipmentDB] = None,
            limit: int = 6) -> tuple[list[Candidate], bool]:
    """Candidatos ordenados por puntuación y si el nombre está **reconocido** (no hace falta preguntar)."""
    db = db or get_db()
    key = normalize(raw)
    best: dict[str, Candidate] = {}

    def add(e: Optional[dict], score: float, reason: str) -> None:
        if not e or not e.get("id"):
            return
        c = best.get(e["id"])
        if c is None or score > c.score:
            best[e["id"]] = Candidate(e, round(min(score, 1.0), 3), reason)

    recognized = False
    exact = db.exact_filter(raw)
    if exact is not None:
        add(exact, 1.0, tr("alias exacto", "exact alias"))
        recognized = True
    entry, how = db.match_filter(raw, instrume)
    if entry is not None:
        if how in (tr("regla Seestar", "Seestar rule"), tr("FILTER vacío → sin filtro", "empty FILTER → no filter")):
            add(entry, 1.0, how)
            recognized = True
        else:
            add(entry, 0.85, tr("alias contenido en el nombre", "alias contained in the name"))

    by_id = {f.get("id"): f for f in db.filters}
    for crit, score, reason in _pattern_hits(raw or ""):
        kind, _, val = crit.partition(":")
        if kind == "id":
            add(by_id.get(val), score, reason)
            # productos del mismo canal un poco por debajo del genérico
            ch = (by_id.get(val) or {}).get("channel")
            if ch and val.startswith(("nb_", "rgb_", "lum")):
                for f in db.filters:
                    if not f.get("generic") and f.get("channel") == ch and f.get("type") == by_id[val].get("type"):
                        add(f, score - 0.15, reason)
        elif kind == "bands":
            n = int(val)
            for f in db.filters:
                if f.get("type") == "multibanda" and (_n_bands(f) == n or (n >= 4 and _n_bands(f) >= 4)):
                    add(f, score, reason)
        elif kind == "type":
            for f in db.filters:
                if f.get("type") == val:
                    add(f, score - (0.0 if f.get("generic") else 0.05), reason)

    if key:
        for f in db.filters:
            names = [normalize(a) for a in f.get("aliases", [])] + [normalize(f.get("name"))]
            r = max((difflib.SequenceMatcher(None, key, n).ratio() for n in names if len(n) >= 2), default=0.0)
            if r >= 0.5:
                add(f, 0.8 * r, tr("nombre parecido ({p})", "similar name ({p})", p=f"{r:.0%}"))

    cands = sorted(best.values(), key=lambda c: (-c.score, bool(c.entry.get("generic")), c.id))
    return cands[:limit], recognized


def detect_filters(frames: list, settings: Optional[FilterSettings] = None,
                   db: Optional[EquipmentDB] = None) -> list[DetectedFilter]:
    """Un ``DetectedFilter`` por filtro de la sesión (agrupado como en el resto de la app)."""
    db = db or get_db()
    settings = settings or get_filter_settings()
    groups: dict[str, list] = {}
    for f in frames:
        groups.setdefault(f.filter_name, []).append(f)
    out = []
    for name in sorted(groups):
        g = groups[name]
        raws = Counter(f.filter_raw for f in g if getattr(f, "filter_raw", None) is not None)
        raw = raws.most_common(1)[0][0] if raws else name
        insts = Counter(f.instrume for f in g if getattr(f, "instrume", None))
        inst = insts.most_common(1)[0][0] if insts else None
        d = DetectedFilter(name=name, raw=raw, n_frames=len(g), instrume=inst)
        d.candidates, recognized = suggest(raw, inst, db)
        assigned = settings.assigned_id(raw)
        if assigned and (assigned == GENERIC_FILTER_ID or db.filter_by_id(assigned) is not None):
            d.status, d.current_id = STATUS_CONFIRMED, assigned
        elif recognized:
            d.status, d.current_id = STATUS_RECOGNIZED, d.candidates[0].id
        elif d.candidates and d.candidates[0].score >= 0.5:
            d.status, d.current_id = STATUS_SUGGESTED, d.candidates[0].id
        else:
            d.status, d.current_id = STATUS_UNKNOWN, None
        out.append(d)
    return out


def pending(detected: list[DetectedFilter]) -> list[DetectedFilter]:
    """Nombres que necesitan confirmación del usuario."""
    return [d for d in detected if d.pending]
