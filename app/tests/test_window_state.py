"""La pantalla principal recuerda ventana y paneles (``window_state``), y el logo del autor no lleva fondo.

Librería sintética en una carpeta temporal. Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_window_state.py <carpeta_app> [carpeta_capturas]
"""
import os, sys, tempfile, time
from pathlib import Path

# sin fuentes, offscreen mide la ventana más ancha que su pantalla de 800 px y pierde el estado de pantalla completa
if os.path.isdir("C:/Windows/Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication
    from astro_library import about_dialog as ab
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import library_window as L
    from astro_library import main as M
    from astro_library import splash as sp
    from astro_library import themes
    from astro_library import window_state as ws

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="ventana_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    make_fits(base / "M31" / "light" / "Ha" / "Light_M31_0.fits", filt="Ha")
    M.save_settings(library_base=str(base))

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    def pump(secs=0.3):
        t = time.time()
        wait(lambda: time.time() - t > secs)

    def stored():
        return ws.load(M.load_settings())

    def open_window():
        win = L.LibraryWindow()
        ws.show(win, win._layout)
        wait(lambda: not win._busy())
        pump()
        return win

    def close(win):
        win.close()
        win.deleteLater()
        pump(0.1)

    screen = app.primaryScreen().availableGeometry()
    # la pantalla offscreen es pequeña (800x600): para los anchos se usa una ventana más grande que ella
    print("primera vez")
    win = L.LibraryWindow()
    check(not stored() and win.splitter.sizes() is not None, "sin nada guardado")
    win.resize(1800, 800)
    win.show()
    wait(lambda: not win._busy())
    pump()
    check(L.LEFT_WIDTH == 585 and abs(win.splitter.sizes()[0] - 585) <= 2,
          f"árbol 50 % más ancho que los 390 de antes ({win.splitter.sizes()})")
    if OUT:
        OUT.mkdir(parents=True, exist_ok=True)
        win.grab().save(str(OUT / "ventana_inicial.png"))

    print("lo que deja el usuario")
    win.splitter.setSizes([430, 700, 650])
    win._on_splitter_moved()                                   # como al arrastrar un divisor
    wait(lambda: "tree" in stored(), 5)
    left, center = win.splitter.sizes()[:2]
    check(stored().get("tree") == left and stored().get("center") == center, "se guarda al soltar el divisor")
    close(win)
    check(stored()["state"] == ws.NORMAL and stored()["geometry"][2:] == [1800, 800], "ventana normal y su tamaño")

    win = L.LibraryWindow()
    win.resize(1800, 800)                                      # la pantalla de prueba recorta el tamaño guardado
    win.show()
    wait(lambda: not win._busy())
    pump()
    check(win.splitter.sizes()[:2] == [left, center], f"los paneles vuelven igual ({win.splitter.sizes()})")
    win._toggle_preview(False)
    pump()
    close(win)
    check(stored()["tree"] == left and stored()["center"] == center, "con la vista previa plegada no se pierden")
    M.save_settings(library_preview=True)

    print("maximizada, pantalla completa y normal")
    for mode in (ws.MAXIMIZED, ws.FULLSCREEN, ws.NORMAL):
        M.save_settings(**{ws.SETTING: {"state": mode, "geometry": [40, 60, 600, 400]}})
        win = open_window()
        check(ws.current(win)["state"] == mode, f"se abre {mode}")
        close(win)
        check(stored()["state"] == mode, f"y se vuelve a guardar {mode}")
    check(stored()["geometry"][:2] == [40, 60], "la posición en modo ventana")
    M.save_settings(**{ws.SETTING: {}})
    win = open_window()
    check(ws.current(win)["state"] == ws.MAXIMIZED, "la primera vez, maximizada")
    close(win)

    print("monitor distinto")
    big, side = QRect(0, 0, 1920, 1040), QRect(1920, 0, 1280, 720)
    inside = QRect(100, 100, 800, 600)
    check(ws.fit_rect(inside, [big]) == inside, "si cabe, igual")
    for rect in (QRect(3000, 2000, 800, 600), QRect(-2000, -500, 800, 600), QRect(0, 0, 4000, 3000),
                 QRect(1500, 800, 900, 700)):
        fitted = ws.fit_rect(rect, [big])
        check(big.contains(fitted) and fitted.y() >= ws.TITLE_BAR, f"visible: {rect.getRect()} → {fitted.getRect()}")
    check(side.contains(ws.fit_rect(QRect(2100, 100, 800, 500), [big, side])), "en el segundo monitor se queda ahí")
    M.save_settings(**{ws.SETTING: {"state": ws.NORMAL, "geometry": [5000, 5000, 3000, 2000], "tree": 4000}})
    win = open_window()
    g = win.geometry()
    check(screen.intersects(g) and g.y() >= screen.y(), f"guardado fuera de pantalla: se ve {g.getRect()}")
    check(all(s > 0 for s in win.splitter.sizes()), f"un árbol enorme no tapa los demás ({win.splitter.sizes()})")
    close(win)
    M.save_settings(**{ws.SETTING: {"state": "otra", "geometry": [1, 2], "tree": -3, "center": "x"}})
    check(stored() == {}, "valores estropeados: se ignoran")

    print("logo sin fondo")
    ab_pix = ab.QPixmap(str(ab.AUTHOR_LOGO)).toImage()
    check(ab_pix.pixelColor(0, 0).alpha() == 0, "el archivo es transparente")
    dark = dict(themes.THEMES[themes.DEFAULT])
    light = dict(dark, bg="#f4f4f1", panel="#ffffff", panel2="#e8e8e4", border="#c8c8c2", text="#1c1f24")
    for name, colors in [(k, v) for k, v in themes.THEMES.items()] + [("claro", light)]:
        M.apply_theme(app, colors)
        dlg, splash = ab.AboutDialog(), sp.Splash()
        for widget, tag in ((dlg, "acerca"), (splash, "inicio")):
            widget.show()
            app.processEvents()
            labels = [l for l in widget.findChildren(L.QLabel) if not l.pixmap().isNull()]
            logo = labels[-1]
            image = logo.pixmap().toImage()
            solid = [image.pixelColor(x, y) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
                     if image.pixelColor(x, y).alpha() > 200]
            window = app.palette().color(QPalette.Window).lightness()
            check("background: transparent" in logo.styleSheet() and image.pixelColor(0, 0).alpha() == 0
                  and solid and abs(solid[0].lightness() - window) > 100, f"[{name}] {tag}: se lee sin recuadro")
            if OUT:
                widget.grab().save(str(OUT / f"logo_{tag}_{name}.png"))
        splash.finish()
        dlg.close()
    M.apply_dark_theme(app)

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
