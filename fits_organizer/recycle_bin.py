"""
recycle_bin.py
==============

Windows: **¿de verdad iría esto a la Papelera?** Sin Qt.

Ni ``SHFileOperation`` ni ``IFileOperation`` lo garantizan: en una ruta de red, una unidad extraíble, con la
Papelera desactivada o con algo mayor que su capacidad, Windows borra **para siempre** aunque se pida reciclar
(comprobado con una ruta ``\\\\equipo\\recurso``, incluso con la vía de ``send2trash`` que usa pywin32). Por eso se
comprueba **antes** y, ante la duda, no se borra. En macOS y Linux ``send2trash`` falla en vez de borrar.
"""

from __future__ import annotations

import ctypes
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .i18n import tr

DRIVE_FIXED = 3
_GB = 1024 ** 3


@dataclass
class VolumeFacts:
    drive_type: int = 0                       # GetDriveTypeW
    has_bin: bool = False                     # SHQueryRecycleBinW responde
    disabled: bool = False                    # «eliminar sin pasar por la Papelera» (usuario o directiva)
    capacity: Optional[int] = None            # bytes que admite la Papelera de la unidad


def default_capacity(total: int) -> int:
    """Tamaño que Windows da a una Papelera sin configurar: 10 % de los primeros 40 GB y 5 % del resto."""
    first = min(total, 40 * _GB)
    return first // 10 + (total - first) // 20


def _registry_value(hive, key: str, name: str) -> Optional[int]:
    import winreg
    try:
        with winreg.OpenKey(hive, key) as handle:
            return int(winreg.QueryValueEx(handle, name)[0])
    except (OSError, ValueError, TypeError):
        return None


def volume_facts(root: str) -> VolumeFacts:
    """Datos de la unidad ``root`` (``D:\\``). Solo Windows; solo lee."""
    import winreg
    kernel32, shell32 = ctypes.windll.kernel32, ctypes.windll.shell32
    facts = VolumeFacts(drive_type=int(kernel32.GetDriveTypeW(root)))
    if facts.drive_type != DRIVE_FIXED:
        return facts

    class Info(ctypes.Structure):                       # SHQUERYRBINFO (sin relleno extra en 64 bits)
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]

    info = Info()
    info.cbSize = ctypes.sizeof(Info)
    facts.has_bin = shell32.SHQueryRecycleBinW(root, ctypes.byref(info)) == 0
    explorer = r"Software\Microsoft\Windows\CurrentVersion"
    facts.disabled = any(_registry_value(hive, explorer + r"\Policies\Explorer", "NoRecycleFiles") == 1
                         for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE))
    capacity = None
    name = ctypes.create_unicode_buffer(64)
    if kernel32.GetVolumeNameForVolumeMountPointW(root, name, 64):
        text = name.value                               # \\?\Volume{guid}\
        guid = text[text.find("{"):text.find("}") + 1]
        key = explorer + r"\Explorer\BitBucket\Volume" + "\\" + guid
        facts.disabled = facts.disabled or _registry_value(winreg.HKEY_CURRENT_USER, key, "NukeOnDelete") == 1
        megabytes = _registry_value(winreg.HKEY_CURRENT_USER, key, "MaxCapacity")
        capacity = None if megabytes is None else megabytes * 1024 * 1024
    facts.capacity = default_capacity(shutil.disk_usage(root).total) if capacity is None else capacity
    return facts


def size_of(path: Path) -> int:
    """Bytes de un archivo, o de todo lo que hay en una carpeta (sin seguir enlaces)."""
    if not os.path.isdir(path):
        return os.lstat(path).st_size
    total = 0
    for dirpath, _dirs, names in os.walk(path):
        for name in names:
            total += os.lstat(os.path.join(dirpath, name)).st_size
    return total


def blocker(path, facts_of=volume_facts) -> Optional[str]:
    """Motivo por el que ``path`` no iría a la Papelera, o ``None`` si es seguro enviarlo. Solo para Windows."""
    # realpath: una unidad de red asignada, ``subst`` o un enlace se resuelven a donde están de verdad
    real = os.path.realpath(str(path))
    if real.startswith("\\\\?\\") and not real.startswith("\\\\?\\UNC\\"):
        real = real[4:]
    drive = os.path.splitdrive(real)[0]
    if real.startswith("\\\\") or len(drive) != 2:
        return tr("es una ruta de red, sin Papelera", "it is a network path, which has no Recycle Bin")
    try:
        facts = facts_of(drive + "\\")
        size = size_of(path)
    except OSError as exc:
        return tr("no se pudo comprobar la Papelera: {e}", "the Recycle Bin could not be checked: {e}", e=exc)
    if facts.drive_type != DRIVE_FIXED or not facts.has_bin:
        return tr("la unidad {d} no tiene Papelera (extraíble o de red)",
                  "drive {d} has no Recycle Bin (removable or network)", d=drive)
    if facts.disabled:
        return tr("la Papelera de {d} está desactivada en Windows", "the Recycle Bin of {d} is turned off in Windows",
                  d=drive)
    if facts.capacity is not None and size > facts.capacity:
        return tr("no cabe en la Papelera de {d}", "it does not fit in the Recycle Bin of {d}", d=drive)
    return None
