"""El listado de archivos solo se llena de un objeto para abajo. Librería sintética.

Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_listing_levels.py <carpeta_app> [carpeta_capturas]
"""
import os, sys, tempfile, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
if os.path.isdir("C:/Windows/Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from make_fits import make_fits  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    from PySide6.QtWidgets import QApplication
    from astro_library import i18n
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import library_window as L
    from astro_library import main as M

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="niveles_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    camera = base / "ASI2600MC"
    session = camera / "2026" / "Session_2026-12-01_RC8"
    obj = session / "M31"
    for i in range(2):
        make_fits(obj / "light" / "Ha" / f"Light_Ha_{i}.fits", filt="Ha", extra_bytes=80 * (i + 1))
    make_fits(obj / "light" / "OIII" / "Light_O.fits", filt="OIII")
    make_fits(obj / "rejected" / "Light_bad.fits", filt="Ha", extra_bytes=400)
    make_fits(obj / "stacked" / "stack.fits", filt="Ha")
    make_fits(session / "Flats" / "Flat_0.fits", imagetyp="Flat")
    make_fits(camera / "00_MASTER_CALIBRATION" / "2026-12" / "Darks" / "Dark_0.fits", imagetyp="Dark", filt=None)
    M.save_settings(library_base=str(base))

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    for lang, hint in (("es", "Selecciona un objeto para ver sus archivos"), ("en", "Select an object to see its files")):
        i18n.set_language(lang)
        print(f"[{lang}]")
        win = L.LibraryWindow(str(base))
        win.offer_restore = False
        win.resize(1600, 900)
        win.show()
        wait(lambda: not win._busy())

        def pick(path):
            win.tree.clearSelection()
            win.tree.setCurrentItem(win.item_for(path))
            app.processEvents()
            return win.files.topLevelItemCount()

        zero = "0 archivos" if lang == "es" else "0 files"
        check(win.files_hint.text() == hint, "texto del listado vacío")
        for path in (camera, camera / "2026", session, camera / "00_MASTER_CALIBRATION"):
            n = pick(path)
            check(n == 0 and win.files_hint.isVisibleTo(win) and win.summary_label.text() == zero
                  and win.summary_view.toPlainText() == "", f"{path.name}: listado vacío, sin resumen ({n})")
        if OUT and lang == "es":
            OUT.mkdir(parents=True, exist_ok=True)
            pick(session)
            win.grab().save(str(OUT / "niveles.png"))
        for path, expected in ((obj, 5), (obj / "light" / "Ha", 2), (obj / "rejected", 1), (obj / "stacked", 1),
                               (session / "Flats", 1), (camera / "00_MASTER_CALIBRATION" / "2026-12" / "Darks", 1)):
            n = pick(path)
            check(n == expected and not win.files_hint.isVisibleTo(win), f"{path.name}: {n} archivos")
            first = win.files.topLevelItem(0)
            check(win.files.currentItem() is first and first.isSelected()
                  and str(win.preview.path) == first.data(L.FILE_NAME, L.PATH_ROLE),
                  f"{path.name}: primer archivo elegido y en el visor")
        pick(obj)
        second = win.files.topLevelItem(1).data(L.FILE_NAME, L.PATH_ROLE)
        win.files.setCurrentItem(win.files.topLevelItem(1))
        win._fill_files()                       # releer las carpetas no mueve la elección
        check(win.files.currentItem().data(L.FILE_NAME, L.PATH_ROLE) == second, "al releer se conserva el elegido")
        pick(obj / "light" / "Ha")
        check(win.files.currentItem() is win.files.topLevelItem(0), "otra carpeta: otra vez el primero")
        win.files.header().setSortIndicator(L.FILE_SIZE, L.Qt.DescendingOrder)
        pick(obj)
        check(win.files.currentItem() is win.files.topLevelItem(0), "ordenado por otra columna: la primera fila")
        win.files.header().setSortIndicator(L.FILE_NAME, L.Qt.AscendingOrder)
        pick(obj)
        win.tree.clearSelection()
        win.item_for(session).setSelected(True)
        win.item_for(obj / "light" / "OIII").setSelected(True)
        app.processEvents()
        check(win.files.topLevelItemCount() == 1, "con varias elegidas solo cuentan las de objeto para abajo")
        win.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
