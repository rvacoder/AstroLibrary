"""Prueba offscreen: el JSON de sesión de la Carpeta Raíz es la ÚNICA fuente de verdad.

Comprueba que:
1. el nivel de rechazo, el perfil del filtro, la óptica, la disposición (organized/all), los estados y las marcas ✋
   se guardan en ``<raíz>/fits_organizer_session.json`` y NO en ``fits_organizer_settings.json`` de la app
   (que solo guarda ``last_root``);
2. dos carpetas tienen configuraciones independientes;
3. al borrar el JSON la app no sabe nada: todas las tomas nuevas, sin analizar, sin marcas, nivel por defecto,
   disposición «ninguna» aunque existan organized/ y rejected/, y no se crea un JSON solo por abrir;
4. migración: un ``fits_analysis.json`` antiguo (sin bloque ``session``) se renombra al abrir, toma la
   configuración antigua de la app (``legacy_session``) y la disposición, y se reescribe en el formato nuevo;
5. las preferencias antiguas de la app (rejection / filter_profile / optics) se apartan a ``legacy_session``.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_session_json.py <carpeta_app> <carpeta_vacía>
(la app usa un fits_organizer_settings.json temporal: no toca el de la carpeta de la app).
"""
import json, os, shutil, sys, time
from pathlib import Path
import numpy as np
from astropy.io import fits
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1]).resolve(); BASE = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(APP))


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


def main():
    if BASE.exists():
        shutil.rmtree(BASE)
    A, B = BASE / "objA", BASE / "objB"
    N = build(A, 0); build(B, 100)
    settings = BASE / "app_settings.json"
    # Preferencias de una versión anterior: con configuración de sesión dentro (se debe apartar)
    legacy = {"last_root": str(A),
              "rejection": {"level": 4, "custom": False, "overrides": {}, "manual": {}, "pierside_ecc": False},
              "filter_profile": {"enabled": True, "assignments": {}},
              "optics": {"trains": {}, "central_pct": 60}}
    settings.write_text(json.dumps(legacy), encoding="utf-8")

    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import QEventLoop, QTimer
    from fits_organizer import library_ops as ops, main as M, analysis_cache as ac, file_organizer as fo, rejection as rj, equipment as eq, field_check as fc
    M.SETTINGS_PATH = settings
    app = QApplication([]); M.apply_dark_theme(app)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.exec = lambda self: 0
    QMessageBox.clickedButton = lambda self: self.button(QMessageBox.Yes) or next(
        (b for b in self.buttons() if self.buttonRole(b) == QMessageBox.AcceptRole), None)

    def wait(win):
        for _ in range(3):
            w = win._worker
            try:
                running = w is not None and w.isRunning()
            except RuntimeError:
                running = False
            if running:
                loop = QEventLoop(); w.finished.connect(loop.quit); QTimer.singleShot(180000, loop.quit); loop.exec()
            for _ in range(5):
                app.processEvents(); time.sleep(0.02)

    def open_root(win, root):
        win._load_root(root); wait(win); wait(win)

    def organize(root, mode):
        states = ops.load_objects([root])
        assert not states[0].error, states[0].error
        rep = ops.move_objects(states, mode, previews=mode == fo.MODE_ORGANIZED)
        assert not rep.errors, rep.errors

    def sess(root):
        return json.loads((root / ac.SESSION_FILENAME).read_text(encoding="utf-8"))

    def app_settings():
        return json.loads(settings.read_text(encoding="utf-8"))

    win = M.MainWindow(); win.show(); app.processEvents()
    s0 = app_settings()
    assert not any(k in s0 for k in ("rejection", "filter_profile", "optics")), s0
    assert s0[M.LEGACY_SESSION]["rejection"]["level"] == 4
    assert win.rej_config.level == rj.DEFAULT_LEVEL and not eq.get_filter_settings().use_filter
    print("0 preferencias antiguas apartadas en legacy_session; la app arranca con la configuración por defecto")

    # --- 1 configurar y analizar A: todo va al JSON de A ------------------------------------------
    open_root(win, A)
    assert win.rej_config.level == rj.DEFAULT_LEVEL, "carpeta sin JSON: nivel por defecto (no el antiguo)"
    assert not (A / ac.SESSION_FILENAME).exists(), "abrir sin cambiar nada no crea el JSON"
    win.run_analysis(); wait(win)
    cfg = win.rej_config.copy(); cfg.set_level(3); win._on_rejection_applied(cfg)
    fc.get_optics_settings().central_pct = 40; win._session_changed()
    man = sorted(win.model.frames, key=lambda f: f.name)[2]
    win.model.set_useful(man.uid, not man.useful, manual=True)
    man_state = man.useful
    win._flush_cache_save()
    organize(A, fo.MODE_ORGANIZED)                      # ORGANIZE FILES y SEND TO SINGLE FOLDER de la Biblioteca
    organize(A, fo.MODE_ALL)                            # → all/
    open_root(win, A)
    d = sess(A)
    assert d["format"] == ac.SESSION_FORMAT and d["schema"] == ac.SCHEMA_VERSION
    assert d["session"]["rejection"]["level"] == 3 and d["session"]["optics"]["central_pct"] == 40
    assert d["session"]["layout"] == fo.MODE_ALL
    ent = {e["name"]: e for e in d["frames"]}[man.name]
    assert ent["state"]["manual"] and ent["state"]["useful"] == man_state
    s1 = app_settings()
    assert set(s1) <= {"last_root", M.LEGACY_SESSION}, s1
    assert s1[M.LEGACY_SESSION]["rejection"]["level"] == 4, "legacy_session no cambia"
    rej_a = sum(not f.useful for f in win.model.frames)
    print(f"1 A: nivel 3, centro 40 %, ✋ {man.name}, disposición all → en {ac.SESSION_FILENAME}; "
          f"settings de la app = {sorted(s1)}")

    # --- 2 B es independiente --------------------------------------------------------------------
    open_root(win, B)
    assert win.rej_config.level == rj.DEFAULT_LEVEL and fc.get_optics_settings().central_pct == fc.DEFAULT_CENTRAL
    assert win.mode == fo.MODE_NONE
    win.chk_filter.setChecked(True); app.processEvents(); win._flush_cache_save()
    assert sess(B)["session"]["filter_profile"]["enabled"] is True
    assert not any(f.analyzed for f in win.model.frames)
    open_root(win, A)
    assert win.rej_config.level == 3 and fc.get_optics_settings().central_pct == 40 and win.mode == fo.MODE_ALL
    assert not eq.get_filter_settings().use_filter and not win.chk_filter.isChecked()
    assert next(f for f in win.model.frames if f.name == man.name).user_manual
    print("2 B guarda su propio perfil del filtro (sin análisis) y A recupera su nivel, centro, disposición y ✋")

    # --- 3 borrar el JSON de A: la app no sabe nada ----------------------------------------------
    win.close(); app.processEvents()
    (A / ac.SESSION_FILENAME).unlink()
    assert (A / "all").is_dir() and (A / "rejected").is_dir() and any((A / "rejected").iterdir())
    win = M.MainWindow(); win.show(); app.processEvents()
    open_root(win, A)
    fr = win.model.frames
    assert len(fr) == N
    assert not any(f.analyzed or f.manual or f.reject_reasons for f in fr), "nada recuperado"
    assert all(f.useful for f in fr), "las de rejected/ no salen Rechazadas"
    assert win.mode == fo.MODE_NONE and win.rej_config.level == rj.DEFAULT_LEVEL
    assert fc.get_optics_settings().central_pct == fc.DEFAULT_CENTRAL
    assert "ya organizado" not in win.statusBar().currentMessage()
    assert win.btn_analyze.text() == M.analyze_text()
    assert not (A / ac.SESSION_FILENAME).exists()
    print(f"3 sin JSON: {N} tomas nuevas, sin analizar ni marcas (aunque {rej_a} siguen en rejected/), nivel por "
          "defecto, disposición ninguna, ningún JSON creado")

    # --- 4 migración desde fits_analysis.json ------------------------------------------------------
    win.run_analysis(); wait(win); win._flush_cache_save()
    d = sess(A)
    d.pop("session"); d["format"] = ac.LEGACY_FORMAT; d["schema"] = 1
    (A / ac.SESSION_FILENAME).unlink()
    (A / ac.LEGACY_FILENAME).write_text(json.dumps(d), encoding="utf-8")
    win.close(); app.processEvents()
    win = M.MainWindow(); win.show(); app.processEvents()
    open_root(win, A)
    assert not (A / ac.LEGACY_FILENAME).exists() and (A / ac.SESSION_FILENAME).exists(), "renombrado"
    assert all(f.analyzed for f in win.model.frames)
    assert win.rej_config.level == 4, "toma la configuración antigua de la app (legacy_session)"
    assert win.mode == fo.MODE_ORGANIZED, win.mode # analizar colocó las tomas en light/ y rejected/
    msg = win.statusBar().currentMessage()
    assert "migrada" in msg, msg
    win._flush_cache_save()
    d = sess(A)
    assert d["format"] == ac.SESSION_FORMAT and d["session"]["rejection"]["level"] == 4
    print("4 migración: fits_analysis.json → fits_organizer_session.json, métricas intactas, nivel antiguo (4) y "
          "disposición organizada · aviso:", msg[msg.find("sesión antigua"):][:90])

    # --- 5 una ventana nueva sin carpeta arranca con la configuración por defecto ------------------
    win.close(); app.processEvents()
    win = M.MainWindow(); win.show(); app.processEvents()
    assert win.rej_config.level == rj.DEFAULT_LEVEL and win.mode == fo.MODE_NONE
    assert fc.get_optics_settings().central_pct == fc.DEFAULT_CENTRAL
    print("5 ventana nueva: nada de la carpeta queda en memoria (configuración por defecto)")
    win.close()
    print("OK")


if __name__ == "__main__":
    main()
