"""
name_parser.py
==============

Datos que lleva el **nombre del archivo** (N.I.N.A., ASIAIR, StellaVita, APT…): tipo de toma, filtro, exposición,
ganancia, temperatura. Sin Qt ni disco. Es solo un respaldo: manda el encabezado.

``strip_meta`` quita esos trozos antes de buscar el nombre del objeto, para que ni la fecha, la ganancia, la
temperatura, HFR / FWHM, el error de guiado o el contador final acaben dentro del nombre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_END = r"(?=$|[_\s.])"
_START = r"(?:^|(?<=[_\s]))"
# fecha, con hora opcional: 2026-12-09, 20261209-212146, 2026-12-09T21-04, 2026-12-09_21-04-33
_DATE = re.compile(_START + r"\d{4}-?\d{2}-?\d{2}(?:[T_\-\s]?\d{2}[-:h]?\d{2}(?:[-:m]?\d{2}s?)?)?" + _END, re.I)
_EXPOSURE = re.compile(_START + r"(\d+(?:[.,]\d+)?)\s?(ms|s|sec|secs)" + _END, re.I)
_GAIN = re.compile(_START + r"g(?:ain)?[_\-\s]?(\d+)" + _END, re.I)
_TEMP = re.compile(_START + r"(?:t(?:emp)?_?(-?\d+(?:[.,]\d+)?)c?|(-?\d+(?:[.,]\d+)?)c)" + _END, re.I)
# medidas que N.I.N.A. puede añadir: HFR_2.14, FWHM_3.12, GUIDE_0.45, ECC_0.4, STARS_812…
_MEASURE = re.compile(_START + r"(?:hfr|hfd|fwhm|guide|rms|ecc|stars|snr|adu|mean|median|offset|focuspos|rot)"
                      r"[_\-\s]?-?\d+(?:[.,]\d+)?" + _END, re.I)

_FILTERS = {"l", "r", "g", "b", "s", "h", "o", "lum", "luminance", "red", "green", "blue", "ha", "halpha", "h-alpha",
            "oiii", "o3", "sii", "s2", "nii", "hb", "lpro", "l-pro", "lextreme", "l-extreme", "lenhance",
            "l-enhance", "lultimate", "l-ultimate", "antrgb", "antquad", "lquad", "optq", "uvir", "uhc", "cls",
            "duoband", "dualband"}
_TYPE = {"light": "Light", "lights": "Light", "dark": "Dark", "darks": "Dark", "flat": "Flat", "flats": "Flat",
         "bias": "Bias", "darkflat": "DarkFlat", "flatdark": "DarkFlat"}
# «Dark» a mitad del nombre puede ser parte del objeto (Dark Shark): solo cuenta pegado a la exposición
_KIND_BEFORE_EXP = re.compile(_START + r"(dark[_\-\s]?flat|flat[_\-\s]?dark|darks?|flats?|bias)"
                              r"[_\s](?=\d+(?:[.,]\d+)?(?:ms|s|sec|secs)" + _END + ")", re.I)
_KIND_START = re.compile(r"^(dark[_\-\s]?flat|flat[_\-\s]?dark|darks?|flats?|bias)(?=[_\-\s.])", re.I)
_LIGHT = re.compile(_START + r"lights?" + _END, re.I)


@dataclass
class NameData:
    kind: Optional[str] = None          # Light / Dark / Flat / DarkFlat / Bias
    filter: str = ""
    exp: Optional[float] = None         # segundos
    gain: Optional[float] = None
    temp: Optional[float] = None


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def parse_name(filename: str) -> NameData:
    stem = Path(filename).stem
    data = NameData()
    m = _KIND_START.match(stem) or _KIND_BEFORE_EXP.search(stem)
    if _LIGHT.search(stem):
        data.kind = "Light"
    elif m:
        data.kind = _TYPE[re.sub(r"[_\-\s]", "", m.group(1).lower())]
    rest = _DATE.sub(" ", stem)
    m = _EXPOSURE.search(rest)
    if m:
        data.exp = _number(m.group(1)) / (1000.0 if m.group(2).lower() == "ms" else 1.0)
    m = _GAIN.search(rest)
    if m:
        data.gain = _number(m.group(1))
    m = _TEMP.search(rest)
    if m:
        data.temp = _number(m.group(1) or m.group(2))
    tokens = [t for t in re.split(r"[_\s]+", _MEASURE.sub(" ", rest)) if t]
    # el primer trozo puede ser el objeto o el tipo; el filtro va después
    first = 0 if tokens and _EXPOSURE.fullmatch(tokens[0]) else 1
    data.filter = next((t for t in tokens[first:] if t.lower() in _FILTERS), "")
    return data


# temperatura sin la «C», como en la plantilla por defecto de N.I.N.A. («…_Ha_-10.00_300.00s_…»)
_BARE_TEMP = re.compile(_START + r"-\d+\.\d+(?=$|[_\s])")


def strip_meta(stem: str) -> str:
    """El nombre sin fecha, exposición, ganancia, temperatura ni medidas (HFR, FWHM, GUIDE…)."""
    for pattern in (_DATE, _MEASURE, _EXPOSURE, _GAIN, _TEMP, _BARE_TEMP):
        stem = pattern.sub(" ", stem)
    return stem.strip(" _-.")
