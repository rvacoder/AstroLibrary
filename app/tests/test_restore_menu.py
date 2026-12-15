"""Clic derecho «Restaurar desde ALL»: en el objeto preparado y en su carpeta all/. Librería sintética.

Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_restore_menu.py <carpeta_app>
"""
import sys, tempfile, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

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
    tmp = Path(tempfile.mkdtemp(prefix="restaurar_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    session = base / "ASI2600MC" / "2026" / "Session_2026-12-09_RC8"
    ready, other = session / "M31", session / "M42"
    make_fits(ready / "all" / "Light_M31_0.fits", filt="Ha")
    make_fits(ready / "all" / "Light_M31_1.fits", filt="OIII", extra_bytes=80)
    make_fits(ready / "light" / "Ha" / "Light_M31_0.fits", filt="Ha", extra_bytes=800)   # mismo nombre
    make_fits(other / "light" / "Ha" / "Light_M42_0.fits", filt="Ha")
    M.save_settings(library_base=str(base))
    kept = (ready / "light" / "Ha" / "Light_M31_0.fits").read_bytes()

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    win = L.LibraryWindow(str(base))
    win.offer_restore = False
    wait(lambda: not win._busy())

    def names(path):
        item = win.item_for(path)
        menu = win.context_menu_for(win.tree, item)
        out = [a.text() for a in menu.actions() if not a.isSeparator()]
        menu.deleteLater()
        return out

    def action(path, text):
        item = win.item_for(path)
        if item is None:
            return None
        menu = win.context_menu_for(win.tree, item)
        found = next((a for a in menu.actions() if a.text() == text + "…"), None)
        win._menu = menu                        # que no se destruya con la acción en la mano
        return found

    for lang, text in (("es", "Restaurar desde ALL"), ("en", "Restore from ALL")):
        i18n.set_language(lang)
        print(f"[{lang}] cuándo aparece")
        check(action(ready, text) is not None, "en el objeto preparado")
        check(action(ready / "all", text) is not None, "en su carpeta all/")
        check(action(other, text) is None, "no en un objeto sin all/")
        only = ["Abrir ubicación" if lang == "es" else "Open location", text + "…"]
        check(all(names(p) == only for p in (ready, ready / "all", ready / "light" / "Ha")),
              f"en all/ solo quedan {only} ({names(ready)})")
        check(len(names(other)) > 3 and len(names(session)) > 2, "fuera, el menú normal")
    i18n.set_language("es")

    print("Analizar en el clic derecho del objeto")
    opened = []
    win.open_review = lambda p: opened.append(p)
    win.tree.setCurrentItem(win.item_for(other))
    first = names(other)[0]
    check(first == "Analizar Lights", f"primero en un objeto ({first})")
    check("Analizar Lights" not in names(session) + names(ready),
          "no en la sesión ni en un objeto en all/")
    menu = win.context_menu_for(win.tree, win.item_for(other))
    menu.actions()[0].trigger()
    check(opened == [other], f"abre el Analizador con ese objeto ({opened})")
    del win.open_review

    print("tomas, atajos y arrastrar")
    from PySide6.QtWidgets import QMessageBox
    warned = []
    QMessageBox.information = staticmethod(lambda *a, **k: warned.append(a[2]))
    win.tree.setCurrentItem(win.item_for(ready))
    wait(lambda: win.files.topLevelItemCount() > 0)
    rows = []

    def walk(item):
        if item.data(0, L.PATH_ROLE) and str(item.data(0, L.PATH_ROLE)).lower().endswith(".fits"):
            rows.append(item)
        for i in range(item.childCount()):
            walk(item.child(i))

    walk(win.files.invisibleRootItem())
    row = rows[0]
    win.files.setCurrentItem(row)
    menu = win.context_menu_for(win.files, row)
    got = [a.text() for a in menu.actions() if not a.isSeparator()]
    check(got == ["Abrir ubicación", "Restaurar desde ALL…"], f"en una toma, lo mismo ({got})")
    total = len(list(base.rglob("*.fits")))
    win.delete_selected(win.files)
    win.tree.setCurrentItem(win.item_for(ready))
    win.delete_selected(win.tree)
    win.rename_object(str(ready))
    check(len(warned) == 3 and len(list(base.rglob("*.fits"))) == total and ready.is_dir(),
          f"Supr y F2 avisan y no hacen nada ({len(warned)})")
    app.processEvents()
    point = lambda p: win.tree.visualItemRect(win.item_for(p)).center()
    win.tree.expandAll()
    win.show()
    app.processEvents()
    check(win._drop_target(point(ready)) == (False, None), "no se puede soltar archivos sobre el objeto en all/")
    check(win._drop_target(point(other)) == (True, session), "sobre otro objeto sí")

    print("restaurar")
    before = sorted(p.name for p in (ready / "all").iterdir())
    win._confirm_restore = lambda obj: False
    action(ready / "all", "Restaurar desde ALL").trigger()
    check(sorted(p.name for p in (ready / "all").iterdir()) == before, "sin confirmar no se mueve nada")
    asked = []
    win._confirm_restore = lambda obj: asked.append(obj.name) or True
    action(ready, "Restaurar desde ALL").trigger()
    check(wait(lambda: not win._busy() and not win._objects()[str(ready)].prepared), "queda sin all/")
    ha = sorted(p.name for p in (ready / "light" / "Ha").iterdir())
    check(asked == ["M31"] and ha == ["Light_M31_0.fits", "Light_M31_0_1.fits"], f"vuelve numerada {ha}")
    check((ready / "light" / "Ha" / "Light_M31_0.fits").read_bytes() == kept, "sin sobrescribir la que había")
    check((ready / "light" / "OIII" / "Light_M31_1.fits").is_file(), "cada una a su filtro")
    check((other / "light" / "Ha" / "Light_M42_0.fits").is_file(), "el otro objeto no se toca")
    check(action(ready, "Restaurar desde ALL") is None and len(names(ready)) > 3
          and win._drop_target(point(ready)) == (True, session), "vuelve el menú normal y se puede soltar")
    win.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
