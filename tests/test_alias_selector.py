"""Alias de objeto, cifra de processed/, selector de sesión en Importar y ancho del árbol. Offscreen, FITS sintéticos.

Uso: python tests/test_alias_selector.py <carpeta_app> [carpeta_de_capturas]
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
from fits_organizer import aliases as al, catalog as cat, catalog_backup as bk, i18n, import_log as il  # noqa: E402
from fits_organizer import importer as im, library_window as L, main as M            # noqa: E402
from fits_organizer.import_dialog import ImportDialog                                # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp(prefix="alias_test_"))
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
CAM = {"INSTRUME": "ATR2600C", "BAYERPAT": "RGGB", "FOCALLEN": 854}


def frame(folder, obj, night, cam=CAM, name=None):
    return make_fits(folder / (name or f"Light_{obj}_{night}.fits"), filt="Ha", date_obs=f"{night}T22:00:00", **cam)


sessions = [base / "ATR2600C" / "2026" / f"Session_2026-{d}_T854" for d in ("08-01", "09-01", "10-01", "11-01", "12-01")]
for s, d in zip(sessions, ("08-01", "09-01", "10-01", "11-01", "12-01")):
    frame(s / "IC1805" / "light" / "Ha", "IC1805", f"2026-{d}")
last = sessions[-1]
frame(last / "M31" / "light" / "Ha", "M31", "2026-12-01")
for name in ("a.png", "b.tif", "c.jpg", "d.xisf"):
    p = last / "M31" / "processed" / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(b"x" * 10)
(last / "M31" / "processed" / "sub").mkdir()
(last / "M31" / "processed" / "sub" / "e.png").write_bytes(b"y")

# ------------------------------------------------------------- Biblioteca #
win = L.LibraryWindow(str(base))
win.resize(1600, 900)
win.show()
check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")
check(win.item_for(last / "M31" / "processed").text(1) == "5", "processed/ muestra sus archivos")
check(win.item_for(last / "M31" / "processed" / "sub").text(1) == "1", "y sus subcarpetas")
check(win.item_for(last / "M31").text(1) == "1" and win.item_for(last).text(1) == "2", "las tomas no cambian")
check(abs(win.splitter.sizes()[0] - L.LEFT_WIDTH) <= 40, f"ancho del árbol {win.splitter.sizes()}")
if SHOTS:
    win.item_for(last / "M31" / "processed").setSelected(True)
    app.processEvents()
    win.grab().save(str(SHOTS / "biblioteca.png"))
    win.tree.clearSelection()

# ------------------------------------------------------------------ alias #
catalog = cat.Catalog(base)
for bad in ("a/b", "CON", "light", "x.", "_x", ""):
    check(not al.plan_rename(base, last / "IC1805", bad).ok, f"nombre rechazado {bad!r}")
(sessions[0] / "Ocupado").mkdir()
(sessions[0] / "Ocupado" / "nota.txt").write_text("x")
check(not al.plan_rename(base, last / "IC1805", "Ocupado").ok, "colisión con una carpeta existente")
check(not al.plan_rename(base, last / "IC1805", "M31").ok, "M31 ya está en una de sus sesiones")
check(all((s / "IC1805").is_dir() for s in sessions) and not catalog.aliases(), "nada cambió")
(sessions[0] / "Ocupado" / "nota.txt").unlink()
(sessions[0] / "Ocupado").rmdir()

win.item_for(last / "IC1805").setSelected(True)
menu = win.context_menu_for(win.tree, win.item_for(last / "IC1805"))
check(any(a.text().startswith("Cambiar nombre") for a in menu.actions()), "menú de alias")
win._ask_alias = lambda title, ident, current: "Corazon"
win._confirm_rename = lambda title, plan: False
win.rename_object(last / "IC1805")
check((last / "IC1805").is_dir(), "cancelar no renombra")
win._confirm_rename = lambda title, plan: True
win.rename_object(last / "IC1805")
check(wait(lambda: win._worker is None and win.item_for(last / "Corazon") is not None), "árbol con el alias")
check(all((s / "Corazon").is_dir() and not (s / "IC1805").exists() for s in sessions), "todas las sesiones")
check(catalog.aliases() == {"IC1805": "Corazon"}, "alias guardado")
check(win.item_for(last / "Corazon").isSelected(), "sigue seleccionado")
check("IC1805" in win.item_for(last / "Corazon").toolTip(0), "el ID en la ayuda")
win.search.setText("ic1805")
check(not win.item_for(last / "Corazon").isHidden() and win.item_for(last / "M31").isHidden(), "buscar por ID")
win.search.setText("")
catalog.refresh()
check(catalog.aliases() == {"IC1805": "Corazon"}, "el alias sobrevive al reindexado")

# tomas nuevas del mismo ID van a la carpeta con alias (sesión existente y nueva)
usb = tmp / "usb"
frame(usb / "sequence" / "IC1805" / "Light", "IC1805", "2026-12-02")
frame(usb / "sequence" / "IC1805" / "Light", "IC1805", "2027-03-02")
scan = im.scan_paths([usb], tz=timezone.utc)
catalog.add_telescope("T854", 854)
plan = im.build_plan(scan.items, base, False, scan=scan)
folders = sorted({e.dest.parents[2].name for e in plan.entries})
check(plan.ok and folders == ["Corazon"], f"importar IC1805 → alias {folders} {plan.blockers}")
journal = il.ImportJournal()
rep = im.execute_plan(plan, journal=journal)
check(not rep.errors and not list(base.rglob("IC1805")), "sin carpetas IC1805 tras importar")

# cambiar de alias con una importación registrada y deshacerla después
second = al.plan_rename(base, last / "Corazon", "Heart")
check(second.ok and second.object_id == "IC1805" and not al.apply_rename(second), "renombrar dos veces")
undo = il.undo_import(il.last_import(base))
check(not undo.errors and not list(base.rglob("Corazon")) and (last / "Heart").is_dir(),
      f"Deimportar no recupera el nombre anterior {undo.errors}")
back = al.plan_rename(base, last / "Heart", "IC1805")
check(back.ok and not al.apply_rename(back) and not catalog.aliases() and (last / "IC1805").is_dir(), "volver al ID")
win.close()

# ------------------------------------------- nombres repetidos entre sesiones #
other = tmp / "repetidos"
one, two, three = (other / "ATR2600C" / "2026" / f"Session_2026-{d}_T854" for d in ("08-01", "09-01", "10-01"))
frame(one / "IC1805" / "light" / "Ha", "IC1805", "2026-08-01")
frame(two / "Mel15" / "light" / "Ha", "Mel15", "2026-09-01")
frame(three / "M31" / "light" / "Ha", "M31", "2026-10-01")
cat.Catalog(other).refresh()


def rename(folder, name):
    p = al.plan_rename(other, folder, name)
    return p.ok and not al.apply_rename(p)


check(rename(one / "IC1805", "Melotte 15"), "«Melotte 15» se admite")
book = al.load(other)
check(book.id_of(one / "Melotte 15") == "IC1805" and book.id_of(two / "Mel15") == "Mel15", "cada una con su ID")
check(rename(two / "Mel15", "Melotte 15") and (one / "Melotte 15").is_dir() and (two / "Melotte 15").is_dir(),
      "mismo nombre en sesiones distintas")
book = al.load(other)
check(book.id_of(one / "Melotte 15") == "IC1805" and book.id_of(two / "Melotte 15") == "Mel15", "no se mezclan")
check(rename(one / "Melotte 15", "Corazon") and (two / "Melotte 15").is_dir() and (one / "Corazon").is_dir(),
      "renombrar uno no toca al otro")
check(rename(one / "Corazon", "M31") and (three / "M31").is_dir(), "la designación de otro, en otra sesión")
book = al.load(other)
check(book.id_of(one / "M31") == "IC1805" and book.id_of(three / "M31") == "M31", "M31 de verdad sigue siendo M31")
mix = tmp / "mismo"
frame(mix / "sequence" / "M31" / "Light", "M31", "2026-08-01")
scan = im.scan_paths([mix], tz=timezone.utc)
plan = im.build_plan(scan.items, other, False, scan=scan, target=cat.read_session(one))
check(not plan.ok and "otro objeto" in plan.blockers[0], f"M31 no entra en la carpeta de IC1805 {plan.blockers}")
cat.Catalog(other).add_telescope("T854", 854)
frame(mix / "sequence" / "IC1805" / "Light", "IC1805", "2027-03-02")
scan = im.scan_paths([mix / "sequence" / "IC1805"], tz=timezone.utc)
plan = im.build_plan(scan.items, other, False, scan=scan)
rep = im.execute_plan(plan)
new = plan.entries[0].dest.parents[2]
check(not rep.errors and new.name == "M31" and al.load(other).id_of(new) == "IC1805", "sesión nueva: alias y su ID")

# ----------------------------------------------------- selector de sesión #
catalog.refresh()


def dialog(**kw):
    d = ImportDialog(None, {"library_base": str(base)}, lambda **k: None, str(tmp), drives_provider=lambda: [], **kw)
    wait(lambda: d._worker is None)
    return d


def load(d, path):
    d.load_paths([path])
    wait(lambda: d._worker is None and d._scan is not None)


dlg = dialog()
check(dlg.rb_auto_session.isChecked() and dlg.session is None, "automático por defecto")
check([p for _r, p in dlg.recent_radios] == sessions[::-1][:3], "las 3 más recientes")
check(dlg.session_combo_all.count() == 5 and not dlg.session_combo_all.isEnabled(), "todas en «Otra sesión»")
check(dlg.recent_radios[0][0].text().endswith("\n2026-12-01 · IC1805, M31")
      and dlg.recent_radios[0][0].text().startswith("ATR2600C · "), dlg.recent_radios[0][0].text())
check("distintas" in dlg.tips_label.text(), "consejos")
dlg.rb_other_session.click()
dlg.session_combo_all.setCurrentIndex(4)
check(dlg.session == sessions[0], "otra sesión")

mixed = tmp / "mezcla"
frame(mixed / "sequence" / "M42" / "Light", "M42", "2026-12-02")
frame(mixed / "sequence" / "M45" / "Light", "M45", "2026-12-02",
      cam={"INSTRUME": "ZWO ASI2600MM Pro", "FOCALLEN": 854})
dlg.recent_radios[0][0].click()
load(dlg, mixed)
check(not dlg.btn_next.isEnabled() and not dlg.conflict_box.isHidden() and "ASI2600MM" in dlg.conflict_label.text()
      and "sesión nueva" in dlg.conflict_label.text(), "mezcla de cámaras: error y sugerencia")
if SHOTS:
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(SHOTS / "importar.png"))
dlg.rb_auto_session.click()
check(dlg.btn_next.isEnabled() and dlg.conflict_box.isHidden(), "en automático no hay conflicto")
dlg.recent_radios[0][0].click()
dlg.btn_suggest.click()
check(wait(lambda: dlg._worker is None and dlg._plan is not None), "importación sugerida")
check(dlg.rb_auto_session.isChecked() and dlg._plan.target is None
      and {e.dest.relative_to(base).parts[0] for e in dlg._plan.entries} == {"ATR2600C", "ASI2600MM"},
      "cada cámara a lo suyo")
dlg.close()

one = tmp / "una"
frame(one / "sequence" / "M42" / "Light", "M42", "2026-12-02")
dlg = dialog()
load(dlg, one)
dlg.recent_radios[1][0].click()
check(dlg.btn_next.isEnabled() and sessions[3].name in dlg.windowTitle(), "sesión válida")
dlg.go_summary()
check(wait(lambda: dlg._worker is None and dlg._plan is not None) and dlg._plan.target == sessions[3], "destino fijo")
dlg.close()
dlg = dialog(session=sessions[0])
check(dlg.rb_other_session.isChecked() and dlg.session_combo_all.currentData() == str(sessions[0]),
      "«Importar a esta sesión» llega elegida")
dlg.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
