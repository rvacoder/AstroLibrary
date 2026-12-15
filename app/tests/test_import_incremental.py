"""Tras importar solo se lee lo importado y el árbol de la Biblioteca no se vacía (offscreen, FITS sintéticos).

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_incremental.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits as _make_fits                    # noqa: E402
from PySide6.QtWidgets import QApplication                       # noqa: E402
from astro_library import catalog as cat, i18n, importer as im  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import file_organizer as fo, library as lib  # noqa: E402
from astro_library import import_dialog as D                    # noqa: E402
from astro_library import library_window as L, main as M        # noqa: E402

app = QApplication.instance() or QApplication([])
i18n.set_language("es")
make_fits = partial(_make_fits, FOCALLEN=854)
fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


tmp = Path(tempfile.mkdtemp(prefix="inc_"))
M.SETTINGS_PATH = tmp / "settings.json"                          # no tocar los ajustes reales
base, usb = tmp / "base", tmp / "usb"
session = base / "Camera-Mono" / "2025" / "Session_2025-01-10_T854"
for obj in ("M31", "M42", "NGC7000"):
    for i in range(3):
        make_fits(session / obj / "light" / "LPRO" / f"Light_{obj}_{i}.fits", date_obs=f"2025-01-10T2{i}:00:00")
cat.Catalog(base).add_telescope("T854", 854)

# qué FITS de la librería se leen (encabezado)
read: list = []


def spy(module, name):
    real = getattr(module, name)

    def wrapper(path, *a, **kw):
        if base in Path(path).parents and not str(path).endswith(im.PART_SUFFIX):
            read.append(Path(path))
        return real(path, *a, **kw)
    setattr(module, name, wrapper)


for module, name in ((fo, "read_frame_info"), (cat, "read_header"), (lib, "read_frame_info")):
    spy(module, name)

win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win.scan is not None and win._worker is None), "escaneo inicial")
names = sorted(o.name for o in win.scan.objects)
check(names == ["M31", "M42", "NGC7000"], f"tres objetos {names}")
old = {o.name: o for o in win.scan.objects}

during: list = []                                                # filas de objeto visibles justo tras importar
source: list = []
action = [im.ACTION_COPY]


def drive(dlg):
    """Hace de usuario dentro del diálogo Importar real."""
    if not source:                                               # cerrar sin importar
        dlg.reject()
        return 0
    dlg.rb_move.setChecked(action[0] == im.ACTION_MOVE)
    dlg.rb_copy.setChecked(action[0] == im.ACTION_COPY)
    wait(lambda: dlg._scan is not None)
    dlg.go_summary()
    wait(lambda: dlg.pages.currentIndex() == D.PAGE_SUMMARY and dlg._worker is None and dlg._plan is not None)
    for ui in list(dlg.session_boxes.values()):                  # con sesiones de ese año hay que elegir una
        if ui.recent and not ui.rb_new.isChecked():
            ui.recent[0][0].click()
    wait(lambda: dlg._worker is None and dlg.btn_go.isEnabled())
    read.clear()
    dlg.start_import()
    wait(lambda: dlg.pages.currentIndex() == D.PAGE_REPORT)
    dlg.accept()
    return 1


D.ImportDialog.exec = drive
L.LibraryWindow._ask_see_imported = lambda self, session: False      # «¿ver lo importado?»: no
D.im.detect_drives = lambda: list(source)


def objects_in_tree():
    return sorted(Path(p).name for p in win._objects() if p in win._items)


# 1) cerrar el diálogo sin importar: no se relee nada
read.clear()
scan_before = win.scan
win.open_import()
check(win._worker is None and win.scan is scan_before and not read, "cerrar sin importar no reescanea")

# 2) importar un objeto nuevo (otra noche: sesión nueva)
for i in range(2):
    make_fits(usb / "sequence" / "IC_342" / "Light" / f"Light_IC_342_{i}.fits", date_obs=f"2026-12-0{i + 1}T22:00:00")
source[:] = [usb]
win.open_import()
during.append((win.tree.topLevelItemCount(), objects_in_tree()))
check(during[0] == (1, ["M31", "M42", "NGC7000"]), f"el árbol sigue visible mientras se actualiza {during[0]}")
check(wait(lambda: win._worker is None), "actualización terminada")
check(objects_in_tree() == ["IC342", "M31", "M42", "NGC7000"], f"aparece el importado {objects_in_tree()}")
others = sorted({p.name for p in read if "IC342" not in p.parts})
check(read and not others, f"solo se leen los importados {others}")
check(all(o is old[o.name] for o in win.scan.objects if o.name in old), "los demás objetos no se releen")
sessions = cat.Catalog(base)._query("SELECT COUNT(*) FROM sessions")[0][0]
objs = sorted(r[0] for r in cat.Catalog(base)._query("SELECT name FROM objects"))
check(sessions >= 2 and objs == ["IC342", "M31", "M42", "NGC7000"],
      f"library.db completo ({sessions} sesiones, {objs})")

# 3) mover más tomas a un objeto que ya existe, junto con flats
usb2 = tmp / "usb2"
make_fits(usb2 / "sequence" / "M_31" / "Light" / "Light_M_31_x.fits", date_obs="2025-01-10T23:30:00")
make_fits(usb2 / "flatassistant" / "S1" / "Flat_1.fits", imagetyp="Flat", date_obs="2025-01-10T23:40:00")
source[:] = [usb2]
action[0] = im.ACTION_MOVE
win.open_import()
check(wait(lambda: win._worker is None), "segunda actualización")
m31 = next(o for o in win.scan.objects if o.name == "M31")
check(m31.total.frames == 4, f"M31 suma la toma nueva ({m31.total.frames})")
others = sorted({p.name for p in read if {"M42", "NGC7000", "IC342"} & set(p.parts) and "Session_2025-01-10_T854" not in p.parts})
check(not others, f"no se leen otras sesiones {others}")
check(next(o for o in win.scan.objects if o.name == "M42") is old["M42"], "M42 queda como estaba")
check(win.item_for(session / "Flats") is not None, "los flats importados salen en el árbol")

# 4) «Actualizar» tampoco vacía el árbol
win.rescan()
check(win.tree.topLevelItemCount() == 1 and win.scan is not None, "árbol visible durante «Actualizar»")
check(wait(lambda: win._worker is None) and len(objects_in_tree()) == 4, "«Actualizar» completa")
win.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
