"""Renombrar un objeto (alias) no vuelve a leer la librería: ni un FITS. Offscreen, FITS sintéticos.

Uso: python tests/test_alias_no_rescan.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                      # noqa: E402
from astropy.io import fits                                                          # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                              # noqa: E402
from astro_library import catalog as cat, catalog_backup as bk, i18n, library as lib  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library_ops as ops, library_window as L, main as M        # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="alias_rapido_"))
M.SETTINGS_PATH = tmp / "settings.json"
bk.MIRROR_ROOT = tmp / "app_backups"
QMessageBox.exec = lambda self: 0
i18n.set_language("es")


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def idle(win):
    return wait(lambda: win._worker is None and win.scan is not None and not win.reading_headers)


base = tmp / "libreria"
sessions = [base / "CAM" / "2026" / f"Session_{d}_T854" for d in ("0801", "0901")]
for s in sessions:
    for obj in ("IC1805", "M31"):
        for n in (1, 2):
            make_fits(s / obj / "light" / "Ha" / f"{obj}_{s.name}_{n}.fits", filt="Ha",
                      date_obs=f"2026-08-0{n}T22:00:00", INSTRUME="CAM")
last = sessions[-1]
cat.Catalog(base).refresh()
marked = last / "IC1805" / "light" / "Ha" / f"IC1805_{last.name}_1.fits"
ops.mark_frames(last / "IC1805", [marked], False)

win = L.LibraryWindow(str(base))
win.show()
check(idle(win), "escaneo")
win.item_for(last / "IC1805").setSelected(True)
check(idle(win), "listado leído")
M.save_settings(library_last_viewed=str(last / "IC1805"))
columns = win.files.topLevelItemCount()

# ---------------------------------------- todo lo que lee FITS, vigilado #
reads: list = []


def spy(owner, name):
    real = getattr(owner, name)

    def wrapper(*a, **kw):
        reads.append((name, str(a[0]) if a else ""))
        return real(*a, **kw)

    setattr(owner, name, wrapper)
    return lambda: setattr(owner, name, real)


undo = [spy(fits, "open"), spy(fits, "getheader"), spy(cat, "read_header"), spy(cat, "find_sessions"),
        spy(lib, "scan_library"), spy(lib, "scan_object"), spy(lib, "frame_columns")]
win.preview_open = False                      # la vista previa abre la toma elegida: no es releer la librería
win.preview.release()
win._ask_alias = lambda title, ident, current: "Corazon"
win._confirm_rename = lambda title, plan: True
win.rename_object(last / "IC1805")
check(idle(win), "renombrado")
for u in undo:
    u()
check(not reads, f"no se lee nada {reads[:6]}")

new = last / "Corazon"
check(all((s / "Corazon").is_dir() and not (s / "IC1805").exists() for s in sessions), "carpetas renombradas")
item = win.item_for(new)
check(item is not None and item.isSelected() and item.text(0) == "Corazon", "árbol: nombre nuevo, seleccionado")
check(win.item_for(last / "IC1805") is None, "árbol: sin el nombre anterior")
check(win.files.topLevelItemCount() == columns > 0, "listado con las mismas tomas")
check(M.load_settings().get("library_last_viewed") == str(new), "ajustes con la ruta nueva")
check(cat.Catalog(base).aliases() == {"IC1805": "Corazon"}, "alias guardado")
rows = set(cat.Catalog(base)._query("SELECT path, name FROM objects"))
check({n for _p, n in rows} == {"Corazon", "M31"} and all(p.endswith("/" + n) for p, n in rows), f"library.db {rows}")

# lo que queda en memoria es lo mismo que daría escanear de cero
fresh = lib.scan_library(base)
check(win.scan.objects == fresh.objects, "objetos = escaneo completo (análisis y marcas incluidos)")
check(lib.build_tree(win.scan) == lib.build_tree(fresh), "árbol = escaneo completo")
check(sum(o.total.rejected for o in win.scan.objects) == 1, "la marca manual sigue")
win.close()

print("FALLOS" if fails else "TODO OK", fails if fails else "")
sys.exit(1 if fails else 0)
