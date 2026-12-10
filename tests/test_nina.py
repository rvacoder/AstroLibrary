"""Archivos de N.I.N.A.: nombres de ejemplo, plantillas de carpetas y encabezados típicos.

python tests/test_nina.py .
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_fits import make_fits                                  # noqa: E402
from fits_organizer import importer as im                         # noqa: E402
from fits_organizer import library as lib                         # noqa: E402
from fits_organizer.name_parser import parse_name                 # noqa: E402

FAILS = []


def check(ok, text):
    print(("ok   " if ok else "FALLA ") + text)
    if not ok:
        FAILS.append(text)


# nombre: (tipo, objeto, filtro, exposición, ganancia, temperatura)
EXAMPLES = {
    "M42_Light_300s_2026-12-09T21-04_Ha_001.fits": ("Light", "M42", "Ha", 300, None, None),
    "NGC7000_LIGHT_180s_OIII_G100_T-10C_0045.fits": ("Light", "NGC7000", "OIII", 180, 100, -10),
    "IC434_LIGHT_600s_Luminance_0012.xisf": ("Light", "IC434", "Luminance", 600, None, None),
    "Flat_0.42s_OIII_G100_T-10C_0001.fits": ("Flat", None, "OIII", 0.42, 100, -10),
    "Dark_300s_G100_T-10C_0015.fits": ("Dark", None, "", 300, 100, -10),
    "Bias_0s_G100_T-10C_0001.fits": ("Bias", None, "", 0, 100, -10),
    "M31_Mono_LIGHT_120s_Red_0014.fits": ("Light", "M31", "Red", 120, None, None),
    "NGC6888_Ha_600sec_Gain100_002.fits": (None, "NGC6888", "Ha", 600, 100, None),
    "M16_LIGHT_HFR_2.14_FWHM_3.12_0054.fits": ("Light", "M16", "", None, None, None),
    "NGC2244_300s_Ha_GUIDE_0.45_0011.fits": (None, "NGC2244", "Ha", 300, None, None),
}

for name, (kind, obj, filt, exp, gain, temp) in EXAMPLES.items():
    d = parse_name(name)
    found = None if kind in ("Flat", "Dark", "Bias") else im.object_from_filename(name)
    check((d.kind, found, d.filter, d.exp, d.gain, d.temp) == (kind, obj, filt, exp, gain, temp),
          f"{name}: {d.kind} {found} {d.filter!r} {d.exp} g{d.gain} {d.temp}C")

# nombres sin catálogo y con filtro de una letra: nada técnico entra en el objeto
check(im.object_from_filename("Rosette_LIGHT_180s_OIII_G100_T-10C_0001.fits") == "Rosette", "objeto sin catálogo")
check(im.object_from_filename("2026-12-09_21-04-33_B_-10.00_300.00s_0001.fits") is None,
      "plantilla por defecto de N.I.N.A.: «B_-10.00» no es Barnard 10")
check(parse_name("Dark_Shark_Nebula_LIGHT_300s_Ha_001.fits").kind == "Light", "«Dark Shark» no es un dark")
check(parse_name("x_700.6ms_0001.fits").exp == 0.7006, "milisegundos")
check(im.night_of(None, "M42_2026-12-09T21-04_Ha.fits") == "2026-12-09", "noche desde la hora del nombre")
check(im.night_of(None, "2026-12-10_01-04-33_Ha.fits") == "2026-12-09", "tras medianoche: noche anterior")

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    src = tmp / "nina"
    full = dict(creator="", SWCREATE="N.I.N.A. 3.1.0.9001 (x64)", INSTRUME="ZWO ASI2600MM Pro", FOCALLEN=550.0)
    # plantilla <objeto>/<fecha>/<tipo>/<filtro>/, con encabezado completo
    make_fits(src / "NGC 7000" / "2026-12-09" / "LIGHT" / "Ha" / "a_0001.fits", "LIGHT", filt="Ha",
              OBJECT="NGC 7000", date_obs="2026-12-09T23:30:00", **full)
    # igual sin SWCREATE: el objeto sale de las carpetas (ni la fecha ni el filtro)
    make_fits(src / "M 31" / "2026-12-09" / "LIGHT" / "b_0001.fits", "LIGHT", creator="")
    # sin FILTER, EXPTIME ni GAIN en el encabezado: del nombre
    p = make_fits(src / "sueltos" / "M42_Light_300s_2026-12-09T21-04_Ha_001.fits", "LIGHT", filt=None, creator="")
    # sin IMAGETYP: el tipo sale del nombre
    from astropy.io import fits
    for n in EXAMPLES:
        if n.endswith(".fits"):
            q = make_fits(src / "sueltos" / n, "LIGHT", filt=None, creator="", exp=1.0)
            with fits.open(q, mode="update", memmap=False) as h:
                for k in ("IMAGETYP", "EXPTIME", "GAIN", "CCD-TEMP"):
                    del h[0].header[k]
    (src / "sueltos" / "IC434_LIGHT_600s_Luminance_0012.xisf").write_bytes(b"XISF0100" + bytes(64))

    res = im.scan_paths([src])
    by = {i.name: i for i in res.items}
    a = by["a_0001.fits"]
    check((a.kind, a.obj, a.filter, a.camera, a.night, a.focal) ==
          ("Light", "NGC7000", "Ha", "ASI2600MM", im.night_of("2026-12-09T23:30:00"), 550.0), f"encabezado N.I.N.A.: {a}")
    check(by["b_0001.fits"].obj == "M31", f"carpetas de plantilla: {by['b_0001.fits'].obj}")
    for n, (kind, obj, filt, exp, gain, temp) in EXAMPLES.items():
        if n.endswith(".xisf"):
            continue
        i = by.get(n)
        want_filter = "" if kind in ("Dark", "Bias") else filt
        check(i is not None and (i.kind, i.obj, i.filter, i.exp, i.gain, i.temp) ==
              (kind or "Light", obj, want_filter, exp, gain, temp),
              f"sin encabezado, {n}: " + (f"{i.kind} {i.obj} {i.filter!r} {i.exp} {i.gain} {i.temp}" if i else "omitido"))
    check([x.name for x in res.xisf] == ["IC434_LIGHT_600s_Luminance_0012.xisf"], "XISF anotado, no importado")

    # Biblioteca: filtro y exposición del nombre cuando el encabezado no los trae
    cols = lib.frame_columns(src / "sueltos" / "M42_Light_300s_2026-12-09T21-04_Ha_001.fits")
    check(cols.filter == "Ha", f"listado, filtro: {cols}")

    base = tmp / "lib"
    obj = base / "M42" / "light" / "Ha"
    make_fits(obj / "M42_Light_300s_2026-12-09T21-04_Ha_001.fits", "LIGHT", creator="")
    o = lib.scan_object(base / "M42")
    check(len(o.columns) == 1 and next(iter(o.columns.values())).width == 64, "el escaneo deja las columnas leídas")

print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS")
sys.exit(1 if FAILS else 0)
