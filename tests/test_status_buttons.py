"""Botones de estado «Todas (X)», «Aceptadas (X)», «Rechazadas (X)» — pedido 2026-12-08.

Terminología oficial: Aceptada(s) / Rechazada(s) (antes Útil / No Útil). El número cuenta las tomas del
filtro elegido en el combo (todas con «Todos los Filtros») y se actualiza al cambiar estados o el combo.
Sin FITS: FrameInfo sintéticos.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_status_buttons.py <carpeta_app>
"""
import re, sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))


def main():
    from PySide6.QtWidgets import QApplication
    from fits_organizer import main as M
    from fits_organizer.fits_processor import FrameInfo

    app = QApplication.instance() or QApplication([])
    win = M.MainWindow()
    win.show(); app.processEvents()

    def texts():
        app.processEvents()
        return [win.status_group.button(i).text() for i in range(3)]

    assert texts() == ["Todas (0)", "Aceptadas (0)", "Rechazadas (0)"], texts()

    def fr(name, filt, useful):
        f = FrameInfo(path=Path("/x") / name, filter_name=filt, exptime=300.0, analyzed=True)
        f.useful = useful
        return f

    frames = [fr("a.fit", "Ha", True), fr("b.fit", "Ha", False), fr("c.fit", "Ha", True),
              fr("d.fit", "OIII", False), fr("e.fit", "OIII", False)]
    win.model.set_frames(frames)
    win._update_filter_combo()
    assert texts() == ["Todas (5)", "Aceptadas (2)", "Rechazadas (3)"], texts()
    print("1 sin filtro:", texts())

    win.model.set_useful(frames[3].uid, True)
    assert texts() == ["Todas (5)", "Aceptadas (3)", "Rechazadas (2)"], texts()
    print("2 tras aceptar d.fit a mano:", texts())

    idx = win.filter_combo.findData("Ha")
    assert idx > 0, "el combo debe tener Ha"
    win.filter_combo.setCurrentIndex(idx)
    assert texts() == ["Todas (3)", "Aceptadas (2)", "Rechazadas (1)"], texts()
    print("3 filtro Ha:", texts())
    win.filter_combo.setCurrentIndex(0)
    assert texts() == ["Todas (5)", "Aceptadas (3)", "Rechazadas (2)"], texts()

    # Ningún texto visible de la ventana usa ya «Útil»
    bad = [w.text() for w in win.findChildren(M.QPushButton) if re.search(r"[ÚúUu]til", w.text())]
    assert not bad, bad
    print("4 ningún botón dice Útil/No Útil; Papelera:", win.btn_trash.text())
    print("OK")


if __name__ == "__main__":
    main()
