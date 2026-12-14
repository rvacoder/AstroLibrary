"""Rondas de rechazo: aviso tras borrar rechazadas, marca «Re-análisis recomendado» y resultado por ronda.

Núcleo (``reanalysis.py``, borrado desde la Biblioteca) y Analizador / Biblioteca offscreen. La Papelera se
sustituye por una carpeta temporal.

Uso: python tests/test_reanalysis.py <carpeta_app>
"""
import json, os, shutil, sys, tempfile, time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(APP))
import numpy as np
from astropy.io import fits


def make(path, filt, seed, fwhm=3.0, ecc=0.2, nstars=120, bg=500.0):
    rng = np.random.default_rng(seed)
    h, w = 300, 400
    img = rng.normal(bg, 12, (h, w))
    yy, xx = np.mgrid[0:h, 0:w]
    sx = fwhm / 2.355; sy = sx * np.sqrt(1 - ecc ** 2)
    for _ in range(nstars):
        x0, y0 = rng.uniform(30, w - 30), rng.uniform(30, h - 30)
        sl = (slice(int(y0) - 12, int(y0) + 12), slice(int(x0) - 12, int(x0) + 12))
        img[sl] += rng.uniform(800, 8000) * np.exp(-((xx[sl] - x0) ** 2 / (2 * sx ** 2)
                                                     + (yy[sl] - y0) ** 2 / (2 * sy ** 2)))
    hd = fits.Header()
    hd["FILTER"] = filt; hd["EXPTIME"] = 300.0; hd["CCD-TEMP"] = -10.0
    hd["INSTRUME"] = "ZWO ASI2600MM Pro"; hd["XPIXSZ"] = 3.76; hd["FOCALLEN"] = 854.0; hd["GAIN"] = 100
    fits.PrimaryHDU(img.astype(np.uint16), hd).writeto(path, overwrite=True)


def build(root: Path, seed0: int) -> int:
    root.mkdir(parents=True)
    i = 0
    for filt in ("H", "O"):
        for k in range(5):
            i += 1
            bad = k == 0
            make(root / f"Light_{filt}_{k:04d}.fit", filt, seed0 + i, fwhm=7.0 if bad else 3.0 + 0.1 * k,
                 ecc=0.75 if bad else 0.2)
    return i



def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="reanalysis_"))
    from fits_organizer import analysis_cache as ac, file_organizer as fo, i18n, library as lib
    from fits_organizer import library_delete as ld, object_summary as osum, reanalysis as ra, scan_snapshot as snap
    snap.CACHE_DIR = tmp / "scan_cache"

    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    sent = []

    def fake_trash(path) -> None:
        sent.append(Path(path).name)
        shutil.move(str(path), str(bin_dir / f"{len(sent)}_{Path(path).name}"))

    fo.send_to_trash = fake_trash

    # ------------------------------------------------------------ 1 rondas #
    r = ra.after_delete(None, 18)
    assert r == {"pending": True, "round": 1, "rejected": 18, "previous": None}
    r = ra.after_delete(r, 7)
    assert r["rejected"] == 18, "varios borrados de la misma ronda no cambian su cifra"
    r = ra.after_evaluation(r, 4)
    assert r == {"pending": False, "round": 2, "rejected": 4, "previous": 18}
    i18n.set_language("es")
    assert ra.round_text(r) == "Ronda 2: 4 rechazadas, antes 18", ra.round_text(r)
    i18n.set_language("en")
    assert ra.round_text(r) == "Round 2: 4 rejected, previously 18", ra.round_text(r)
    i18n.set_language("es")
    assert ra.after_evaluation(r, 40, new_data=True) is None, "con tomas nuevas las rondas ya no comparan"
    assert ra.after_evaluation(None, 3) is None and ra.clean({"round": "x"}) is None
    print("1 registro de rondas y textos ES/EN")

    # ------------------------------------------------------------ 2 Analizador #
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from fits_organizer import main as M
    M.SETTINGS_PATH = tmp / "settings.json"
    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)

    asked, answer = [], {"now": False}
    M.ask_reanalyze = lambda parent, n: (asked.append(n), answer["now"])[1]
    QMessageBox.exec = lambda self: 0
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.clickedButton = lambda self: next(
        (b for b in self.buttons() if self.buttonRole(b) == QMessageBox.DestructiveRole), None)

    def wait(win):
        for _ in range(4):
            w = win._worker
            try:
                running = w is not None and w.isRunning()
            except RuntimeError:
                running = False
            if running:
                loop = QEventLoop()
                w.finished.connect(loop.quit)
                QTimer.singleShot(180000, loop.quit)
                loop.exec()
            for _ in range(8):
                app.processEvents()
                time.sleep(0.02)

    base = tmp / "lib"
    obj = base / "M1"
    build(obj, 0)

    def session():
        return json.loads((obj / ac.SESSION_FILENAME).read_text(encoding="utf-8"))["session"]

    win = M.MainWindow()
    win.show()
    win._load_root(obj); wait(win)
    win.run_analysis(); wait(win); wait(win)
    bad = sum(not f.useful for f in win.model.frames)
    assert bad and ra.KEY not in session() and not win.reanalysis_row.isVisible()

    win.trash_rejected(); wait(win)
    assert asked == [bad], asked
    assert session()[ra.KEY] == {"pending": True, "round": 1, "rejected": bad, "previous": None}
    assert win.reanalysis_row.isVisible() and win.btn_reanalyze_round.isVisible()
    assert "Re-análisis recomendado" in win.reanalysis_label.text()
    print(f"2 «Más tarde» tras borrar {bad}: marca en {ac.SESSION_FILENAME} y en el Analizador")

    # ------------------------------------------------------------ 3 Biblioteca y reapertura #
    found = lib.scan_object(obj)
    assert ra.is_pending(found.reanalysis)
    assert "Re-análisis recomendado" in osum.build_text(found, osum.measure(found))
    snapshot = snap._object_from(lib, snap._object_to(found))
    assert snapshot.reanalysis == found.reanalysis
    win.close(); app.processEvents()
    win = M.MainWindow()
    win.show()
    win._load_root(obj); wait(win)
    states = {f.name: f.useful for f in win.model.frames}
    assert all(states.values()), "con re-análisis pendiente al abrir no se re-etiqueta"
    assert ra.is_pending(win.reanalysis) and win.reanalysis_row.isVisible()
    print("3 la marca persiste al reabrir, en la Biblioteca y en su resumen")

    win.btn_reanalyze_round.click(); wait(win); wait(win)
    now = sum(not f.useful for f in win.model.frames)
    assert session()[ra.KEY] == {"pending": False, "round": 2, "rejected": now, "previous": bad}, session()[ra.KEY]
    assert not win.btn_reanalyze_round.isVisible()
    assert win.reanalysis_label.text() == ra.round_text(win.reanalysis) != ""
    assert not ra.is_pending(lib.scan_object(obj).reanalysis)
    print("4 al analizar de nuevo desaparece la marca:", win.reanalysis_label.text())

    # ------------------------------------------------------------ 4 «Analizar de nuevo» en el aviso #
    for f in sorted(win.model.frames, key=lambda f: f.name)[:2]:
        win.model.set_useful(f.uid, False, manual=True)
    win._flush_cache_save()
    count = sum(not f.useful for f in win.model.frames)
    answer["now"] = True
    win.trash_rejected(); wait(win); wait(win); wait(win)
    assert asked[-1] == count
    assert session()[ra.KEY]["pending"] is False and session()[ra.KEY]["round"] == 3, session()[ra.KEY]
    win.close(); app.processEvents()
    print("5 «Analizar de nuevo» en el aviso calcula la ronda 3 al momento")

    # ------------------------------------------------------------ 5 borrado desde la Biblioteca #
    obj2 = base / "M2"
    build(obj2, 100)
    win = M.MainWindow()
    win.show()
    win._load_root(obj2); wait(win)
    win.run_analysis(); wait(win); wait(win)
    rejected = [f.path for f in win.model.frames if not f.useful]
    accepted = [f.path for f in win.model.frames if f.useful]
    win.close(); app.processEvents()
    rep = ld.delete(ld.plan_delete(accepted[:1], base))
    assert not rep.errors and not rep.reanalyze, "borrar aceptadas no marca nada"
    rep = ld.delete(ld.plan_delete(rejected, base))
    assert not rep.errors, rep.errors
    (n, record), = rep.reanalyze.values()
    assert n == len(rejected) and record["pending"] and record["rejected"] == len(rejected)
    assert ra.is_pending(lib.scan_object(obj2).reanalysis)
    print(f"6 borrar {n} rechazadas desde la Biblioteca marca el objeto; borrar aceptadas no")
    print("OK")


if __name__ == "__main__":
    main()
