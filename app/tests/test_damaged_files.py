"""FITS dañados en la Biblioteca (offscreen): el aviso lleva al archivo, se marca en el listado, la vista previa lo
explica y se puede enviar a la Papelera (simulada).

    python tests/test_damaged_files.py .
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

from PySide6.QtWidgets import QApplication               # noqa: E402

from make_fits import make_fits                          # noqa: E402
from astro_library import file_organizer as fo          # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library_window as lw          # noqa: E402
from astro_library import main as M                     # noqa: E402

FAILS = []


def check(ok, name):
    print(("ok   " if ok else "FALLO ") + name)
    if not ok:
        FAILS.append(name)


def wait(cond, seconds=20):
    end = time.time() + seconds
    while not cond() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def damage(path):
    data = path.read_bytes()
    end = next(i for i in range(0, len(data), 80) if data[i:i + 8] == b"END     ")
    path.write_bytes(data[:end] + b" " * 80 + data[end + 80:])
    return path


tmp = Path(tempfile.mkdtemp(prefix="damaged_"))
M.SETTINGS_PATH = tmp / "settings.json"
base = tmp / "base"
make_fits(base / "M31" / "light" / "a_good.fit", filt="Ha")
bad1 = damage(make_fits(base / "M31" / "light" / "b_bad.fit", filt="Ha"))
make_fits(base / "NGC7000" / "light" / "a_good.fit", filt="Ha")
bad2 = damage(make_fits(base / "NGC7000" / "light" / "z_bad.fit", filt="Ha"))
trash = tmp / "trash"
trash.mkdir()
fo.send_to_trash = lambda p: shutil.move(str(p), str(trash / Path(p).name))

app = QApplication.instance() or QApplication([])
win = lw.LibraryWindow(str(base))
win.offer_restore = False
win.show()
check(wait(lambda: win.scan is not None and win._worker is None), "escaneo terminado")


def selected():
    item = win.files.currentItem()
    return Path(item.data(lw.FILE_NAME, lw.PATH_ROLE)) if item else None


check(win.damaged_note.isVisible() and "b_bad.fit" in win.damaged_note.text(), "aviso con enlace")
win.search.setText("NGC")                                  # M31 queda oculto por la búsqueda
win.damaged_note.linkActivated.emit("damaged")
check(selected() == bad1 and len(win.files.selectedItems()) == 1, "el clic lleva al primero y lo elige")
check(win.tree.currentItem().isSelected() and win.single_object() == str(base / "M31"), "árbol en su objeto")
row = win.files.currentItem()
check(not row.icon(lw.FILE_NAME).isNull() and row.text(lw.FILE_FILTER) in ("Dañado", "Damaged")
      and "END" in row.toolTip(lw.FILE_NAME), "marcado con icono, texto y motivo")
wait(lambda: not win.reading_headers)
check(row.text(lw.FILE_FILTER).startswith(("Dañado", "Damaged")), "la marca sigue tras leer encabezados")
check(wait(lambda: "END" in win.preview.info.text()) and ("dañado" in win.preview.picture.text()
      or "Damaged" in win.preview.picture.text()), "vista previa: mensaje de archivo dañado")
win.show_next_damaged()
check(selected() == bad2, "segundo clic: el siguiente")
win.show_next_damaged()
check(selected() == bad1, "y vuelve al primero")

win._confirm_delete = lambda title, plan: True
win.delete_selected(win.files)
check(wait(lambda: not bad1.exists() and win._task is None and win._worker is None
           and list(win._damaged_files()) == [str(bad2)]), "se envía a la Papelera y se actualiza el aviso")
win.show_next_damaged()
win.delete_selected(win.files)
check(wait(lambda: not bad2.exists() and win._task is None and win._worker is None
           and not win._damaged_files()) and not win.damaged_note.isVisible(), "sin dañados, sin aviso")

win._release_files()
win.close()
shutil.rmtree(tmp, ignore_errors=True)
print("TODO OK" if not FAILS else f"FALLOS: {FAILS}")
sys.exit(1 if FAILS else 0)
