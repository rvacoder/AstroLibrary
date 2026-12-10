"""Importar y «Deimportar» (import_log.py), copiar y mover, con FITS sintéticos en una carpeta temporal. Sin Qt.

Uso: python tests/test_import_undo.py <carpeta_app>
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from functools import partial                                    # noqa: E402
from make_fits import make_fits as _make_fits                     # noqa: E402
from fits_organizer import catalog as cat, import_log as il, importer as im   # noqa: E402

make_fits = partial(_make_fits, FOCALLEN=854)


def library(path: Path) -> Path:
    path.mkdir()
    cat.Catalog(path).add_telescope("T854", 854)
    return path


def obj_dir(base: Path, name: str) -> Path:
    return next(base.glob(f"*/*/Session_*/{name}"))


def c60_lights(base: Path) -> list:
    return sorted((obj_dir(base, "C60") / "light" / "LPRO").glob("*.fits"))

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def state(root: Path, skip=(il.LOG_DIR, cat.bk.CATALOG_DIR)) -> dict:
    """{ruta relativa: (sha1, mtime_ns)} de archivos y {ruta/: None} de carpetas."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if rel.split("/")[0] in skip:
            continue
        out[rel if p.is_file() else rel + "/"] = \
            (hashlib.sha1(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) if p.is_file() else None
    return out


def make_usb(root: Path) -> Path:
    s = root / "StellaVita"
    for i in range(4):
        make_fits(s / "sequence" / "C_60" / "Light" / f"Light_C_60_{i}.fits", extra_bytes=80 * i)
        make_fits(s / "sequence" / "M_74" / "Light" / f"Light_M_74_{i}.fits")
    for i in range(3):
        make_fits(s / "flatassistant" / "ManualFlatPanel_1" / f"Flat_{i}.fits", imagetyp="Flat", exp=1.0)
    (s / "sequence" / "C_60" / "notes.txt").write_text("log")
    return root


def run_import(usb: Path, base: Path, move: bool):
    src = im.recognize_source(usb)[0]
    scan = im.scan_source(src)
    plan = im.build_plan(scan.items, base, move, scan=scan, source=src)
    journal = il.ImportJournal()
    rep = im.execute_plan(plan, journal=journal)
    return rep, journal


def fake_organize(obj: Path):
    """Lo que dejan el análisis y «Preparar para APP»: tomas movidas y el JSON de sesión."""
    lights = sorted((obj / "light" / "LPRO").glob("*.fits"))
    frames = []
    for i, p in enumerate(lights):
        dest = obj / ("rejected" if i == 0 else "all" if i == 1 else "light/LPRO") / p.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest))
        frames.append({"rel_path": dest.relative_to(obj).as_posix(), "name": p.name})
    return frames


def write_session(obj: Path, frames: list):
    (obj / "fits_organizer_session.json").write_text(
        json.dumps({"format": "fits-organizer-session", "session": {}, "frames": frames}), encoding="utf-8")


for move in (False, True):
    tag = "mover" if move else "copiar"
    tmp = Path(tempfile.mkdtemp(prefix="undo_test_"))
    usb, base = make_usb(tmp / "F"), library(tmp / "base")
    # Objeto que ya existía en la librería, con una toma propia y su sesión de análisis
    make_fits(tmp / "antes" / "StellaVita" / "sequence" / "M_74" / "Light" / "Light_M_74_old.fits", extra_bytes=800)
    src_old = im.recognize_source(tmp / "antes")[0]
    im.execute_plan(im.build_plan(im.scan_source(src_old).items, base, False))
    m74 = obj_dir(base, "M74")
    write_session(m74, [{"rel_path": "light/LPRO/Light_M_74_old.fits", "name": "Light_M_74_old.fits"}])
    usb0, base0 = state(usb), state(base)

    rep, journal = run_import(usb, base, move)
    check(rep.copied == 11 and not rep.errors, f"[{tag}] importa 11 archivos ({rep.copied}, {rep.errors[:2]})")
    record = il.last_import(base)
    check(record == journal.path and record is not None, f"[{tag}] hay registro")
    data = il.read_log(record)
    check(data["action"] == ("move" if move else "copy") and len(data["files"]) == 11
          and data["status"] == il.ST_DONE, f"[{tag}] registro completo")
    check((state(usb) == usb0) != move, f"[{tag}] origen " + ("vaciado" if move else "intacto"))

    # análisis + organizar de lo importado (y de la toma antigua de M74)
    c60 = obj_dir(base, "C60")
    write_session(c60, fake_organize(c60))
    write_session(m74, fake_organize(m74))
    after_org = state(base)

    plan = il.plan_undo(record)
    check(not plan.blockers and plan.files == 11 and not plan.problems,
          f"[{tag}] plan de deshacer: {plan.files} {plan.blockers} {plan.problems}")
    check(state(base) == after_org, f"[{tag}] planificar no toca nada")

    res = il.undo_import(record)
    check(not res.errors and res.deleted == 11, f"[{tag}] deshace sin errores ({res.deleted}, {res.errors[:3]})")
    check(res.restored == (11 if move else 0), f"[{tag}] devueltos {res.restored}")
    check(state(usb) == usb0, f"[{tag}] origen idéntico (hash y fecha)")
    now = state(base)
    sess = (m74 / "fits_organizer_session.json").relative_to(base).as_posix()
    check({k: v for k, v in now.items() if k != sess} == {k: v for k, v in base0.items() if k != sess},
          f"[{tag}] base como antes: sobra {sorted(set(now) - set(base0))}, falta {sorted(set(base0) - set(now))}")
    kept = json.loads((base / sess).read_text(encoding="utf-8"))["frames"]
    check([e["rel_path"] for e in kept] == ["light/LPRO/Light_M_74_old.fits"], f"[{tag}] sesión solo con la toma antigua")
    check(il.read_log(record)["status"] == il.ST_UNDONE and il.last_import(base) is None, f"[{tag}] queda anotado")
    shutil.rmtree(tmp)

# --- seguridad -------------------------------------------------------------
tmp = Path(tempfile.mkdtemp(prefix="undo_safe_"))
usb, base = make_usb(tmp / "F"), library(tmp / "base")
run_import(usb, base, False)
record = il.last_import(base)
lights = c60_lights(base)
make_fits(lights[0], filt="Ha", extra_bytes=1600)                    # cambiada después
mine = make_fits(lights[0].parent / "mine.fits")             # creada por el usuario
(usb / "StellaVita" / "sequence" / "C_60" / "Light" / lights[1].name).unlink()   # ya no está en el origen
res = il.undo_import(record)
check(lights[0].exists() and mine.exists() and lights[1].exists(), "no borra lo cambiado, lo del usuario ni la única copia")
check(res.deleted == 9 and len(res.errors) == 2, f"avisa de los dos conservados ({res.deleted}, {res.errors})")
check(il.read_log(record)["status"] == il.ST_PARTIAL, "queda como parcial")
shutil.rmtree(tmp)

# mover: sin la unidad no se hace nada; con el nombre ocupado no se sobrescribe
tmp = Path(tempfile.mkdtemp(prefix="undo_safe2_"))
usb, base = make_usb(tmp / "F"), library(tmp / "base")
run_import(usb, base, True)
record = il.last_import(base)
before = state(base)
os.rename(usb, tmp / "desconectado")
res = il.undo_import(record)
check(res.errors and not res.deleted and state(base) == before, "sin el origen: avisa y no toca nada")
os.rename(tmp / "desconectado", usb)
busy = usb / "StellaVita" / "sequence" / "C_60" / "Light" / "Light_C_60_2.fits"
make_fits(busy, filt="OIII", extra_bytes=2400)
other = busy.read_bytes()
res = il.undo_import(record)
check(busy.read_bytes() == other and (obj_dir(base, "C60") / "light" / "LPRO" / busy.name).exists(), "nombre ocupado: no sobrescribe ni borra")
check(res.restored == 10 and res.deleted == 10 and len(res.errors) == 1, f"el resto vuelve ({res.restored}, {res.deleted}, {res.errors})")
shutil.rmtree(tmp)

# nada escrito → no queda registro
tmp = Path(tempfile.mkdtemp(prefix="undo_none_"))
usb, base = make_usb(tmp / "F"), library(tmp / "base")
run_import(usb, base, False)
first = il.last_import(base)
run_import(usb, base, False)                     # todo repetido: se salta
check(il.last_import(base) == first and len(list((base / il.LOG_DIR).glob("*.json"))) == 1, "importar nada no crea registro")
shutil.rmtree(tmp)

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
