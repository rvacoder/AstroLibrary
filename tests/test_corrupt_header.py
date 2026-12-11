"""FITS con el encabezado dañado: se marca como ilegible al momento y no detiene el escaneo (sin Qt).

    python tests/test_corrupt_header.py .
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")

import numpy as np
from astropy.io import fits

from fits_organizer import library as lib
from fits_organizer.fits_processor import CorruptHeaderError, check_header, load_image_data, read_frame_info

FAILS = []


def check(ok, name):
    print(("ok   " if ok else "FALLO ") + name)
    if not ok:
        FAILS.append(name)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp) / "Sh2-292" / "light"
    folder.mkdir(parents=True)
    good = folder / "good.fit"
    hdu = fits.PrimaryHDU(np.full((2000, 2000), 1000, dtype=np.uint16))
    hdu.header["IMAGETYP"] = "Light"
    hdu.header["EXPTIME"] = 300.0
    for n in range(100):                       # encabezado de varios bloques
        hdu.header["HISTORY"] = f"step {n}"
    hdu.writeto(good)
    data = good.read_bytes()
    end = next(i for i in range(0, len(data), 80) if data[i:i + 8] == b"END     ")
    bad = folder / "bad.fit"                   # sin END, como el archivo real
    bad.write_bytes(data[:end] + b" " * 80 + data[end + 80:])
    zeros = folder / "zeros.fit"               # copia a medias: solo ceros
    zeros.write_bytes(bytes(len(data)))

    check_header(good)
    check(True, "un encabezado largo y correcto pasa")
    for path in (bad, zeros):
        start = time.time()
        try:
            load_image_data(path)
            raised = False
        except CorruptHeaderError:
            raised = True
        info = read_frame_info(path)
        check(raised and bool(info.error) and time.time() - start < 2, f"{path.name}: ilegible y al momento")
    scan = lib.scan_library(folder.parent)
    obj = scan.objects[0]
    check(obj.total.frames == 3 and sorted(p.name for p in obj.unreadable) == ["bad.fit", "zeros.fit"],
          "el escaneo termina y los lista como ilegibles")

print("TODO OK" if not FAILS else f"FALLOS: {FAILS}")
sys.exit(1 if FAILS else 0)
