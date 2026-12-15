"""«Reescanear y organizar» un objeto: archivos movidos a mano, tomas de otro objeto, y el menú de la Biblioteca.

Librería sintética en una carpeta temporal. Con un segundo argumento guarda capturas de los diálogos ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_repair.py <carpeta_app> [carpeta_capturas]
"""
import json, os, sys, tempfile, time
from pathlib import Path

import numpy as np
from astropy.io import fits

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


def files(base):
    return sorted(p.relative_to(base).as_posix() for p in Path(base).rglob("*")
                  if p.is_file() and p.suffix == ".fits")


def main():
    from PySide6.QtWidgets import QApplication, QMessageBox
    from astro_library import i18n
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import library_ops as ops
    from astro_library import library_window as L
    from astro_library import main as M
    from astro_library import repair

    app = QApplication.instance() or QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="repair_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    i18n.set_language("es")
    base = tmp / "lib"
    session = base / "ASI2600MM" / "2026" / "Session_2026-12-09_RC8"
    obj = session / "M31"

    def light(rel, filt="Ha", name_obj="M 31", n=[0], **more):
        n[0] += 1
        return make_fits(obj / rel, filt=filt, OBJECT=name_obj, extra_bytes=80 * n[0],
                         date_obs=f"2026-12-09T22:{n[0]:02d}:00", **more)

    light("light/Ha/a.fits")
    light("light/Ha/mejores/f.fits")
    light("light/Ha/x.fits")
    light("light/Ha/h.fits")
    other_session = make_fits(session / "NGC1499" / "light" / "Ha" / "n.fits", filt="Ha", OBJECT="NGC1499")
    ops.mark_frames(obj, [str(obj / "light/Ha/h.fits")], False)          # h queda rechazada en el JSON
    # lo que el usuario movió a mano
    os.replace(obj / "rejected/h.fits", obj / "h.fits")                  # rechazada sacada de rejected/
    light("light/OIII/b.fits")                                           # Ha en la carpeta de OIII
    light("stacked/c.fits")                                              # toma metida en stacked/
    light("e.fits", filt="OIII")                                         # suelta en la raíz
    light("x.fits")                                                      # mismo nombre que light/Ha/x.fits
    light("light/Ha/g.fits", name_obj="M 42")                            # de otro objeto
    light("light/Ha/stack.fits", NCOMBINE=20)                            # apilado fuera de stacked/
    make_fits(obj / "light/Ha/flat1.fits", imagetyp="Flat", filt="Ha")
    make_fits(obj / "dark1.fits", imagetyp="Dark", date_obs="2026-12-09T06:00:00")
    (obj / "processed").mkdir()
    hdr = fits.Header({"SOFTWARE": "PixInsight", "OBJECT": "M31"})
    fits.PrimaryHDU(np.zeros((48, 64), dtype=np.float32), hdr).writeto(obj / "processed/final.fits")

    print("plan")
    before = files(base)
    plan = repair.plan_repair(obj, base)
    check(not plan.error and files(base) == before, "leer no mueve nada")
    moves = {m.source.relative_to(obj).as_posix(): (m.folder, m.group) for m in plan.moves}
    check([p.name for p, _o in plan.foreign] == ["g.fits"] and plan.foreign[0][1] == "M 42",
          f"la de otro objeto {plan.foreign}")
    expected = {"h.fits": obj / "rejected", "light/OIII/b.fits": obj / "light/Ha", "stacked/c.fits": obj / "light/Ha",
                "e.fits": obj / "light/OIII", "x.fits": obj / "light/Ha", "light/Ha/stack.fits": obj / "stacked",
                "light/Ha/flat1.fits": session / "Flats",
                "dark1.fits": base / "ASI2600MM/00_MASTER_CALIBRATION/2026-12/Darks"}
    check({k: v[0] for k, v in moves.items()} == expected,
          f"destinos {sorted((k, str(v[0].relative_to(base))) for k, v in moves.items())}")
    check("processed/final.fits" not in moves and "light/Ha/mejores/f.fits" not in moves and plan.in_place == 3,
          f"lo que está bien no se toca ({plan.in_place} en su sitio)")

    # ------------------------------------------------------------ ventana #
    answers = {"move": False, "open": False}
    texts, opened = [], []

    def box_exec(box):
        texts.append(box.text() + "\n" + box.informativeText())
        if OUT:
            OUT.mkdir(parents=True, exist_ok=True)
            box.show()
            app.processEvents()
            box.grab().save(str(OUT / f"reescanear_{len(texts)}.png"))
            box.hide()
        return 0

    def clicked(box):
        by_role = {box.buttonRole(b): b for b in box.buttons()}
        if QMessageBox.ActionRole in by_role:                  # aviso de otro objeto
            return by_role[QMessageBox.ActionRole if answers["open"] else QMessageBox.AcceptRole]
        return by_role[QMessageBox.AcceptRole if answers["move"] else QMessageBox.RejectRole]

    QMessageBox.exec = box_exec
    QMessageBox.clickedButton = clicked
    QMessageBox.information = staticmethod(lambda _p, _t, text, *a: texts.append(text))

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    def idle(win):
        app.processEvents()
        return wait(lambda: win._worker is None and win._task is None)

    win = L.LibraryWindow(str(base))
    win.open_location = lambda p: opened.append(Path(p))
    win.resize(1300, 720)
    win.show()
    check(idle(win) and win.scan is not None, "escaneo")

    def menu_texts(path):
        item = win.item_for(path)
        return [a.text() for a in win.context_menu_for(win.tree, item).actions()] if item is not None else []

    check("Reescanear y organizar…" in menu_texts(obj), f"menú del objeto {menu_texts(obj)}")
    check("Reescanear y organizar…" in menu_texts(obj / "light/Ha"), "y de sus subcarpetas")
    check("Reescanear y organizar…" not in menu_texts(session), "no en la sesión")

    print("cancelar")
    answers.update(open=True, move=False)
    win.repair_object(str(obj))
    check(idle(win) and files(base) == before, "cancelar no mueve nada")
    check(len(texts) == 2 and "otro objeto" in texts[0] and "g.fits" in texts[0] and "M 42" in texts[0],
          "avisa de la toma de otro objeto")
    check(opened == [obj / "light/Ha/g.fits"], "«Abrir carpeta» la muestra")
    check("8 archivos fuera de lugar" in texts[1], f"resumen: {texts[1]}")

    print("mover")
    answers.update(open=False, move=True)
    scanned = []
    update = win.update_imported
    win.update_imported = lambda paths: (scanned.append(paths), update(paths))
    win.repair_object(str(obj))
    check(idle(win), "termina")
    after = files(obj)
    check(after == sorted(["light/Ha/a.fits", "light/Ha/b.fits", "light/Ha/c.fits", "light/Ha/g.fits",
                           "light/Ha/mejores/f.fits", "light/Ha/x.fits", "light/Ha/x_1.fits", "light/OIII/e.fits",
                           "processed/final.fits", "rejected/h.fits", "stacked/stack.fits"]), f"queda {after}")
    check((session / "Flats/flat1.fits").is_file()
          and (base / "ASI2600MM/00_MASTER_CALIBRATION/2026-12/Darks/dark1.fits").is_file(), "calibración a su sitio")
    check(other_session.is_file() and len(files(base)) == len(before), "nada se perdió ni se tocó otro objeto")
    check(scanned and not any("NGC1499" in p for p in scanned[0]), "solo se relee este objeto")
    data = json.loads((obj / "fits_organizer_session.json").read_text(encoding="utf-8"))
    entry = {e["name"]: e for e in data["frames"]}
    check(entry["h.fits"]["rel_path"] == "rejected/h.fits" and entry["h.fits"]["state"]["manual"]
          and "flat1.fits" not in entry, "el JSON conserva la marca y las rutas nuevas")
    summary = next(o for o in win.scan.objects if o.path == obj)
    check(summary.total.frames == 9, f"la Biblioteca cuenta las recuperadas ({summary.total})")

    print("otra vez")
    n = len(texts)
    win.repair_object(str(obj))
    check(idle(win) and any("todo está en su sitio" in t for t in texts[n:]), "no queda nada por mover")

    i18n.set_language("en")
    check(L.repair_text() == "Rescan and organize", "en inglés")
    win.close()
    print("TODO OK" if not FAILS else f"FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
