"""
reanalysis.py
=============

Rondas de rechazo. Los umbrales se calculan con la estadística del lote, así que al borrar las peores tomas el
umbral se aprieta y un nuevo análisis puede rechazar otras. Aquí está el registro de eso, que va en el bloque
``session`` del JSON del objeto (clave ``reanalysis``, todo en inglés en disco):

``{"pending": bool, "round": int, "rejected": int, "previous": int | None}``

``pending`` es la marca «Re-análisis recomendado»; ``rejected`` las rechazadas de la ronda ``round``. Sin Qt.
"""

from __future__ import annotations

from typing import Optional

from .i18n import plural, tr

KEY = "reanalysis"


def clean(record) -> Optional[dict]:
    """El registro leído de un JSON, o None si falta o no vale."""
    if not isinstance(record, dict):
        return None
    number, rejected, previous = record.get("round"), record.get("rejected"), record.get("previous")
    if not isinstance(number, int) or not isinstance(rejected, int):
        return None
    return {"pending": bool(record.get("pending")), "round": number, "rejected": rejected,
            "previous": previous if isinstance(previous, int) else None}


def is_pending(record) -> bool:
    return bool(clean(record) and record["pending"])


def after_delete(record, rejected_before: int) -> dict:
    """Se borraron tomas rechazadas; ``rejected_before`` son las que había justo antes de borrar."""
    record = clean(record)
    if record is None:
        return {"pending": True, "round": 1, "rejected": rejected_before, "previous": None}
    if not record["pending"]:                  # los borrados de una misma ronda no cambian su cifra
        record["rejected"] = rejected_before
    record["pending"] = True
    return record


def after_evaluation(record, rejected: int, new_data: bool = False) -> Optional[dict]:
    """Se volvieron a calcular los umbrales y ahora hay ``rejected`` rechazadas. ``new_data``: se midieron tomas."""
    record = clean(record)
    if record is None:
        return None
    if record["pending"]:
        return {"pending": False, "round": record["round"] + 1, "rejected": rejected, "previous": record["rejected"]}
    if new_data:                               # otra noche, otro lote: las rondas anteriores ya no comparan
        return None
    record["rejected"] = rejected
    return record


def recommended_text() -> str:
    return tr("Re-análisis recomendado", "Re-analysis recommended")


def round_text(record) -> str:
    """«Ronda 2: 4 rechazadas, antes 18», o vacío si aún no hay una segunda ronda."""
    record = clean(record)
    if record is None or record["previous"] is None:
        return ""
    return plural(record["rejected"], "Ronda {r}: {n} rechazada, antes {p}", "Ronda {r}: {n} rechazadas, antes {p}",
                  "Round {r}: {n} rejected, previously {p}", "Round {r}: {n} rejected, previously {p}",
                  r=record["round"], p=record["previous"])


def deleted_text(count: int) -> str:
    return plural(count, "Se borró {n} toma rechazada.", "Se borraron {n} tomas rechazadas.",
                  "{n} rejected frame was deleted.", "{n} rejected frames were deleted.") + " " + tr(
        "Los umbrales se calculan con el promedio del lote, así que conviene volver a analizar: puede aparecer otra "
        "tanda de rechazos más leves.",
        "Thresholds are computed from the batch average, so it is worth analyzing again: another, milder batch of "
        "rejections may show up.")
