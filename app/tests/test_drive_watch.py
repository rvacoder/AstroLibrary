"""Abrir Importar al conectar una memoria USB (``drive_watch``), con unidades falsas: carpetas temporales.

Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_drive_watch.py <carpeta_app> [carpeta_capturas]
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
    from PySide6.QtWidgets import QApplication, QDialog
    from astro_library import drive_watch as dw
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import import_dialog as idg
    from astro_library import i18n
    from astro_library import importer as im
    from astro_library import library_window as L
    from astro_library import main as M
    from astro_library import settings_dialog as sd

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="usb_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    make_fits(base / "M31" / "light" / "Ha" / "Light_M31_0.fits", filt="Ha")
    M.save_settings(library_base=str(base))

    def drive(name, *files, folders=()):
        root = tmp / name
        root.mkdir()
        for f in folders:
            (root / f).mkdir(parents=True)
        for i, f in enumerate(files):
            make_fits(root / f, filt="Ha", extra_bytes=80 * (i + 1))
        return root

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    asiair = drive("asiair", "ASIAIR/Autorun/Light/M42/Light_M42_0.fits")
    stella = drive("stella", "StellaVita/sequence/M45/Light/Light_M45_0.fits")
    generic = drive("generic", "fotos/Light_M13_0.fits")
    empty_asiair = drive("empty_asiair", folders=["ASIAIR/Autorun", "ASIAIR/Plan"])
    plain = drive("plain", folders=["docs"])
    (plain / "docs" / "nota.txt").write_text("x")
    present = drive("present", "Light_M1_0.fits")
    internal = drive("internal", "Light_M2_0.fits")

    print("qué unidades tienen tomas")
    for d, expected in ((asiair, True), (stella, True), (generic, True), (empty_asiair, False), (plain, False)):
        check(dw.has_frames(d) is expected, f"{d.name}: {expected}")

    class Window:                                   # lo que el vigilante mira de la ventana principal
        def __init__(self):
            self.base, self.busy, self.drives_used, self.opened = base, False, set(), []

        def isVisible(self):
            return True

        def isMinimized(self):
            return False

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def _busy(self):
            return self.busy

        def open_import(self, drive=None):
            self.opened.append(drive)

    win = Window()
    mounted = [present]
    QApplication.alert = staticmethod(lambda *a: None)
    watcher = dw.DriveWatcher(lambda: win, volumes=lambda: list(mounted), external=lambda d: d != internal)

    def poll():
        watcher.poll()
        wait(lambda: watcher.worker is None)

    print("vigilancia")
    poll()
    poll()
    check(win.opened == [], "lo conectado al arrancar no abre nada")
    for d in (asiair, stella, generic):
        mounted.append(d)
        poll()
        check(win.opened[-1:] == [d], f"al conectar {d.name} se abre Importar con ella")
    check(len(win.opened) == 3, "una sola vez por unidad")
    mounted.extend([internal, empty_asiair, plain, base.parent])
    poll()
    check(len(win.opened) == 3, "ni discos internos, ni sin tomas, ni la unidad de la librería")
    mounted.remove(asiair)
    poll()
    mounted.append(asiair)
    poll()
    check(win.opened[-1] == asiair and len(win.opened) == 4, "al volver a conectarla se avisa otra vez")

    print("app ocupada o diálogo abierto")
    mounted.remove(generic)
    poll()
    win.busy = True
    mounted.append(generic)
    poll()
    check(len(win.opened) == 4 and watcher.pending == [generic], "ocupada: espera")
    win.busy = False
    modal = QDialog()
    modal.setModal(True)
    modal.show()
    app.processEvents()
    poll()
    check(len(win.opened) == 4, "con un diálogo abierto: espera")
    modal.close()
    poll()
    check(win.opened[-1] == generic and not watcher.pending, "al quedar libre se abre")
    mounted.remove(stella)
    poll()
    win.busy = True
    mounted.append(stella)
    poll()
    mounted.remove(stella)
    poll()
    win.busy = False
    poll()
    check(len(win.opened) == 5 and not watcher.pending, "retirada mientras esperaba: no se abre")
    win.busy = True
    mounted.append(stella)
    poll()
    win.drives_used.add(stella)                     # se leyó en el Importar que ya estaba abierto
    win.busy = False
    poll()
    check(len(win.opened) == 5 and not watcher.pending, "ya leída a mano: no se vuelve a abrir")

    print("interruptor en Configuración")
    M.save_settings(**{dw.SETTING: False})
    mounted.remove(stella)
    poll()
    mounted.append(stella)
    poll()
    check(len(win.opened) == 5 and not watcher.pending, "apagado: no se abre")
    M.save_settings(**{dw.SETTING: True})
    poll()
    check(len(win.opened) == 5, "al encenderlo no salta por lo que ya estaba")

    print("Importar abre con esa unidad elegida")
    im.drive_label = lambda p: Path(p).name
    for d in (asiair, stella, generic):
        imp = idg.ImportDialog(None, M.load_settings() | {"library_base": str(base)}, M.save_settings, str(base),
                               drives_provider=lambda: [generic, asiair, stella], drive=d)
        imp.show()
        check(wait(lambda: imp.source_drive == d and imp._worker is None), f"preseleccionada {d.name}")
        if OUT:
            OUT.mkdir(parents=True, exist_ok=True)
            app.processEvents()
            imp.grab().save(str(OUT / f"usb_{d.name}.png"))
        imp.reject()
        wait(lambda: imp._worker is None)

    print("la ventana principal pasa la unidad")
    seen = []

    class FakeDialog:
        ran, report, plan_base = False, None, None

        def __init__(self, *a, drive=None, **k):
            self.source_drive = drive
            seen.append(drive)

        def exec(self):
            return 0

    L.ImportDialog = FakeDialog
    real = L.LibraryWindow(str(base))
    wait(lambda: not real._busy())
    real.open_import(drive=asiair)
    check(seen == [asiair] and real.drives_used == {asiair}, "open_import(drive=…)")
    wait(lambda: not real._busy())
    for lang in ("es", "en"):
        i18n.set_language(lang)
        prefs = sd.SettingsDialog(real)
        check(prefs.open_on_usb.isChecked(), f"[{lang}] activado por defecto")
        prefs.open_on_usb.setChecked(False)
        check(not dw.enabled(M.load_settings()) and not sd.SettingsDialog(real).open_on_usb.isChecked(),
              f"[{lang}] apagarlo se guarda")
        prefs.open_on_usb.setChecked(True)
        check(dw.enabled(M.load_settings()), f"[{lang}] y volver a encenderlo")
        if OUT:
            prefs.show()
            prefs.sections.setCurrentRow(sd.section_names().index("Importar" if lang == "es" else "Import"))
            app.processEvents()
            prefs.grab().save(str(OUT / f"usb_ajustes_{lang}.png"))
            prefs.close()
    watcher.stop()
    real.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
