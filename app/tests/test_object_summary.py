"""Resumen del objeto bajo el listado: texto, copiar y exportar. Librería sintética en una carpeta temporal.

Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_object_summary.py <carpeta_app> [carpeta_capturas]
"""
import os, sys, tempfile, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
if os.path.isdir("C:/Windows/Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from make_fits import make_fits  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    from PySide6.QtWidgets import QApplication
    from astro_library import i18n
    from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta
    from astro_library import library as lib
    from astro_library import library_window as L
    from astro_library import main as M
    from astro_library import object_summary as osum
    from astro_library import window_state as ws

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    tmp = Path(tempfile.mkdtemp(prefix="resumen_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    base = tmp / "lib"
    first = base / "ASI2600MC" / "2026" / "Session_2026-12-01_RC8" / "M31"
    second = base / "ASI2600MC" / "2026" / "Session_2026-11-01_RC8" / "M31"
    other = base / "ASI2600MC" / "2026" / "Session_2026-12-01_RC8" / "M42"
    for i in range(3):
        make_fits(first / "light" / "Ha" / f"Light_Ha_{i}.fits", filt="Ha", exp=300.0, FOCALLEN=1624.0,
                  date_obs=f"2026-12-0{1 + (i > 1)}T23:00:00", extra_bytes=80 * (i + 1))
    make_fits(first / "light" / "OIII" / "Light_O_0.fits", filt="OIII", exp=600.0, FOCALLEN=1624.0,
              date_obs="2026-12-03T23:00:00")
    make_fits(first / "stacked" / "stack_Ha.fits", filt="Ha", exp=900.0)
    (first / "processed").mkdir(parents=True)
    (first / "processed" / "final.png").write_bytes(b"x" * 5000)
    (first.parent / "Flats").mkdir()
    make_fits(first.parent / "Flats" / "Flat_0.fits", imagetyp="Flat")
    make_fits(second / "light" / "Ha" / "Light_old.fits", filt="Ha", exp=1200.0, date_obs="2026-11-01T23:00:00")
    make_fits(other / "light" / "Ha" / "Light_M42.fits", filt="Ha")
    M.save_settings(library_base=str(base))

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    print("texto")
    i18n.set_language("es")
    obj = lib.scan_object(first)
    states = ["accepted", "accepted", "rejected", "unanalyzed"]
    for shot, state in zip(sorted(obj.shots, key=lambda s: (s.filter, s.seconds, s.size)), states):
        shot.state = state
        shot.fwhm, shot.snr = 2.5, 40.0
    obj.total.accepted_seconds = sum(s.seconds for s in obj.shots if s.state == "accepted")
    disk = osum.measure(obj)
    check(disk.stacked == 1 and disk.processed == 1 and disk.flats == 1 and disk.flats_bytes > 0,
          f"apilados, procesadas y flats {disk}")
    check(disk.total == sum(p.stat().st_size for p in first.rglob("*") if p.is_file()), "peso total de la carpeta")
    text = osum.build_text(obj, disk, "M31", (lib.scan_object(second),), today="2026-12-10")
    for part in ("Resumen de M31", "Cámara: ASI2600MC", "RC8 · focal 1624 mm", "Noches: 3 (del 2026-12-01 al 2026-12-03)",
                 "Aceptadas: 10 min (2 tomas)", "Rechazadas: 5 min (1 toma)", "Sin analizar: 10 min (1 toma)",
                 "Capturado en total: 25 min (4 tomas)", "Ha: aceptadas 10 min (2 × 300 s); rechazadas 5 min (1 × 300 s)",
                 "OIII: sin analizar 10 min (1 × 600 s)", "Rechazo: 33.3 %", "FWHM mediano (aceptadas): 2.50 px",
                 "SNR mediano (aceptadas): 40.0", "Apilados: 1 · Procesadas: 1", "Flats de la sesión (compartidos): 1",
                 "EN TODA LA LIBRERÍA", "2 sesiones"):
        check(part in text, part)
    check(osum.file_name("M31") == "M31_resumen.txt" and osum.file_name('a/b:c') == "a_b_c_resumen.txt", "nombre (es)")
    i18n.set_language("en")
    check("Summary of M31" in osum.build_text(obj, disk) and osum.file_name("M31") == "M31_summary.txt", "en inglés")
    i18n.set_language("es")

    print("en la ventana")
    win = L.LibraryWindow(str(base))
    win.offer_restore = False
    win.resize(1600, 900)
    win.show()
    wait(lambda: not win._busy())

    def pick(path):
        win.tree.setCurrentItem(win.item_for(path))
        wait(lambda: win._summary_worker is None and win._summary_next is None)
        app.processEvents()
        return win.summary_view.toPlainText()

    text = pick(first)
    check(text.startswith("Resumen de M31") and "2 sesiones" in text, "resumen del objeto elegido")
    check(win.summary_label.text() == f"{win.files.topLevelItemCount()} archivos", f"arriba, solo los archivos: "
          f"«{win.summary_label.text()}»")
    check(pick(first / "light" / "OIII") == text, "en una carpeta de filtro, el total del objeto")
    check(pick(other).startswith("Resumen de M42"), "cambia con el objeto")
    session = first.parent
    check(pick(session) == "" and not win.btn_copy_summary.isEnabled(), "en una sesión no hay resumen")
    for p in (first, other, first):                        # cambios rápidos: se queda el último
        win.tree.setCurrentItem(win.item_for(p))
    wait(lambda: win._summary_worker is None and win._summary_next is None)
    app.processEvents()
    check(win.summary_view.toPlainText().startswith("Resumen de M31"), "tras cambiar deprisa, el último")

    win.copy_summary()
    check(QApplication.clipboard().text() == text, "Copiar")
    out = tmp / "exportados"
    out.mkdir()
    asked = []
    win._ask_export_path = lambda suggested: asked.append(suggested) or str(out / Path(suggested).name)
    win.export_summary()
    check((out / "M31_resumen.txt").read_text(encoding="utf-8") == text if text.endswith("\n")
          else (out / "M31_resumen.txt").read_text(encoding="utf-8") == text + "\n", "Exportar a TXT")
    win.export_summary()
    check(Path(asked[-1]).parent == out and M.load_settings()[L.SUMMARY_DIR] == str(out), "recuerda la carpeta")
    win._ask_export_path = lambda suggested: ""
    win.export_summary()

    if OUT:
        OUT.mkdir(parents=True, exist_ok=True)
        pick(first)
        win.grab().save(str(OUT / "resumen.png"))

    print("altura recordada")
    win.center_splitter.setSizes([400, 340])
    win._on_summary_moved()
    wait(lambda: "summary" in ws.load(M.load_settings()), 5)
    height = win.center_splitter.sizes()[1]
    win.close()
    win2 = L.LibraryWindow(str(base))
    win2.resize(1600, 900)
    win2.show()
    wait(lambda: not win2._busy())
    wait(lambda: win2.center_splitter.sizes()[1] == height, 3)
    check(win2.center_splitter.sizes()[1] == height, f"el panel vuelve a {height} ({win2.center_splitter.sizes()})")
    win2.close()

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
