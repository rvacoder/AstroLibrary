"""Clics rápidos y doble clic en la Biblioteca. FITS sintéticos y lectura lenta a propósito.

1. Doble clic en un objeto del árbol: solo despliega o pliega, no abre el Analizador.
2. Diez archivos elegidos seguidos, en la vista previa y en el Analizador: las cargas intermedias no se hacen,
   la última no espera a la cola y ninguna vieja pisa la imagen del archivo actual.

Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_quick_clicks.py <carpeta_app>
"""
import os, sys, tempfile, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
if os.path.isdir("C:/Windows/Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from make_fits import make_fits  # noqa: E402

FAILS = []
SLOW = 0.5          # segundos que tarda cada lectura
CLICKS = 10


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    from PySide6.QtWidgets import QApplication
    from astro_library import fits_processor as fp
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import library_window as L
    from astro_library import main as M

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="clics_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    obj = base / "ASI2600MC" / "2026" / "Session_1201_RC8" / "M31"
    for i in range(CLICKS + 2):                  # cada toma, con un ancho distinto para reconocer su imagen
        make_fits(obj / "light" / "Ha" / f"Light_{i:02d}.fits", filt="Ha", naxis=(64 + 2 * i, 48))
    M.save_settings(library_base=str(base))

    reads = []
    real_load = fp.load_image_data

    def slow_load(path):
        reads.append(Path(path).name)
        time.sleep(SLOW)
        return real_load(path)

    def pump(secs):
        t = time.perf_counter()
        while time.perf_counter() - t < secs:
            app.processEvents()
            time.sleep(0.005)

    def wait(cond, secs=60):
        t = time.perf_counter()
        while not cond() and time.perf_counter() - t < secs:
            pump(0.01)
        return cond()

    win = L.LibraryWindow(str(base))
    win.offer_restore = False
    win.resize(1600, 900)
    win.show()
    wait(lambda: not win._busy())

    print("[doble clic]")
    item = win.item_for(obj)
    win.tree.setCurrentItem(item)
    for expected in (True, False):
        win.tree.itemDoubleClicked.emit(item, 0)
        app.processEvents()
        check(item.isExpanded() == expected and win.review is None,
              f"{'despliega' if expected else 'pliega'} sin abrir el Analizador")

    print("[vista previa]")
    wait(lambda: win.preview.picture.source is not None)
    fp.load_image_data = slow_load
    name = lambda i: f"Light_{i:02d}.fits"                       # noqa: E731
    shown = []
    real_show = win.preview.picture.show_pixmap
    win.preview.picture.show_pixmap = lambda pm, msg="": (shown.append(pm.width()) if pm else None, real_show(pm, msg))
    for gap in (0.02, 0.15):
        win.files.setCurrentItem(win.files.topLevelItem(0))
        wait(lambda: win.preview.picture.source is not None)
        reads.clear()
        shown.clear()
        for i in range(1, CLICKS + 1):
            win.files.setCurrentItem(win.files.topLevelItem(i))
            pump(gap)
        last = time.perf_counter()
        wait(lambda: win.preview.picture.source is not None)
        took = time.perf_counter() - last
        pump(3 * SLOW)                                          # que lleguen las rezagadas
        check(took < 1.6 * SLOW, f"cada {gap}s: el último aparece sin esperar la cola ({took:.2f}s)")
        check(shown == [64 + 2 * CLICKS], f"cada {gap}s: solo se pinta el último ({shown})")
        if gap < 0.05:
            check(reads == [name(CLICKS)], f"cada {gap}s: solo se lee el último ({reads})")
    win.preview.picture.show_pixmap = real_show

    print("[analizador]")
    fp.load_image_data = real_load
    win.open_review(obj)
    review = win.review
    wait(lambda: not review._busy and review.proxy.rowCount() == CLICKS + 2 and not review.loader.busy)
    review.pool.waitForDone()
    review.cache.invalidate()
    painted = []
    real_image = review.viewer.show_image
    review.viewer.show_image = lambda img: (painted.append(img.shape[1]), real_image(img))
    fp.load_image_data = slow_load
    reads.clear()
    start = time.perf_counter()
    for row in range(1, CLICKS + 1):
        review.table.setCurrentIndex(review.proxy.index(row, M.COL_NAME))
        pump(0.02)
    clicking = time.perf_counter() - start
    check(clicking < SLOW + CLICKS * 0.1, f"los clics no esperan a la lectura ({clicking:.2f}s)")
    last = time.perf_counter()
    wait(lambda: not review.loader.busy)
    took = time.perf_counter() - last
    target = review._current_frame()
    check(took < 1.6 * SLOW and painted == [target.width], f"solo se pinta la última ({painted}, {took:.2f}s)")
    check(reads[:1] == [target.name], f"las intermedias no se leen ({reads})")
    fp.load_image_data = real_load
    review.close()
    pump(0.2)
    win.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
