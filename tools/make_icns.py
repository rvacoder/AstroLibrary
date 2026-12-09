"""Genera ``assets/fits_organizer.icns`` (icono de macOS) a partir de ``assets/fits_organizer.png``.

No necesita ``iconutil`` (solo existe en macOS) ni Pillow: reescala con Qt (PySide6, ya en
``requirements.txt``) y escribe el contenedor ICNS a mano con entradas PNG (formato admitido desde
macOS 10.7). Se puede ejecutar en Windows, macOS o Linux:

    python tools/make_icns.py

Solo hace falta volver a ejecutarlo si cambia el PNG. Lo usa ``crear_acceso_directo.command`` para el
``Fits Organizer.app`` del Escritorio; la ventana de la app usa el PNG (``fits_organizer.main.app_icon``).
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage

HERE = Path(__file__).resolve().parents[1] / "assets"
SRC = HERE / "fits_organizer.png"
DST = HERE / "fits_organizer.icns"

# Tipo ICNS → lado en píxeles (las @2x son el doble del tamaño en puntos). Sin 1024: el PNG es de 512.
ENTRIES = (
    (b"icp4", 16), (b"icp5", 32), (b"icp6", 64), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512),
    (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512),
)


def png_bytes(img: QImage, side: int) -> bytes:
    if img.width() != side or img.height() != side:
        img = img.scaled(side, side, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    if not img.save(buf, "PNG"):
        raise RuntimeError(f"no se pudo codificar el PNG de {side} px")
    buf.close()
    return bytes(data)


def build_icns(img: QImage) -> bytes:
    body = b""
    for kind, side in ENTRIES:
        png = png_bytes(img, side)
        body += kind + struct.pack(">I", len(png) + 8) + png
    return b"icns" + struct.pack(">I", len(body) + 8) + body


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 (Qt lo necesita)
    img = QImage(str(SRC))
    if img.isNull():
        print(f"[ERROR] No se puede leer {SRC}")
        return 1
    img = img.convertToFormat(QImage.Format_ARGB32)
    DST.write_bytes(build_icns(img))
    print(f"{DST.name}: {DST.stat().st_size} bytes, {len(ENTRIES)} tamaños")
    return 0


if __name__ == "__main__":
    sys.exit(main())
