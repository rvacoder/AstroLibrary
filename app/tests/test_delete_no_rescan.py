"""Borrar (a la Papelera) no vuelve a leer la librería: ni un FITS. Offscreen, FITS sintéticos.

Uso: python tests/test_delete_no_rescan.py <carpeta_app>
"""
import os
import shutil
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
from astro_library import analysis_cache as ac, catalog as cat, catalog_backup as bk, i18n  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import file_organizer as fo, library as lib, library_delete as ld  # noqa: E402
from astro_library import library_ops as ops, library_window as L, main as M        # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="borrar_rapido_"))
M.SETTINGS_PATH = tmp / "settings.json"
bk.MIRROR_ROOT = tmp / "app_backups"
trash = tmp / "papelera"
trash.mkdir()
count = [0]


def fake_trash(path):
    count[0] += 1
    shutil.move(path, trash / f"{count[0]}_{Path(path).name}")


fo.send2trash = fake_trash
fo._windows_trash_is_safe = lambda: True
QMessageBox.exec = lambda self: 0
i18n.set_language("es")


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def idle(win):
    return wait(lambda: win._worker is None and win._task is None and win.scan is not None
                and not win.reading_headers)


base = tmp / "libreria"
sessions = [base / "CAM" / "2026" / f"Session_{d}_T854" for d in ("0801", "0901")]
for s in sessions:
    for obj in ("M31", "M42"):
        for n in (1, 2, 3):
            make_fits(s / obj / "light" / "Ha" / f"{obj}_{s.name}_{n}.fits", filt="Ha",
                      date_obs=f"2026-08-0{n}T22:00:00", INSTRUME="CAM")
last = sessions[-1]
ha = last / "M31" / "light" / "Ha"
broken = ha / "roto.fits"
broken.write_bytes(b"esto no es un FITS" * 20)
make_fits(last / "M31" / "light" / "OIII" / "oiii.fits", filt="OIII", INSTRUME="CAM")
make_fits(last / "M31" / "dark.fits", imagetyp="Dark")
make_fits(last / "M31" / "stacked" / "master.fits")
make_fits(last / "Flats" / "flat1.fits", imagetyp="Flat")
make_fits(last / "Flats" / "flat2.fits", imagetyp="Flat")
cat.Catalog(base).refresh()
ops.mark_frames(last / "M31", [ha / f"M31_{last.name}_1.fits"], False)

win = L.LibraryWindow(str(base))
win.show()
check(idle(win), "escaneo")
win.preview_open = False                      # la vista previa abre la toma elegida: no es releer la librería
win.preview.release()
win.item_for(last / "M31").setSelected(True)
check(idle(win), "listado leído")
check(not win.damaged_note.isHidden(), "aviso del archivo dañado")

reads: list = []


def spy(owner, name):
    real = getattr(owner, name)

    def wrapper(*a, **kw):
        reads.append((name, str(a[0]) if a else ""))
        return real(*a, **kw)

    setattr(owner, name, wrapper)
    return lambda: setattr(owner, name, real)


def delete(*paths):
    """Borra como la ventana y comprueba que no se lee nada y que queda igual que un escaneo completo."""
    del reads[:]
    undo = [spy(fits, "open"), spy(fits, "getheader"), spy(cat, "read_header"), spy(cat, "find_sessions"),
            spy(lib, "scan_library"), spy(lib, "scan_object"), spy(lib, "frame_columns")]
    win._confirm_delete = lambda title, plan: True
    plan = ld.plan_delete(list(paths), base)
    win._run_task(L.TaskWorker(ld.delete, plan, parent=win), "Borrando…", "Borrando", win._on_deleted)
    done = wait(lambda: not any(p.exists() for p in paths)) and idle(win)
    for u in undo:
        u()
    label = ", ".join(p.name for p in paths)
    check(done, f"[{label}] borrado")
    check(not reads, f"[{label}] no se lee nada {reads[:5]}")
    index = {r[0]: r[1] for r in cat.Catalog(base)._query("SELECT path, frames FROM objects")}
    fresh = lib.scan_library(base)
    for a, b in zip(win.scan.objects, fresh.objects):
        diff = [f for f in a.__dataclass_fields__ if getattr(a, f) != getattr(b, f)]
        if diff:
            print("     difiere", a.name, diff)
    check(win.scan.objects == fresh.objects, f"[{label}] objetos = escaneo completo")
    check(win.scan.sessions == fresh.sessions and win.scan.calibration == fresh.calibration,
          f"[{label}] sesiones y calibración = escaneo completo")
    check(win.scan.other_folders == fresh.other_folders and lib.build_tree(win.scan) == lib.build_tree(fresh),
          f"[{label}] árbol = escaneo completo")
    after = {r[0]: r[1] for r in cat.Catalog(base)._query("SELECT path, frames FROM objects")}   # tras el completo
    check(index == after, f"[{label}] library.db = escaneo completo {index} {after}")


delete(broken)
check(win.damaged_note.isHidden(), "sin aviso de dañados")
check(win.item_for(last / "M31") is not None and win.item_for(last / "M31").isSelected(), "sigue seleccionado")
delete(ha / f"M31_{last.name}_2.fits", last / "M31" / "dark.fits")
check(win.files.topLevelItemCount() == len(lib.list_files([last / "M31"], base,
                                                          [str(o.path) for o in win.scan.objects])), "listado al día")
delete(last / "Flats" / "flat1.fits")
delete(last / "M31" / "light" / "OIII")
delete(last / "M42")
delete(sessions[0] / "M42" / "light")
delete(sessions[0])

# borrar el JSON de sesión sí cambia lo que se sabe del objeto: se relee solo ese
seen: list = []
real = lib.scan_object
lib.scan_object = lambda folder, *a, **kw: seen.append(Path(folder)) or real(folder, *a, **kw)
plan = ld.plan_delete([last / "M31" / ac.SESSION_FILENAME], base)
win._run_task(L.TaskWorker(ld.delete, plan, parent=win), "Borrando…", "Borrando", win._on_deleted)
check(wait(lambda: not (last / "M31" / ac.SESSION_FILENAME).exists() and bool(seen)) and idle(win), "JSON borrado")
check(seen == [last / "M31"], f"solo se relee su objeto {seen}")
lib.scan_object = real
win.close()

print("FALLOS" if fails else "TODO OK", fails if fails else "")
sys.exit(1 if fails else 0)
