"""Comparador de tomas del Analizador: alineación por estrellas, la mejor por filtro y la ventana de cortina.

Campos de estrellas sintéticos (con una toma girada 180° como tras un cambio de meridiano y otra sin nada en común),
FITS en una carpeta temporal. Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_compare.py <carpeta_app> [carpeta_capturas]
"""
import hashlib, sys, tempfile, time
from pathlib import Path

import numpy as np
from astropy.io import fits

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
SHOTS = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))

W, H = 800, 600
FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def sky(stars, flux, seed, sigma=1.8):
    rng = np.random.default_rng(seed)
    img = rng.normal(1000, 12, (H, W))
    yy, xx = np.mgrid[-8:9, -8:9]
    for (x, y), f in zip(stars, flux):
        ix, iy = int(round(x)), int(round(y))
        if 9 <= ix < W - 9 and 9 <= iy < H - 9:
            img[iy - 8:iy + 9, ix - 8:ix + 9] += f * np.exp(-((xx + ix - x) ** 2 + (yy + iy - y) ** 2) / (2 * sigma ** 2))
    return np.clip(img, 0, 65535).astype(np.uint16)


def moved(stars, degrees, dx=0.0, dy=0.0):
    a = np.radians(degrees)
    r = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    return (stars - [W / 2, H / 2]) @ r.T + [W / 2 + dx, H / 2 + dy]


def main():
    from PySide6.QtWidgets import QApplication, QLabel, QMenu
    from fits_organizer import frame_score, i18n, star_align
    from fits_organizer import main as M
    from fits_organizer.compare_dialog import CompareDialog
    from fits_organizer.fits_processor import FrameInfo

    i18n.set_language("es")
    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)

    rng = np.random.default_rng(7)
    stars = rng.uniform((10, 10), (W - 10, H - 10), (70, 2))
    flux = rng.uniform(600, 20000, 70)
    other = np.random.default_rng(99).uniform((10, 10), (W - 10, H - 10), (70, 2))
    base = sky(stars, flux, 1)

    print("alineación")
    flipped = sky(moved(stars, 180, 13, -7), flux, 2)
    m = star_align.align(base, flipped)
    check(m is not None and abs(abs(m.rotation_deg) - 180) < 0.5 and m.inliers >= 30,
          f"girada 180° (meridiano) {None if m is None else (round(m.rotation_deg, 2), m.inliers)}")
    if m is not None:
        # las coordenadas de star_align ponen el centro del píxel en +0.5
        err = np.linalg.norm(star_align.apply(m.matrix, moved(stars, 180, 13, -7) + 0.5) - (stars + 0.5), axis=1)
        check(np.median(err) < 1.0, f"cada estrella cae en su sitio ({np.median(err):.2f} px)")
    m = star_align.align(base, sky(moved(stars, 2.0, 25, 18), flux, 3))
    check(m is not None and abs(m.rotation_deg + 2.0) < 0.3, "giro pequeño y desplazamiento")
    check(star_align.align(base, sky(other, flux, 4)) is None, "otra zona del cielo: no alinea")
    check(star_align.align(base, sky(stars[:6], flux[:6], 5)) is None, "con 6 estrellas (menos de 12) no alinea")

    print("la mejor")

    def frame(path, filt="Ha", fwhm=3.0, ecc=0.45, snr=50.0, useful=True, analyzed=True):
        f = FrameInfo(path=path, filter_name=filt, exptime=300.0, width=W, height=H)
        f.analyzed, f.useful = analyzed, useful
        if analyzed:
            f.fwhm, f.eccentricity, f.snr, f.star_count, f.bg_rate = fwhm, ecc, snr, 200, 3.0
        return f

    folder = Path(tempfile.mkdtemp(prefix="comparar_test_"))
    data = {"mejor.fits": base, "girada.fits": flipped, "otra.fits": sky(other, flux, 4), "mala.fits": base,
            "oiii.fits": base}
    for name, img in data.items():
        fits.PrimaryHDU(img).writeto(folder / name)
    frames = [frame(folder / "mejor.fits", fwhm=2.4, ecc=0.35, snr=60),
              frame(folder / "girada.fits"), frame(folder / "otra.fits", fwhm=3.2),
              frame(folder / "mala.fits", fwhm=1.0, ecc=0.1, snr=500, useful=False),
              frame(folder / "oiii.fits", filt="OIII")]
    best, flip, odd, bad, oiii = frames
    table = frame_score.scores(frames)
    check(frame_score.best_frame(frames, "Ha") is best, "la aceptada de mayor puntuación (la rechazada no cuenta)")
    check(frame_score.best_frame(frames, "OIII") is oiii, "una por filtro")
    check(table[best.uid] > table[flip.uid] > table[odd.uid], "mejor FWHM = más puntuación")
    check(frame_score.best_frame([frame(Path("x"), analyzed=False)], "Ha") is None, "sin análisis no hay mejor")

    def digest():
        return {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    before = digest()

    print("analizador")
    win = M.MainWindow()
    win.resize(1400, 850)
    win.show()
    app.processEvents()
    check(not win.btn_compare.isEnabled() and win.btn_compare.text().endswith("Comparar con la mejor"),
          "botón apagado sin tomas")
    x = lambda w: w.mapTo(win, w.rect().topLeft()).x()
    y = lambda w: w.mapTo(win, w.rect().center()).y()
    rejected = win.status_group.button(2)
    check(x(rejected) < x(win.btn_compare) < x(win.filter_combo) and abs(y(rejected) - y(win.btn_compare)) < 6,
          "entre «Rechazadas» y el selector de filtros")
    win.model.set_frames(frames)
    win._update_filter_combo()
    win._on_model_data_changed()
    app.processEvents()
    row = [win.status_group.button(i) for i in range(3)] + [win.btn_compare, win.filter_combo]
    check(all(w.width() >= w.sizeHint().width() - 1 for w in row),
          f"ningún botón de la fila se corta {[(w.width(), w.sizeHint().width()) for w in row]}")

    def pick(f):
        win._select_uid(f.uid)
        app.processEvents()

    pick(best)
    check(not win.btn_compare.isEnabled() and "mejor" in win.btn_compare.toolTip(), "apagado en la mejor")
    pick(oiii)
    check(not win.btn_compare.isEnabled(), "apagado: es la única (y mejor) de su filtro")
    pick(flip)
    check(win.btn_compare.isEnabled() and "mejor.fits" in win.btn_compare.toolTip(), "encendido y dice cuál es")

    actions = []
    class Menu(QMenu):
        def exec(self, *_a):
            actions.extend((x.text(), x.isEnabled()) for x in self.actions())

    M.QMenu = Menu
    win._table_context_menu(win.table.visualRect(win.table.currentIndex()).center())
    M.QMenu = QMenu
    check(("⇔ Comparar con la mejor", True) in actions, "también en el clic derecho")

    def open_dialog(f):
        dlg = CompareDialog(win, best, f, table, True, {"bg": M.BG, "accent": M.ACCENT})
        dlg.show()
        app.processEvents()
        check(dlg.loading.isVisible() and dlg.loading.bar.maximum() == 0 and "Alineando" in dlg.loading.text.text(),
              "indicador de carga mientras alinea")
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            dlg.grab().save(str(SHOTS / "comparar_cargando.png"))
        end = time.time() + 60
        while not dlg.ready and time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
        return dlg

    def shot(dlg, name):
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            app.processEvents()
            dlg.grab().save(str(SHOTS / name))

    print("comparador alineado")
    dlg = open_dialog(flip)
    view = dlg.view
    check(dlg.match is not None and "Alineadas" in dlg.notice.text(), "alinea la girada 180°")
    check("mejor.fits" in dlg.label_best.text() and "girada.fits" in dlg.label_other.text()
          and "puntuación" in dlg.label_other.text(), "dice qué toma es cada lado")
    a_buttons, b_buttons = dlg.turn_buttons["a"], dlg.turn_buttons["b"]
    check(not dlg.loading.isVisible() and all(bt.isEnabled() for bt in a_buttons + b_buttons), "giros en cada imagen")
    check(not hasattr(dlg, "target") and not any("Rueda" in l.text() for l in dlg.findChildren(QLabel)),
          "sin selector ni instrucciones")
    check(a_buttons[0].mapTo(dlg, a_buttons[0].rect().topLeft()).x() < dlg.width() / 2
          < b_buttons[0].mapTo(dlg, b_buttons[0].rect().topLeft()).x(), "cada grupo en su lado")
    dlg.slider.setValue(250)
    check(abs(view.split - 0.25) < 1e-6, "la cortina sigue al deslizador")
    img = view.grab().toImage()
    y = img.height() // 3
    row = [img.pixelColor(x, y).lightness() for x in range(img.width())]
    check(max(row) > 0, "se pinta")
    shot(dlg, "comparar_alineadas.png")
    start = {k: m_.copy() for k, m_ in view.matrix.items()}
    check(view.is_aligned() and not dlg.btn_realign.isEnabled(), "alineadas: nada que realinear")
    b_buttons[1].click()
    check(np.allclose(view.matrix["a"], start["a"]) and not np.allclose(view.matrix["b"], start["b"]),
          "girar la comparada no toca la mejor")
    check(not view.is_aligned() and dlg.btn_realign.isEnabled() and "Desalineadas" in dlg.notice.text(),
          "avisa de que se desalinearon")
    dlg.btn_realign.click()
    check(view.is_aligned() and all(np.allclose(view.matrix[k], start[k]) for k in start), "realinear")
    a_buttons[1].click()
    dlg.btn_realign.click()
    check(view.is_aligned() and not np.allclose(view.matrix["a"], start["a"]), "realinear sigue el giro de la mejor")
    shot(dlg, "comparar_realineadas.png")
    dlg.btn_reset.click()
    check(all(np.allclose(view.matrix[k], start[k]) for k in start), "restablecer")
    zoom = view.zoom
    view.zoom_at(100, 100, 3.0)
    check(view.zoom > zoom * 2.9 and not view.fitted, "zoom común a las dos")
    dlg.reject()

    print("comparador sin alinear")
    dlg = open_dialog(odd)
    view = dlg.view
    check(dlg.match is None and "Sin alinear" in dlg.notice.text(), "avisa y compara igual")
    check(not dlg.btn_realign.isVisible() and set(view.pixmaps) == {"a", "b"}, "cortina; sin «Realinear»")
    a0, b0 = view.matrix["a"].copy(), view.matrix["b"].copy()
    center = view._center("b")
    half = dlg.turn_buttons["b"][2]
    half.click()
    check(np.allclose(view.matrix["a"], a0) and not np.allclose(view.matrix["b"], b0)
          and np.allclose(view._center("b"), center), "180° solo a la comparada, sin moverla de sitio")
    half.click()
    check(np.allclose(view.matrix["b"], b0), "dos veces 180° vuelve")
    dlg.turn_buttons["a"][0].click()
    check(not np.allclose(view.matrix["a"], a0) and np.allclose(view.matrix["b"], b0), "la mejor, por su cuenta")
    shot(dlg, "comparar_sin_alinear.png")
    dlg.reject()

    print("cerrar mientras alinea")
    dlg = CompareDialog(win, best, flip, table, True, {"bg": M.BG, "accent": M.ACCENT})
    dlg.show()
    worker = dlg._worker
    started = time.perf_counter()
    dlg.reject()
    check(time.perf_counter() - started < 0.5 and worker.cancelled(), "cierra sin esperar y cancela")
    check(worker.wait(30000), "el hilo termina solo")
    for _ in range(20):
        app.processEvents()
        time.sleep(0.01)
    check(not dlg.ready and dlg.match is None, "el resultado tardío se ignora")
    dlg.deleteLater()

    check(digest() == before, "ningún archivo cambió")
    i18n.set_language("en")
    check(M.compare_text() == "Compare with best", "en inglés")
    shot(win, "analizador_boton.png")
    win.close()

    print("TODO OK" if not FAILS else f"FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
