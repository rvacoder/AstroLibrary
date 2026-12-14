"""Crea FITS sintéticos mínimos (encabezado real, imagen pequeña) para las pruebas de importación."""
from pathlib import Path

import numpy as np
from astropy.io import fits


def make_fits(path, imagetyp="Light", date_obs="2026-12-09T11:10:11.839", exp=300.0, gain=100, temp=-10.0,
              filt="LPRO", creator="StellaVita 2.0.45", naxis=(64, 48), extra_bytes=0, **more):
    """Escribe un FITS 16 bit de ``naxis`` = (ancho, alto). ``extra_bytes`` cambia el tamaño del archivo."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = naxis
    hd = fits.Header()
    hd["IMAGETYP"] = imagetyp
    if date_obs:
        hd["DATE-OBS"] = date_obs
    hd["CREATOR"] = creator
    hd["EXPTIME"] = exp
    hd["GAIN"] = gain
    hd["CCD-TEMP"] = temp
    if filt is not None:
        hd["FILTER"] = filt
    for k, v in more.items():
        hd[k.replace("_", "-")] = v
    for i in range(extra_bytes // 80):
        hd["COMMENT"] = "pad %d" % i
    rng = np.random.default_rng(abs(hash(path.name)) % 2**32)
    fits.PrimaryHDU(rng.integers(100, 900, (h, w)).astype(np.uint16), hd).writeto(path, overwrite=True)
    return path
