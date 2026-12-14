"""Importar: la elección copiar / mover se guarda al momento y «Continuar» muestra el análisis sin bloquear.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_progress.py <carpeta_app>
Con ``IMPORT_SHOTS=<carpeta>`` guarda una captura de la pantalla de análisis.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

app_dir = str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())
sys.path.insert(0, app_dir)
sys.path.insert(0, str(Path(app_dir) / "tests"))

from make_fits import make_fits                                   # noqa: E402
from PySide6.QtCore import QTimer                                 # noqa: E402
from PySide6.QtWidgets import QApplication                        # noqa: E402
from fits_organizer import catalog as cat, importer as im         # noqa: E402
from fits_organizer.import_dialog import ImportDialog, PAGE_PROGRESS, PAGE_SELECT, PAGE_SUMMARY  # noqa: E402

app = QApplication.instance() or QApplication([])
fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def wait(cond, secs=15):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


tmp = Path(tempfile.mkdtemp(prefix="progress_"))
usb, base = tmp / "usb", tmp / "base"
base.mkdir()
cat.Catalog(base).add_telescope("T854", 854)
for i in range(6):
    make_fits(usb / "s" / "IC_342" / "Light" / f"Light_IC_342_{i}.fits", FOCALLEN=854,
              date_obs=f"2026-12-0{i + 1}T11:00:00")
# una sesión ya en la librería, para que haya encabezados que leer al analizar
camera = im.scan_paths([usb]).items[0].camera
for i in range(3):
    make_fits(base / camera / "2026" / "Session_1101_T854" / "M74" / "light" / "L" / f"a{i}.fits",
              FOCALLEN=854, date_obs="2026-11-01T11:00:00")

settings: dict = {}


def dialog():
    d = ImportDialog(None, dict(settings, library_base=str(base)), lambda **kw: settings.update(kw), str(tmp),
                     drives_provider=lambda: [])
    d.show()
    d.load_paths([str(usb)])
    wait(lambda: d._scan is not None)
    return d


# --- la elección se guarda aunque no se llegue a importar
d = dialog()
d.rb_move.setChecked(True)
check(not settings.get("import_action"), "sin «Recordar» no se guarda la acción")
d.chk_remember.setChecked(True)
check(settings.get("import_action") == im.ACTION_MOVE and settings.get("import_remember") is True, "se guarda al marcar")
d.reject()
d = dialog()
check(d.rb_move.isChecked() and d.chk_remember.isChecked(), "tras cancelar, la próxima vez empieza en MOVER")
d.rb_copy.setChecked(True)
check(settings.get("import_action") == im.ACTION_COPY, "cambiar a COPIAR se guarda")
d.reject()
d = dialog()
check(d.rb_copy.isChecked() and d.chk_remember.isChecked(), "y se precarga COPIAR")

# --- análisis lento: pantalla de carga, ventana viva y cancelar
real = im.build_plan


def slow(*a, progress=None, **kw):
    for n in range(1, 101):
        time.sleep(0.02)
        progress("compare", n, 100)
    return real(*a, progress=progress, **kw)


im.build_plan = slow
ticks = []
timer = QTimer()
timer.timeout.connect(lambda: ticks.append(1))
timer.start(20)
d.go_summary()
check(d.pages.currentIndex() == PAGE_PROGRESS and "naliz" in d.prog_title.text(), "al continuar se ve el análisis")
check(wait(lambda: d.prog_bar.maximum() == 100 and d.prog_bar.value() > 20), "la barra avanza con el progreso")
check(len(ticks) > 5, "la interfaz sigue respondiendo")
shots = os.environ.get("IMPORT_SHOTS")
if shots:
    d.grab().save(str(Path(shots) / "import_analizando.png"))
d.btn_cancel_run.click()
check(wait(lambda: d.pages.currentIndex() == PAGE_SELECT and d._worker is None, 5), "cancelar vuelve a la selección")
check(d.btn_next.isEnabled() and d.rb_copy.isChecked(), "y se puede continuar de nuevo")

im.build_plan = real
phases = []
real_progress = d._on_plan_progress
d._on_plan_progress = lambda p: (phases.append(p[0]), real_progress(p))
d.go_summary()
check(wait(lambda: d.pages.currentIndex() == PAGE_SUMMARY), "sin cancelar llega al resumen")
# «library» only appears when frames of the library are really read (not when the session cache is valid)
check({"compare", "plan"} <= set(phases), f"fases informadas: {sorted(set(phases))}")
check(d.prog_bar.maximum() == 1000, "la barra queda lista para copiar")
d.reject()

print("FALLOS:" if fails else "TODO OK", *fails)
sys.exit(1 if fails else 0)
