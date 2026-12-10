"""
disk_names.py
=============

Lo que la app escribe en el disco va **siempre en inglés**. Aquí se renombra lo que versiones anteriores escribieron
en español. Sin Qt.

    <librería>/_catalogo                    → _catalog
    <librería>/_Importaciones               → _imports            (importacion_*.json → import_*.json)
    <librería>/_Calibracion                 → _Calibration
    <librería>/<CÁMARA>/00_CALIBRACION_MAESTRA → 00_MASTER_CALIBRATION

Nunca se sobrescribe ni se borra un archivo: si ya existe la carpeta nueva, el contenido se junta con ella y lo que
choque por nombre entra con el sufijo ``_old``. Solo se quita la carpeta antigua cuando queda vacía.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import folder_move as fm
from . import structure as st

CATALOG, LEGACY_CATALOG = "_catalog", "_catalogo"                     # i18n: ok
IMPORTS, LEGACY_IMPORTS = "_imports", "_Importaciones"                # i18n: ok
CALIB, LEGACY_CALIB = "_Calibration", "_Calibracion"                  # i18n: ok
# prefijo antiguo → nuevo, para los archivos que van dentro de esas carpetas
_FILES = (("library_raiz_", "library_root_"),                         # i18n: ok
          ("library_antes_de_restaurar_", "library_before_restore_"), # i18n: ok
          ("importacion_", "import_"))                                # i18n: ok


@dataclass
class Report:
    renamed: list = field(default_factory=list)      # (antes, después), relativos a la librería
    kept_both: list = field(default_factory=list)    # nombres que chocaban y entraron como «_old»
    failed: list = field(default_factory=list)       # (carpeta, motivo): se sigue usando con su nombre antiguo


def _free_name(path: Path) -> Path:
    candidate, n = path.with_name(f"{path.stem}_old{path.suffix}"), 1
    while candidate.exists():
        n += 1
        candidate = path.with_name(f"{path.stem}_old{n}{path.suffix}")
    return candidate


def _merge(old: Path, new: Path, report: Report) -> None:
    """Pasa lo de ``old`` a ``new`` sin pisar nada y quita ``old`` si queda vacía."""
    for child in list(old.iterdir()):
        target = new / child.name
        if not target.exists():
            fm.rename(child, target)
        elif child.is_dir() and target.is_dir():
            _merge(child, target, report)
        else:
            kept = _free_name(target)
            os.rename(child, kept)
            report.kept_both.append(str(kept))
    os.rmdir(old)


def move_dir(old: Path, new: Path, report: Report, base: Path) -> None:
    try:
        if not old.is_dir():
            return
        if new.exists():
            if not new.is_dir():
                raise OSError(f"{new.name}: no es una carpeta / not a folder")     # i18n: ok
            _merge(old, new, report)
        else:
            fm.rename(old, new)
        report.renamed.append((old.relative_to(base).as_posix(), new.relative_to(base).as_posix()))
    except OSError as exc:
        report.failed.append((str(old), str(exc)))


def rename_files(folder: Path, report: Report) -> None:
    """Los archivos con nombre en español dentro de ``folder``."""
    try:
        children = [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return
    for path in children:
        for old, new in _FILES:
            if path.name.startswith(old):
                target = path.with_name(new + path.name[len(old):])
                if target.exists():
                    target = _free_name(target)
                try:
                    os.rename(path, target)
                except OSError as exc:
                    report.failed.append((str(path), str(exc)))
                break


def is_library(base: Path) -> bool:
    """Solo se renombra dentro de una librería de la app, no en una carpeta cualquiera."""
    base = Path(base)
    if any((base / name).is_dir() for name in (CATALOG, LEGACY_CATALOG, IMPORTS, LEGACY_IMPORTS)) \
            or (base / "library.db").is_file():
        return True
    try:
        return any(st.is_camera_dir(p) for p in base.iterdir() if p.is_dir())
    except OSError:
        return False


def migrate_library(base: Path) -> Report:
    """Todo lo antiguo de la librería ``base``, a sus nombres en inglés."""
    base = Path(base)
    report = Report()
    if not base.is_dir() or not is_library(base):
        return report
    # El catálogo lo mueve catalog_backup.migrate, que además junta los equipos de dos library.db
    from . import catalog_backup as bk
    bk.migrate(base, report)
    for old, new in ((LEGACY_IMPORTS, IMPORTS), (LEGACY_CALIB, CALIB)):
        move_dir(base / old, base / new, report, base)
    rename_files(base / IMPORTS, report)
    try:
        cameras = [p for p in base.iterdir() if p.is_dir() and not p.name.startswith("_")]
    except OSError:
        cameras = []
    for camera in cameras:
        move_dir(camera / st.LEGACY_MASTER_DIR, camera / st.MASTER_DIR, report, base)
    mirror = bk.mirror_dir(base)
    if mirror is not None and mirror.name.startswith("drive_"):
        old = mirror.with_name("disco_" + mirror.name[len("drive_"):])              # i18n: ok
        move_dir(old, mirror, report, mirror.parent)
    return report
