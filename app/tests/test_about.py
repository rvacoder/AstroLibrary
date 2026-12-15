"""«Acerca de», licencia y pantalla de inicio.

Librería sintética en una carpeta temporal. Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_about.py <carpeta_app> [carpeta_capturas]
"""
import sys, tempfile, time
from pathlib import Path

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
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QDialog, QLabel
    from astro_library import about_dialog as ab
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import i18n
    from astro_library import library_window as L
    from astro_library import main as M
    from astro_library import scan_snapshot as snap
    from astro_library import splash as sp

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="about_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    snap.CACHE_DIR = tmp / "cache"                          # no tocar la carpeta de la app
    base = tmp / "lib"
    for i in range(3):
        make_fits(base / "M31" / "light" / "Ha" / f"Light_M31_{i}.fits", filt="Ha", extra_bytes=80 * (i + 1))
    M.save_settings(library_base=str(base))

    def shot(widget, name):
        if OUT:
            OUT.mkdir(parents=True, exist_ok=True)
            app.processEvents()
            widget.grab().save(str(OUT / name))

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    opened = []
    QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()) or True)
    for lang in ("es", "en"):
        i18n.set_language(lang)
        print(f"[{lang}] acerca de")
        dlg = ab.AboutDialog()
        dlg.show()
        app.processEvents()
        text = " ".join(l.text() for l in dlg.paragraphs)
        check("AstroVandrac" in text and ("complicado" if lang == "es" else "hard to keep") in text, "el mensaje")
        check(sum(1 for l in dlg.findChildren(QLabel) if not l.pixmap().isNull()) == 2, "logo de la app y el del autor")
        check(any(ab.__version__ in l.text() for l in dlg.findChildren(QLabel)), "la versión")
        dlg.btn_github.click()
        check(opened[-1] == "https://github.com/rvacoder/AstroLibrary/issues", "botón a los comentarios de GitHub")
        lic = ab.LicenseDialog(dlg)
        lic.show()
        check("PolyForm Noncommercial License 1.0.0" in lic.text.toPlainText()
              and "AstroVandrac" in lic.text.toPlainText(), "la licencia, con su titular")
        before = len(opened)
        lic.btn_third_party.click()
        check(lic.btn_third_party.isEnabled() and len(opened) == before + 1
              and opened[-1].endswith("third_party_licenses"), "abre las licencias de terceros")
        for name, mark in (("LGPL-3.0.txt", "GNU LESSER GENERAL PUBLIC LICENSE"),
                           ("GPL-3.0.txt", "GNU GENERAL PUBLIC LICENSE"), ("sep.txt", "LGPLv3"),
                           ("README.md", "PySide6")):
            check(mark in (ab.THIRD_PARTY_DIR / name).read_text(encoding="utf-8"), f"está {name}")
        shot(dlg, f"acerca_{lang}.png")
        shot(lic, f"licencia_{lang}.png")
        lic.close()
        dlg.close()

        print(f"[{lang}] inicio")
        snap.forget(base)                                   # sin lectura guardada: el inicio espera a leer
        splash = sp.Splash()
        splash.show()
        splash.done("settings")
        check(not splash.run("catalogs", lambda: 1 / 0) and splash.states["catalogs"] == sp.FAILED,
              "un paso que falla se marca")
        splash.close()
        check(splash.isVisible(), "no se cierra mientras carga")
        shot(splash, f"inicio_{lang}.png")
        win = L.show_library(None, splash)
        check(not win.isVisible() and splash.isVisible() and splash.states["scan"] == sp.RUNNING,
              "la ventana espera a tener los datos")
        check(wait(lambda: win.isVisible()), "se muestra al terminar")
        check(not splash.isVisible() and splash.states["window"] == sp.DONE and splash.states["scan"] == sp.DONE,
              "el inicio se cierra")
        check(win.item_for(base / "M31") is not None, "y la ventana ya trae la librería")
        check(app.quitOnLastWindowClosed(), "cerrar la última ventana vuelve a salir de la app")

        check(win.btn_about.text() == "ⓘ" and win.btn_about.isVisible(), "icono junto al engrane")
        menus = [a for m in win.menuBar().actions() for a in m.menu().actions()]
        about = [a for a in menus if "Astro Library" in a.text()]
        check(len(about) == 1, "entrada en el menú Ayuda")
        QTimer.singleShot(0, lambda: [w.reject() for w in app.topLevelWidgets() if isinstance(w, ab.AboutDialog)])
        about[0].trigger()
        check(True, "se abre y se cierra")
        shot(win, f"principal_{lang}.png")
        win.close()

    print("sin librería")
    M.save_settings(library_base=str(tmp / "no_existe"), import_base="")
    splash = sp.Splash()
    splash.show()
    win = L.show_library(None, splash)
    check(win.isVisible() and not splash.isVisible(), "se muestra enseguida")
    win.close()
    print("TODO OK" if not FAILS else f"FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
