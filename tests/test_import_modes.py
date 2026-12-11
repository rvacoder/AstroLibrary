"""Importar: mientras se leen archivos no se puede cambiar de modo, y nada de una lectura vieja llega a la ventana.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_modes.py <carpeta_app>
Con ``IMPORT_SHOTS=<carpeta>`` guarda una captura de la lectura en curso.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app_dir = str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())
sys.path.insert(0, app_dir)
sys.path.insert(0, str(Path(app_dir) / "tests"))

from make_fits import make_fits                                   # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton           # noqa: E402
from fits_organizer import importer as im                         # noqa: E402
from fits_organizer.import_dialog import ImportDialog, PAGE_SELECT, PAGE_SUMMARY  # noqa: E402

app = QApplication.instance() or QApplication([])
from fits_organizer.main import apply_dark_theme                  # noqa: E402
apply_dark_theme(app)
fails, errors = [], []
sys.excepthook = lambda *a: errors.append(a[1])      # las excepciones de los slots también cuentan


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def wait(cond, secs=20):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.005)
    return cond()


tmp = Path(tempfile.mkdtemp(prefix="modes_"))
usb, base = tmp / "usb", tmp / "base"
base.mkdir()
for i in range(120):
    make_fits(usb / "s" / "IC_342" / "Light" / f"Light_IC_342_{i}.fits", FOCALLEN=854)

real_scan, real_plan = im.scan_paths, im.build_plan


def slow_scan(paths, progress=None, cancelled=None):
    def step(*a):
        time.sleep(0.01)
        progress(*a)
    return real_scan(paths, progress=step, cancelled=cancelled)


def slow_plan(*a, **kw):
    time.sleep(0.4)
    return real_plan(*a, **kw)


im.scan_paths = slow_scan


def dialog():
    d = ImportDialog(None, {"library_base": str(base)}, lambda **kw: None, str(tmp), drives_provider=lambda: [])
    d.import_dropped([str(usb)])             # como al soltar en el árbol fuera de una sesión: antes de mostrarse
    d.show()
    return d


def locked(d):
    return not (d.btn_auto.isEnabled() or d.btn_manual.isEnabled() or d.drop.isEnabled()
                or d.btn_refresh.isEnabled() or d.source_list.isEnabled())


# --- soltar abre en Manual y, mientras lee, solo queda Cancelar
d = dialog()
check(d.btn_manual.isChecked() and d.mode_stack.currentIndex() == 1, "al soltar abre en modo Manual")
check(locked(d) and d.btn_scan_cancel.isVisible(), "leyendo: modos y origen deshabilitados, Cancelar visible")
check(wait(lambda: "de 120" in d.scan_label.text() or "of 120" in d.scan_label.text()), "se ve el avance")
check("700" in d.scan_label.styleSheet(), "el avance va en negritas")
shots = os.environ.get("IMPORT_SHOTS")
if shots:
    d.grab().save(str(Path(shots) / "import_leyendo.png"))
d.btn_auto.click()
d.btn_manual.click()
check(d.btn_manual.isChecked() and d._worker is not None, "los clics en los modos no hacen nada")
check(wait(lambda: d._worker is None), "la lectura termina")
check(d.tree.topLevelItemCount() == 1 and len(d._scan.items) == 120 and d.btn_next.isEnabled(), "con todo lo soltado")
check(d.btn_auto.isEnabled() and d.btn_manual.isEnabled() and d.drop.isEnabled() and not d.btn_scan_cancel.isVisible()
      and not d.scan_label.styleSheet(), "al terminar se rehabilita y el texto vuelve a normal")
d.btn_manual.click()
check(d.tree.topLevelItemCount() == 1 and d.btn_next.isEnabled(), "pulsar el modo actual no borra lo leído")

# --- «← Volver» mientras se recalcula el resumen y cambiar de modo
d.go_summary()
check(wait(lambda: d.pages.currentIndex() == PAGE_SUMMARY), "resumen")
im.build_plan = slow_plan
d._replan()
back = next(b for b in d.pages.widget(PAGE_SUMMARY).findChildren(QPushButton) if "←" in b.text())
back.click()
check(d._worker is None and d.pages.currentIndex() == PAGE_SELECT and d.btn_next.isEnabled(), "Volver descarta el cálculo")
d.btn_auto.click()
wait(lambda: d._worker is None)
wait(lambda: False, 0.3)
check(d.pages.currentIndex() == PAGE_SELECT and d._scan is None and not errors, f"y cambiar de modo no falla {errors}")
im.build_plan = real_plan
d.reject()

# --- Cancelar a media lectura devuelve los controles
d = dialog()
wait(lambda: "de 120" in d.scan_label.text() or "of 120" in d.scan_label.text())
d.btn_scan_cancel.click()
check(wait(lambda: d._worker is None) and d.btn_auto.isEnabled() and d.drop.isEnabled(), "Cancelar rehabilita los modos")
d.btn_auto.click()
check(d.btn_auto.isChecked() and d._scan is None and d.tree.topLevelItemCount() == 0, "y Automático empieza limpio")
check(wait(lambda: d._worker is None) and d.btn_refresh.isEnabled(), "con la búsqueda de unidades rehecha")
d.reject()

# --- una lectura sustituida por otra no pisa la nueva
d = dialog()
wait(lambda: "de 120" in d.scan_label.text() or "of 120" in d.scan_label.text())
d.load_paths([str(usb / "s" / "IC_342" / "Light" / "Light_IC_342_0.fits")])
check(wait(lambda: d._worker is None), "la segunda lectura termina")
wait(lambda: False, 0.3)
check(len(d._scan.items) == 1 and "120" not in d.scan_label.text(), "solo queda la segunda")
d.reject()

check(not errors, f"sin excepciones {errors}")
print("FALLOS:" if fails else "TODO OK", *fails)
sys.exit(1 if fails else 0)
