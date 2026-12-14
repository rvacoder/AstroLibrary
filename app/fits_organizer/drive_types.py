"""
drive_types.py
==============

Qué unidades son **externas** de verdad (las únicas que el modo Automático de «Importar» puede recorrer).

No vale «extraíble»: un SSD o disco USB aparece como fijo. Se mira el **bus** del disco que respalda la unidad:
Windows con ``IOCTL_STORAGE_QUERY_PROPERTY`` (ctypes: sin procesos, sin consola y sin permisos de administrador) y
macOS con ``diskutil info -plist``. Un SSD NVMe dentro de una carcasa USB se declara como USB y cuenta como externo.
**Si no se puede determinar, no es externa** (queda el modo Manual).

Este módulo no depende de Qt.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

# STORAGE_BUS_TYPE de Windows (winioctl.h)
BUS_1394, BUS_USB, BUS_SD, BUS_MMC = 4, 7, 12, 13
EXTERNAL_BUS_TYPES = frozenset({BUS_1394, BUS_USB, BUS_SD, BUS_MMC})

MAC_EXTERNAL_PROTOCOLS = frozenset({"usb", "securedigital", "firewire"})
DISKUTIL_TIMEOUT = 8.0


def windows_bus_is_external(bus: Optional[int]) -> bool:
    """USB, 1394, SD o MMC. NVMe, SATA/ATA, SAS, RAID, virtual, iSCSI o desconocido (``None``): no."""
    return bus in EXTERNAL_BUS_TYPES


def mac_info_is_external(info: Optional[dict]) -> bool:
    """Decide con la salida de ``diskutil info -plist``: las imágenes de disco no; USB / SD / FireWire sí (también el
    lector de tarjetas integrado, que se declara interno); el resto solo si ``Internal`` es ``False`` (Thunderbolt…)."""
    if not info:
        return False
    protocol = str(info.get("BusProtocol", "")).replace(" ", "").lower()
    if protocol == "diskimage":
        return False
    return protocol in MAC_EXTERNAL_PROTOCOLS or info.get("Internal") is False


def windows_bus_type(letter: str) -> Optional[int]:
    """Tipo de bus del disco que respalda ``letter:``; ``None`` si no se puede saber (red, error…)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.DeviceIoControl.restype = wintypes.BOOL
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    # acceso 0 (solo consultar), compartido lectura|escritura, OPEN_EXISTING
    handle = kernel.CreateFileW(f"\\\\.\\{letter}:", 0, 0x1 | 0x2, None, 3, 0, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return None
    try:
        query = (wintypes.DWORD * 3)(0, 0, 0)      # StorageDeviceProperty, PropertyStandardQuery
        out = ctypes.create_string_buffer(1024)
        got = wintypes.DWORD(0)
        ok = kernel.DeviceIoControl(handle, 0x002D1400, query, ctypes.sizeof(query),   # IOCTL_STORAGE_QUERY_PROPERTY
                                    out, ctypes.sizeof(out), ctypes.byref(got), None)
        if not ok or got.value < 32:
            return None
        return int.from_bytes(out.raw[28:32], "little")     # STORAGE_DEVICE_DESCRIPTOR.BusType
    finally:
        kernel.CloseHandle(handle)


def mac_disk_info(volume: Path) -> Optional[dict]:
    """``diskutil info -plist <volumen>``; ``None`` si falla (p. ej. un volumen de red) o tarda demasiado."""
    try:
        res = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", str(volume)],
                             capture_output=True, timeout=DISKUTIL_TIMEOUT, check=True)
        return plistlib.loads(res.stdout)
    except Exception:  # noqa: BLE001
        return None


def windows_external_letters(letters: str, system_letter: str,
                             bus_type: Callable[[str], Optional[int]] = windows_bus_type) -> list[str]:
    """De ``letters``, las que están en un bus externo, sin contar la unidad del sistema."""
    return [c for c in letters if c.upper() != system_letter.upper() and windows_bus_is_external(bus_type(c))]


def mounted_volumes() -> list[Path]:
    """Volúmenes montados que podrían ser externos (sin mirar el bus: es barato y vale para vigilar altas). Windows:
    unidades extraíbles o fijas con soporte puesto, sin la del sistema; macOS: ``/Volumes``."""
    if sys.platform.startswith("win"):
        import ctypes
        kernel = ctypes.windll.kernel32           # type: ignore[attr-defined]
        old = kernel.SetErrorMode(0x0001)
        try:
            mask = kernel.GetLogicalDrives()
            system = os.environ.get("SystemDrive", "C:")[:1].upper()
            return [Path(f"{c}:\\") for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                    if mask & (1 << i) and c != system and kernel.GetDriveTypeW(f"{c}:\\") in (2, 3)
                    and os.path.isdir(f"{c}:\\")]
        finally:
            kernel.SetErrorMode(old)
    found: list[Path] = []
    if sys.platform == "darwin" and Path("/Volumes").is_dir():
        for p in sorted(Path("/Volumes").iterdir()):
            try:
                if p.is_dir() and not os.path.samefile(p, "/"):
                    found.append(p)
            except OSError:
                continue
    return found


def is_external(volume: Path) -> bool:
    """¿El volumen está en un bus externo (USB, SD…)? Si no se puede saber, no."""
    if sys.platform.startswith("win"):
        return windows_bus_is_external(windows_bus_type(str(volume)[:1]))
    return sys.platform == "darwin" and mac_info_is_external(mac_disk_info(volume))


def external_drives() -> list[Path]:
    """Raíces de las unidades externas montadas. En otros sistemas no se determina el bus: lista vacía."""
    if sys.platform.startswith("win"):
        import ctypes
        kernel = ctypes.windll.kernel32           # type: ignore[attr-defined]
        old = kernel.SetErrorMode(0x0001)        # SEM_FAILCRITICALERRORS: sin diálogo «inserte un disco»
        try:
            mask = kernel.GetLogicalDrives()
            # solo extraíbles (2) y fijas (3): fuera red, CD, RAM y sin raíz
            letters = "".join(c for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                              if mask & (1 << i) and kernel.GetDriveTypeW(f"{c}:\\") in (2, 3))
            system = os.environ.get("SystemDrive", "C:")[:1]
            return [Path(f"{c}:\\") for c in windows_external_letters(letters, system)
                    if os.path.isdir(f"{c}:\\")]
        finally:
            kernel.SetErrorMode(old)
    found: list[Path] = []
    if sys.platform == "darwin":
        vols = Path("/Volumes")
        if vols.is_dir():
            for p in sorted(vols.iterdir()):
                try:
                    if p.is_dir() and not os.path.samefile(p, "/") and mac_info_is_external(mac_disk_info(p)):
                        found.append(p)
                except OSError:
                    continue
    return found
