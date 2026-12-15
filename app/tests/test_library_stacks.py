"""Apilados en la Biblioteca: no cuentan como tomas y el listado los marca. Offscreen, FITS sintéticos.

Los tres apilados imitan los de Astro Pixel Processor 2.0 (un master por filtro SHO): BITPIX -32, sin IMAGETYP,
FILTER ni DATE-OBS, con NUMFRAME, claves de integración y FILT-1.

Uso: python tests/test_library_stacks.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from astropy.io import fits

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits                         # noqa: E402
from astro_library import i18n                         # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library as lib               # noqa: E402
from astro_library import stack_detect as sd           # noqa: E402

fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def make_app_stack(path, filt, frames):
    hd = fits.Header()
    hd["SOFTWARE"] = "Astro Pixel Processor by Aries Productions"
    hd["INTEGRAT"] = ("Integration", "integration of light frames")
    hd["EXPTIME"] = 300.0 * frames
    hd["NUMFRAME"] = frames
    hd["INT-METH"] = "average"
    hd["OUTL-REJ"] = "adaptive rejection"
    hd["FILT-1"] = filt
    hd["SESSNUM"] = 1
    path.parent.mkdir(parents=True, exist_ok=True)
    fits.PrimaryHDU(np.full((60, 90), 0.05, np.float32), hd).writeto(path)
    return path


tmp = Path(tempfile.mkdtemp(prefix="lib_stacks_", dir=os.environ.get("IMPORT_TMP") or None))
base = tmp / "base"
obj = base / "Melote 15"
for n, f in enumerate(("Ha", "Oiii", "Sii")):
    make_fits(obj / f / f"Light_IC1805_300.0s_{f}_000{n}.fit", filt=None)
stacks = [make_app_stack(obj / f"melote_15_2024-{f}-session_1.fits", f, n)
          for f, n in (("Hydrogen-alpha", 36), ("Oxygen_III", 38), ("Sulphur_II", 29))]
only = make_app_stack(base / "solo_apilado" / "integracion.fits", "Hydrogen-alpha", 10)

scan = lib.scan_library(base)
o = {x.name: x for x in scan.objects}["Melote 15"]
check(o.total.frames == 3 and o.ignored == 3, f"3 tomas y 3 apilados ({o.total.frames}, {o.ignored})")
check(set(o.ignored_kinds) == {str(p) for p in stacks} and set(o.ignored_kinds.values()) == {sd.KIND_STACK},
      "los tres apilados se reconocen")
check(scan.ignored_kinds == {str(only): sd.KIND_STACK}, "carpeta con solo apilados")
ignored = {**scan.ignored_kinds, **o.ignored_kinds}
rows = {r.path: r for r in lib.list_files([base], base, [obj], ignored=ignored)}
check(all((rows[p].state, rows[p].kind) == (lib.ST_IGNORED, sd.KIND_STACK) for p in [*stacks, only]),
      "el listado los marca como apilados")
check(sum(r.state == lib.ST_NEW for r in rows.values()) == 3, "las tomas siguen sin analizar")

from PySide6.QtWidgets import QApplication              # noqa: E402

app = QApplication.instance() or QApplication([])
from astro_library import main as M, library_window as L   # noqa: E402

M.SETTINGS_PATH = tmp / "settings.json"                 # no tocar los ajustes reales
for lang, label in (("es", "Apilado"), ("en", "Stack")):
    i18n.set_language(lang)
    win = L.LibraryWindow(str(base))
    win.show()
    t = time.time()
    while (win._worker is not None or win.scan is None) and time.time() - t < 60:
        app.processEvents()
        time.sleep(0.01)
    win.item_for(obj).setSelected(True)
    while win.reading_headers and time.time() - t < 60:
        app.processEvents()
        time.sleep(0.01)
    items = [win.files.topLevelItem(i) for i in range(win.files.topLevelItemCount())]
    marked = [i for i in items if i.text(L.FILE_FILTER).startswith(label)]
    check(sorted(i.text(L.FILE_NAME) for i in marked) == sorted(p.name for p in stacks),
          f"[{lang}] columna Filtro dice «{label}» solo en los apilados")
    check(all(i.font(L.FILE_NAME).italic() == (i in marked) for i in items), f"[{lang}] solo ellos en cursiva")
    win.close()
    app.processEvents()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
