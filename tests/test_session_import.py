"""«Importar a esta sesión» (núcleo y menú de la Biblioteca) y árbol con un solo filtro. Offscreen, FITS sintéticos.

Uso: python tests/test_session_import.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from datetime import timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                              # noqa: E402
from fits_organizer import catalog as cat, catalog_backup as bk, i18n, import_log as il  # noqa: E402
from fits_organizer import importer as im, library_window as L, main as M            # noqa: E402
from fits_organizer.import_dialog import ImportDialog                                # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="sesion_test_"))
M.SETTINGS_PATH = tmp / "settings.json"
bk.MIRROR_ROOT = tmp / "app_backups"
asked = []
QMessageBox.exec = lambda self: asked.append(self.text()) or 0
QMessageBox.warning = staticmethod(lambda *a: asked.append(a[2]))
i18n.set_language("es")


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


base = tmp / "libreria"
CAM = {"INSTRUME": "ATR2600C", "BAYERPAT": "RGGB"}
session = base / "ATR2600C" / "2026" / "Session_2026-12-01_T854"
m31 = session / "M31"
make_fits(m31 / "light" / "Ha" / "Light_M31_1.fits", filt="Ha", date_obs="2026-12-01T22:00:00", FOCALLEN=854, **CAM)
two = session / "M42"
for f in ("Ha", "OIII"):
    make_fits(two / "light" / f / f"Light_M42_{f}.fits", filt=f, date_obs="2026-12-01T22:00:00", **CAM)
make_fits(session / "Flats" / "Flat_0.fits", imagetyp="Flat", filt="Ha", date_obs="2026-12-01T22:00:00", **CAM)

usb = tmp / "usb"


def new(obj, night, filt="Ha", kind=None, cam=CAM, focal=854, name=None, **more):
    extra = dict(cam, FOCALLEN=focal, **more)
    if kind:
        return make_fits(usb / kind / (name or f"{kind}_{night}.fits"), imagetyp=kind,
                         date_obs=f"{night}T22:00:00", filt=filt if kind == "Flat" else None, exp=1, **extra)
    return make_fits(usb / "sequence" / obj / "Light" / (name or f"Light_{obj}_{night}.fits"),
                     date_obs=f"{night}T22:00:00", filt=filt, **extra)


# ------------------------------------------------------------------ rutas #
for path in (session, m31, m31 / "light" / "Ha", session / "Flats", m31 / "light" / "Ha" / "Light_M31_1.fits"):
    check(cat.session_folder(base, path) == session, f"sesión de {path.relative_to(base).as_posix()}")
for path in (base, base / "ATR2600C", base / "ATR2600C" / "2026"):
    check(cat.session_folder(base, path) is None, f"sin sesión: {path.name}")

# ----------------------------------------------------------------- núcleo #
new("M31", "2026-12-02")
new("M_45", "2026-12-20", filt="OIII")                      # lejos de la sesión: solo avisa
new(None, "2026-12-02", kind="Flat")
new(None, "2026-12-02", kind="Dark")
target = cat.read_session(session)
scan = im.scan_paths([usb], tz=timezone.utc)
plan = im.build_plan(scan.items, base, False, scan=scan, target=target)
check(plan.ok and not plan.trains and not plan.segments, f"plan sin preguntar equipo {plan.blockers}")
rel = sorted(e.dest.relative_to(base).parent.as_posix() for e in plan.entries)
prefix = session.relative_to(base).as_posix()
check(rel == sorted([f"{prefix}/M31/light/Ha", f"{prefix}/M45/light/OIII", f"{prefix}/Flats",
                     "ATR2600C/00_CALIBRACION_MAESTRA/2026-12/Darks"]), f"destinos {rel}")
check("session_nights" in [w.code for w in plan.warnings], "avisa de noches lejanas")

other = tmp / "otro"
make_fits(other / "sequence" / "M31" / "Light" / "Light_M31_x.fits", filt="Ha", date_obs="2026-12-02T22:00:00",
          INSTRUME="ZWO ASI2600MM Pro", FOCALLEN=135)
scan2 = im.scan_paths([other], tz=timezone.utc)
plan2 = im.build_plan(scan2.items, base, False, scan=scan2, target=target)
check(not plan2.ok and not plan2.entries and "otra cámara" in plan2.blockers[0], f"otra cámara bloquea {plan2.blockers}")
check("session_focal" in [w.code for w in plan2.warnings], "avisa de otra focal")

journal = il.ImportJournal()
rep = im.execute_plan(plan, journal=journal)
check(not rep.errors and rep.copied == 4 and (session / "M45" / "light" / "OIII").is_dir(), f"copiado {rep.errors}")
undo = il.undo_import(il.last_import(base))
check(not undo.errors and not (session / "M45").exists() and (m31 / "light" / "Ha" / "Light_M31_1.fits").is_file(),
      "Deimportar deja la sesión como estaba")

# ------------------------------------------------------------- Biblioteca #
win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")
check(win.item_for(m31 / "light" / "Ha") is None and win.item_for(m31).childCount() == 0,
      "un solo filtro: su carpeta no se muestra")
check(win.item_for(two / "light" / "Ha") is not None and win.item_for(two / "light" / "OIII") is not None,
      "dos filtros: se muestran")
win.item_for(m31).setSelected(True)
check(win.files.topLevelItemCount() == 1 and win.selected_paths() == [str(m31)]
      and win.btn_organize.isEnabled() and win.btn_toggle.isEnabled(), "al elegir el objeto se ven sus archivos")
opened = []
win.open_import = lambda s=None: opened.append(s)
for node in (session, m31, session / "Flats"):
    menu = win.context_menu_for(win.tree, win.item_for(node))
    act = next(a for a in menu.actions() if a.text().startswith("Importar a esta"))
    act.trigger()
check(opened == [session] * 3, f"menú → sesión {opened}")
menu = win.context_menu_for(win.tree, win.item_for(base / "ATR2600C"))
check(len(menu.actions()) == 2, "en la cámara no se ofrece")
check((session.parents[2] / "_catalogo" / "library.db").is_file() and win.item_for(base / "_catalogo") is None,
      "_catalogo no sale en el árbol")

dlg = ImportDialog(win, dict(M.load_settings(), library_base=str(base)), M.save_settings, str(base),
                   drives_provider=lambda: [], session=session)
check(wait(lambda: dlg._worker is None), "diálogo listo")
dlg.load_paths([usb])
check(wait(lambda: dlg._worker is None and dlg._scan is not None), "origen leído")
dlg.go_summary()
check(wait(lambda: dlg._worker is None and dlg._plan is not None), "resumen")
check(dlg._plan.target == session and dlg.confirm_box.isHidden() and session.name in dlg.windowTitle()
      and "Sesión de destino" in dlg.summary_view.toPlainText() and dlg.btn_go.isEnabled(), "resumen con destino fijo")
dlg.close()

# ---------------------------------------------------- respaldo y restaurar #
win.close()
copies = bk.list_backups(base)
check({b.mirror for b in copies} == {True, False}, f"al cerrar se respalda en los dos sitios {len(copies)}")
cat.Catalog(base).add_telescope("Posterior", 400)
win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win._worker is None and win.scan is not None), "escaneo 2")
win._choose_backup = lambda title, found: found[0]
win._confirm_restore = lambda title, item: True
win.restore_backup()
check(wait(lambda: win._worker is None and win.scan is not None)
      and "Posterior" not in [t.name for t in cat.Catalog(base).telescopes()], "Restaurar desde respaldo")
win.close()

(base / "_catalogo" / "library.db").write_bytes(b"basura" * 200)
asked.clear()
win = L.LibraryWindow(str(base))
win.show()
check(wait(lambda: win._worker is None and win.scan is not None and bool(asked)), "avisa al recuperar")
check(bool(asked) and "se restauró la copia" in asked[0] and bk.check(base / "_catalogo" / "library.db") == bk.OK,
      f"restaurado {asked[:1]}")
win.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
