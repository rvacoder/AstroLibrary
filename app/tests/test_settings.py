"""Configuración: temas y colores (rejected siempre rojo), idioma, y que cada ajuste se guarda y hace efecto.
Offscreen, FITS sintéticos.

Uso: python tests/test_settings.py <carpeta_app> [carpeta_capturas]
"""
import os
import sys
import tempfile
import time
from datetime import timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                              # noqa: E402
from astro_library import catalog as cat, catalog_backup as bk, error_log, i18n     # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import importer as im, library_window as L, main as M            # noqa: E402
from astro_library import rejection as rj, settings_dialog as S, themes             # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="config_test_"))
M.SETTINGS_PATH = tmp / "settings.json"
M.USER_DIR = tmp / "app"
M.apply_preferences({})
M.apply_dark_theme(app)
QMessageBox.exec = lambda self: 0
QMessageBox.information = staticmethod(lambda *a: None)
QMessageBox.warning = staticmethod(lambda *a: print("aviso", a[2]))
i18n.set_language("es")


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


base = tmp / "libreria"
session = base / "CAM" / "2026" / "Session_2026-12-01_T854"
obj = session / "M31"
make_fits(obj / "light" / "Ha" / "a.fits", filt="Ha", date_obs="2026-12-01T22:00:00", INSTRUME="CAM", FOCALLEN=854)
for folder in ("processed", "stacked", "rejected"):
    make_fits(obj / folder / f"{folder}.fits", filt="Ha", date_obs="2026-12-01T23:00:00", INSTRUME="CAM")
catalog = cat.Catalog(base)
catalog.add_telescope("T854", 854)
catalog.add_telescope("Sin uso", 400)
catalog.add_reducer("0.8x", 0.8)
catalog.refresh()

win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")
check(not hasattr(win, "btn_organize") and not hasattr(win, "btn_undo_import"), "sin ORGANIZE FILES ni Deimportar abajo")
win.tree.clearSelection()
dlg = win._settings_dialog(S.MAINTENANCE)
check(not dlg.btn_organize.isEnabled(), "sin selección, ORGANIZE FILES apagado")
win.item_for(obj).setSelected(True)
check(win._settings_dialog(S.MAINTENANCE).btn_organize.text() == "ORGANIZE FILES"
      and win._settings_dialog(S.MAINTENANCE).btn_organize.isEnabled(), "con selección, en Mantenimiento")
check(any(a.text().startswith("Configuración") for a in win.menuBar().actions()[0].menu().actions()), "en Archivo")

dlg = win._settings_dialog()
check([dlg.sections.item(i).text() for i in range(dlg.sections.count())]
      == ["Librería", "Respaldos", "Importar", "Equipo", "Rechazo", "Apariencia", "Borrado", "Mantenimiento"],
      "secciones en la lista lateral")
check(dlg.library_path.text() == str(base), "ruta de la librería")


def color(folder):
    return win.item_for(obj / folder).foreground(0).color().name()


# ------------------------------------------------------------------ temas #
check(color("processed") == "#c9a6ff" and M.ACCENT == "#4c8dff", "por defecto, los colores de siempre")
for key in ("forest", "ocean"):
    dlg.set_theme(key)
    app.processEvents()
    t = themes.THEMES[key]
    check(color("processed") == t["processed"] and color("stacked") == t["stacked"] and M.ACCENT == t["accent"]
          and t["bg"] in app.styleSheet() and M.load_settings()["theme"] == key, f"tema {key} sin reiniciar")
    check(color("rejected") == M.BAD_TEXT == "#ff6b6b", f"{key}: rejected en rojo")
    if SHOTS:
        win.resize(1280, 760)
        app.processEvents()
        win.grab().save(str(SHOTS / f"tema_{key}.png"))
picked = iter(["#ff00aa", "#00ff00"])
dlg.pick_color = lambda current, title: next(picked)
dlg.choose_color("processed")
dlg.choose_color("accent")
check(color("processed") == "#ff00aa" and M.ACCENT == "#00ff00" and "#00ff00" in app.styleSheet(), "colores a mano")
check(themes.colors({"theme": "x", "theme_colors": {"flats": "rojo", "rejected": "#000000"}})
      == themes.THEMES["default"], "lo que no vale se ignora y rejected no se puede cambiar")
dlg.set_theme("default")
check(color("processed") == "#c9a6ff" and M.ACCENT == "#4c8dff" and not M.load_settings()["theme_colors"], "de vuelta")
if SHOTS:
    dlg.sections.setCurrentRow(S.APPEARANCE)
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(SHOTS / "configuracion.png"))

# --------------------------------------------------------------- respaldos #
dlg.keep.setValue(3)
check(bk.KEEP_RECENT == 3 and M.load_settings()["backup_keep"] == 3, "copias que se conservan")
mirror = tmp / "segunda"
dlg.set_mirror(mirror)
check(bk.MIRROR_ROOT == mirror and str(mirror) == dlg.mirror_path.text(), "carpeta de la segunda copia")
dlg.back_up_now()
check(list(mirror.rglob("library_*.db")) and list((base / "_catalog" / "backups").glob("library_*.db")),
      "Respaldar ahora")
dlg.set_mirror(None)
check(bk.MIRROR_ROOT == M.USER_DIR / "backups", "por defecto, junto a la app")

# ---------------------------------------------------------------- importar #
dlg.rb_move.setChecked(True)
check(M.load_settings()["import_action"] == "move" and M.load_settings()["import_remember"], "mover por defecto")
dlg.rb_copy.setChecked(True)
check(M.load_settings()["import_action"] == "copy", "copiar por defecto")
usb = tmp / "usb"
make_fits(usb / "sequence" / "M31" / "Light" / "n.fits", filt="Ha", date_obs="2026-12-04T22:00:00", INSTRUME="CAM",
          FOCALLEN=875)
scan = im.scan_paths([usb], tz=timezone.utc)
target = cat.read_session(session)


def codes():
    return [w.code for w in im.build_plan(scan.items, base, False, scan=scan, target=target).warnings]


check("session_nights" not in codes() and "session_focal" not in codes(), "con 7 días y 3 % no avisa")
dlg.gap_days.setValue(1)
dlg.focal.setValue(1)
check("session_nights" in codes() and "session_focal" in codes(), "con 1 día y 1 % avisa")
dlg.gap_days.setValue(7)
dlg.focal.setValue(3)

# ------------------------------------------------------------------ equipo #
def entry(name):
    for i in range(dlg.equipment.topLevelItemCount()):
        top = dlg.equipment.topLevelItem(i)
        for j in range(top.childCount()):
            if top.child(j).text(0) == name:
                dlg.equipment.clearSelection()
                top.child(j).setSelected(True)
                return top.child(j)


check(entry("T854") is not None and entry("0.8x") is not None and entry("CAM") is not None, "equipos y cámaras")
dlg.confirm = lambda text: True
entry("T854")
dlg.remove_equipment()
check(entry("T854") is not None, "no se quita un tubo en uso")
entry("Sin uso")
dlg.remove_equipment()
check(entry("Sin uso") is None and "T854" in [t.name for t in catalog.telescopes()], "se quita el que no se usa")

# ------------------------------------------------------- rechazo y borrado #
dlg.level.setCurrentIndex(4)
check(rj.RejectionConfig().level == 4 and rj.RejectionConfig.from_dict(None).level == 4, "nivel por defecto")
check(rj.RejectionConfig.from_dict({"level": 1}).level == 1, "un objeto con sesión conserva el suyo")
dlg.level.setCurrentIndex(2)
dlg.enter_confirms.setChecked(False)
check(M.load_settings()["delete_enter_confirms"] is False, "Enter no confirma el borrado")
saved = M.load_settings()
M.apply_preferences({})
M.apply_preferences(saved)
check(bk.KEEP_RECENT == 3 and im.WARN_GAP_DAYS == 7, "se recupera al volver a abrir")

# ----------------------------------------------------------- mantenimiento #
error_log.path = tmp / "log.txt"
error_log.write("fallo de prueba")
check("fallo de prueba" in error_log.path.read_text(encoding="utf-8"), "registro de errores")
win._columns[("x", 0.0, 0)] = None
dlg.clear_cache()
check(wait(lambda: win._worker is None) and ("x", 0.0, 0) not in win._columns, "caché de lectura vacía")

# ------------------------------------------------------------------ idioma #
dlg = win._settings_dialog(S.APPEARANCE)
dlg.lang.setCurrentIndex(dlg.lang.findData("en"))
dlg._on_language()
check(dlg.language == "en" and M.load_settings()["language"] == "en", "idioma elegido")
new = L.switch_language(win, "en")
check(wait(lambda: new._worker is None and new.scan is not None), "ventana en el idioma nuevo")
dlg = new._settings_dialog()
check(dlg.sections.item(0).text() == "Library" and dlg.windowTitle() == "Settings", "Configuración en inglés")
new.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
