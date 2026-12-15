"""Pruebas del núcleo de importación (importer.py) con carpetas sintéticas que imitan ASIAIR y Stellavita.

Sin Qt. Todo se crea en una carpeta temporal (nunca se toca ninguna unidad ni toma real).
Uso: python tests/test_import.py <carpeta_app>
"""
import errno
import os
import sys
import tempfile
from datetime import timedelta, timezone
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from functools import partial                       # noqa: E402
from make_fits import make_fits as _make_fits        # noqa: E402
from astro_library import catalog as cat, importer as im   # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702

make_fits = partial(_make_fits, FOCALLEN=854)


def library(path):
    """Carpeta de librería con un telescopio dado de alta (así el plan no pregunta)."""
    path.mkdir(exist_ok=True)
    cat.Catalog(path).add_telescope("T854", 854)
    return path

TZ = timezone(timedelta(hours=-6))
fails = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


tmp = Path(tempfile.mkdtemp(prefix="imp_test_"))
usb_s, usb_a, base = tmp / "F", tmp / "E", tmp / "base"
for d in (usb_s, usb_a):
    d.mkdir()
library(base)

# ---- Stellavita: sequence/<Obj>/Light, flatassistant/<sesión>/Flat_*, Darks, thin/ ignorado
S = usb_s / "StellaVita"
for i in range(3):
    make_fits(S / "sequence" / "C_60" / "Light" / f"Light_C_60_20261209_05{i}512_#0001_000{i}_LPRO_300.0s_Gain100.fits",
              date_obs=f"2026-12-09T11:1{i}:11")
make_fits(S / "sequence" / "M_74" / "Light" / "Light_M_74_20261208_230000_#0001_0001_LPRO_300.0s.fits",
          date_obs="2026-12-09T05:00:00")                     # 23:00 local del 8 → noche 8-dic
for i in range(2):
    make_fits(S / "flatassistant" / "TwilightFlats_20261102_083232" / f"Flat_x_{i}.fits", imagetyp="Flat",
              date_obs="2026-11-02T14:09:37", exp=0.27, filt="ANTRGB", naxis=(2064, 1386))
make_fits(S / "sequence" / "Darks" / "Dark_300s_0001.fits", imagetyp="Dark", filt=None)
make_fits(S / "thin" / "sequence" / "x" / "Light" / "thumb.fits")
(S / "thin" / "a.jpg").parent.mkdir(parents=True, exist_ok=True)
(S / "sequence" / "C_60" / "Light" / "notes.txt").write_text("x")

# ---- ASIAIR: Autorun/Light/<Obj>, Plan/<plan>/Light/<Obj>, Autorun/Dark, log, Preview
A = usb_a / "ASIAIR"
for i in range(2):
    make_fits(A / "Autorun" / "Light" / "IC 342" / f"Light_IC342_300.0s_Bin1_gain100_20261207-2200{i}0_-10.0C_000{i}.fit",
              filt="Ha", creator="ZWO ASIAIR", date_obs=f"2026-12-08T04:0{i}:00")
make_fits(A / "Plan" / "MiPlan" / "Light" / "NGC 7000" / "Light_NGC7000_300.0s_x.fit", filt="Ha", creator="ZWO ASIAIR")
make_fits(A / "Autorun" / "Dark" / "Dark_300.0s_Bin1_gain100_-10.0C_0001.fit", imagetyp="Dark", filt=None,
          creator="ZWO ASIAIR")
(A / "log").mkdir()
(A / "log" / "Autorun_Log.txt").write_text("log")
make_fits(A / "Preview" / "p.fit")
make_fits(A / "Live" / "l.fit")

# --- Normalización de nombres
n = im.normalize_object
check(n("IC342") == n("IC_342") == n("IC 342") == "IC342", "IC342 = IC_342 = IC 342")
check(n("M_74") == n("M 74") == n("m74") == "M74", "M_74 = M 74 = m74")

# --- Ángulo de rotación: nunca forma parte del objeto
REAL = "Light_M 41_87deg_300.0s_Bin1_OPTQ_20260121-013527_0007.fit"
for angle in ("87deg", "-12.5deg", "0deg", "12,5deg", "+3DEG"):
    name = REAL.replace("87deg", angle)
    check(im.classify_path(["Autorun", "Light"], name)[1] == "M41", f"{angle}: ASIAIR plano -> M41")
    check(im.classify_path(["x"], name)[1] == "M41", f"{angle}: sin carpeta Light -> M41")
    check(im.object_from_filename(name) == "M41", f"{angle}: unidad genérica -> M41")
    check(im.classify_path(["Light", f"M 41_{angle}"], name)[1] == "M41", f"{angle}: carpeta del objeto -> M41")
    check(im.object_from_folders([f"M 41_{angle}"]) == "M41", f"{angle}: carpeta contenedora -> M41")
    rose = f"Light_Rosette Nebula_{angle}_300.0s_Bin1_20260121-013527_0007.fit"
    check(im.classify_path(["x"], rose)[1] == "Rosette Nebula", f"{angle}: objeto con espacios (ASIAIR)")
    check(im.object_from_filename(rose) == "Rosette Nebula", f"{angle}: objeto con espacios (genérico)")
check(n("M 41 87deg") == "M41", "ángulo separado por espacio (OBJECT del encabezado)")
check(n("Sh2-155_-90deg") == n("Sh2-155"), "catálogo con guion + ángulo negativo")
check(im.classify_path(["x"], REAL.replace("_87deg", ""))[1] == "M41", "sin deg: igual que antes")
check(n("Degas 87") == "Degas 87", "«deg» dentro de una palabra no se toca")
with tempfile.TemporaryDirectory() as t:
    (Path(t) / "M 41_87deg").mkdir()
    check(im.resolve_object_dir(Path(t), "M41") == Path(t) / "M41", "no reutiliza una carpeta con ángulo")
check(n("Sh2_101") == "Sh2-101" and n("NGC 7000") == "NGC7000" and n("C_60") == "C60", "otros catálogos")
check(n("Nebulosa Norteamérica") == "Nebulosa Norteamérica", "nombre libre se conserva")
check(n("a/b..") == "a_b", "saneo de separadores")

# --- Nombres de lotes de calibración
_it = im.ImportItem(Path("x.fits"), 1, "Dark", None, "2026-12-01", exp=300.0, gain=100, temp=-9.6)
check(im.calib_folder(_it) == "2026-12-01_300s_g100_-10C", f"carpeta de darks {im.calib_folder(_it)}")

# --- Noche
check(im.night_of("2026-12-09T11:10:11", "", None, TZ) == "2026-12-08", "noche: 05:10 local → noche del 8")
check(im.night_of("2026-12-09T05:00:00", "", None, TZ) == "2026-12-08", "noche: 23:00 local del 8")
check(im.night_of("2026-12-09T23:30:00", "", None, TZ) == "2026-12-09", "noche: 17:30 local del 9")
check(im.night_of(None, "Light_x_20261209_051512_.fits", None, TZ) == "2026-12-08", "noche por nombre")

# --- Reconocimiento
src_s = im.recognize_source(usb_s)
src_a = im.recognize_source(usb_a)
check(len(src_s) == 1 and src_s[0].kind == im.SRC_STELLAVITA, "reconoce Stellavita")
check(len(src_a) == 1 and src_a[0].kind == im.SRC_ASIAIR, "reconoce ASIAIR")
check(im.recognize_source(tmp / "base") == [], "carpeta cualquiera no se reconoce")

# --- Escaneo
rs = im.scan_source(src_s[0], tz=TZ)
objs = {(i.kind, i.obj) for i in rs.items}
check(("Light", "C60") in objs and ("Light", "M74") in objs, f"Stellavita: objetos {sorted(objs, key=str)}")
check(sum(1 for i in rs.items if i.kind == "Flat") == 2, "Stellavita: 2 flats")
check(sum(1 for i in rs.items if i.kind == "Dark") == 1, "Stellavita: carpeta Darks no es objeto")
check(not any("thumb" in i.name for i in rs.items), "Stellavita: thin/ ignorado")
check(all(i.obj != "Darks" for i in rs.items), "Darks no es un objeto")
m74 = [i for i in rs.items if i.obj == "M74"][0]
check(m74.night == "2026-12-08" or m74.night == "2026-12-08", "noche de la toma de M74")
ra = im.scan_source(src_a[0], tz=TZ)
objs_a = {(i.kind, i.obj) for i in ra.items}
check(("Light", "IC342") in objs_a and ("Light", "NGC7000") in objs_a, f"ASIAIR objetos {sorted(objs_a, key=str)}")
check(all(i.obj != "MiPlan" for i in ra.items), "el plan no es objeto")
check(not any(i.name in ("p.fit", "l.fit") for i in ra.items), "Preview/Live ignorados")
check(any(i.kind == "Dark" for i in ra.items), "ASIAIR: darks en Autorun/Dark")
check(im.creator_mismatch(src_a[0], ra.creators) is None, "CREATOR ASIAIR coincide")
check(im.creator_mismatch(src_a[0], rs.creators) is not None, "CREATOR distinto → aviso")

# --- Darks de flats: tipo propio, no son darks
k = im.kind_from_imagetyp
check(all(k(v) == "DarkFlat" for v in ("Dark Flat", "DarkFlat", "FlatDark", "Flat Dark", "dark_flat", "FLAT-DARK")),
      "IMAGETYP de dark flat → DarkFlat")
check(k("Dark Frame") == "Dark" and k("Flat Field") == "Flat" and k("Master DarkFlat") is None, "Dark y Flat no cambian")
cp = im.classify_path
check(all(cp([], n)[0] == "DarkFlat" for n in ("DarkFlat_1s_0001.fits", "FlatDark_1.fit", "Dark_Flat_1.fit",
                                               "Flat-Darks_2.fit", "darkflats 3.fit")), "prefijo del nombre → DarkFlat")
check(all(cp([d], "x.fit")[0] == "DarkFlat" for d in ("DarkFlat", "DarkFlats", "Flat Darks", "dark_flat")),
      "carpeta → DarkFlat")
check(cp(["Dark"], "DarkFlat_1.fit")[0] == "DarkFlat" and cp(["flatassistant", "s"], "DarkFlat_1.fit")[0] == "DarkFlat"
      and cp(["Dark"], "Dark_1.fit")[0] == "Dark" and cp([], "Flat_1.fit")[0] == "Flat", "el nombre DarkFlat gana a la carpeta")
check(cp(["sequence", "M31", "Light"], "DarkFlat_M31.fit")[0] == "Light", "dentro de Light/ sigue siendo light por carpeta")
dfd = tmp / "df"
make_fits(dfd / "a" / "x1.fit", imagetyp="Dark Flat", exp=1.5, filt=None)
make_fits(dfd / "a" / "DarkFlat_2.fit", imagetyp="Dark", exp=1.5, filt=None)          # la cámara escribe «Dark»
make_fits(dfd / "FlatDarks" / "x3.fit", imagetyp="Flat", exp=1.5, filt=None)
make_fits(dfd / "a" / "Dark_4.fit", imagetyp="Dark", exp=300.0, filt=None)
rd = im.scan_paths([dfd], tz=TZ)
check(sorted(i.kind for i in rd.items) == ["Dark", "DarkFlat", "DarkFlat", "DarkFlat"], f"escaneo {[i.kind for i in rd.items]}")
dfb = library(tmp / "base_df")
pd_ = im.build_plan(rd.items, dfb, move=False)
rd_rep = im.execute_plan(pd_)
check(rd_rep.copied == 4 and len(list(dfb.glob("*/*/Session_*/DarkFlats/*.fit"))) == 3
      and len(list(dfb.glob("*/00_MASTER_CALIBRATION/*/Darks/*.fit"))) == 1, "DarkFlats a la sesión, Darks a maestra")
check([g.kind for g in im.summarize(rd.items)] == ["Dark", "DarkFlat"], "grupo propio en el resumen")

# --- Plan y ejecución (copiar)
all_items = rs.items + ra.items
plan = im.build_plan(all_items, base, move=False, scan=rs)
check(plan.ok, f"plan válido {plan.blockers}")
check(len(plan.to_write) == len(all_items), "todo por copiar la primera vez")
codes = {w.code for w in plan.warnings}
check("missing_flats" in codes, "avisa flats que faltan (Ha / LPRO)")
check("naxis" in codes, "avisa NAXIS distintos (flats 2064x1386 vs lights 64x48)")
check(all(str(e.dest).startswith(str(base)) for e in plan.entries), "todos los destinos dentro de la base")
before = {p: p.stat().st_size for p in tmp.rglob("*") if p.is_file() and base not in p.parents}
rep = im.execute_plan(plan)
check(rep.copied == len(all_items) and not rep.errors, f"copiados {rep.copied}, errores {rep.errors}")
check(any(base.glob("*/*/Session_*/C60/light/LPRO/*.fits")) and any(base.glob("*/*/Session_*/IC342/light/Ha/*.fit")),
      "<cámara>/<año>/Session_*/<Objeto>/light/<filtro>")
check(any(base.glob("*/00_MASTER_CALIBRATION/*/Darks/*")), "Darks en la calibración maestra")
check(any(base.glob("*/*/Session_*/Flats/*.fits")), "flats en la sesión")
check(not list(base.rglob("*.part")), "sin .part huérfanos")
after = {p: p.stat().st_size for p in tmp.rglob("*") if p.is_file() and base not in p.parents}
check(before == after, "copiar no toca el origen")

# --- Repetir: se salta todo, sin sobrescribir
plan2 = im.build_plan(all_items, base, move=False)
check(len(plan2.skipped) == len(all_items) and not plan2.to_write, "segunda vez: todo repetido se salta")
# nombre igual y tamaño distinto → sufijo
victim = rs.items[0]
dest_existing = [e for e in plan.entries if e.item is victim][0].dest
make_fits(dest_existing, extra_bytes=2880 * 2, date_obs="2026-12-09T11:10:11")   # otro tamaño
sid = im.build_plan([victim], base, move=False).segments[0].sid           # a la misma sesión que la primera vez
same = {sid: str(dest_existing.parents[3])}
plan3 = im.build_plan([victim], base, move=False, choices=same)
check(plan3.entries[0].action == im.A_RENAME and plan3.entries[0].dest.name.endswith("_1.fits"), "mismo nombre, otro tamaño → _1")
size_before = dest_existing.stat().st_size
im.execute_plan(plan3)
check(dest_existing.stat().st_size == size_before and plan3.entries[0].dest.exists(), "no sobrescribe")
plan3b = im.build_plan([victim], base, move=False, choices=same)
check(plan3b.entries[0].action == im.A_SKIP, "el sufijado ya existente se reconoce y no se duplica")

# --- Preparado para apilar (all/) también cuenta como repetido
o = [e for e in plan.entries if e.item.obj == "C60"][1]
all_dir = o.dest.parent.parent.parent / "all"
os.replace(o.dest, all_dir / o.dest.name)
plan4 = im.build_plan([o.item], base, move=False)
check(plan4.entries[0].action == im.A_SKIP, "ya movido a all/ → se salta")

# --- Mover seguro
mv = tmp / "mv"; mvbase = library(tmp / "base2")
SM = mv / "StellaVita"
make_fits(SM / "sequence" / "M_1" / "Light" / "Light_M_1_20261209_051512_a.fits")
make_fits(SM / "sequence" / "M_1" / "Light" / "Light_M_1_20261209_051612_b.fits")
(SM / "sequence" / "M_1" / "log.txt").write_text("keep")
(SM / "flatassistant" / "S1").mkdir(parents=True)
make_fits(SM / "flatassistant" / "S1" / "Flat_a.fits", imagetyp="Flat", filt="L")
srcm = im.recognize_source(mv)[0]
sc = im.scan_source(srcm, tz=TZ)
pl = im.build_plan(sc.items, mvbase, move=True)
rep = im.execute_plan(pl)
check(rep.copied == 3 and rep.deleted == 3 and not rep.errors, f"mover: copia 3, borra 3 ({rep.deleted})")
check(not list((SM / "sequence").rglob("*.fits")) and not (SM / "flatassistant" / "S1").exists(),
      "mover: origen vacío de FITS; carpeta de sesión vacía eliminada")
check((SM / "sequence" / "M_1" / "log.txt").exists() and (SM / "sequence").is_dir()
      and (SM / "flatassistant").is_dir(), "mover: no toca otros archivos ni carpetas protegidas")

# --- Mover con ya existente idéntico: se borra del origen solo lo verificado
SM2 = tmp / "mv2" / "StellaVita"
(SM2 / "sequence" / "M_1" / "Light").mkdir(parents=True)
for done in sorted(mvbase.rglob("Light_M_1_*.fits")):              # copia exacta de lo ya importado
    (SM2 / "sequence" / "M_1" / "Light" / done.name).write_bytes(done.read_bytes())
sc2 = im.scan_source(im.recognize_source(tmp / "mv2")[0], tz=TZ)
pl2 = im.build_plan(sc2.items, mvbase, move=True)
check(len(pl2.skipped) == 2, "a.fits y b.fits ya están en destino (idénticos)")
# un archivo del origen cambia de tamaño en destino → no se verifica → no se borra
dest_a = [e for e in pl2.entries if e.action == im.A_SKIP][0].dest
dest_a_size = dest_a.stat().st_size
rep2 = im.execute_plan(pl2)
check(rep2.skipped == 2 and rep2.deleted == 2, "mover: idéntico verificado también se borra del origen")

# --- Mover: destino modificado entre plan y ejecución → no se borra el origen
SM3 = tmp / "mv3" / "StellaVita"
make_fits(SM3 / "sequence" / "M_9" / "Light" / "Light_M_9_20261209_051512_a.fits")
sc3 = im.scan_source(im.recognize_source(tmp / "mv3")[0], tz=TZ)
first = im.build_plan(sc3.items, mvbase, move=False)
where = {s.sid: str(next(mvbase.glob(f"{s.sid}/*/Session_*"))) for s in first.segments}   # a una sesión que ya hay
im.execute_plan(im.build_plan(sc3.items, mvbase, move=False, choices=where))
pl3 = im.build_plan(sc3.items, mvbase, move=True)
check(pl3.skipped and not pl3.to_write, "ya copiado antes")
pl3.skipped[0].dest.write_bytes(b"corrupto")                    # el destino ya no es idéntico
rep3 = im.execute_plan(pl3)
check(rep3.deleted == 0 and rep3.kept == 1 and sc3.items[0].path.exists(), "destino no verificable → el origen se queda")

# --- Cancelar: sin .part huérfanos, lo copiado queda completo
SC = tmp / "cn" / "StellaVita"
for i in range(6):
    make_fits(SC / "sequence" / "M_2" / "Light" / f"Light_M_2_20261209_0{i}1512_a.fits", extra_bytes=2880 * 20)
scc = im.scan_source(im.recognize_source(tmp / "cn")[0], tz=TZ)
cb = library(tmp / "base3")
state = {"n": 0}


def cancel_after_two():
    return state["n"] >= 2


def prog(p):
    state["n"] = p.done_files


repc = im.execute_plan(im.build_plan(scc.items, cb, move=True), progress=prog, cancelled=cancel_after_two)
check(repc.cancelled and 0 < repc.copied < 6, f"cancelar a mitad ({repc.copied}/6)")
check(not list(cb.rglob("*.part")), "cancelar: sin .part")
check(len(list((SC / "sequence" / "M_2" / "Light").glob("*.fits"))) == 6 - repc.deleted, "cancelar: origen intacto salvo lo verificado")
check(all(im.read_header(p) for p in cb.rglob("*.fits")), "cancelar: lo copiado es legible")

# --- Mover en el mismo disco: renombra sin copiar; en otro disco: copia, verifica y borra
def one_light(name):
    src = tmp / name / "StellaVita"
    path = src / "sequence" / "M_3" / "Light" / "Light_M_3_20261209_051512_a.fits"
    make_fits(path)
    return path, im.scan_source(im.recognize_source(tmp / name)[0], tz=TZ).items


real_copy, real_rename = im._copy_verified, os.rename


def no_copy(*_a, **_k):
    raise AssertionError("no debía copiar")


path, items = one_light("same")
ino, data = path.stat().st_ino, path.read_bytes()
pls = im.build_plan(items, library(tmp / "base_same"), move=True)
orig = im.free_space
im.free_space = lambda p: 10
check(im.build_plan(items, pls.base, move=True).ok, "mover en el mismo disco no pide espacio libre")
im.free_space = orig
im._copy_verified = no_copy
reps = im.execute_plan(pls)
im._copy_verified = real_copy
dest = reps.new_paths[0]
check(reps.moved == reps.copied == reps.deleted == 1 and not reps.errors and reps.bytes_copied == 0,
      f"mismo disco: movido sin copiar {reps.errors}")
check(not path.exists() and dest.read_bytes() == data and dest.stat().st_ino == ino, "mismo disco: es el mismo archivo")
check(reps.removed_paths == [path] and reps.objects, "mismo disco: informe y objetos al día")
check(any("sin copiar" in t or "without copying" in t for t in reps.lines()), "mismo disco: el informe lo dice")

path, items = one_light("clash")                         # mismo nombre, otro contenido: sufijo, sin sobrescribir
plc = im.build_plan(items, library(tmp / "base_clash"), move=True)
plc.entries[0].dest.parent.mkdir(parents=True)
plc.entries[0].dest.write_bytes(b"otro")
repn = im.execute_plan(plc)
check(plc.entries[0].dest.read_bytes() == b"otro" and repn.moved == 1 and repn.renamed == 1
      and repn.new_paths[0].stem.endswith("_1"), "mover: nunca sobrescribe")


def other_disk(src, dst, *a, **k):
    if str(src).endswith(".fits"):
        raise OSError(errno.EXDEV, "cross-device")
    return real_rename(src, dst, *a, **k)


path, items = one_light("xdev")
plx = im.build_plan(items, library(tmp / "base_xdev"), move=True)
os.rename = other_disk
repx = im.execute_plan(plx)
os.rename = real_rename
check(repx.moved == 0 and repx.copied == repx.deleted == 1 and repx.bytes_copied > 0 and not repx.errors
      and not path.exists() and repx.new_paths[0].is_file(), f"otro disco: copia, verifica y borra {repx.errors}")

# --- Espacio insuficiente
orig = im.free_space
im.free_space = lambda p: 10
empty = library(tmp / "empty")
plan_sp = im.build_plan(sc.items, empty, move=False)
im.free_space = orig
check(not plan_sp.ok and any("espacio" in b.lower() or "space" in b.lower() for b in plan_sp.blockers),
      "espacio insuficiente bloquea")
check(im.execute_plan(plan_sp).copied == 0, "plan bloqueado no ejecuta")

# --- Seguridad: enlace simbólico que escapa, origen dentro de la base
ext = tmp / "ext"; make_fits(ext / "secret.fits")
lnk = tmp / "ln" / "StellaVita" / "sequence" / "X" / "Light"
lnk.mkdir(parents=True)
try:
    os.symlink(ext, lnk / "escape", target_is_directory=True)
    scl = im.scan_paths([tmp / "ln"], tz=TZ)
    check(not scl.items and scl.unsafe, "enlace simbólico fuera del origen rechazado")
except (OSError, NotImplementedError):
    print("skip (sin permiso para crear enlaces simbólicos)")
scd = im.scan_paths([tmp / "ln" / ".." / "ext"], tz=TZ)
check(scd.unsafe and not scd.items, "ruta con '..' rechazada")
pin = im.build_plan(im.scan_paths([next(base.glob("*/*/Session_*/C60"))], tz=TZ).items, base, move=False)
check(not pin.ok, "origen dentro de la base bloquea")

# --- Objeto existente con otro formato de nombre se reutiliza
(base / "IC_342x").mkdir()
(base / "M 31").mkdir()
check(im.resolve_object_dir(base, "M31") == base / "M 31", "reutiliza carpeta «M 31» para M31")

# --- Manual: carpeta suelta con IMAGETYP y objeto en el nombre de la carpeta
man = tmp / "manual" / "NGC 1499" / "Light"
make_fits(man / "a.fits")
make_fits(tmp / "manual" / "loose_flat.fit", imagetyp="Flat Field", filt="Ha")
(tmp / "manual" / "readme.txt").write_text("x")
scm = im.scan_paths([tmp / "manual"], tz=TZ)
check(("Light", "NGC1499") in {(i.kind, i.obj) for i in scm.items}, "manual: objeto por carpeta")
check(("Flat", None) in {(i.kind, i.obj) for i in scm.items}, "manual: flat por IMAGETYP")


# --- USB genérico (sin formato ASIAIR / Stellavita): FITS en cualquier carpeta, objeto por nombre de archivo
G = tmp / "G"
make_fits(G / "Sesion1" / "Light_M31_300s_20261209-221500_0001.fits", filt="Ha")
make_fits(G / "Sesion1" / "IC_342_Ha_300s_002.fit", filt="Ha")
make_fits(G / "NGC 7000" / "frame001.fit", filt="Ha")                      # objeto por la carpeta
make_fits(G / "x" / "Light_Rosette_Nebula_300s_001.fts", filt="Ha")
make_fits(G / "x" / "IMG_0001.fit", filt="Ha", OBJECT="")                  # sin objeto deducible
make_fits(G / "x" / "Flat_Ha_0001.fits", imagetyp="Flat Field", filt="Ha")
make_fits(G / "y" / "Dark_300s_01.fits", imagetyp="Dark", filt=None)
make_fits(G / "$RECYCLE.BIN" / "Light_M1_300s.fits")
make_fits(G / "System Volume Information" / "Light_M2_300s.fits")
make_fits(G / ".Trashes" / "Light_M3_300s.fits")
gs = im.recognize_source(G)
check(len(gs) == 1 and gs[0].kind == im.SRC_GENERIC, "USB sin formato con FITS → genérico")
check(im.recognize_source(tmp / "base" / "M 31") == [], "carpeta sin FITS no es unidad genérica")
found = im.scan_source(gs[0], tz=TZ)
lights = {i.obj for i in found.items if i.kind == "Light"}
check(lights == {"M31", "IC342", "NGC7000", "Rosette Nebula", None}, f"objetos por nombre/carpeta, uno sin objeto: {lights}")
check(not any("M1_" in i.name or "M2_" in i.name or "M3_" in i.name for i in found.items), "carpetas del sistema ignoradas")
check({i.kind for i in found.items} == {"Light", "Flat", "Dark"}, "tipos por IMAGETYP")
check(im.creator_mismatch(gs[0], found.creators) is None, "unidad genérica no avisa de CREATOR")
check(im.object_from_filename("Light_IC 342_Ha_300s.fit") == "IC342" and im.object_from_filename("IMG_0001.fit") is None
      and im.object_from_filename("Sh2-155_L_120s.fit") == "Sh2-155", "object_from_filename")
# el usuario nombra el grupo sin objeto
import dataclasses                                    # noqa: E402
named = [dataclasses.replace(i, obj="MiObjeto") if i.kind == "Light" and i.obj is None else i for i in found.items]
bg = library(tmp / "base_g")
pg = im.build_plan(named, bg, move=False)
check(pg.ok and "MiObjeto" in pg.objects and "M31" in pg.objects, "plan con nombre escrito por el usuario")
check(im.build_plan(found.items, bg, move=False).no_object == 1, "sin nombre las lights sin objeto no se importan")
seen = []
im.scan_paths([G], tz=TZ, progress=lambda d, t, n: seen.append(t), cancelled=lambda: False)
check(0 in seen, "progreso de la fase de búsqueda (total 0)")
check(im.scan_paths([G], tz=TZ, cancelled=lambda: True).items == [], "escaneo cancelable")

print()
print("FALLOS:" if fails else "TODO OK", *fails, sep="\n  " if fails else " ")
sys.exit(1 if fails else 0)
