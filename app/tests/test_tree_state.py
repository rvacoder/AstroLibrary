"""Árbol de la Biblioteca: abre contraído, vuelve a la última carpeta vista y los refrescos conservan lo abierto.
Offscreen, FITS sintéticos.

Uso: python tests/test_tree_state.py <carpeta_app>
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
from make_fits import make_fits                                                  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                          # noqa: E402
from astro_library import catalog_backup as bk, i18n, library_window as L, main as M   # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="arbol_test_"))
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


base = tmp / "libreria"
session = base / "CAM" / "2026" / "Session_2026-12-01_T854"
other = base / "CAM" / "2025" / "Session_2025-01-01_T854"
for folder, obj in ((session, "M31"), (session, "M42"), (other, "M45")):
    for filt in ("Ha", "OIII"):
        make_fits(folder / obj / "light" / filt / f"{obj}_{filt}.fits", filt=filt, date_obs="2026-12-01T22:00:00",
                  INSTRUME="CAM")


def open_window():
    win = L.LibraryWindow(str(base))
    win.show()
    check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")
    return win


def opened(win):
    return sorted(Path(p).relative_to(base).as_posix() for p, i in win._items.items() if i.isExpanded())


win = open_window()
check(opened(win) == [] and not win.tree.selectedItems(), f"la primera vez, todo contraído {opened(win)}")

ha = session / "M31" / "light" / "Ha"
win.tree.expandAll()
check(len(opened(win)) > 5, "Expandir todo")
win.tree.collapseAll()
win.item_for(ha).setSelected(True)
check(M.load_settings()["library_last_viewed"] == str(ha), "se guarda la carpeta que se está viendo")
win.close()

win = open_window()
check(win.item_for(ha).isSelected() and win.files.topLevelItemCount() == 1, "vuelve a la última carpeta vista")
parts = ha.relative_to(base).parts
want = ["/".join(parts[:n]) for n in range(1, len(parts) + 1) if str(base.joinpath(*parts[:n])) in win._items]
check(set(want) <= set(opened(win)) and not any("2025" in p or "M42" in p for p in opened(win)),
      f"solo se abre hasta ella {opened(win)}")

win.item_for(other).setExpanded(True)
before = opened(win)
win.rescan()
check(wait(lambda: win._worker is None) and opened(win) == before, f"Actualizar conserva lo abierto {opened(win)}")
win.refresh_objects([session / "M31"])
check(wait(lambda: win._worker is None) and opened(win) == before, "refrescar un objeto, también")
win.tree.collapseAll()
win.rescan()
check(wait(lambda: win._worker is None) and opened(win) == [], "contraído sigue contraído")

new = L.switch_language(win, "en")
check(wait(lambda: new._worker is None and new.scan is not None) and opened(new) == [], "al cambiar de idioma, igual")
new.close()

shutil.rmtree(session / "M31")
win = open_window()
# la última carpeta vista se muestra desde la lectura guardada; al verificar el disco ya no existe y la selección
# se queda en la carpeta de encima que sí (lo mismo que si desaparece con la app abierta)
check(wait(lambda: win._worker is None) and str(ha) not in win._items, "si ya no existe, deja de estar en el árbol")
check([Path(i.data(0, L.PATH_ROLE)) for i in win.tree.selectedItems()] in ([], [session / "M31"], [session]),
      "y no se queda seleccionada")
win.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
