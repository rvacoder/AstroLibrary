"""Astro Library: revisión, análisis de calidad y organización de tomas FITS de astrofotografía.

Arranque:  ``python -m fits_organizer [carpeta]`` desde ``app/`` (lo hacen ``run.bat`` / ``run.command``, en la raíz).

``APP_DIR`` es la carpeta ``app/``, la que contiene este paquete; en ella están ``data/`` y ``assets/`` (``RESOURCE_DIR``)
y en ella se escriben las preferencias, los respaldos y las cachés (``USER_DIR``). La raíz del proyecto queda solo
con los lanzadores.
"""
import os
import shutil
from pathlib import Path

# Nombres de cuando la app se llamaba «Fits Organizer»: solo para recuperar lo que guardó. Lo viejo se copia, no se borra.
OLD_USER_FOLDER = "Fits Organizer"
SETTINGS_FILE, OLD_SETTINGS_FILE = "astro_library_settings.json", "fits_organizer_settings.json"


def adopt_old_settings(path: Path) -> None:
    """Si ``path`` (los ajustes) aún no existe, empieza con los guardados con el nombre anterior, en la misma carpeta."""
    old = path.with_name(OLD_SETTINGS_FILE)
    try:
        if not path.exists() and old.is_file():
            shutil.copy2(old, path)
    except OSError:
        pass                                   # sin permiso: se arranca con los valores por defecto


def adopt_root_layout(app_dir: Path) -> None:
    """Versiones anteriores guardaban los datos del usuario en la raíz del proyecto, ahora en ``app/``. Copia a
    ``app_dir`` lo que haya allí; solo mientras ``app_dir`` no tenga ajustes, sin sobrescribir ni borrar nada."""
    root = app_dir.parent
    if app_dir.name != "app" or (app_dir / SETTINGS_FILE).exists() or (app_dir / OLD_SETTINGS_FILE).exists():
        return
    if not ((root / SETTINGS_FILE).is_file() or (root / OLD_SETTINGS_FILE).is_file()):
        return

    def copy_missing(source: str, target: str) -> None:
        if not os.path.exists(target):
            shutil.copy2(source, target)

    for name in (SETTINGS_FILE, OLD_SETTINGS_FILE, "data/user_filters.json", "backups"):
        source, target = root / name, app_dir / name
        try:
            if source.is_dir():
                shutil.copytree(source, target, copy_function=copy_missing, dirs_exist_ok=True)
            elif source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_missing(str(source), str(target))
        except (OSError, shutil.Error):
            pass                               # lo que no se pueda copiar sigue en la raíz


__version__ = "1.1.0-beta"

APP_DIR = Path(__file__).resolve().parent.parent
RESOURCE_DIR = APP_DIR
USER_DIR = APP_DIR
adopt_root_layout(APP_DIR)
