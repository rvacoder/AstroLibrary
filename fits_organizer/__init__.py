"""Fits Organizer: revisión, análisis de calidad y organización de tomas FITS de astrofotografía.

Arranque:  ``python -m fits_organizer [carpeta]`` desde la carpeta de la app (lo hacen ``run.bat`` / ``run.command``).

``APP_DIR`` es la carpeta de la app (la que contiene este paquete): ahí están ``data/``, ``assets/`` y las
preferencias portables ``fits_organizer_settings.json``.
"""
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
