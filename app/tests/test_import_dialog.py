"""Prueba offscreen del diálogo Importar (es/en) con carpetas sintéticas; guarda capturas.

Uso: QT_QPA_PLATFORM=offscreen python tests/test_import_dialog.py <carpeta_app> [carpeta_capturas]
"""
import os
import sys
import tempfile
import time
from datetime import timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from functools import partial                                    # noqa: E402
from make_fits import make_fits as _make_fits                   # noqa: E402
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402
from astro_library import catalog as cat, i18n, importer as im   # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library.import_dialog import ImportDialog, PAGE_REPORT, PAGE_SUMMARY  # noqa: E402

make_fits = partial(_make_fits, FOCALLEN=854)
app = QApplication.instance() or QApplication([])
from astro_library.main import apply_dark_theme                # noqa: E402
apply_dark_theme(app)
fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def wait(cond, secs=15):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


for lang in ("es", "en"):
    i18n.set_language(lang)
    tmp = Path(tempfile.mkdtemp(prefix="demo_", dir=os.environ.get("IMPORT_TMP") or None))
    usb, base = tmp / "F", tmp / "base"
    base.mkdir()
    cat.Catalog(base).add_telescope("T854", 854)
    S = usb / "StellaVita"
    for i in range(4):
        make_fits(S / "sequence" / "IC_342" / "Light" / f"Light_IC_342_2026120{i}_051512_a.fits", date_obs=f"2026-12-0{i + 1}T11:00:00")
    for i in range(2):
        make_fits(S / "sequence" / "M_74" / "Light" / f"Light_M_74_2026120{i}_051512_a.fits", date_obs="2026-12-05T11:00:00")
    make_fits(S / "flatassistant" / "S1" / "Flat_1.fits", imagetyp="Flat", filt="ANTRGB", naxis=(2064, 1386))
    make_fits(S / "sequence" / "Darks" / "Dark_1.fits", imagetyp="Dark", filt=None)
    saved = {}
    dlg = ImportDialog(None, {}, lambda **kw: saved.update(kw), str(tmp), drives_provider=lambda: [usb])
    dlg.show()
    check(wait(lambda: dlg.source_list.count() == 1 and dlg.source_list.item(0).data(256) is not None), f"[{lang}] unidad detectada")
    check(wait(lambda: dlg._scan is not None), f"[{lang}] escaneo automático al ser única")
    check(not hasattr(dlg, "base_edit") and not dlg.btn_next.isEnabled(), f"[{lang}] sin campo de carpeta base")
    dlg.set_base(base)
    check(dlg.btn_next.isEnabled(), f"[{lang}] con la base elegida se continúa")
    if OUT:
        OUT.mkdir(parents=True, exist_ok=True)
        dlg.grab().save(str(OUT / f"import_select_{lang}.png"))
    dlg.rb_move.setChecked(True)
    dlg.chk_remember.setChecked(True)
    dlg.go_summary()
    check(wait(lambda: dlg.pages.currentIndex() == PAGE_SUMMARY), f"[{lang}] resumen")
    check(saved.get("library_base") == str(base), f"[{lang}] librería recordada")
    txt, detail = dlg.summary_label.text(), dlg.detail_label.text()
    check("IC342" in txt and "M74" in txt and "00_MASTER_CALIBRATION" not in txt and "00_MASTER_CALIBRATION" in detail
          and "Session_" in detail and dlg.detail_label.isHidden(), f"[{lang}] resumen de una línea y detalle plegado")
    box = next(iter(dlg.session_boxes.values()))
    check(len(dlg.session_boxes) == 1 and box.rb_new.isChecked() and box.name_edit.text() == "T854"
          and len(box.prefix.text()) == len("Session_MMDD_") and not box.recent, f"[{lang}] sin sesiones: nueva, con el telescopio")
    check(len(dlg.train_combos) == 1 and next(iter(dlg.train_combos.values())).currentData() == "T854",
          f"[{lang}] tubo propuesto por FOCALLEN, confirmable")
    check(dlg.btn_go.isEnabled(), f"[{lang}] botón de ejecutar")
    for _ in range(5):
        app.processEvents()          # los controles de confirmación se muestran en el siguiente ciclo
    if OUT:
        dlg.grab().save(str(OUT / f"import_summary_{lang}.png"))
    dlg.start_import()
    check(wait(lambda: dlg.pages.currentIndex() == PAGE_REPORT), f"[{lang}] informe")
    check(saved.get("import_action") == "move" and saved.get("import_remember") is True, f"[{lang}] recuerda mover")
    check(not list(S.rglob("*.fits")), f"[{lang}] USB vaciado de FITS (mover)")
    lights = list(base.glob("*/*/Session_*/IC342/light/*/*.fits"))
    check(len(lights) == 4, f"[{lang}] IC342/light/<filtro>")
    check(not hasattr(dlg, "object_list") and not hasattr(dlg, "chk_organize"), f"[{lang}] sin preguntar qué analizar")
    dlg.btn_close.click()

    # modo manual con carpeta suelta
    man = tmp / "manual" / "NGC 1499" / "Light"
    make_fits(man / "a.fit")
    d2 = ImportDialog(None, {"library_base": str(base), "import_action": "move", "import_remember": True},
                      lambda **kw: None, str(tmp), drives_provider=lambda: [])
    check(d2.rb_move.isChecked() and d2.chk_remember.isChecked(), f"[{lang}] elección recordada")
    d2.show()
    d2.load_paths([str(tmp / "manual")])
    check(wait(lambda: d2._scan is not None and d2._scan.items), f"[{lang}] manual: escaneo")
    if OUT:
        d2.grab().save(str(OUT / f"import_manual_{lang}.png"))
    d2.close()
    dlg.close()

    # --- USB genérico: lights sin objeto, sin FOCALLEN ni INSTRUME (el tubo hay que elegirlo)
    G = tmp / "G"
    _make_fits(G / "s" / "Light_M31_300s_0001.fits")
    _make_fits(G / "s" / "IMG_0002.fits")
    d3 = ImportDialog(None, {"library_base": str(base)}, lambda **kw: None, str(tmp), drives_provider=lambda: [G])
    d3.show()
    check(wait(lambda: d3.source_list.count() == 1 and d3.source_list.item(0).data(256) is not None), f"[{lang}] unidad genérica detectada")
    check(wait(lambda: d3._scan is not None), f"[{lang}] escaneo genérico")
    check(d3.btn_next.text() in ("Continuar", "Continue"), f"[{lang}] botón Continuar/Continue")
    check(d3.rb_copy.text() in ("COPIAR ARCHIVOS", "COPY FILES") and d3.rb_move.text() in ("MOVER ARCHIVOS", "MOVE FILES"), f"[{lang}] textos copiar/mover")
    check(d3.rb_copy.toolTip() == "" and d3.rb_move.toolTip() == "", f"[{lang}] sin explicaciones")
    check(len(d3.selected_keys()) == 1, f"[{lang}] lights sin objeto no marcadas hasta escribir nombre")
    noobj = next(d3.tree.topLevelItem(0).child(j) for j in range(d3.tree.topLevelItem(0).childCount())
                 if d3.tree.topLevelItem(0).child(j).data(0, 256) == (im.KIND_LIGHT, None))
    noobj.setText(0, "ic 342")
    check(d3._noobj_name == "IC342" and len(d3.selected_keys()) == 2, f"[{lang}] nombre escrito normalizado y marcado")
    d3.go_summary()
    check(wait(lambda: d3.pages.currentIndex() == PAGE_SUMMARY and d3.train_combos), f"[{lang}] resumen genérico")
    check(not d3.btn_go.isEnabled(), f"[{lang}] sin tubo no se importa")
    for ui in d3.session_boxes.values():          # con sesiones de ese año, el telescopio sale al elegir «Crear nueva»
        if not ui.rb_new.isChecked():
            ui.rb_new.click()
    check(wait(lambda: d3._worker is None), f"[{lang}] crear nueva sesión")
    for _ in range(5):
        app.processEvents()
    check(all(w.isVisible() for w in d3.train_combos.values()), f"[{lang}] controles de confirmación visibles")
    tel = next(iter(d3.train_combos.values()))
    tel.setCurrentIndex(tel.findData("T854"))
    tel.activated.emit(tel.currentIndex())
    check(wait(lambda: d3.btn_go.isEnabled()), f"[{lang}] con el tubo elegido se puede importar")
    check("IC342" in d3.summary_label.text(), f"[{lang}] resumen con el nombre escrito")
    for _ in range(5):
        app.processEvents()          # los controles de confirmación se muestran en el siguiente ciclo
    if OUT:
        d3.grab().save(str(OUT / f"import_confirm_{lang}.png"))
    d3.start_import()
    check(wait(lambda: d3.pages.currentIndex() == PAGE_REPORT), f"[{lang}] termina")
    check("IC342" in d3.report_view.toPlainText() and "M31" in d3.report_view.toPlainText(), f"[{lang}] informe con objetos")
    if OUT:
        d3.grab().save(str(OUT / f"import_report_{lang}.png"))
    d3.close()

# --- el telescopio elegido tiene otra focal que la de los archivos: se guardan los dos datos, sin mezclarlos
i18n.set_language("es")
tmp = Path(tempfile.mkdtemp(prefix="focal_", dir=os.environ.get("IMPORT_TMP") or None))
base, src = tmp / "base", tmp / "usb"
base.mkdir()
cat.Catalog(base).add_telescope("SVBONY – SV550 122mm", 677)
make_fits(src / "sequence" / "M_31" / "Light" / "Light_M_31_1.fits", FOCALLEN=860, INSTRUME="ATR2600C",
          date_obs="2026-12-01T22:00:00")
d4 = ImportDialog(None, {"library_base": str(base)}, lambda **kw: None, str(tmp), drives_provider=lambda: [])
d4.show()
d4.load_paths([str(src)])
check(wait(lambda: d4._worker is None and d4._scan is not None), "focal distinta: escaneo")
d4.go_summary()
check(wait(lambda: d4._worker is None and d4.train_combos), "focal distinta: resumen")
camera, tel = next(iter(d4.train_combos.items()))
texts = [tel.itemText(i) for i in range(tel.count())]
check("SVBONY – SV550 122mm" in texts and not any("677" in t for t in texts), f"opciones sin focal {texts}")
label = tel.parentWidget().layout().labelForField(tel).text()
check("(860 mm)" in label, f"la etiqueta muestra la focal de los archivos: {label}")
tel.setCurrentIndex(tel.findText("SVBONY – SV550 122mm"))
tel.activated.emit(tel.currentIndex())
check(wait(lambda: d4._worker is None and d4.btn_go.isEnabled()), "focal distinta: se puede importar")
name = next(iter(d4.session_boxes.values())).name_edit.text()
d4.start_import()
check(wait(lambda: d4.pages.currentIndex() == PAGE_REPORT), "focal distinta: importado")
c = cat.Catalog(base)
slug = next(t.slug for t in c.telescopes())
check(name and list(c.session_scopes().values()) == [slug], f"se guarda el telescopio elegido ({name})")
check(c.remembered(camera, 860) == (slug, None) and c.remembered(camera, 677) is None, "y la focal detectada, aparte")
check([t.focal_mm for t in c.telescopes()] == [677] and [s.focal for s in cat.find_sessions(base)] == [860],
      "ninguna focal pisa a la otra")
d4.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
