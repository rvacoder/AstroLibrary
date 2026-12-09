"""ORGANIZAR tras importar (cadena por objeto en MainWindow) y orden/nombres de la barra superior. Offscreen, FITS sintéticos
en una carpeta temporal; los ajustes de la app se redirigen a una carpeta temporal (no toca los reales).

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_organize.py <carpeta_app>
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
from make_fits import make_fits                                  # noqa: E402
from PySide6.QtWidgets import QApplication                       # noqa: E402
from fits_organizer import i18n, main as M                       # noqa: E402


def run() -> None:
    global app
    app = QApplication.instance() or QApplication([])
    fails = []


    def check(c, m):
        print(("ok   " if c else "FAIL ") + m)
        if not c:
            fails.append(m)


    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.02)
        return cond()


    tmp = Path(tempfile.mkdtemp(prefix="org_test_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "base"
    for obj in ("M31", "NGC1499"):
        for i in range(3):
            make_fits(base / obj / "Light" / f"Light_{obj}_300s_{i:03d}.fits", filt="Ha", date_obs=f"2026-12-0{i + 1}T11:00:00")

    i18n.set_language("es")
    win = M.MainWindow()
    win.show()
    app.processEvents()

    # barra superior: Importar primero, luego Abrir carpeta
    lay = win.btn_import.parentWidget().layout()
    order = [lay.itemAt(i).widget() for i in range(lay.count()) if lay.itemAt(i).widget() is not None]
    check(order.index(win.btn_import) < order.index(win.btn_open), "Importar va antes que Abrir carpeta")
    check("Abrir carpeta" in win.btn_open.text() and "Raíz" not in win.btn_open.text(), "botón renombrado (es)")
    check("import_organize" in M.APP_SETTINGS_KEYS, "import_organize es ajuste de la app")

    ini = win.statusBar().currentMessage()
    asked = []
    M.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: asked.append(a[2]) or "")
    M.ImportDialog.exec = lambda self: check(False, "cancelar el selector no abre Importar")
    M.save_settings(import_base=str(base))
    win.open_import()
    check(asked == [str(base)] and M.load_settings()["import_base"] == str(base), "selector en la última base; cancelar no hace nada")
    win._start_import_chain([base / "NGC1499"], organize=False)
    check(wait(lambda: win._chain is None), "solo analizar: termina")
    check(len(list((base / "NGC1499" / "Light").glob("*.fits"))) == 3 and (base / "NGC1499" / "fits_organizer_session.json").is_file(),
          "solo analizar: analiza sin mover nada")
    check(win.btn_undo_import.isHidden(), "Deimportar oculto sin modo pruebas")
    check(win.btn_import.objectName() == "primary", "Importar en azul")

    win._start_import_chain([base / "M31", base / "NGC1499"])
    check(wait(lambda: win._chain is None), "la cadena termina")
    for obj in ("M31", "NGC1499"):
        org = list((base / obj).rglob("*.fits"))
        check(len(org) == 3, f"{obj}: 3 tomas siguen presentes")
        check(not list((base / obj / "Light").glob("*.fits")) or any(p.parent.parent.name in ("organized", "rejected", "all")
              for p in org) or any("organized" in p.parts or "rejected" in p.parts for p in org),
              f"{obj}: movidas a organized/ o rejected/")
        check((base / obj / "fits_organizer_session.json").is_file(), f"{obj}: JSON de sesión escrito")
    check("2 de 2" in win.statusBar().currentMessage(), "resumen final: " + win.statusBar().currentMessage())

    # objeto sin FITS → se omite sin romper la cadena
    (base / "Vacio" / "Light").mkdir(parents=True)
    win._start_import_chain([base / "Vacio", base / "M31"])
    check(wait(lambda: win._chain is None), "cadena con objeto vacío termina")
    check("Vacio" in win.statusBar().currentMessage() and "1 de 2" in win.statusBar().currentMessage(),
          "objeto vacío listado como no organizado: " + win.statusBar().currentMessage())
    win.close()

    print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":          # el análisis usa procesos que reimportan este script
    run()
