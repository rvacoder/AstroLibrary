"""Clasificación de unidades externas (drive_types.py) con datos simulados. Sin Qt ni FITS.

Uso: python tests/test_drive_types.py <carpeta_app>
En Windows, además lista (solo lectura) las unidades reales de este equipo con su bus.
"""
import sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))

from fits_organizer import drive_types as dt  # noqa: E402

failed = []


def check(cond, msg):
    print(("OK   " if cond else "FALLO ") + msg)
    if not cond:
        failed.append(msg)


# Windows: tipo de bus simulado por letra
BUSES = {"C": 17, "D": 17, "E": 7, "F": 7, "G": 11, "H": 3, "I": 12, "J": 13, "K": 4, "L": 14, "M": 15,
         "N": 9, "O": 10, "P": 8, "Q": 16, "R": 1, "S": 0, "T": None}
got = dt.windows_external_letters("".join(BUSES), "C", BUSES.get)
check(got == ["E", "F", "I", "J", "K"], f"solo USB, SD, MMC y 1394: {got}")
for bus, name in ((17, "NVMe"), (11, "SATA"), (None, "desconocido"), (0, "Unknown")):
    check(not dt.windows_bus_is_external(bus), f"{name} no es externo")
# un SSD NVMe en carcasa USB se declara USB
check(dt.windows_bus_is_external(7), "SSD NVMe en carcasa USB (bus USB) es externo")
check(dt.windows_external_letters("CE", "e", {"C": 7, "E": 7}.get) == ["C"], "la unidad del sistema nunca, ni por USB")

# macOS: diccionarios como los de `diskutil info -plist`
for info, expected, name in (
        ({"BusProtocol": "USB", "Internal": False}, True, "USB"),
        ({"BusProtocol": "PCI-Express", "Internal": False}, True, "NVMe Thunderbolt"),
        ({"BusProtocol": "Secure Digital", "Internal": True}, True, "lector SD integrado"),
        ({"BusProtocol": "PCI-Express", "Internal": True}, False, "NVMe interno"),
        ({"BusProtocol": "Apple Fabric", "Internal": True}, False, "disco interno Apple Silicon"),
        ({"BusProtocol": "SATA", "Internal": True}, False, "SATA interno"),
        ({"BusProtocol": "Disk Image", "Internal": False}, False, "imagen de disco"),
        ({"BusProtocol": "SATA"}, False, "sin dato Internal"),
        ({}, False, "vacío"),
        (None, False, "diskutil falló")):
    check(dt.mac_info_is_external(info) is expected, f"macOS {name} → {expected}")

if sys.platform.startswith("win"):
    import ctypes
    import os
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    print("\nUnidades reales (solo lectura):")
    for i in range(26):
        if mask & (1 << i):
            c = chr(65 + i)
            bus = dt.windows_bus_type(c)
            system = c + ":" == os.environ.get("SystemDrive", "C:").upper()
            ext = not system and dt.windows_bus_is_external(bus)
            print(f"  {c}:  bus={bus}  {'sistema' if system else 'EXTERNA' if ext else 'no externa'}")
    print("detect_drives:", [str(p) for p in dt.external_drives()])

print("\n" + ("FALLOS: %d" % len(failed) if failed else "Todo OK"))
sys.exit(1 if failed else 0)
