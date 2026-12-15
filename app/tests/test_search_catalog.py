"""Búsqueda de objetos, columnas del listado, carpeta inicial de los diálogos y catálogo de telescopios (offscreen).

python tests/test_search_catalog.py .   (con un segundo argumento guarda capturas en esa carpeta)
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_fits import make_fits                                  # noqa: E402
from PySide6.QtWidgets import QApplication, QHeaderView          # noqa: E402

from astro_library import equipment as eq                        # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import i18n, main as M, structure as st       # noqa: E402
from astro_library import library_window as lw                   # noqa: E402
from astro_library.import_dialog import EquipmentDialog          # noqa: E402

OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None
FAILS = []


def check(ok, text):
    print(("ok   " if ok else "FALLA ") + text)
    if not ok:
        FAILS.append(text)


def wait(cond, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


app = QApplication([])
M.apply_dark_theme(app)
M.save_settings = lambda **k: None
i18n.set_language("es")

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    base = tmp / "lib"
    session = base / "ASI533MC" / "2026" / "Session_2026-12-01_T854"
    for obj in ("M41", "M42", "NGC7000"):
        make_fits(session / obj / "light" / "OSC" / f"{obj}_300s_0001.fits")
    make_fits(session / "Flats" / "Flat_1s_0001.fits", "Flat", exp=1.0)

    # ------------------------------------------------ carpeta de los diálogos
    check(st.folder_dialog_start(base) == str(base), "el diálogo abre dentro de la carpeta elegida")
    check(st.folder_dialog_start(base / "ya" / "no") == str(base), "si ya no existe: el ancestro más cercano")
    check(st.folder_dialog_start(None) == str(Path.home()), "sin carpeta recordada: la del usuario")

    # ------------------------------------------------ Biblioteca
    win = lw.LibraryWindow(str(base))
    win.offer_restore = False
    win.resize(1400, 700)
    win.show()
    check(wait(lambda: win.scan is not None and win._worker is None), "escaneo")
    check(win.files.header().sectionResizeMode(1) == QHeaderView.Interactive, "el listado no mide en cada celda")
    visible = lambda: sorted(Path(p).name for p in win._objects() if not win.item_for(p).isHidden())

    win.item_for(session).setSelected(True)
    check(wait(lambda: not win.reading_headers) and not win.read_progress.isVisible(), "propiedades leídas, sin barra")
    rows = [win.files.topLevelItem(i) for i in range(win.files.topLevelItemCount())]
    check(all(r.text(lw.FILE_RES) == "64 × 48" for r in rows), "resolución en todas las filas")

    for query, found in (("m 41", ["M41"]), ("M4", ["M41", "M42"]), ("ngc-70", ["NGC7000"]), ("zzz", [])):
        win.search.setText(query)
        check(visible() == found, f"buscar «{query}» → {visible()}")
    win.search.setText("m41")
    win.tree.clearSelection()
    win.item_for(session).setSelected(True)
    check([Path(p).name for p in win.selected_paths()] == ["M41"], "la sesión filtrada solo actúa sobre lo visible")
    listed = [win.files.topLevelItem(i).text(0) for i in range(win.files.topLevelItemCount())]
    check(not any(n.startswith(("M42", "NGC")) for n in listed), f"el listado tampoco muestra lo filtrado {listed}")
    if OUT:
        OUT.mkdir(parents=True, exist_ok=True)
        wait(lambda: not win.reading_headers)
        win.grab().save(str(OUT / "search.png"))
    win.rescan()
    check(wait(lambda: win.scan is not None and win._worker is None) and visible() == ["M41"],
          "la búsqueda sigue tras actualizar")
    win.search.setText("")
    check(visible() == ["M41", "M42", "NGC7000"] and not win.item_for(session / "Flats").isHidden(),
          "sin texto vuelve todo")
    check(win.btn_review.text().endswith("Analizar Lights"), "botón «Analizar Lights»")
    i18n.set_language("en")
    other = lw.LibraryWindow(str(base))
    check(other.btn_review.text().endswith("Analyze Lights"), "botón «Analyze Lights»")
    wait(lambda: other._worker is None)
    other.close()
    i18n.set_language("es")
    win.close()

# ------------------------------------------------ catálogo de telescopios
labels = dict(eq.telescope_catalog())
check(len(labels) >= 90 and "William Optics – RedCat 51" in labels and "ZWO – Seestar S50" in labels, "catálogo")
check(len({st.slug(x) for x in labels}) == len(labels), "cada modelo da un nombre de carpeta distinto")
check(all("_" not in st.slug(x) and st.slug(x) for x in labels), "nombres válidos para la sesión")

dlg = EquipmentDialog(None, False, 0.0)
check(dlg.value.value() == 0 and not dlg.btn_ok.isEnabled(), "sin FOCALLEN la focal empieza vacía")
dlg.catalog.setCurrentIndex(dlg.catalog.findText("William Optics – RedCat 51"))
check(dlg.name.text() == "William Optics – RedCat 51" and not dlg.btn_ok.isEnabled(), "sin dato: hay que escribirla")
dlg.value.setValue(250)
check(dlg.btn_ok.isEnabled(), "con focal se puede guardar")
dlg.catalog.setCurrentIndex(dlg.catalog.findText("ZWO – Seestar S50"))
check(dlg.value.value() == 250, "focal conocida del catálogo")
dlg = EquipmentDialog(None, False, 854.0)
dlg.catalog.setCurrentIndex(dlg.catalog.findText("Askar – 103APO"))
check(dlg.value.value() == 854 and dlg.btn_ok.isEnabled(), "sin dato del catálogo: la de las tomas, editable")
dlg = EquipmentDialog(None, False, 0.0)
check(dlg.name is dlg.catalog.lineEdit(), "un solo control para buscar y escribir")
dlg.name.setText("sigma – 14mm art")
check(dlg.value.value() == 14 and dlg.btn_ok.isEnabled(), "escrito a mano igual que en el catálogo: su focal")
dlg.name.setText("Mi lente")
check(dlg.value.value() == 0 and not dlg.btn_ok.isEnabled(), "otro nombre: la focal anterior no vale")
dlg.value.setValue(50)
check(dlg.btn_ok.isEnabled() and dlg.name.text() == "Mi lente", "nombre propio con su focal")
dlg.catalog.setCurrentIndex(dlg.catalog.findText("Canon – 70-200mm L"))
check(dlg.value.value() == 0, "zoom: la focal la confirma el usuario")
check(labels["Nikon – 180mm ED"] == 180 and labels["Samyang – 135mm"] == 135 and labels["Laowa – 15mm Zero-D"] == 15
      and labels["Tamron – 70-200mm G2"] is None, "lentes de cámara en el catálogo")
dlg = EquipmentDialog(None, False, 854.0)
dlg.catalog.setCurrentIndex(dlg.catalog.findText("Askar – 103APO"))
if OUT:
    dlg.resize(460, 220)
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(OUT / "equipment.png"))
reducer = EquipmentDialog(None, True, 0.8)
check(reducer.value.value() == 0.8 and reducer.catalog is None, "reductor como antes")

print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS")
sys.exit(1 if FAILS else 0)
