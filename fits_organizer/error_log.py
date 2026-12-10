"""
error_log.py
============

Registro de errores inesperados (``fits_organizer.log``, junto a los ajustes). Sin Qt. No se versiona ni se envía a
ningún sitio.
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

FILE_NAME = "fits_organizer.log"
MAX_BYTES = 1_000_000                    # al pasarse, el anterior queda en ``.1`` y se empieza otro
path: Optional[Path] = None              # lo fija la app al arrancar; sin él no se registra nada


def write(text: str) -> None:
    if path is None:
        return
    try:
        if path.is_file() and path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text.rstrip()}\n")
    except OSError:
        pass


def install(folder: Path) -> None:
    """Anota las excepciones no capturadas, sin cambiar lo que ya pasaba con ellas."""
    global path
    path = Path(folder) / FILE_NAME
    previous = sys.excepthook

    def hook(kind, value, tb) -> None:
        write("".join(traceback.format_exception(kind, value, tb)))
        previous(kind, value, tb)

    sys.excepthook = hook
