"""Biblioteca (library.py + library_dialog.py): carpeta base sintética, cifras por objeto y filtro, calibración,
y comprobación de que no escribe nada. Offscreen.

Uso: python tests/test_library.py <carpeta_app> [carpeta_capturas]
"""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits                         # noqa: E402
from fits_organizer import analysis_cache as ac         # noqa: E402
from fits_organizer import i18n                         # noqa: E402
from fits_organizer import library as lib               # noqa: E402

fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def snapshot(root):
    """Todo lo que hay bajo ``root``: carpetas, y por archivo tamaño, fecha y contenido."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        key = p.relative_to(root).as_posix()
        out[key] = None if p.is_dir() else (p.stat().st_mtime_ns, hashlib.md5(p.read_bytes()).hexdigest())
    return out


def entry(root, path, useful, analyzed=True, manual=False):
    st = path.stat()
    return {"rel_path": path.relative_to(root).as_posix(), "name": path.name, "size": st.st_size,
            "mtime": st.st_mtime, "qhash": ac.quick_hash(path, st.st_size),
            "algo_version": ac.ANALYSIS_VERSION if analyzed else None,
            "metrics": {"fwhm": 3.0, "eccentricity": 0.4, "star_count": 100} if analyzed else None,
            "state": {"useful": useful, "manual": manual, "source": "user" if manual else None, "reasons": []}}


def write_session(root, entries, name="fits_organizer_session.json", fmt=ac.SESSION_FORMAT):
    data = {"format": fmt, "schema": ac.SCHEMA_VERSION, "frames": entries}
    if fmt == ac.SESSION_FORMAT:
        data["session"] = {}
    (root / name).write_text(json.dumps(data), encoding="utf-8")


tmp = Path(tempfile.mkdtemp(prefix="lib_test_", dir=os.environ.get("IMPORT_TMP") or None))
base = tmp / "base"
# M31: dos filtros, dos noches, aceptadas en organized/, una rechazada y una sin analizar
m31 = base / "M31"
a = make_fits(m31 / "organized" / "Ha" / "Light_M31_Ha_1.fits", filt="Ha", date_obs="2026-12-01T05:00:00")
b = make_fits(m31 / "organized" / "Ha" / "Light_M31_Ha_2.fits", filt="Hydrogen-alpha", date_obs="2026-12-02T05:00:00")
c = make_fits(m31 / "rejected" / "Light_M31_Ha_3.fits", filt="Ha", date_obs="2026-12-02T06:00:00")
make_fits(m31 / "Light" / "Light_M31_OIII_1.fits", filt="OIII", exp=120.0, date_obs="2026-12-02T07:00:00")
make_fits(m31 / "Light" / "Dark_suelto.fits", imagetyp="Dark", filt=None)
write_session(m31, [entry(m31, a, True), entry(m31, b, True), entry(m31, c, False)])
# NGC7000: sin JSON → todo sin analizar
make_fits(base / "NGC7000" / "Light" / "Light_NGC7000_1.fits", filt="Ha")
make_fits(base / "NGC7000" / "Light" / "Light_NGC7000_2.fits", filt="Ha")
# IC342: JSON antiguo (fits_analysis.json): se lee sin renombrarlo; marca manual sin métricas
ic = base / "IC342"
d = make_fits(ic / "Light" / "Light_IC342_1.fits", filt="LPRO")
write_session(ic, [entry(ic, d, False, analyzed=False, manual=True)], "fits_analysis.json", ac.LEGACY_FORMAT)
# Carpetas desconocidas / vacías y FITS suelto
(base / "notas").mkdir()
(base / "notas" / "leeme.txt").write_text("x")
(base / "vacia").mkdir()
(base / "rota" / "Light").mkdir(parents=True)
(base / "rota" / "Light" / "mala.fits").write_bytes(b"no soy un fits")
make_fits(base / "suelto.fits")
# Calibración
for kind, batch, n in (("Dark", "2026-12-01_300s_g100_-10C", 3), ("DarkFlat", "2026-12-01_1.5s_g100_-10C", 2),
                       ("Flat", "2026-12-01_Ha", 2), ("Bias", "2026-12-01_0s_g100_-10C", 1)):
    for i in range(n):
        make_fits(base / "_Calibracion" / kind / batch / f"{kind}_{i}.fits", imagetyp=kind)
(base / "_Importaciones").mkdir()

before = snapshot(base)
seen = []
scan = lib.scan_library(base, progress=lambda d_, t, m: seen.append((d_, t)))
objs = {o.name: o for o in scan.objects}
check(sorted(objs) == ["IC342", "M31", "NGC7000", "rota"], f"objetos {sorted(objs)}")
o = objs["M31"]
check((o.total.frames, o.total.accepted, o.total.rejected, o.total.unanalyzed) == (4, 2, 1, 1),
      f"M31 estados {o.total}")
check(sorted(o.filters) == ["Ha", "OIII"] and o.filters["Ha"].frames == 3, f"filtros (alias unidos) {sorted(o.filters)}")
check(o.total.seconds == 1020 and o.filters["Ha"].seconds == 900 and o.total.accepted_seconds == 600, "integración")
check(len(o.total.nights) == 2 and o.calibration_inside == 1, f"noches {sorted(o.total.nights)} y dark suelto")
check((objs["NGC7000"].total.unanalyzed, objs["NGC7000"].has_session) == (2, False), "sin JSON → sin analizar")
check((objs["IC342"].total.rejected, objs["IC342"].has_session) == (1, True), "JSON antiguo leído")
check(objs["rota"].total.rejected == 1, "FITS ilegible cuenta como rechazada")
check(sorted(scan.other_folders) == ["notas", "vacia"] and scan.loose_files == 1 and not scan.errors,
      f"otras carpetas {scan.other_folders}, sueltos {scan.loose_files}, errores {scan.errors}")
got = {(b_.kind, b_.name): b_.files for b_ in scan.calibration}
check(len(got) == 4 and got[("DarkFlat", "2026-12-01_1.5s_g100_-10C")] == 2 and sum(got.values()) == 8,
      f"calibración {got}")
check(seen and seen[-1][0] == seen[-1][1], "progreso llega al final")
check(snapshot(base) == before, "el escaneo no escribe, mueve ni crea nada")
check(lib.scan_library(base, cancelled=lambda: True).cancelled, "cancelable")
check(lib.scan_library(tmp / "no_existe").errors, "base inexistente → error, sin excepción")
check((lib.format_duration(0), lib.format_duration(45), lib.format_duration(600), lib.format_duration(9300))
      == ("—", "45 s", "10 min", "2 h 35 min"), "duraciones")

# ------------------------------------------------------------------ vista #
from PySide6.QtWidgets import QApplication              # noqa: E402

app = QApplication.instance() or QApplication([])
from fits_organizer.main import apply_dark_theme        # noqa: E402
from fits_organizer.library_dialog import LibraryDialog  # noqa: E402

apply_dark_theme(app)


def wait(cond, secs=30):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents()
        time.sleep(0.01)
    return cond()


for lang in ("es", "en"):
    i18n.set_language(lang)
    dlg = LibraryDialog(None, str(base))
    dlg.show()
    check(wait(lambda: dlg.scan is not None), f"[{lang}] escaneo en hilo")
    objects, calib = dlg.tree.topLevelItem(0), dlg.tree.topLevelItem(1)
    check(objects.childCount() == 4 and calib.childCount() == 4, f"[{lang}] árbol de objetos y calibración")
    check(dlg.windowTitle() == ("Biblioteca" if lang == "es" else "Library"), f"[{lang}] título")
    check(not dlg.btn_open.isEnabled(), f"[{lang}] sin selección no se puede abrir")
    dlg.tree.setCurrentItem(calib.child(0))
    check(not dlg.btn_open.isEnabled(), f"[{lang}] la calibración no se abre en el visor")
    row = next(objects.child(i) for i in range(objects.childCount()) if objects.child(i).text(0) == "M31")
    dlg.tree.setCurrentItem(row.child(0))
    check(dlg.btn_open.isEnabled(), f"[{lang}] fila de filtro seleccionada → abrir")
    if OUT:
        app.processEvents()
        dlg.grab().save(str(OUT / f"library_{lang}.png"))
    dlg.btn_open.click()
    check(dlg.open_path == m31 and not dlg.isVisible(), f"[{lang}] «abrir en el visor» devuelve la carpeta del objeto")

d2 = LibraryDialog(None, "")
check(d2.base is None and not d2.btn_rescan.isEnabled(), "sin carpeta base: pide elegirla")
d2.close()
d3 = LibraryDialog(None, str(base))
d3.reject()                                            # cerrar en pleno escaneo
check(d3._worker is None, "cerrar durante el escaneo cancela el hilo")
check(snapshot(base) == before, "la vista tampoco escribe nada")

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
