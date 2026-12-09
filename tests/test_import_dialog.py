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
from make_fits import make_fits                                 # noqa: E402
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402
from fits_organizer import i18n, importer as im                 # noqa: E402
from fits_organizer.import_dialog import ImportDialog, PAGE_REPORT, PAGE_SUMMARY  # noqa: E402

app = QApplication.instance() or QApplication([])
from fits_organizer.main import apply_dark_theme                # noqa: E402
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
    check(saved.get("import_base") == str(base), f"[{lang}] base recordada")
    txt = dlg.summary_view.toPlainText()
    check("IC342" in txt and "M74" in txt and "_Calibracion" in txt, f"[{lang}] resumen lista objetos y biblioteca")
    check(dlg.btn_go.isEnabled(), f"[{lang}] botón de ejecutar")
    if OUT:
        dlg.grab().save(str(OUT / f"import_summary_{lang}.png"))
    dlg.start_import()
    check(wait(lambda: dlg.pages.currentIndex() == PAGE_REPORT), f"[{lang}] informe")
    check(saved.get("import_action") == "move" and saved.get("import_remember") is True, f"[{lang}] recuerda mover")
    check(not list(S.rglob("*.fits")), f"[{lang}] USB vaciado de FITS (mover)")
    check((base / "IC342" / "Light").is_dir() and len(list((base / "IC342" / "Light").glob("*.fits"))) == 4, f"[{lang}] IC342/Light")
    check(dlg.object_list.count() == 2 and len(dlg.checked_objects()) == 2, f"[{lang}] pregunta qué objetos analizar")
    check(not dlg.chk_organize.isChecked() and dlg.btn_analyze.text() in ("Analizar", "Analyze"), f"[{lang}] solo analizar")
    for i in range(2):
        dlg.object_list.item(i).setCheckState(Qt.Unchecked)
    check(not dlg.btn_analyze.isEnabled(), f"[{lang}] sin marcar ninguno no se analiza")
    dlg.object_list.item(0).setCheckState(Qt.Checked)
    dlg.btn_analyze.click()
    check([p.parent for p in dlg.analyze_paths] == [base] and not dlg.analyze_organize, f"[{lang}] analizar el marcado")

    # modo manual con carpeta suelta
    man = tmp / "manual" / "NGC 1499" / "Light"
    make_fits(man / "a.fit")
    d2 = ImportDialog(None, {"import_base": str(base), "import_action": "move", "import_remember": True},
                      lambda **kw: None, str(tmp), drives_provider=lambda: [])
    check(d2.rb_move.isChecked() and d2.chk_remember.isChecked(), f"[{lang}] elección recordada")
    d2.show()
    d2.load_paths([str(tmp / "manual")])
    check(wait(lambda: d2._scan is not None and d2._scan.items), f"[{lang}] manual: escaneo")
    if OUT:
        d2.grab().save(str(OUT / f"import_manual_{lang}.png"))
    d2.close()
    dlg.close()

    # --- USB genérico + lights sin objeto + ORGANIZAR recordado
    G = tmp / "G"
    make_fits(G / "s" / "Light_M31_300s_0001.fits")
    make_fits(G / "s" / "IMG_0002.fits")
    saved3 = {}
    d3 = ImportDialog(None, {"import_base": str(base)}, lambda **kw: saved3.update(kw), str(tmp), drives_provider=lambda: [G])
    d3.show()
    check(wait(lambda: d3.source_list.count() == 1 and isinstance(d3.source_list.item(0).data(256), im.ImportItem.__class__) or d3.source_list.item(0).data(256) is not None), f"[{lang}] unidad genérica detectada")
    check(wait(lambda: d3._scan is not None), f"[{lang}] escaneo genérico")
    check(d3.btn_next.text() in ("Continuar", "Continue"), f"[{lang}] botón Continuar/Continue")
    check(d3.rb_copy.text() in ("COPIAR ARCHIVOS", "COPY FILES") and d3.rb_move.text() in ("MOVER ARCHIVOS", "MOVE FILES"), f"[{lang}] textos copiar/mover")
    check(d3.rb_copy.toolTip() == "" and d3.rb_move.toolTip() == "", f"[{lang}] sin explicaciones")
    check(d3.chk_organize.text() in ("ORGANIZAR", "ORGANIZE") and not d3.chk_organize.isChecked(), f"[{lang}] ORGANIZE desmarcado por defecto")
    check(len(d3.selected_keys()) == 1, f"[{lang}] lights sin objeto no marcadas hasta escribir nombre")
    noobj = next(d3.tree.topLevelItem(0).child(j) for j in range(d3.tree.topLevelItem(0).childCount())
                 if d3.tree.topLevelItem(0).child(j).data(0, 256) == (im.KIND_LIGHT, None))
    noobj.setText(0, "ic 342")
    check(d3._noobj_name == "IC342" and len(d3.selected_keys()) == 2, f"[{lang}] nombre escrito normalizado y marcado")
    if OUT:
        d3.grab().save(str(OUT / f"import_select_{lang}.png"))
    d3.chk_organize.setChecked(True)
    d3.chk_remember.setChecked(True)
    d3.go_summary()
    check(wait(lambda: d3.pages.currentIndex() == PAGE_SUMMARY), f"[{lang}] resumen genérico")
    check("IC342" in d3.summary_view.toPlainText(), f"[{lang}] resumen con el nombre escrito")
    d3.start_import()
    check(wait(lambda: not d3.isVisible() or d3.pages.currentIndex() == PAGE_REPORT), f"[{lang}] termina")
    check(saved3.get("import_organize") is True, f"[{lang}] ORGANIZE recordado")
    check(wait(lambda: d3.pages.currentIndex() == PAGE_REPORT) and d3.isVisible(), f"[{lang}] pregunta en el informe")
    check([o for o, _p in d3.checked_objects()] == ["IC342", "M31"] and not d3.analyze_paths, f"[{lang}] todos marcados, nada sin pulsar")
    if OUT:
        d3.grab().save(str(OUT / f"import_report_{lang}.png"))
    d3.object_list.item(1).setCheckState(Qt.Unchecked)
    d3.btn_analyze.click()
    check([p.name for p in d3.analyze_paths] == ["IC342"] and d3.analyze_organize, f"[{lang}] solo el marcado")
    d4 = ImportDialog(None, {"import_organize": True, "import_action": "copy", "import_remember": True}, lambda **kw: None, str(tmp),
                      drives_provider=lambda: [])
    check(d4.chk_organize.isChecked(), f"[{lang}] ORGANIZE recordado al reabrir")
    d5 = ImportDialog(None, {"import_organize": True}, lambda **kw: None, str(tmp), drives_provider=lambda: [])
    check(not d5.chk_organize.isChecked(), f"[{lang}] sin «recordar» no se restaura")
    for d in (d4, d5):
        d.close()

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
