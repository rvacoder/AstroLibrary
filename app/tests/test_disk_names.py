"""Nombres en disco en inglés y migración de los antiguos, y botón de Configuración. Offscreen, datos sintéticos.

Uso: python tests/test_disk_names.py <carpeta_app> [carpeta_capturas]
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                          # noqa: E402
from astro_library import catalog as cat, catalog_backup as bk, disk_names as dn, i18n   # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library_window as L, main as M                        # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="nombres_test_"))
M.SETTINGS_PATH = tmp / "settings.json"
M.apply_dark_theme(app)
bk.MIRROR_ROOT = tmp / "app_backups"
shown = []
QMessageBox.exec = lambda self: 0
QMessageBox.warning = staticmethod(lambda *a: shown.append(a[2]))
i18n.set_language("es")


def put(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file())


def library(name):
    """Librería como la dejaba la versión anterior."""
    base = tmp / name
    make_fits(base / "CAM" / "2026" / "Session_2026-12-01_T854" / "M31" / "light" / "Ha" / "a.fits", filt="Ha",
              INSTRUME="CAM")
    catalog = cat.Catalog(base)
    catalog.add_telescope("T854", 854)
    os.rename(base / "_catalog", base / "_catalogo")
    put(base / "_catalogo" / "backups" / "library_2026-12-01_1000.db", "copia")
    put(base / "_catalogo" / "library_raiz_1.db", "raiz")
    put(base / "_catalogo" / "library_antes_de_restaurar_2026-12-01_100000.db", "antes")
    put(base / "_Importaciones" / "importacion_20261201-100000.json", "{}")
    put(base / "_Calibracion" / "Flats" / "lote" / "f.fits")
    put(base / "CAM" / "00_CALIBRACION_MAESTRA" / "2026-12" / "Darks" / "d.fits", "dark")
    return base


# ------------------------------------------------------------------ simple #
base = library("simple")
count = len(files(base))
report = dn.migrate_library(base)
check(not report.failed and not report.kept_both and len(files(base)) == count, f"sin perder archivos {report}")
top = sorted(p.name for p in base.iterdir())
check(top == ["CAM", "_Calibration", "_catalog", "_imports"], f"raíz en inglés {top}")
check((base / "CAM" / "00_MASTER_CALIBRATION" / "2026-12" / "Darks" / "d.fits").read_text() == "dark", "maestra")
inside = files(base / "_catalog")
check({"library.db", "backups/library_2026-12-01_1000.db", "library_root_1.db",
       "library_before_restore_2026-12-01_100000.db"} <= set(inside), f"catálogo y respaldos {inside}")
check(files(base / "_imports") == ["import_20261201-100000.json"], "registros antiguos en _imports")
check([t.name for t in cat.Catalog(base).telescopes()] == ["T854"], "el catálogo conserva los equipos")
again = dn.migrate_library(base)
check(not again.renamed and not again.failed, "la segunda vez no hace nada")

# ---------------------------------------------------- ya existen las nuevas #
base = library("dobles")
catalog = base / "_catalog"
os.rename(base / "_catalogo", tmp / "aparte")
cat.Catalog(base).add_telescope("Nuevo", 400)
os.rename(tmp / "aparte", base / "_catalogo")
put(catalog / "backups" / "library_2026-12-01_1000.db", "otra copia")
put(base / "_imports" / "import_20261201-100000.json", "{\"b\": 1}")
put(base / "CAM" / "00_MASTER_CALIBRATION" / "2026-12" / "Darks" / "d.fits", "nuevo")
count = len(files(base))
report = dn.migrate_library(base)
check(not report.failed and len(files(base)) == count, f"se juntan sin perder nada {len(files(base))}/{count}")
check(not (base / "_catalogo").exists() and not (base / "_Importaciones").exists()
      and not (base / "CAM" / "00_CALIBRACION_MAESTRA").exists(), "no quedan las antiguas")
names = [t.name for t in cat.Catalog(base).telescopes()]
check(sorted(names) == ["Nuevo", "T854"], f"equipos de los dos catálogos {names}")
darks = base / "CAM" / "00_MASTER_CALIBRATION" / "2026-12" / "Darks"
check((darks / "d.fits").read_text() == "nuevo" and (darks / "d_old.fits").read_text() == "dark", "no sobrescribe")
check(report.kept_both, "y lo avisa")

# --------------------------------------------------- una carpeta cualquiera #
plain = tmp / "cualquiera"
put(plain / "_Calibracion" / "x.txt")
dn.migrate_library(plain)
check((plain / "_Calibracion").is_dir(), "fuera de una librería no se toca nada")

# --------------------------------------------------------- al abrir la app #
base = library("app")
win = L.LibraryWindow(str(base))
win.resize(1300, 720)
win.show()
t = time.time()
while (win._worker is not None or win.scan is None) and time.time() - t < 60:
    app.processEvents()
    time.sleep(0.01)
app.processEvents()
check(not (base / "_catalogo").exists() and (base / "_catalog" / "library.db").is_file() and not shown,
      f"al abrir se renombra, sin avisos {shown}")
check(win.item_for(base / "_catalog") is None and win.item_for(base / "_imports") is None, "no salen en el árbol")
check(win.btn_settings.isVisible() and "Ctrl+," in win.btn_settings.toolTip()
      and win.btn_settings.geometry().right() > win.centralWidget().width() - 30, "engrane arriba a la derecha")
opened = []
win.open_settings = lambda section=0: opened.append(section)
win.btn_settings.click()
check(opened == [0], "abre Configuración")
if SHOTS:
    win.grab().save(str(SHOTS / "engrane.png"))
win.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
