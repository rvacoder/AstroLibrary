"""La fila seleccionada conserva su estado (Aceptada / Rechazada / ✋) — pedido 2026-12-08.

Antes toda selección era el mismo azul y una Rechazada seleccionada no se distinguía. Ahora el delegado
StatusSelectionDelegate pinta la selección con el color del estado (SELECTED_BG_ROLE) y una franja
verde/roja a la izquierda. Sin FITS: FrameInfo sintéticos.
Uso (offscreen): QT_QPA_PLATFORM="offscreen:configfile=<json 1920x1080>" python tests/test_selection_colors.py <carpeta_app> [captura.png]
"""
import sys, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))


def main():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from fits_organizer import main as M
    from fits_organizer.fits_processor import FrameInfo, MANUAL_USER

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)
    win = M.MainWindow()
    win.show(); win.resize(1920, 1000)       # ancho fijo: con la pantalla offscreen por defecto (800×600) la columna Ecc queda fuera
    app.processEvents(); time.sleep(0.05); app.processEvents()

    def fr(name, useful=True, reasons=(), manual=False):
        f = FrameInfo(path=Path("/x") / name, filter_name="Ha", exptime=300.0, fwhm=3.0, eccentricity=0.4,
                      star_count=200, snr=240.0, bg_rate=1.2, temperature=-10.0, analyzed=True)
        f.useful = useful
        f.reject_reasons = list(reasons)
        if manual:
            f.set_manual(useful, MANUAL_USER)
        return f

    frames = [fr("Light_0001.fit"),
              fr("Light_0002.fit", False, ["Excentricidad 0.73 > 0.65"]),
              fr("Light_0003.fit"),
              fr("Light_0004.fit", True, ["FWHM 5.25″ > 4.83″"], manual=True),
              fr("Light_0005.fit", False, ["FWHM 5.25″ > 4.83″"], manual=True)]
    win.model.set_frames(frames)
    app.processEvents()
    t = win.table
    assert isinstance(t.itemDelegate(), M.StatusSelectionDelegate)

    def rgb(c):
        return QColor(c).getRgb()[:3]

    expected = {  # nombre → (color de la fila seleccionada en Archivo, franja, celda resaltada)
        "Light_0001.fit": (M.SEL_OK_ROW, M.OK_TEXT, None),
        "Light_0002.fit": (M.SEL_REJECT_ROW, M.BAD_TEXT, (M.COL_ECC, M.SEL_REJECT_CELL)),
        "Light_0004.fit": (M.SEL_MANUAL_OK_ROW, M.OK_TEXT, None),
        "Light_0005.fit": (M.SEL_MANUAL_BAD_ROW, M.BAD_TEXT, (M.COL_FWHM, M.SEL_REJECT_CELL)),
    }
    shots = []
    widths_before = [t.horizontalHeader().sectionSize(c) for c in range(M.N_COLUMNS)]
    for row in range(t.model().rowCount()):
        name = t.model().index(row, M.COL_NAME).data()
        t.selectRow(row); t.setFocus(); app.processEvents()
        img = t.viewport().grab().toImage()
        rect = t.visualRect(t.model().index(row, M.COL_NAME))
        y = rect.center().y()
        got_name = img.pixelColor(rect.right() - 3, y).getRgb()[:3]
        got_stripe = img.pixelColor(1, y).getRgb()[:3]
        if name in expected:
            row_c, stripe_c, cell = expected[name]
            assert got_name == rgb(row_c), (name, got_name, rgb(row_c))
            assert got_stripe == rgb(stripe_c), (name, got_stripe, rgb(stripe_c))
            if cell:
                cr = t.visualRect(t.model().index(row, cell[0]))
                got_cell = img.pixelColor(cr.left() + 3, y).getRgb()[:3]
                assert got_cell == rgb(cell[1]), (name, got_cell)
            # otra fila (no seleccionada) sin franja
            other = (row + 1) % t.model().rowCount()
            oy = t.visualRect(t.model().index(other, M.COL_NAME)).center().y()
            assert img.pixelColor(1, oy).getRgb()[:3] not in (rgb(M.OK_TEXT), rgb(M.BAD_TEXT))
            print(f"  {name}: fila {got_name} · franja {got_stripe}")
        if OUT is not None:
            h = t.visualRect(t.model().index(t.model().rowCount() - 1, 0)).bottom() + 4
            shots.append((name, img.copy(0, 0, min(img.width(), 760), h)))
    assert widths_before == [t.horizontalHeader().sectionSize(c) for c in range(M.N_COLUMNS)], "layout cambiado"
    print("1 selección por estado: Aceptada azul, Rechazada rojo (+ celda del motivo), ✋ cian / granate, franja verde/roja OK")

    if OUT is not None:
        w = max(s.width() for _, s in shots); hh = sum(s.height() + 6 for _, s in shots)
        canvas = QImage(w, hh, QImage.Format_RGB32); canvas.fill(QColor(M.BG))
        p = QPainter(canvas); yy = 0
        for _, s in shots:
            p.drawImage(0, yy, s); yy += s.height() + 6
        p.end(); canvas.save(str(OUT))
        win.table.selectRow(1); app.processEvents()
        win.grab().save(str(OUT.with_name(OUT.stem + "_ventana.png")))
        print("captura:", OUT)
    win.close()
    print("OK")


if __name__ == "__main__":
    main()
