"""
object_summary.py
=================

El resumen de un objeto en texto plano (el que muestra la Biblioteca bajo el listado, se copia y se exporta): horas
aceptadas y rechazadas, filtros, noches, calidad, resultados y peso. Siempre del objeto entero.

Parte de lo que ya leyó el escaneo (``LibraryObject.shots``); ``measure`` recorre la carpeta para pesar los archivos
(solo lectura, para llamarlo en un hilo). Este módulo no depende de Qt.
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import median
from typing import Callable

from . import library as lib
from . import reanalysis as ra
from . import structure as st
from .i18n import plural, tr
from .importer import human_size, is_fits_name

IMAGE_EXTS = (".png", ".tif", ".tiff", ".jpg", ".jpeg", ".xisf")


@dataclass
class Disk:
    total: int = 0                   # todo lo que hay en la carpeta del objeto
    results: int = 0                 # apilados y procesadas
    stacked: int = 0
    processed: int = 0
    flats: int = 0                   # los de la sesión: los comparten sus objetos
    flats_bytes: int = 0


def _walk(folder: Path, cancelled: Callable):
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        if cancelled():
            return
        for name in filenames:
            path = Path(dirpath) / name
            try:
                yield path, path.stat().st_size
            except OSError:
                continue


def measure(obj: "lib.LibraryObject", cancelled: Callable = lambda: False) -> Disk:
    disk = Disk()
    elsewhere = {str(p) for p in obj.ignored_kinds}              # apilados que no están en su carpeta
    for path, size in _walk(obj.path, cancelled):
        disk.total += size
        top = path.relative_to(obj.path).parts[0].lower()
        image = is_fits_name(path.name) or path.suffix.lower() in IMAGE_EXTS
        if top in (st.PROCESSED_DIR, "procesados"):              # i18n: ok
            disk.processed += image
        elif top == st.STACKED_DIR or str(path) in elsewhere:
            disk.stacked += image
        else:
            continue
        disk.results += size
    if obj.session:
        for path, size in _walk(obj.path.parent / st.FLATS_DIR, cancelled):
            if is_fits_name(path.name):
                disk.flats += 1
                disk.flats_bytes += size
    return disk


def _hours(seconds: float) -> str:
    return lib.format_duration(seconds) if seconds > 0 else "0 min"


def _frames(count: int) -> str:
    return plural(count, "{n} toma", "{n} tomas", "{n} frame", "{n} frames")


def _exposures(shots: list) -> str:
    """``80 × 300 s + 12 × 120 s``, la exposición más usada primero."""
    counts = Counter(round(s.seconds, 1) for s in shots)
    return " + ".join(f"{n} × {exp:g} s" for exp, n in sorted(counts.items(), key=lambda c: (-c[1], c[0])))


def _common(values) -> str:
    found = Counter(v for v in values if v is not None)
    return ", ".join(f"{v:g}" for v, _n in found.most_common(3))


def _equipment(obj) -> list[str]:
    session = st.parse_session_name(obj.session) if obj.session else None
    lines = []
    camera = obj.camera or ", ".join(sorted({s.camera for s in obj.shots if s.camera}))
    if camera:
        lines.append(tr("Cámara: {c}", "Camera: {c}", c=camera))
    tube = obj.gear or " · ".join(p for p in session[1:] if p) if session else \
        ", ".join(sorted({s.telescope for s in obj.shots if s.telescope}))
    focals = [s.focal for s in obj.shots if s.focal]
    if focals:
        tube = " · ".join(p for p in (tube, tr("focal {f} mm", "focal length {f} mm", f=f"{median(focals):g}")) if p)
    if tube:
        lines.append(tr("Telescopio / lente: {t}", "Telescope / lens: {t}", t=tube))
    return lines


def _by_state(obj, state: str) -> list:
    return [s for s in obj.shots if s.state == state]


def build_text(obj: "lib.LibraryObject", disk: Disk, ident: str = "", others: tuple = (), today: str = "") -> str:
    """``others``: el mismo objeto en otras sesiones de la librería."""
    out = [tr("Resumen de {n}", "Summary of {n}", n=obj.name),
           tr("Generado: {d}", "Generated: {d}", d=today or date.today().isoformat()), ""]
    if ident and ident != obj.name:
        out.append(tr("Objeto: {n} (ID: {i})", "Object: {n} (ID: {i})", n=obj.name, i=ident))
    else:
        out.append(tr("Objeto: {n}", "Object: {n}", n=obj.name))
    if obj.session:
        out.append(tr("Sesión: {s}", "Session: {s}", s=st.with_year(obj.session, obj.year)))
    out += _equipment(obj)
    if ra.is_pending(obj.reanalysis):
        out.append("⟳ " + ra.recommended_text())
    elif ra.round_text(obj.reanalysis):
        out.append(ra.round_text(obj.reanalysis))
    nights = sorted(obj.total.nights)
    if nights:
        span = nights[0] if len(nights) == 1 else tr("del {a} al {b}", "{a} to {b}", a=nights[0], b=nights[-1])
        out.append(tr("Noches: {n} ({s})", "Nights: {n} ({s})", n=len(nights), s=span))

    accepted, rejected, pending = (_by_state(obj, s) for s in (lib.ACCEPTED, lib.REJECTED, lib.UNANALYZED))
    out += ["", tr("INTEGRACIÓN", "INTEGRATION")]
    for label, shots in ((tr("Aceptadas", "Accepted"), accepted), (tr("Rechazadas", "Rejected"), rejected),
                         (tr("Sin analizar", "Not analyzed"), pending)):
        if shots or label != tr("Sin analizar", "Not analyzed"):
            out.append(f"  {label}: {_hours(sum(s.seconds for s in shots))} ({_frames(len(shots))})")
    out.append("  " + tr("Capturado en total: {h} ({f})", "Captured in total: {h} ({f})",
                         h=_hours(obj.total.seconds), f=_frames(obj.total.frames)))

    out += ["", tr("POR FILTRO", "BY FILTER")]
    for name in sorted(obj.filters, key=str.lower):
        parts = []
        for label, state in ((tr("aceptadas", "accepted"), lib.ACCEPTED), (tr("rechazadas", "rejected"), lib.REJECTED),
                             (tr("sin analizar", "not analyzed"), lib.UNANALYZED)):
            shots = [s for s in obj.shots if s.filter == name and s.state == state]
            if shots:
                parts.append(f"{label} {_hours(sum(s.seconds for s in shots))} ({_exposures(shots)})")
        out.append(f"  {name or tr('Sin filtro', 'No filter')}: " + "; ".join(parts))

    quality = []
    judged = len(accepted) + len(rejected)
    if judged:
        quality.append("  " + tr("Rechazo: {p} % de las analizadas", "Rejected: {p} % of the analyzed frames",
                                 p=f"{100 * len(rejected) / judged:.1f}"))
    for text, values, digits in (
            (tr("FWHM mediano (aceptadas): {v} px", "Median FWHM (accepted): {v} px", v="{v}"),
             [s.fwhm for s in accepted if s.fwhm], 2),
            (tr("SNR mediano (aceptadas): {v}", "Median SNR (accepted): {v}", v="{v}"),
             [s.snr for s in accepted if s.snr], 1)):
        if values:
            quality.append("  " + text.replace("{v}", f"{median(values):.{digits}f}"))
    if quality:
        out += ["", tr("CALIDAD", "QUALITY")] + quality

    camera = []
    gain, temp = _common(s.gain for s in obj.shots), _common(
        None if s.temperature is None else round(s.temperature) for s in obj.shots)
    if gain:
        camera.append("  " + tr("Ganancia: {v}", "Gain: {v}", v=gain))
    if temp:
        camera.append("  " + tr("Temperatura del sensor: {v} °C", "Sensor temperature: {v} °C", v=temp))
    if camera:
        out += ["", tr("CAPTURA", "CAPTURE")] + camera

    lights = sum(s.size for s in obj.shots)
    rest = max(disk.total - lights - obj.calibration_bytes - disk.results, 0)
    out += ["", tr("ARCHIVOS", "FILES"),
            "  " + tr("Apilados: {s} · Procesadas: {p}", "Stacks: {s} · Processed images: {p}",
                      s=disk.stacked, p=disk.processed),
            "  " + tr("Peso del objeto: {t}", "Object size: {t}", t=human_size(disk.total)),
            "    " + tr("Lights: {v}", "Lights: {v}", v=human_size(lights)),
            "    " + tr("Calibración dentro de la carpeta: {v}", "Calibration inside the folder: {v}",
                        v=human_size(obj.calibration_bytes)),
            "    " + tr("Apilados y procesadas: {v}", "Stacks and processed images: {v}", v=human_size(disk.results))]
    if rest:
        out.append("    " + tr("Otros (análisis, vistas previas…): {v}", "Other (analysis, previews…): {v}",
                               v=human_size(rest)))
    if disk.flats:
        out.append("  " + tr("Flats de la sesión (compartidos): {n}, {v}", "Session flats (shared): {n}, {v}",
                             n=disk.flats, v=human_size(disk.flats_bytes)))
    if obj.prepared:
        out.append("  " + tr("Preparado para apilar (tomas en all/)", "Prepared for stacking (frames in all/)"))

    if others:
        everywhere = [obj, *others]
        out += ["", tr("EN TODA LA LIBRERÍA", "ACROSS THE LIBRARY"),
                "  " + tr("{n} sesiones · aceptadas {a} · rechazadas {r} · capturado {c}",
                          "{n} sessions · accepted {a} · rejected {r} · captured {c}", n=len(everywhere),
                          a=_hours(sum(o.total.accepted_seconds for o in everywhere)),
                          r=_hours(sum(s.seconds for o in everywhere for s in _by_state(o, lib.REJECTED))),
                          c=_hours(sum(o.total.seconds for o in everywhere)))]
    return "\n".join(out) + "\n"


def file_name(name: str) -> str:
    """Nombre sugerido para exportar (en el idioma de la interfaz), sin caracteres que el disco no admita."""
    safe = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).strip(" .") or "object"
    return safe + tr("_resumen.txt", "_summary.txt")
