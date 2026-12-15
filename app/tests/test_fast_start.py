"""Arranque rápido de la Biblioteca (library.verify_scan + scan_snapshot): la última lectura se muestra sin tocar el
disco, la verificación en segundo plano solo lee lo que cambió, y un disco ausente se marca sin leerlo. Offscreen.

Uso: python tests/test_fast_start.py <carpeta_app>
"""
import gzip
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits                         # noqa: E402
from astro_library import file_organizer as fo         # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import i18n                         # noqa: E402
from astro_library import importer as im               # noqa: E402
from astro_library import library as lib               # noqa: E402
from astro_library import scan_snapshot as snap        # noqa: E402

fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


tmp = Path(tempfile.mkdtemp(prefix="fast_start_", dir=os.environ.get("IMPORT_TMP") or None))
snap.CACHE_DIR = tmp / "cache"                          # no tocar la carpeta de la app
base = tmp / "lib"
for sess, obj in (("0301_RedCat", "M42"), ("0302_RedCat", "M43")):
    for flt in ("Ha", "OIII"):
        for i in range(4):
            make_fits(base / "ASI2600MM" / "2026" / f"Session_{sess}" / obj / "light" / flt / f"Light_{obj}_{flt}_{i}.fits",
                      filt=flt, date_obs=f"2026-03-0{1 + i % 2}T05:{i:02d}:00")
make_fits(base / "ASI2600MM" / "2026" / "Session_0301_RedCat" / "Flats" / "Flat_Ha_1.fits", imagetyp="Flat", filt="Ha")
make_fits(base / "IC1805" / "Light" / "Light_IC1805_1.fits", filt="Ha")           # disposición anterior

# ------------------------------------------------------------ lecturas contadas #
reads = {"frames": 0, "headers": 0}
_orig_frame, _orig_header = fo.read_frame_info, im.read_header


def counting_frame(*a, **k):
    reads["frames"] += 1
    return _orig_frame(*a, **k)


def counting_header(*a, **k):
    reads["headers"] += 1
    return _orig_header(*a, **k)


fo.read_frame_info, im.read_header = counting_frame, counting_header


def reset():
    reads["frames"] = reads["headers"] = 0


def summary(scan):
    """Todo lo que la Biblioteca muestra de una lectura, para comparar dos."""
    return [(str(o.path), o.name, asdict(o.total), {k: asdict(v) for k, v in o.filters.items()}, o.camera, o.year,
             o.session, o.gear, o.layout, o.prepared, [asdict(s) for s in o.shots],
             {k: asdict(v) for k, v in o.columns.items()}, o.ignored_kinds, [str(p) for p in o.unreadable])
            for o in scan.objects], [(b.kind, b.name, str(b.path), b.files, b.bytes) for b in scan.calibration], \
        scan.other_folders, scan.loose_files, [(s.camera, s.year, s.name, s.flats) for s in scan.sessions]


# -------------------------------------------------------------- núcleo (sin Qt) #
check(snap.load(base) is None, "sin lectura guardada: no hay nada que mostrar")
reset()
full = lib.scan_library(base)
check(reads["frames"] == 17 and len(full.objects) == 3, f"lectura completa: {reads['frames']} tomas, {len(full.objects)} objetos")
check(snap.snapshot_path(base).is_file() and len(full.fingerprints) == 3, "la lectura completa guarda la instantánea")

loaded = lib.load_snapshot(base)
check(loaded is not None and loaded.from_snapshot, "la instantánea se carga")
check(summary(loaded) == summary(full), "lo cargado es idéntico a lo leído")
check(loaded.fingerprints == full.fingerprints, "con las mismas firmas")

reset()
quick = lib.verify_scan(loaded)
check(reads["frames"] == 0 and reads["headers"] == 0, f"sin cambios: no se abre ningún FITS ({reads})")
check(quick.changed == 0 and not quick.offline, "sin cambios: nada que repintar")
check(summary(quick) == summary(full), "sin cambios: mismo resultado")

# una toma nueva en M42: solo se lee M42 (y la sesión en el índice), no M43 ni IC1805
make_fits(base / "ASI2600MM" / "2026" / "Session_0301_RedCat" / "M42" / "light" / "Ha" / "Light_M42_Ha_9.fits", filt="Ha")
reset()
after = lib.verify_scan(quick)
objs = {o.name: o for o in after.objects}
check(after.changed == 1 and objs["M42"].total.frames == 9, f"toma nueva: M42 actualizado ({objs['M42'].total.frames})")
check(reads["frames"] == 9, f"solo se leyeron las 9 tomas de M42 ({reads['frames']})")
check(objs["M43"].total.frames == 8 and objs["IC1805"].total.frames == 1, "los demás objetos siguen igual")
check(lib.load_snapshot(base).objects[0].total.frames in (8, 9) and
      sum(o.total.frames for o in lib.load_snapshot(base).objects) == 18, "la instantánea se puso al día")
reset()
check(lib.verify_scan(lib.load_snapshot(base)).changed == 0 and reads["frames"] == 0, "y la siguiente vez no hay nada")

# un cambio de tamaño (mismo nombre) también se ve
victim = base / "IC1805" / "Light" / "Light_IC1805_1.fits"
make_fits(victim, filt="Ha", extra_bytes=2880)
check(lib.verify_scan(lib.load_snapshot(base)).changed == 1, "archivo modificado: se vuelve a leer su objeto")

# un objeto desaparecido
shutil.rmtree(base / "IC1805")
gone = lib.verify_scan(lib.load_snapshot(base))
check([o.name for o in gone.objects] == ["M42", "M43"] and gone.changed >= 1, "objeto borrado: desaparece")

# un objeto nuevo
make_fits(base / "NGC7000" / "Light" / "Light_NGC7000_1.fits", filt="Ha")
new = lib.verify_scan(gone)
check("NGC7000" in [o.name for o in new.objects], "objeto nuevo: aparece")

# una carpeta nueva y vacía en la cámara no cambia ningún objeto, pero sí el árbol
(base / "ASI2600MM" / "Extra").mkdir()
tree = lib.verify_scan(new)
check(tree.changed == 0 and tree.tree_changed, "carpeta nueva: el árbol cambia sin releer ningún objeto")
check(not lib.verify_scan(tree).tree_changed, "y después ya no")

# ------------------------------------------------------------ disco ausente #
away = tmp / "lib_away"
shutil.move(str(base), str(away))
reset()
off = lib.verify_scan(lib.load_snapshot(away.parent / "lib"))
check(off is not None and off.offline and reads["frames"] == 0, "disco ausente: se marca sin leer nada")
check(len(off.objects) == len(new.objects), "disco ausente: se conserva lo último leído")
check(lib.verify_scan(replace_scan := lib.load_snapshot(base)).offline and replace_scan.objects, "otra vez, igual")
shutil.move(str(away), str(base))

# --------------------------------------------------- instantánea inservible #
path = snap.snapshot_path(base)
path.write_bytes(b"no es gzip")
check(lib.load_snapshot(base) is None, "instantánea dañada: se ignora")
lib.scan_library(base)
data = json.loads(gzip.open(path).read())
data["version"] = 999
path.write_bytes(gzip.compress(json.dumps(data).encode()))
check(lib.load_snapshot(base) is None, "instantánea de otra versión: se ignora")
data = json.loads(gzip.open(snap.snapshot_path(base)).read()) if False else None
lib.scan_library(base)
check(lib.load_snapshot(base) is not None, "y se rehace con la siguiente lectura completa")
cancelled = lib.scan_library(base, cancelled=lambda: True)
check(cancelled.cancelled, "cancelada: no guarda")

# ----------------------------------------------------------------- ventana #
from PySide6.QtWidgets import QApplication              # noqa: E402

app = QApplication.instance() or QApplication([])
from astro_library import main as M, library_window as L   # noqa: E402

M.SETTINGS_PATH = tmp / "settings.json"
M.apply_dark_theme(app)
i18n.set_language("en")


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


lib.scan_library(base)                                  # instantánea al día
M.save_settings(library_base=str(base), library_last_viewed=None)
reset()
win = L.LibraryWindow()
check(win.scan is not None and win.scan.from_snapshot and len(win._items) > 0,
      "al abrir, el árbol ya está lleno (instantánea) sin esperar al disco")
check(reads["frames"] == 0 and reads["headers"] == 0, "y sin abrir ningún FITS")
check(win._worker is not None and win.progress.isVisible() is False or win._worker is not None,
      "la verificación va en segundo plano")
shown = {str(p) for p in win._items}
check(wait(lambda: win._worker is None), "la verificación termina")
check(reads["frames"] == 0, f"sin cambios: no se leyó ninguna toma ({reads})")
check({str(p) for p in win._items} == shown, "sin cambios: el árbol no se rehízo")
check("no changes" in win.statusBar().currentMessage(), f"mensaje «{win.statusBar().currentMessage()}»")

# un cambio en el disco mientras la app está abierta: «Actualizar» lee solo ese objeto
make_fits(base / "NGC7000" / "Light" / "Light_NGC7000_2.fits", filt="Ha")
reset()
win.btn_rescan.click()
check(wait(lambda: win._worker is None), "Actualizar termina")
check(reads["frames"] == 2 and win._objects()[str(base / "NGC7000")].total.frames == 2,
      f"Actualizar lee solo el objeto que cambió ({reads['frames']} tomas)")
check("1 object updated" in win.statusBar().currentMessage(), f"mensaje «{win.statusBar().currentMessage()}»")
win.btn_verify.click()
reset()
check(wait(lambda: win._worker is None and reads["frames"] > 0), "Verificar biblioteca lee todo")
check(wait(lambda: win._worker is None), "y termina")
check(reads["frames"] >= 18, f"Verificar biblioteca: lectura completa ({reads['frames']} tomas)")
win.close()
app.processEvents()

# disco ausente al abrir: se muestra lo último leído y se avisa
shutil.move(str(base), str(away))
reset()
win = L.LibraryWindow()
check(win.scan is not None and len(win._items) > 0, "disco ausente al abrir: se ve lo último leído")
check(wait(lambda: win._worker is None), "la verificación termina")
check(win._offline and "not available" in win.notes.text() and reads["frames"] == 0,
      f"disco ausente: aviso y nada leído «{win.notes.text()[:50]}»")
shutil.move(str(away), str(base))
win.btn_rescan.click()
check(wait(lambda: win._worker is None and not win._offline), "al volver el disco, Actualizar lo recupera")
check("not available" not in win.notes.text(), "y el aviso desaparece")
win.close()
app.processEvents()

# sin instantánea: primera vez = lectura completa
snap.forget(base)
win = L.LibraryWindow()
check(win.scan is None and win._worker is not None, "sin instantánea: lectura completa la primera vez")
check(wait(lambda: win._worker is None and win.scan is not None) and snap.snapshot_path(base).is_file(),
      "que además guarda la instantánea")
win.close()
app.processEvents()

shutil.rmtree(tmp, ignore_errors=True)
print()
print("TODO OK" if not fails else f"FALLAN {len(fails)}: {fails}")
sys.exit(1 if fails else 0)
