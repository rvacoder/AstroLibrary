"""Regresión: estrellas dobles por un salto del guiado (M_78, 2026-12-08) y menú contextual del listado.

Problema: en Muy permisivo / Permisivo se aceptaba Light_M_78_…_0024 (cada estrella repetida ~17 px por un
salto del guiado). Las métricas de siempre no lo ven: sep separa las dos copias y cada una es redonda
(Ecc 0.47, FWHM normal); solo baja la SNR (116 vs 185), que no llega al suelo de esos niveles.
Solución: métrica ``doubles`` (batch_analyzer._double_metrics, ANALYSIS_VERSION 3) y regla absoluta
«Estrellas dobles» igual en todos los niveles (rejection.DOUBLE_STARS_MIN_FRACTION).

Uso:  python tests/test_double_stars.py [carpeta app]     (offscreen; sin FITS reales)
"""
import os
import sys
from pathlib import Path

APP = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np            # noqa: E402
import sep                    # noqa: E402

from fits_organizer import batch_analyzer as ba   # noqa: E402
from fits_organizer import field_check as fc      # noqa: E402
from fits_organizer import file_organizer as fo   # noqa: E402
from fits_organizer import rejection as rj        # noqa: E402
import test_rejection_json as tj  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
BAD = "_0024_"


# ------------------------------------------------------------------ métrica #
def _field(seed=1, n=600, shape=(1400, 2000), double=None, trail=0.0):
    """Campo estelar sintético. ``double=(dx, dy, ratio)`` añade una copia de cada estrella;
    ``trail`` alarga las estrellas en x (guiado malo sin salto)."""
    rng = np.random.default_rng(seed)
    h, w = shape
    img = rng.normal(1000.0, 10.0, shape).astype(np.float32)
    xs, ys = rng.uniform(40, w - 40, n), rng.uniform(40, h - 40, n)
    fl = rng.pareto(1.3, n) * 3000 + 400
    yy, xx = np.mgrid[0:31, 0:31]
    def put(x, y, f, sx, sy):
        ix, iy = int(x) - 15, int(y) - 15
        g = np.exp(-(((xx + ix - x) / sx) ** 2 + ((yy + iy - y) / sy) ** 2) / 2)
        img[iy:iy + 31, ix:ix + 31] += (f * g / g.sum()).astype(np.float32)
    for x, y, f in zip(xs, ys, fl):
        put(x, y, f, 1.7 + trail, 1.7)
        if double:
            dx, dy, r = double
            if 20 < x + dx < w - 20 and 20 < y + dy < h - 20:
                put(x + dx, y + dy, f * r, 1.7, 1.7)
    bkg = sep.Background(img, bw=64, bh=64, fw=3, fh=3)
    sub = img - bkg.back()
    return ba._double_metrics(ba._extract(sub, float(bkg.globalrms)), w, h)


def test_metric_synthetic():
    ok = _field()
    dbl = _field(double=(9.0, -4.0, 0.8))
    faint = _field(seed=3, double=(-12.0, 6.0, 0.3))
    trail = _field(seed=4, trail=2.5)
    print(f"sintético: normal {ok['frac']:.3f} · doble {dbl['frac']:.3f} (vector {dbl['dx']}, {dbl['dy']}) · "
          f"copia débil {faint['frac']:.3f} · trazas {trail['frac']:.3f}")
    assert ok["frac"] < 0.05 and trail["frac"] < 0.05, (ok, trail)
    assert dbl["frac"] > 0.6 and abs(dbl["dx"] - 9) < 1 and abs(dbl["dy"] + 4) < 1, dbl
    assert faint["frac"] >= rj.DOUBLE_STARS_MIN_FRACTION, faint
    assert abs(abs(faint["dx"]) - 12) < 1, faint


# ------------------------------------------------------------------ regla #
def _levels(frames):
    return [rj.run(frames, rj.RejectionConfig(), level=lvl) for lvl in range(5)]


def test_m78_rule():
    fc.set_optics_settings(fc.OpticsSettings())
    frames = tj.load(DATA / "m78_cache_min.json")
    assert len(frames) == 60
    bad = next(f for f in frames if BAD in f.path.name)
    new = _levels(frames)
    saved = {f.uid: f.doubles for f in frames}
    for f in frames:
        f.doubles = None                # como un caché v2: la regla no se aplica
    old = _levels(frames)
    for f in frames:
        f.doubles = saved[f.uid]
    n_old = [sum(1 for v in r.values() if v) for r in old]
    n_new = [sum(1 for v in r.values() if v) for r in new]
    print("M_78 rechazadas por nivel sin / con la regla:", n_old, n_new)
    assert n_old == [15, 16, 21, 23, 34], n_old
    assert n_new == [16, 17, 21, 23, 34], n_new
    for lvl in range(5):
        assert any(rj.reason_code(r) == "doubles" for r in new[lvl][bad.uid]), (lvl, new[lvl][bad.uid])
        changed = [f.path.name for f in frames if bool(old[lvl][f.uid]) != bool(new[lvl][f.uid])]
        assert changed in ([], [bad.path.name]), (lvl, changed)
        # Nunca se rechaza por dobles una toma con fracción baja (las buenas: ≤ 2.5 %)
        for f in frames:
            has = any(rj.reason_code(r) == "doubles" for r in new[lvl][f.uid])
            assert has == ((f.doubles or {}).get("frac", 0) >= rj.DOUBLE_STARS_MIN_FRACTION), f.path.name
    dbl = sorted(f.path.name.split("_")[6] for f in frames
                 if (f.doubles or {}).get("frac", 0) >= rj.DOUBLE_STARS_MIN_FRACTION)
    assert dbl == ["0009", "0015", "0021", "0022", "0023", "0024"], dbl
    good = max(f.doubles["frac"] for f in frames if f.doubles["frac"] < rj.DOUBLE_STARS_MIN_FRACTION)
    assert good < 0.05, good
    reason = next(r for r in new[0][bad.uid] if rj.reason_code(r) == "doubles")
    assert rj.reason_metric(reason) == "doubles", reason
    print("0024:", rj.reason_text(reason))


def test_other_sessions_unchanged():
    """IC342 y M 50: sus fixtures (v2) no tienen ``doubles`` → mismas tasas que antes de la regla."""
    fc.set_optics_settings(fc.OpticsSettings())
    ic = [sum(1 for v in r.values() if v) for r in _levels(tj.load(DATA / "ic342_cache_min.json"))]
    assert ic == [53, 61, 89, 145, 230], ic
    print("IC342 sin cambios:", ic)


# ------------------------------------------------------------------ UI #
def test_reveal_commands():
    p = "/datos/M 50/Light/L_#0001.fits"
    full = fo.full_path_text(p)
    assert fo.reveal_command(p, "win32") == f'explorer /select,"{full}"'
    assert fo.reveal_command(p, "darwin") == ["open", "-R", full]
    assert fo.reveal_command(p, "linux") == ["xdg-open", os.path.dirname(full)]
    assert fo.reveal_label("win32") == "Mostrar en el Explorador"
    assert fo.reveal_label("darwin") == "Mostrar en el Finder"
    assert fo.reveal_in_file_manager("/no/existe/ni/la/carpeta/x.fits")


def test_table_and_menu(tmp):
    from PySide6.QtWidgets import QApplication, QMenu
    from fits_organizer import main as M
    from fits_organizer.fits_processor import FrameInfo
    app = QApplication.instance() or QApplication([])  # noqa: F841
    win = M.MainWindow()
    a = FrameInfo(path=tmp / "A b" / "L_#0001_ok.fits", filter_name="L")
    b = FrameInfo(path=tmp / "A b" / "L_#0002_doble.fits", filter_name="L")
    for f, frac in ((a, 0.02), (b, 0.97)):
        f.analyzed, f.fwhm, f.eccentricity, f.star_count, f.snr = True, 4.0, 0.47, 580, 116.0
        f.doubles = {"frac": frac, "dx": 14.7, "dy": -8.9, "sep_px": 17.2, "flux_ratio": 0.8, "n": 300}
    b.useful = False
    b.reject_reasons = ["Estrellas dobles (salto del guiado): 97 % de las estrellas repetidas a 17 px"]
    win.model.set_frames([a, b])
    rb = win.model.row_of(b.uid)
    cell = win.model.data(win.model.index(rb, M.COL_DOUBLES), M.Qt.BackgroundRole)
    assert cell == M.REJECT_CELL, cell
    assert win.model.data(win.model.index(rb, M.COL_DOUBLES)) == "97 %"
    assert win.model.data(win.model.index(win.model.row_of(a.uid), M.COL_DOUBLES)) == "2 %"
    assert win.model.data(win.model.index(rb, M.COL_ECC), M.Qt.BackgroundRole) == M.REJECT_ROW
    tip = win.model.data(win.model.index(rb, M.COL_DOUBLES), M.Qt.ToolTipRole)
    assert "Estrellas dobles: 97 %" in tip, tip

    # Menú de clic derecho: capturar las acciones sin ejecutar el menú (exec es modal)
    seen = {}

    class FakeMenu(QMenu):
        def exec(self, *args, **kw):          # noqa: A003
            seen["actions"] = {x.text(): x for x in self.actions() if x.text()}
            seen["menu"] = self
            return None
    orig = M.QMenu
    M.QMenu = FakeMenu
    try:
        win._select_uid(b.uid)
        idx = win.proxy.mapFromSource(win.model.index(rb, M.COL_NAME))
        win._table_context_menu(win.table.visualRect(idx).center())
    finally:
        M.QMenu = orig
    acts = seen["actions"]
    label = fo.reveal_label()
    for t in (label, "Copiar nombre", "Copiar ruta completa"):
        assert t in acts, (t, list(acts))
    acts["Copiar nombre"].trigger()
    assert QApplication.clipboard().text() == b.name
    acts["Copiar ruta completa"].trigger()
    assert QApplication.clipboard().text() == fo.full_path_text(b.path)
    called = []
    fo_reveal = fo.reveal_in_file_manager
    fo.reveal_in_file_manager = lambda p: called.append(p)
    try:
        acts[label].trigger()
    finally:
        fo.reveal_in_file_manager = fo_reveal
    assert called == [b.path], called
    print("menú:", [t for t in acts if not t.startswith(b.name)])
    win.close()


if __name__ == "__main__":
    import tempfile
    test_metric_synthetic()
    test_m78_rule()
    test_other_sessions_unchanged()
    test_reveal_commands()
    with tempfile.TemporaryDirectory() as d:
        test_table_and_menu(Path(d))
    print("\nOK")
