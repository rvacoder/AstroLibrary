"""La interfaz no se bloquea al elegir una toma que no está en la caché (Analizador) ni un archivo en la vista previa.

FITS sintéticos de tamaño real de cámara (6248 × 4176). Se mide el mayor hueco entre dos vueltas del bucle de eventos
mientras se lee y se estira la imagen; además: el indicador «Cargando…» sale al pedirla, la ruta con caché es
instantánea y síncrona, y una carga vieja no pisa la imagen de la toma actual.

Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_ui_not_blocked.py <carpeta_app>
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
N = 6
MAX_GAP = 0.25          # s: por encima de esto la interfaz se nota congelada


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    from PySide6.QtWidgets import QApplication
    from astro_library import object_names as _on; _on.ENABLED = False
    from astro_library import library_window as L
    from astro_library import main as M

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="nobloq_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    obj = base / "ASI2600MC" / "2026" / "Session_1201_RC8" / "M31"
    for i in range(N):
        make_fits(obj / "light" / "Ha" / f"Light_{i:02d}.fits", filt="Ha", naxis=(6248, 4176))
    M.save_settings(library_base=str(base))

    def pump(secs):
        t = time.perf_counter()
        while time.perf_counter() - t < secs:
            app.processEvents()
            time.sleep(0.001)

    def wait(cond, secs=90):
        t = time.perf_counter()
        while not cond() and time.perf_counter() - t < secs:
            pump(0.01)
        return cond()

    def worst_gap(action, until):
        """Mayor hueco entre vueltas del bucle de eventos desde ``action()`` hasta que ``until()``."""
        start = last = time.perf_counter()
        action()
        worst = time.perf_counter() - last          # lo que tarda la propia acción en el hilo de la UI
        while not until() and time.perf_counter() - start < 60:
            app.processEvents()
            now = time.perf_counter()
            worst = max(worst, now - last)
            last = now
            time.sleep(0.001)
        return worst

    win = L.LibraryWindow(str(base))
    win.offer_restore = False
    win.resize(1600, 900)
    win.show()
    wait(lambda: not win._busy())

    print("[vista previa]")
    win.tree.setCurrentItem(win.item_for(obj))
    wait(lambda: win.files.topLevelItemCount() == N)
    wait(lambda: win.preview.picture.source is not None)
    for i in range(1, N):
        win.preview.picture.show_pixmap(None, "")
        gap = worst_gap(lambda i=i: win.files.setCurrentItem(win.files.topLevelItem(i)),
                        lambda: win.preview.picture.source is not None)
        check(gap < MAX_GAP, f"archivo {i}: la interfaz responde mientras carga (hueco máx. {gap * 1000:.0f} ms)")

    print("[analizador]")
    win.open_review(obj)
    review = win.review
    wait(lambda: not review._busy and review.proxy.rowCount() == N and not review.loader.busy)
    review.pool.waitForDone()
    review.cache.invalidate()
    idx = lambda r: review.proxy.index(r, M.COL_NAME)           # noqa: E731
    for row in range(1, N):
        uid = review.model.frames[review.proxy.mapToSource(idx(row)).row()].uid
        gap = worst_gap(lambda row=row: review.table.setCurrentIndex(idx(row)),
                        lambda uid=uid: review.cache.get((uid, True)) is not None and not review.loader.busy)
        check(gap < MAX_GAP, f"toma {row}: la interfaz responde mientras carga (hueco máx. {gap * 1000:.0f} ms)")
    # indicador de carga: al pedir una toma que no está en la caché, la línea de datos dice «Cargando»
    review.cache.invalidate()
    review.table.setCurrentIndex(idx(2))
    text = review.viewer.info.text()
    check("Cargando" in text or "Loading" in text, f"el indicador de carga sale al pedirla («{text}»)")
    check(review.loader.busy, "la carga queda en curso en segundo plano")
    wait(lambda: not review.loader.busy)
    review.pool.waitForDone()
    # ruta con caché: síncrona, sin pasar por el hilo de carga
    review.table.setCurrentIndex(idx(3))
    wait(lambda: not review.loader.busy)
    review.pool.waitForDone()
    t = time.perf_counter()
    review.table.setCurrentIndex(idx(2))
    took = time.perf_counter() - t
    check(not review.loader.busy and took < 0.15, f"con caché la imagen sale al instante y sin cargar ({took * 1000:.0f} ms)")
    # carga vieja no pisa la actual
    review.cache.invalidate()
    review.table.setCurrentIndex(idx(4))
    pump(0.15)
    review.table.setCurrentIndex(idx(5))
    wait(lambda: not review.loader.busy)
    cur = review._current_frame()
    check(cur is not None and cur.uid == review.model.frames[review.proxy.mapToSource(idx(5)).row()].uid,
          "tras clics seguidos, la toma actual es la última")
    review.close()
    pump(0.2)
    win.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
