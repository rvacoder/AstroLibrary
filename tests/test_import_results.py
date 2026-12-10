"""Importar resultados: apilados → ``stacked/``, procesados e imágenes → ``processed/``. FITS sintéticos, sin Qt
salvo la última parte (diálogo offscreen).

Uso: python tests/test_import_results.py <carpeta_app> [carpeta_capturas]
"""
import os
import sys
import tempfile
import time
from datetime import timedelta, timezone
from functools import partial
from pathlib import Path

import numpy as np
from astropy.io import fits

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits as _make_fits                    # noqa: E402
from fits_organizer import catalog as cat, i18n, importer as im  # noqa: E402
from fits_organizer import import_log as ilog, library as lib, stack_detect as sd   # noqa: E402

make_fits = partial(_make_fits, FOCALLEN=854, INSTRUME="ZWO ASI2600MM Pro")
TZ = timezone(timedelta(hours=-6))
fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def app_stack(path, frames=36):
    """Como los masters de Astro Pixel Processor: sin IMAGETYP, FILTER, DATE-OBS ni INSTRUME."""
    hd = fits.Header()
    hd["SOFTWARE"] = "Astro Pixel Processor by Aries Productions"
    hd["EXPTIME"] = 300.0 * frames
    hd["NUMFRAME"] = frames
    path.parent.mkdir(parents=True, exist_ok=True)
    fits.PrimaryHDU(np.full((60, 90), frames / 100, np.float32), hd).writeto(path)
    return path


def blob(path, size, seed=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(np.random.default_rng(seed).integers(0, 255, size).astype(np.uint8).tobytes())
    return path


def make_source(root):
    obj = root / "[IC1805] Melote 15"
    lights = [make_fits(obj / "Ha" / f"Light_IC1805_300.0s_H_gain101_2024012{n}-194234_000{n}.fit",
                        date_obs=f"2024-01-2{n}T03:00:00", filt="H", extra_bytes=8000) for n in (2, 3)]
    stacks = [app_stack(obj / f"melote_15_2024-{f}-session_1.fits", n)
              for f, n in (("Hydrogen-alpha", 36), ("Oxygen_III", 38))]
    images = [blob(obj / n, 5000, k) for k, n in enumerate(("Hubble.tif", "melote_final.png", "melote_final.jpeg"))]
    # vista previa de una toma (ASIAIR) y miniatura suelta: no se importan; un ._ de macOS tampoco
    blob(obj / "Ha" / f"{lights[0].stem}_thn.jpg", 600)
    blob(obj / "Ha" / "otra_cosa_thumb.jpg", 600)
    blob(obj / "._Hubble.tif", 100)
    return obj, lights, stacks, images


i18n.set_language("es")
tmp = Path(tempfile.mkdtemp(prefix="results_", dir=os.environ.get("IMPORT_TMP") or None))
base = tmp / "base"
base.mkdir()
cat.Catalog(base).add_telescope("T854", 854)
obj, lights, stacks, images = make_source(tmp / "usb")

scan = im.scan_paths([obj], tz=TZ)
kinds = {i.name: (i.kind, i.obj) for i in scan.items}
check(all(kinds[p.name] == (im.KIND_STACKED, "IC1805") for p in stacks), "apilados de APP → Stacked IC1805")
check(all(kinds[p.name] == (im.KIND_PROCESSED, "IC1805") for p in images), "tif/png/jpeg → Processed IC1805")
check(all(kinds[p.name][0] == im.KIND_LIGHT for p in lights), "las lights siguen siendo lights")
check(len(scan.previews) == 2 and not any(i.name.endswith(("_thn.jpg", "_thumb.jpg")) for i in scan.items),
      "las vistas previas no se importan")
check(not scan.unclassified and len(scan.items) == 7, "nada sin tipo ni de más")

# solo los apilados y las imágenes, arrastrados como archivos sueltos
loose = im.scan_paths(stacks + images, tz=TZ)
check({(i.kind, i.obj) for i in loose.items} == {(im.KIND_STACKED, "IC1805"), (im.KIND_PROCESSED, "IC1805")},
      "archivos sueltos: se aceptan y el objeto sale de la carpeta «[IC1805] …»")

# intermedios, master de calibración y FITS en coma flotante sin pistas
extra = tmp / "extra" / "M31"
pp = make_fits(extra / "pp_light_0001.fit", imagetyp="Light", HISTORY="Calibration with Siril")
master = app_stack(extra / "masterDark_300s.fits", 20)
plain = extra / "veil.fits"
fits.PrimaryHDU(np.zeros((40, 60), np.float32)).writeto(plain)
got = {i.name: i.kind for i in im.scan_paths([extra], tz=TZ).items}
check(got.get(pp.name) == im.KIND_PROCESSED, "intermedio calibrado → Processed")
check(got.get(plain.name) == im.KIND_PROCESSED, "FITS float sin tipo → Processed")
check(got.get(master.name) not in im.RESULT_KINDS, "un master dark no es el apilado de un objeto")
usb = im.scan_source(im.SourceInfo(im.SRC_GENERIC, obj, obj, [obj]), tz=TZ)
check(not any(i.path.suffix.lower() in im.PICTURE_EXTENSIONS for i in usb.items), "modo Automático: sin imágenes")

# sin lights ni sesiones no hay dónde guardarlos
plan = im.build_plan(loose.items, base, False, scan=loose)
check(not plan.ok and len(plan.results) == 1 and not plan.results[0].options, "sin sesiones: bloqueado con aviso")

# junto con las lights: a su sesión
plan = im.build_plan(scan.items, base, False, scan=scan)
check(plan.ok and plan.results[0].choice is not None, f"plan con la sesión de las lights ({plan.blockers})")
rep = im.execute_plan(plan, journal=ilog.ImportJournal())
check(not rep.errors and rep.copied == 7, f"7 copiados ({rep.copied}, {rep.errors})")
session = next(base.glob("*/2024/Session_*"))
target = session / "IC1805"
check(sorted(p.name for p in (target / "stacked").iterdir()) == sorted(p.name for p in stacks), "stacked/")
check(sorted(p.name for p in (target / "processed").iterdir()) == sorted(p.name for p in images), "processed/")
check((target / "processed" / images[0].name).read_bytes() == images[0].read_bytes(), "imagen idéntica al origen")
check(list(rep.objects) == ["IC1805"] and not list(base.rglob("*_thn.jpg")), "solo IC1805, sin previews")

# la Biblioteca: no cuentan como tomas y el listado lo dice
lscan = lib.scan_library(base)
o = lscan.objects[0]
check(o.total.frames == 2, f"2 tomas ({o.total.frames})")
rows = {r.path.name: r for r in lib.list_files([o.path], base, [o.path])}
check((rows[stacks[0].name].state, rows[stacks[0].name].kind) == (lib.ST_IGNORED, sd.KIND_STACK), "listado: apilado")
check(rows["Hubble.tif"].state == lib.ST_OTHER, "listado: la imagen no es una toma")

# repetir: todo saltado
again = im.build_plan(scan.items, base, False, scan=scan)
check(again.ok and not again.to_write and len(again.skipped) == 7, "volver a importar no duplica")

# Deimportar la copia
undo = ilog.undo_import(ilog.last_import(base))
check(not undo.errors and not list(base.rglob("*.tif")) and not list(base.rglob("*.fits"))
      and all(p.is_file() for p in stacks + images), f"Deimportar quita lo copiado ({undo.errors})")

# solo resultados cuando las lights ya están: se propone la sesión del objeto; mover y deshacer
lp = im.build_plan([i for i in scan.items if i.kind == im.KIND_LIGHT], base, False)
im.execute_plan(lp)
session = next(base.glob("*/2024/Session_*"))
plan = im.build_plan(loose.items, base, True, scan=loose)
check(plan.ok and plan.results[0].choice == session, f"solo resultados → sesión del objeto ({plan.blockers})")
rep = im.execute_plan(plan, journal=ilog.ImportJournal())
check(not rep.errors and rep.deleted == 5 and not any(p.exists() for p in stacks + images), "mover verificado")
undo = ilog.undo_import(ilog.last_import(base))
check(not undo.errors and all(p.is_file() for p in stacks + images), f"Deimportar devuelve lo movido ({undo.errors})")
check(not list(base.rglob("*.tif")), "y no queda nada en la librería")

# el objeto en dos sesiones: hay que elegir
second = session.parent / "Session_2024-06-01_T854" / "IC1805"
second.mkdir(parents=True)
plan = im.build_plan(loose.items, base, False, scan=loose)
check(not plan.ok and plan.results[0].choice is None and len(plan.results[0].options) == 2, "dos sesiones: se pregunta")
plan = im.build_plan(loose.items, base, False, scan=loose, result_choices={"IC1805": str(second.parent)})
check(plan.ok and all(e.dest.parents[1] == second for e in plan.entries), "se usa la elegida")

# «Importar a esta sesión»
plan = im.build_plan(loose.items, base, False, scan=loose, target=cat.read_session(second.parent))
check(plan.ok and not plan.results and all(e.dest.parents[1] == second for e in plan.entries),
      "Importar a esta sesión: sin preguntas")

# ------------------------------------------------------------------ diálogo (offscreen)
from PySide6.QtWidgets import QApplication                       # noqa: E402

app = QApplication.instance() or QApplication([])
from fits_organizer.main import apply_dark_theme                 # noqa: E402
from fits_organizer.import_dialog import ImportDialog, PAGE_REPORT, PAGE_SUMMARY   # noqa: E402

apply_dark_theme(app)


def wait(cond, secs=20):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


for lang in ("es", "en"):
    i18n.set_language(lang)
    d = ImportDialog(None, {"library_base": str(base)}, lambda **kw: None, str(tmp), drives_provider=lambda: [])
    d.show()
    d.load_paths([str(p) for p in stacks + images])              # arrastrar archivos
    check(wait(lambda: d._scan is not None and d._worker is None), f"[{lang}] escaneo de los arrastrados")
    titles = [d.tree.topLevelItem(i).text(0) for i in range(d.tree.topLevelItemCount())]
    check(titles == (["Apilados (a stacked/)", "Procesadas (a processed/)"] if lang == "es"
                     else ["Stacks (to stacked/)", "Processed (to processed/)"]), f"[{lang}] tipos en la tabla {titles}")
    check(len(d.selected_keys()) == 2 and d.btn_next.isEnabled(), f"[{lang}] marcados y se puede continuar")
    d.go_summary()
    check(wait(lambda: d.pages.currentIndex() == PAGE_SUMMARY and d._worker is None), f"[{lang}] resumen")
    check("IC1805" in d.result_combos and not d.btn_go.isEnabled(), f"[{lang}] pide la sesión")
    combo = d.result_combos["IC1805"]
    combo.setCurrentIndex(combo.findData(str(second.parent)))
    combo.activated.emit(combo.currentIndex())
    check(wait(lambda: d._worker is None and d.btn_go.isEnabled()), f"[{lang}] con la sesión elegida se importa")
    text = d.summary_view.toPlainText()
    check("IC1805/stacked/" in text and "IC1805/processed/" in text
          and ("Apilado" if lang == "es" else "Stack") in text, f"[{lang}] resumen con destinos y tipo")
    if OUT:
        for _ in range(5):
            app.processEvents()
        OUT.mkdir(parents=True, exist_ok=True)
        d.grab().save(str(OUT / f"import_results_{lang}.png"))
    if lang == "en":
        d.start_import()
        check(wait(lambda: d.pages.currentIndex() == PAGE_REPORT), "[en] termina")
        check(len(list(second.rglob("*.*"))) == 5, "[en] 5 archivos en la sesión elegida")
    d.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
