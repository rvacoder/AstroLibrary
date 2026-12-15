"""Alias de objeto, cifra de processed/, selector de sesión en Importar y ancho del árbol. Offscreen, FITS sintéticos.

Uso: python tests/test_alias_selector.py <carpeta_app> [carpeta_de_capturas]
"""
import os
import shutil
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
from astro_library import aliases as al, catalog as cat, catalog_backup as bk, i18n  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import importer as im, library_window as L, main as M            # noqa: E402
from astro_library.import_dialog import ImportDialog                                # noqa: E402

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
plan = im.build_plan(scan.items, base, False, scan=scan, choices={"ATR2600C": str(last)})
folders = sorted({e.dest.parents[2].name for e in plan.entries})
check(plan.ok and folders == ["Corazon"], f"importar IC1805 → alias {folders} {plan.blockers}")
before = set(base.glob("*/*/Session_*"))
rep = im.execute_plan(plan)
check(not rep.errors and not list(base.rglob("IC1805")), "sin carpetas IC1805 tras importar")
for p in rep.new_paths:                   # la librería como estaba, para lo que sigue
    p.unlink()
for d in set(base.glob("*/*/Session_*")) - before:
    shutil.rmtree(d)

# cambiar de alias otra vez
second = al.plan_rename(base, last / "Corazon", "Heart")
check(second.ok and second.object_id == "IC1805" and not al.apply_rename(second), "renombrar dos veces")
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
plan = im.build_plan(scan.items, other, False, scan=scan, choices={"ATR2600C": "new"})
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


mixed = tmp / "mezcla"
frame(mixed / "sequence" / "M42" / "Light", "M42", "2026-12-02")
frame(mixed / "sequence" / "M45" / "Light", "M45", "2026-12-02",
      cam={"INSTRUME": "ZWO ASI2600MM Pro", "FOCALLEN": 854})


def summary(d):
    d.go_summary()
    wait(lambda: d._worker is None and d._plan is not None and d.pages.currentIndex() == 1)


def settle(d):
    wait(lambda: not d._typing.isActive() and d._worker is None)


# --- al agregar no se pregunta la sesión; al final, una por cámara
dlg = dialog()
check(dlg.session is None and not hasattr(dlg, "rb_auto_session") and "distintas" in dlg.tips_label.text(),
      "sin selector al agregar")
load(dlg, mixed)
check(dlg.btn_next.isEnabled() and dlg.conflict_box.isHidden(), "dos cámaras: se continúa")
summary(dlg)
boxes = dlg.session_boxes
check(sorted(boxes) == ["ASI2600MM", "ATR2600C"], f"un bloque por cámara {sorted(boxes)}")
box = boxes["ATR2600C"]
check(not box.rb_new.isChecked() and not any(r.isChecked() for r, _p in box.recent) and not dlg.btn_go.isEnabled(),
      "con sesiones existentes no hay nada preseleccionado")
check([p for _r, p in box.recent] == sessions[::-1][:3] and [p for _r, p in box.others] == sessions[::-1][3:]
      and box.more.isHidden(), "las 3 más recientes; el resto tras «Ver todas»")
check(box.recent[0][0].text() == "ATR2600C - 2026 - Session_2026-12-01_T854", box.recent[0][0].text())
check(box.new_panel.isHidden(), "el telescopio solo aparece al crear")
only = boxes["ASI2600MM"]
check(only.recent == [] and only.btn_all is None and only.rb_new.isChecked() and not only.new_panel.isHidden(),
      "sin sesiones de esa cámara se abre «Crear nueva sesión»")
if SHOTS:
    dlg.resize(780, 560)
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(SHOTS / "importar_pequena.png"))
    dlg.resize(1020, 860)
    app.processEvents()
    dlg.grab().save(str(SHOTS / "importar.png"))
box.btn_all.click()
check(not box.more.isHidden(), "«Ver todas» las despliega")
box.others[-1][0].click()
settle(dlg)
box = dlg.session_boxes["ATR2600C"]
seg = next(s for s in dlg._plan.segments if s.camera == "ATR2600C")
check(seg.path == sessions[0] and dlg.btn_go.isEnabled() and box.others[-1][0].isChecked(), f"una de «Ver todas» {seg.path}")
box.recent[1][0].click()
settle(dlg)
seg = next(s for s in dlg._plan.segments if s.camera == "ATR2600C")
check(seg.path == sessions[3] and dlg.session_boxes["ATR2600C"].recent[1][0].isChecked(), "una de las recientes")
# crear nueva: ahí, el telescopio y el nombre
dlg.session_boxes["ATR2600C"].rb_new.click()
settle(dlg)
box = dlg.session_boxes["ATR2600C"]
check(box.rb_new.isChecked() and not box.new_panel.isHidden() and box.prefix.text() == "Session_1202_"
      and box.name_edit.text() == "T854" and box.tel.currentData() == "T854" and dlg.btn_go.isEnabled(), "propuesta")
if SHOTS:
    app.processEvents()
    dlg.grab().save(str(SHOTS / "importar_nueva.png"))
box.name_edit.setText("Velo de otoño")
check(not dlg.btn_go.isEnabled(), "hasta comprobar el nombre no se ejecuta")
settle(dlg)
folders = {e.dest.relative_to(base).parts[2] for e in dlg._plan.entries if e.dest.relative_to(base).parts[0] == "ATR2600C"}
check(folders == {"Session_1202_Velodeotono"} and dlg.btn_go.isEnabled(), f"nombre escrito {folders}")
check(dlg.session_boxes["ATR2600C"] is box and box.result.text().endswith("Session_1202_Velodeotono"),
      "al escribir no se rehacen los controles")
box.name_edit.setText("")
settle(dlg)
check(not dlg.btn_go.isEnabled(), "sin nombre no se importa")
(base / "ATR2600C" / "2026" / "Session_1202_Ocupada").mkdir()
box.name_edit.setText("ocupada")
settle(dlg)
check(not dlg.btn_go.isEnabled() and "Ya existe" in dlg.notes_label.text(), "nombre repetido en el año")
(base / "ATR2600C" / "2026" / "Session_1202_Ocupada").rmdir()
dlg.close()

# --- «Importar a esta sesión»: destino fijo; otra cámara bloquea
dlg = dialog(session=sessions[0])
check(sessions[0].name in dlg.windowTitle(), "llega elegida")
load(dlg, mixed)
check(not dlg.btn_next.isEnabled() and not dlg.conflict_box.isHidden() and "ASI2600MM" in dlg.conflict_label.text(),
      "mezcla de cámaras: error y sugerencia")
dlg.btn_suggest.click()
check(wait(lambda: dlg._worker is None and dlg._plan is not None), "importación sugerida")
check(dlg.session is None and dlg._plan.target is None
      and {s.camera for s in dlg._plan.segments} == {"ATR2600C", "ASI2600MM"},
      "cada cámara a lo suyo")
dlg.close()
one = tmp / "una"
frame(one / "sequence" / "M42" / "Light", "M42", "2026-12-02")
dlg = dialog(session=sessions[3])
load(dlg, one)
summary(dlg)
check(dlg._plan.target == sessions[3] and dlg.confirm_box.isHidden(), "destino fijo")
dlg.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
