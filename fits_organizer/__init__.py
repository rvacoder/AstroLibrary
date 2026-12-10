"""Astro Library: revisión, análisis de calidad y organización de tomas FITS de astrofotografía.

Arranque:  ``python -m fits_organizer [carpeta]`` desde la carpeta de la app (lo hacen ``run.bat`` / ``run.command``),
o el ejecutable empaquetado con PyInstaller (``packaging/``).

Tres carpetas, que desde el código fuente son la misma:

* ``APP_DIR``: la carpeta de la app (desde el código, la que contiene este paquete; en el ejecutable, la que contiene el .exe).
* ``RESOURCE_DIR``: de solo lectura, donde están ``data/`` y ``assets/`` (en el ejecutable, la carpeta interna de PyInstaller).
* ``USER_DIR``: donde se escriben las preferencias (``astro_library_settings.json``) y ``data/user_filters.json``.
  Desde el código y en el ejecutable portable es ``APP_DIR``; si el ejecutable está en una carpeta sin permiso de
  escritura (p. ej. Archivos de programa), pasa a la carpeta de datos del usuario del sistema.
"""
import os
import shutil
import sys
import uuid
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))


def _is_writable(folder: Path) -> bool:
    """¿Se puede crear un archivo en ``folder``? (prueba real: ``os.access`` no es fiable en Windows)."""
    probe = folder / f".write_test_{uuid.uuid4().hex}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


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


def adopt_old_user_folder(new: Path) -> None:
    """Copia a la carpeta de datos ``new`` lo que haya en la antigua. Solo mientras ``new`` no tenga ajustes (así lo
    ya guardado con el nombre nuevo manda y no reaparece lo que se borre después); nunca sobrescribe."""
    old = new.parent / OLD_USER_FOLDER
    if not old.is_dir() or (new / SETTINGS_FILE).exists() or (new / OLD_SETTINGS_FILE).exists():
        return

    def copy_missing(source: str, target: str) -> None:
        if not os.path.exists(target):
            shutil.copy2(source, target)

    try:
        shutil.copytree(old, new, copy_function=copy_missing, dirs_exist_ok=True)
    except (OSError, shutil.Error):
        pass                                   # lo que no se pueda copiar sigue en la carpeta antigua


def _user_data_dir() -> Path:
    """Carpeta de datos por usuario del sistema (solo para el ejecutable sin permiso de escritura junto al .exe)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "Astro Library"


__version__ = "1.0.0"

if FROZEN:
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
    if _is_writable(APP_DIR):
        USER_DIR = APP_DIR
    else:
        USER_DIR = _user_data_dir()
        try:
            USER_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        adopt_old_user_folder(USER_DIR)
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    RESOURCE_DIR = APP_DIR
    USER_DIR = APP_DIR
