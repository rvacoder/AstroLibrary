"""Organizar desde la Biblioteca (library_ops.py + LibraryWindow.start_action): varios objetos, sin y con análisis,
PREPARE FOR APP / RESTORE FROM ALL, Papelera (simulada) y confirmación. FITS sintéticos en una carpeta temporal; los
ajustes de la app se redirigen allí.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_library_ops.py <carpeta_app> [carpeta_capturas]
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                   # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox           # noqa: E402
from fits_organizer import analysis_cache as ac, file_organizer as fo, i18n   # noqa: E402
from fits_organizer import library_ops as ops, library_window as L, main as M  # noqa: E402

fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def mark_rejected(root: Path, name: str) -> None:
    """Marca manual de rechazo guardada en el JSON del objeto (como si se hubiera hecho en la revisión)."""
    state = ops.load_object(root)
    frame = next(f for f in state.frames if f.name == name)
    frame.set_manual(False)
    state.cache.session = state.session
    assert state.cache.save(state.frames)


def build(base: Path) -> None:
    for obj, filters in (("M31", ("Ha", "Ha", "OIII")), ("NGC1499", ("L", "L"))):
        for i, filt in enumerate(filters):
            make_fits(base / obj / "Light" / f"Light_{obj}_{i}.fits", filt=filt, date_obs=f"2026-12-0{i + 1}T11:00:00")
    (base / "M31" / "Light" / "Light_M31_0.jpg").write_bytes(b"jpg")
    make_fits(base / "M31" / "Light" / "Dark_300s_0.fits", imagetyp="Dark", filt=None, date_obs="2026-12-01T11:00:00")


def main() -> None:
    app = QApplication.instance() or QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="libops_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "base"
    build(base)
    m31, ngc = base / "M31", base / "NGC1499"
    i18n.set_language("es")

    # ----------------------------------------------------------- núcleo #
    before = files(base)
    states = ops.load_objects([m31, ngc])
    plan = ops.plan_object(states[0], fo.MODE_ORGANIZED, previews=True)
    check((plan.accepted_moves, plan.rejected_moves, plan.unjudged, plan.previews, plan.calibration) == (3, 0, 3, 1, 1),
          f"resumen sin análisis {plan}")
    check(plan.filters == {"Ha": 2, "OIII": 1}, f"por filtro {plan.filters}")
    check(files(base) == before, "leer y resumir no mueve ni crea nada")

    rep = ops.move_objects(states, fo.MODE_ORGANIZED, previews=True)
    check(not rep.errors and rep.objects == 2 and rep.moved == 5 and rep.previews == 1, f"organizar sin análisis {rep}")
    check((m31 / "light" / "Ha" / "Light_M31_0.fits").is_file() and (m31 / "light" / "OIII" / "Light_M31_2.fits").is_file()
          and (ngc / "light" / "L" / "Light_NGC1499_0.fits").is_file(), "ordenadas por filtro")
    check(not list((m31 / "rejected").glob("*")), "sin veredicto no hay rechazadas")
    check((m31 / "Light" / "Dark_300s_0.fits").is_file(), "el dark suelto no se toca")
    check((m31 / "previews" / "Light_M31_0.jpg").is_file(), "la vista previa va a previews/")
    data = json.loads((m31 / ac.SESSION_FILENAME).read_text(encoding="utf-8"))
    check(data["session"]["layout"] == fo.MODE_ORGANIZED, "la disposición queda en el JSON del objeto")

    mark_rejected(m31, "Light_M31_1.fits")
    states = ops.load_objects([m31, ngc])
    plan = ops.plan_object(states[0], fo.MODE_ORGANIZED)
    check((plan.rejected_moves, plan.rejected, plan.in_place) == (1, 1, 2), f"con marca: {plan}")
    rep = ops.move_objects(states, fo.MODE_ALL)
    check(not rep.errors and (m31 / "rejected" / "Light_M31_1.fits").is_file()
          and len(list((m31 / "all").glob("*.fits"))) == 2 and len(list((ngc / "all").glob("*.fits"))) == 2,
          "PREPARE FOR APP: aceptadas a all/, la rechazada a rejected/")
    rep = ops.move_objects(ops.load_objects([m31, ngc]), fo.MODE_ORGANIZED)
    check(not rep.errors and (m31 / "light" / "Ha" / "Light_M31_0.fits").is_file(), "vuelta a light/<filtro>")

    # carpeta que agrupa varios objetos: no se toca
    before = files(base)
    group = ops.load_objects([base])
    check(group[0].error and ops.move_objects(group, fo.MODE_ORGANIZED).objects == 0 and files(base) == before,
          "una carpeta con objetos dentro no se organiza como si fuera uno")

    # JSON ilegible: no se toca
    broken = base / "roto"
    make_fits(broken / "Light" / "a.fits", filt="Ha")
    (broken / ac.SESSION_FILENAME).write_text("{no", encoding="utf-8")
    bad = ops.load_objects([broken])
    check(bad[0].error and ops.move_objects(bad, fo.MODE_ORGANIZED).objects == 0 and (broken / "Light" / "a.fits").is_file(),
          "JSON ilegible: no se mueve nada")

    # ------------------------------------------------------------ ventana #
    sent = []
    fo.send2trash = lambda p: (sent.append(Path(p).name), os.remove(p))      # simulada: nada va a la Papelera real
    answer = {"ok": False}
    texts = []

    def box_exec(box):
        texts.append(box.text() + "\n" + box.informativeText())
        if OUT:
            box.show()
            app.processEvents()
            box.grab().save(str(OUT / f"confirm_{len(texts)}_{i18n.language()}.png"))
            box.hide()
        return 0

    QMessageBox.exec = box_exec
    QMessageBox.clickedButton = lambda box: next(
        b for b in box.buttons()
        if (box.buttonRole(b) != QMessageBox.RejectRole) == answer["ok"])

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    def idle(win):
        return wait(lambda: win._worker is None and win._task is None)

    win = L.LibraryWindow(str(base))
    win.resize(1300, 720)
    win.show()
    check(idle(win) and win.scan is not None, "escaneo")

    def select(*names):
        win.tree.clearSelection()
        objects = win.tree.topLevelItem(0)
        for i in range(objects.childCount()):
            objects.child(i).setSelected(objects.child(i).text(0) in names)

    select("M31", "NGC1499")
    check(win.btn_toggle.isEnabled() and win.btn_toggle.text() == "PREPARE FOR APP", "botón reversible (organizados)")
    check(win.btn_trash.text().endswith("(1)"), f"rechazadas de la selección: {win.btn_trash.text()}")
    before = files(base)
    win.btn_toggle.click()
    check(idle(win) and files(base) == before and len(texts) == 1, "cancelar la confirmación no mueve nada")
    check("2 objetos" in texts[-1] and "M31" in texts[-1] and "NGC1499" in texts[-1], "resumen por objeto")
    answer["ok"] = True
    win.btn_toggle.click()
    check(idle(win) and (m31 / "all").is_dir() and len(list((ngc / "all").glob("*.fits"))) == 2, "confirmado: a all/")
    check(win.btn_toggle.text() == "RESTORE FROM ALL" and len(win.selected_paths()) == 2, "botón RESTORE y selección")
    n_texts = len(texts)
    win.btn_toggle.click()
    check(idle(win) and not list((ngc / "all").glob("*.fits")) and len(texts) == n_texts,
          "RESTORE FROM ALL devuelve a su filtro sin preguntar")
    select("M31", "NGC1499")
    win.btn_organize.click()
    check(idle(win) and len(list((ngc / "light" / "L").glob("*.fits"))) == 2, "ORGANIZE FILES desde la ventana")
    win.btn_trash.click()
    check(idle(win) and sent == ["Light_M31_1.fits"], f"Papelera: solo la rechazada {sent}")
    check(win.btn_trash.text().endswith("(0)") and not win.btn_trash.isEnabled(), "cifras refrescadas")
    check((m31 / "Light" / "Dark_300s_0.fits").is_file(), "el dark sigue en su sitio")
    win.close()

    print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
