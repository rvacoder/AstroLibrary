"""Columna «Cámara» de Importar y aviso de mezcla de cámaras, offscreen y con FITS sintéticos.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_cameras.py <carpeta_app> [carpeta_capturas]
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                 # noqa: E402
from PySide6.QtCore import Qt                                   # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402
from fits_organizer import i18n                                 # noqa: E402
from fits_organizer.import_dialog import ImportDialog           # noqa: E402

app = QApplication.instance() or QApplication([])
from fits_organizer.main import apply_dark_theme                # noqa: E402
apply_dark_theme(app)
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


def rows(dlg):
    return {p.child(j).text(0): p.child(j) for i in range(dlg.tree.topLevelItemCount())
            for p in [dlg.tree.topLevelItem(i)] for j in range(p.childCount())}


for lang in ("es", "en"):
    i18n.set_language(lang)
    tmp = Path(tempfile.mkdtemp(prefix="cameras_", dir=os.environ.get("IMPORT_TMP") or None))
    base, src = tmp / "base", tmp / "src"
    base.mkdir()
    for i in range(3):
        make_fits(src / "M_31" / "Light" / f"Light_M_31_{i}.fits", INSTRUME="ZWO ASI2600MM Pro")
    for i in range(2):
        make_fits(src / "M_33" / "Light" / f"Light_M_33_{i}.fits", INSTRUME="ZWO ASI2600MM Pro")
    make_fits(src / "M_33" / "Light" / "Light_M_33_x.fits", INSTRUME=None)        # sin INSTRUME: otra «cámara»
    dlg = ImportDialog(None, {"library_base": str(base)}, lambda **kw: None, str(tmp), drives_provider=lambda: [])
    dlg.show()
    dlg.load_paths([str(src)])
    check(wait(lambda: dlg._worker is None and dlg._scan is not None), f"[{lang}] escaneo")
    r = rows(dlg)
    check(dlg.tree.headerItem().text(1) == ("Cámara" if lang == "es" else "Camera"), f"[{lang}] columna")
    check(r["M31"].text(1) == "ASI2600MM", f"[{lang}] una cámara: {r['M31'].text(1)}")
    check(r["M33"].text(1) == "ASI2600MM ×2, Camera-Mono ×1", f"[{lang}] dos: {r['M33'].text(1)}")
    check(r["M31"].text(2) == "3", f"[{lang}] archivos en su columna")
    check("ZWO ASI2600MM Pro" in r["M33"].toolTip(1) and "INSTRUME" in r["M33"].toolTip(1), f"[{lang}] dato del encabezado")
    text = dlg.camera_label.text()
    check(dlg.camera_label.isVisible() and "Camera-Mono (1)" in text and "ASI2600MM (5)" in text
          and "INSTRUME" in text, f"[{lang}] aviso: {text}")
    check(r["M31"].data(1, Qt.ForegroundRole) is not None, f"[{lang}] celda resaltada")
    check(dlg.btn_next.isEnabled(), f"[{lang}] solo avisa, no bloquea")
    if OUT:
        OUT.mkdir(parents=True, exist_ok=True)
        dlg.resize(1020, 760)
        app.processEvents()
        dlg.grab().save(str(OUT / f"import_cameras_{lang}.png"))
    r["M33"].setCheckState(0, Qt.Unchecked)
    check(not dlg.camera_label.isVisible() and r["M31"].data(1, Qt.ForegroundRole) is None,
          f"[{lang}] al desmarcar la mezcla se quita el aviso")
    dlg.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
