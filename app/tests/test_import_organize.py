"""Al analizar un objeto («Analizar Lights») las tomas se colocan solas en light/<FILTRO>/ y rejected/; si estaba
preparado para apilar (all/), antes vuelven a su filtro. También barra superior de la Biblioteca. Offscreen, FITS sintéticos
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
from PySide6.QtWidgets import QApplication, QMessageBox          # noqa: E402
from astro_library import file_organizer as fo, i18n, library_ops as ops, library_window as L, main as M  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702


def run() -> None:
    app = QApplication.instance() or QApplication([])
    fails = []

    def check(c, m):
        print(("ok   " if c else "FAIL ") + m)
        if not c:
            fails.append(m)

    def wait(cond, secs=90):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.02)
        return cond()

    tmp = Path(tempfile.mkdtemp(prefix="org_test_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "libreria"
    obj = base / "CAM" / "2026" / "Session_2026-12-01_T854" / "M31"
    for i in range(3):
        make_fits(obj / "light" / "Ha" / f"Light_M31_{i}.fits", filt="Ha", date_obs=f"2026-12-01T2{i}:00:00")
    asked = []
    QMessageBox.exec = lambda self: asked.append(self.text()) or 0
    M.MainWindow._maybe_ask_corrector = lambda self: None

    i18n.set_language("es")
    win = L.LibraryWindow(str(base))
    win.show()
    check(wait(lambda: win._worker is None and win.scan is not None), "la Biblioteca escanea al abrir")

    lay = win.centralWidget().layout().itemAt(0).layout()
    order = [lay.itemAt(i).widget() for i in range(lay.count()) if lay.itemAt(i).widget() is not None]
    check(order[0] is win.btn_import and not hasattr(win, "btn_choose") and not hasattr(win, "lang_combo"),
          "arriba, sin Seleccionar librería ni selector de idioma")
    check(win.btn_import.objectName() == "primary", "Importar en azul")

    # preparar para apilar y entrar a revisar: vuelven a su filtro
    state = ops.load_object(obj)
    fo.apply_layout(state.subs, obj, fo.MODE_ALL)
    check(len(list((obj / "all").glob("*.fits"))) == 3, "preparado: 3 en all/")
    win.open_review(obj)
    review = win.review
    check(review is not None and len(list((obj / "light" / "Ha").glob("*.fits"))) == 3 and not fo.is_prepared(obj),
          "al revisar, vuelven de all/ a light/Ha")
    check(wait(lambda: not review._busy and len(review.model.frames) == 3), "revisión cargada")

    review.run_analysis()
    check(wait(lambda: not review._busy and all(f.analyzed or f.error for f in review.model.frames)), "análisis termina")
    for _ in range(100):
        app.processEvents()
        time.sleep(0.02)
    wait(lambda: not review._busy)
    for f in review.model.frames:
        want = (obj / "light" / "Ha") if f.useful else (obj / "rejected")
        check(f.path.parent == want and f.path.is_file(), f"{f.name}: {'aceptada' if f.useful else 'rechazada'} en su sitio")
    check((obj / "fits_organizer_session.json").is_file() and not (base / "fits_organizer_session.json").exists(),
          "JSON de sesión solo en el objeto")

    # marcar a mano y cerrar: se mueve a rejected/
    good = next((f for f in review.model.frames if f.useful), review.model.frames[0])
    review.model.set_useful(good.uid, not good.useful)
    target = (obj / "light" / "Ha") if good.useful else (obj / "rejected")
    review.close()
    check(wait(lambda: win.review is None and win._worker is None), "al cerrar vuelve a la Biblioteca")
    check((target / good.name).is_file(), "la marcada a mano se coloca al cerrar")
    win.close()

    print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":          # el análisis usa procesos que reimportan este script
    run()
