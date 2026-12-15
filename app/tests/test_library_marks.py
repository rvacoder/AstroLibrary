"""Biblioteca: colores de rejected / processed / stacked, marcas manuales desde el listado y refresco del objeto con el
Analizador abierto (incluido un análisis). Offscreen, FITS sintéticos.

Uso: python tests/test_library_marks.py <carpeta_app>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits                                                      # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                              # noqa: E402
from astro_library import catalog_backup as bk, i18n, library as lib                # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import library_ops as ops, library_window as L, main as M        # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def main() -> None:
    app = QApplication.instance() or QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="marcas_test_"))
    M.SETTINGS_PATH = tmp / "settings.json"
    bk.MIRROR_ROOT = tmp / "app_backups"
    QMessageBox.exec = lambda self: 0
    QMessageBox.warning = staticmethod(lambda *a: print("aviso", a[2]))
    i18n.set_language("es")

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    base = tmp / "libreria"
    obj = base / "CAM" / "2026" / "Session_2026-12-01_T854" / "M31"
    for i in range(4):
        make_fits(obj / "light" / "Ha" / f"Light_M31_{i}.fits", filt="Ha", date_obs=f"2026-12-01T2{i}:00:00",
                  INSTRUME="CAM")
    for folder in ("processed", "stacked"):
        make_fits(obj / folder / f"{folder}_M31.fits", filt="Ha", date_obs="2026-12-01T23:00:00", INSTRUME="CAM")
    (obj / "processed" / "final.png").write_bytes(b"png")

    win = L.LibraryWindow(str(base))
    win.show()
    check(wait(lambda: win._worker is None and win.scan is not None), "escaneo")

    def idle():
        return wait(lambda: win._worker is None and win._task is None and win._live_worker is None
                    and not win.reading_headers)

    def row(name):
        return next((win.files.topLevelItem(i) for i in range(win.files.topLevelItemCount())
                     if win.files.topLevelItem(i).text(L.FILE_NAME) == name), None)

    def color(item, col=0):
        return item.foreground(col).color().name()

    def select(*names):
        win.files.clearSelection()
        for n in names:
            row(n).setSelected(True)

    def status(name):
        return row(name).toolTip(L.FILE_NAME).split("\n")[-1]

    win.item_for(obj).setSelected(True)
    idle()
    for folder in ("processed", "stacked"):
        font = win.item_for(obj / folder).font(0)
        check(font.bold() and font.italic(), f"{folder} en negrita y cursiva")
    purple = L.FOLDER_STYLES["processed"]
    check(color(row("final.png")) in purple and color(row("processed_M31.fits")) in purple,
          "los archivos de processed, en su color")
    check(color(row("stacked_M31.fits")) in L.FOLDER_STYLES["stacked"], "stacked sigue en el suyo")

    # --------------------------------------------------------- orden del árbol #
    other = base / "CAM" / "2026" / "Session_2026-12-02_T854" / "IC1805"
    for filt in ("SII", "Ha", "OIII"):
        make_fits(other / "light" / filt / f"{filt}.fits", filt=filt, date_obs="2026-12-02T22:00:00", INSTRUME="CAM")
    for rel in ("processed", "stacked", "rejected", "all", "mias"):
        make_fits(other / rel / f"{rel}.fits", filt="Ha", date_obs="2026-12-02T23:00:00", INSTRUME="CAM")
    make_fits(other.parent / "stacked" / "s.fits", date_obs="2026-12-02T23:00:00", INSTRUME="CAM")
    make_fits(other.parent / "processed" / "p.fits", date_obs="2026-12-02T23:00:00", INSTRUME="CAM")
    win.rescan()
    idle()

    def children(path):
        item = win.item_for(path)
        return [Path(item.child(i).data(L.COL_NAME, L.PATH_ROLE)).name for i in range(item.childCount())]

    check(children(other) == ["processed", "stacked", "Ha", "OIII", "SII", "all", "mias", "rejected"],
          f"orden del árbol en el objeto {children(other)}")
    check(children(other.parent) == ["processed", "stacked", "IC1805"], f"y en la sesión {children(other.parent)}")
    win.tree.clearSelection()
    win.item_for(obj).setSelected(True)
    idle()

    # ------------------------------------------------------- orden del listado #
    def names():
        return [win.files.topLevelItem(i).text(L.FILE_NAME) for i in range(win.files.topLevelItemCount())]

    head = win.files.header()
    fixed = ["final.png", "processed_M31.fits", "stacked_M31.fits"] + [f"Light_M31_{i}.fits" for i in range(4)]
    check(names() == fixed, f"orden: processed, stacked, lights {names()}")
    win.files.sortByColumn(L.FILE_NAME, L.Qt.DescendingOrder)
    check(names() == fixed and not head.isSortIndicatorShown(), "«Archivo» no ordena")
    for order in (L.Qt.AscendingOrder, L.Qt.DescendingOrder):
        win.files.sortByColumn(L.FILE_DATE, order)
        got = names()
        check(sorted(got[:2]) == fixed[:2] and got[2] == fixed[2] and sorted(got[3:]) == fixed[3:],
              f"ordenar por fecha no mezcla los grupos {got}")
    win.files.sortByColumn(L.FILE_NAME, L.Qt.AscendingOrder)
    check(names() == fixed, "y «Archivo» vuelve al orden fijo")

    # ------------------------------------------------- marcas desde el listado #
    select("Light_M31_0.fits")
    menu = win.context_menu_for(win.files, row("Light_M31_0.fits"))
    texts = [a.text() for a in menu.actions() if a.text()]
    for wanted in ("Aceptar manualmente", "Rechazar manualmente", "Quitar marca manual", "Copiar nombre",
                   "Copiar ruta completa", "Abrir ubicación"):
        check(sum(wanted in t for t in texts) == 1, f"menú: {wanted}")
    act = {a.text(): a for a in menu.actions()}
    check(not next(a for t, a in act.items() if "Quitar marca" in t).isEnabled(), "sin marca, no hay que quitar")
    act["Copiar nombre"].trigger()
    check(QApplication.clipboard().text() == "Light_M31_0.fits", "copia el nombre")
    act["Copiar ruta completa"].trigger()
    check(QApplication.clipboard().text().endswith("Light_M31_0.fits")
          and len(QApplication.clipboard().text()) > 30, "copia la ruta")
    win.mark_selected(False)
    check(idle() and status("Light_M31_0.fits") == "Rechazada", "rechazada a mano")
    check(color(row("Light_M31_0.fits")) == M.BAD_TEXT and not row("Light_M31_0.fits").background(0).style().value,
          "nombre en el rojo del Analizador, sin fondo")
    ha, rej = obj / "light" / "Ha", obj / "rejected"
    check((rej / "Light_M31_0.fits").is_file() and not (ha / "Light_M31_0.fits").exists(), "se mueve a rejected/ al momento")
    check(sorted(p.name for p in ha.iterdir()) == [f"Light_M31_{i}.fits" for i in (1, 2, 3)], "las demás no se tocan")
    check(win.item_for(rej) is not None and win.item_for(rej).foreground(0).color().name() == M.BAD_TEXT,
          "rejected aparece en el árbol")
    check(names()[-1] == "Light_M31_0.fits", f"las rechazadas, al final {names()}")
    select("Light_M31_0.fits")
    menu = win.context_menu_for(win.files, row("Light_M31_0.fits"))
    check(next(a for a in menu.actions() if "Quitar marca" in a.text()).isEnabled(), "se puede quitar la marca")
    win.mark_selected(None)
    check(idle() and status("Light_M31_0.fits") != "Rechazada", "marca quitada")
    check((ha / "Light_M31_0.fits").is_file() and not (rej / "Light_M31_0.fits").exists(), "y vuelve a light/Ha/")
    check(not next(f for f in ops.load_object(obj).frames if f.name == "Light_M31_0.fits").manual, "en el JSON también")

    # nombre repetido en rejected/: no se sobrescribe
    (rej / "Light_M31_1.fits").write_bytes(b"otra cosa")
    select("Light_M31_1.fits")
    win.mark_selected(False)
    check(idle() and (rej / "Light_M31_1.fits").read_bytes() == b"otra cosa"
          and (rej / "Light_M31_1_1.fits").is_file(), "no sobrescribe: se renombra")
    check(not next(f for f in ops.load_object(obj).frames if f.name == "Light_M31_1_1.fits").useful, "el JSON la sigue")
    select("Light_M31_1_1.fits")
    win.mark_selected(True)
    check(idle() and (ha / "Light_M31_1_1.fits").is_file(), "aceptada: vuelve a light/Ha/")
    (rej / "Light_M31_1.fits").unlink()
    select("processed_M31.fits")
    check(not win._selected_frames(), "lo que no es una toma no se marca")

    # ------------------------------------------- refresco con el Analizador abierto #
    win.item_for(obj).setSelected(True)
    scanned = []
    real = L._scan_objects
    L._scan_objects = lambda paths, **kw: scanned.append(list(paths)) or real(paths, **kw)
    real_full = lib.scan_library
    full = []
    lib.scan_library = lambda *a, **kw: full.append(1) or real_full(*a, **kw)
    win.review_selected()
    review = win.review
    check(wait(lambda: not review._busy and len(review.model.frames) == 4), "Analizador abierto")
    review.run_analysis()
    check(wait(lambda: not review._busy and all(f.analyzed or f.error for f in review.model.frames), 120), "análisis")
    wait(lambda: False, 1)
    review.model.set_useful(review.model.frames[0].uid, False, manual=True)
    review._auto_organize()
    check(wait(lambda: win.item_for(obj / "rejected") is not None), "aparece rejected sin cerrar el Analizador")
    idle()
    folder = win.item_for(obj / "rejected")
    check(win.review is review and folder.foreground(0).color().name() == M.BAD_TEXT
          and folder.font(0).bold() and folder.font(0).italic(), "rejected en rojo, negrita y cursiva")
    names = [f.name for f in review.model.frames if not f.useful]
    check(bool(names) and all(color(row(n)) == M.BAD_TEXT for n in names), f"rechazadas en rojo {names}")
    review.close()
    check(wait(lambda: win.review is None) and idle(), "cerrado")
    check(scanned and all(p == [obj] for p in scanned) and not full, "solo se relee ese objeto")
    win.close()


if __name__ == "__main__":
    main()
    print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
    sys.exit(1 if fails else 0)
