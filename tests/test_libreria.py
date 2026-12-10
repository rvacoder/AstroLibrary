"""Librería (cámara / año / sesión / objeto): importación, catálogo y all/. pytest, sin Qt.

Uso: python -m pytest tests/test_libreria.py
"""
import hashlib
import shutil
import sys
from datetime import timezone
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from make_fits import make_fits                                                       # noqa: E402
from fits_organizer import analysis_cache as ac, catalog as cat, file_organizer as fo   # noqa: E402
from fits_organizer import importer as im, library as lib            # noqa: E402
from fits_organizer import library_ops as ops, sessions as ss, structure as st         # noqa: E402

OSC = {"INSTRUME": "ATR2600C", "BAYERPAT": "RGGB"}
MONO = {"INSTRUME": "ZWO ASI2600MM Pro"}


def light(usb, obj, night, i=0, filt="LPRO", focal=854, cam=OSC, **more):
    """Light de la noche ``night`` (``DATE-OBS`` a las 22 h UTC: la noche es esa fecha)."""
    extra = dict(cam, **more)
    if focal:
        extra["FOCALLEN"] = focal
    name = f"Light_{obj}_{night.replace('-', '')}_{i:04d}.fits"
    return make_fits(usb / "sequence" / obj / "Light" / name, date_obs=f"{night}T22:00:00", filt=filt, **extra)


def calib(usb, kind, night, i=0, filt="LPRO", focal=854, cam=OSC):
    extra = dict(cam)
    if focal and kind in ("Flat", "DarkFlat"):
        extra["FOCALLEN"] = focal
    return make_fits(usb / kind / f"{kind}_{night}_{i}.fits", imagetyp=kind, date_obs=f"{night}T22:00:00",
                     filt=filt if kind == "Flat" else None, exp=300 if kind == "Dark" else 1, **extra)


def run(usb, root, move=False, **kw):
    scan = im.scan_paths([usb], tz=timezone.utc)
    plan = im.build_plan(scan.items, root, move, scan=scan, **kw)
    assert plan.ok, plan.blockers
    rep = im.execute_plan(plan)
    assert not rep.errors, rep.errors
    return plan, rep


def tree(root):
    return sorted(p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file()
                  and p.suffix == ".fits")


def digest(root):
    return {p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "libreria"
    folder.mkdir()
    c = cat.Catalog(folder)
    c.add_telescope("SharpStar 854", 854)
    c.add_telescope("Samyang135", 135)
    return folder


def test_nombres():
    assert st.camera_slug("ZWO ASI2600MM Pro") == "ASI2600MM"
    assert st.camera_slug("ZWO ASI2600MC Pro", "RGGB") == "ASI2600MC"
    assert st.camera_slug("ASI2600", "RGGB") == "ASI2600C" and st.camera_slug("ASI2600") == "ASI2600M"
    assert st.camera_slug("ATR2600C", "RGGB") == "ATR2600C"
    assert st.camera_slug("", "RGGB") == "Camera-OSC"
    name = st.session_name("2026-12-02", st.slug("Askar 107_PHQ"), "0.8x")
    assert st.parse_session_name(name) == ("2026-12-02", "Askar107PHQ", "0.8x")


def test_estructura_sesiones_y_calibracion(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "NGC_5139", "2026-12-02", filt="Ha")
    light(usb, "NGC_5139", "2026-12-03", filt="OIII", ROTATANG=12.5, OBJCTROT=98)       # el ángulo no separa
    light(usb, "M_31", "2026-12-04", ROTATANG=15.0)
    light(usb, "M_45", "2026-12-04", cam=MONO, filt="L")                               # otra cámara
    calib(usb, "Flat", "2026-12-03")
    calib(usb, "DarkFlat", "2026-12-03")
    for night in ("2026-11-30", "2026-12-01"):                                          # un lote a caballo de dos meses
        calib(usb, "Dark", night)
    calib(usb, "Bias", "2026-12-01")
    plan, rep = run(usb, root)
    session = "ATR2600C/2026/Session_2026-12-02_SharpStar854"
    files = tree(root)
    assert f"{session}/NGC5139/light/Ha/Light_NGC_5139_20261202_0000.fits" in files
    assert f"{session}/NGC5139/light/OIII/Light_NGC_5139_20261203_0000.fits" in files
    assert f"{session}/M31/light/LPRO/Light_M_31_20261204_0000.fits" in files
    assert f"{session}/Flats/Flat_2026-12-03_0.fits" in files
    assert f"{session}/DarkFlats/DarkFlat_2026-12-03_0.fits" in files
    assert "ATR2600C/00_MASTER_CALIBRATION/2026-11/Darks/Dark_2026-12-01_0.fits" in files
    assert "ATR2600C/00_MASTER_CALIBRATION/2026-12/Bias/Bias_2026-12-01_0.fits" in files
    assert any(f.startswith("ASI2600MM/2026/Session_2026-12-04_SharpStar854/M45/light/L/") for f in files)
    assert sorted(p.name for p in (root / session / "M31").iterdir()) == sorted(st.OBJECT_SUBDIRS)
    assert len(plan.segments) == 2 and len(rep.objects) == 3
    assert sorted(w.params["filter"] for w in plan.warnings if w.code == "missing_flats") == ["Ha", "L", "OIII"]


def test_otro_tren_y_hueco(tmp_path, root):
    cat.Catalog(root).add_telescope("Otro600", 600)
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-11-01")
    light(usb, "M_31", "2026-11-02", focal=600)                 # otro telescopio / lente: otra sesión
    light(usb, "M_31", "2026-11-03", 1)                         # vuelta tras cambiar: sesión nueva
    light(usb, "M_31", "2026-11-25", 2)                         # más de GAP_DAYS: sesión nueva
    run(usb, root)
    names = sorted(p.name for p in (root / "ATR2600C" / "2026").iterdir())
    assert names == ["Session_2026-11-01_SharpStar854", "Session_2026-11-02_Otro600",
                     "Session_2026-11-03_SharpStar854", "Session_2026-11-25_SharpStar854"]


def test_el_reductor_no_se_propone_al_crear(tmp_path, root):
    cat.Catalog(root).add_reducer("0.8x", 0.8)
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-11-02", focal=683)                 # 854 × 0.8: ya no se adivina
    plan = im.build_plan(im.scan_paths([usb]).items, root, False)
    assert not plan.ok and plan.trains[0].choice is None and not plan.trains[0].candidates
    cat.Catalog(root).remember("ATR2600C", 683, "SharpStar854", "0.8x")      # recordado por una versión anterior
    plan = im.build_plan(im.scan_paths([usb]).items, root, False)
    assert plan.ok and plan.trains[0].choice == ("SharpStar854", None)


def test_sesion_antigua_con_reductor_se_continua(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01")
    run(usb, root)
    year = root / "ATR2600C" / "2026"
    old = year / "Session_2026-12-01_SharpStar854_0.8x"
    (year / "Session_2026-12-01_SharpStar854").rename(old)
    more = tmp_path / "more"
    light(more, "M_33", "2026-12-02")
    plan, _rep = run(more, root)
    assert [s.path for s in plan.segments] == [old] and sorted(p.name for p in year.iterdir()) == [old.name]
    again = tmp_path / "again"
    light(again, "M_45", "2026-12-03")
    scan = im.scan_paths([again], tz=timezone.utc)
    sid = im.build_plan(scan.items, root, False).segments[0].sid
    fresh = im.build_plan(scan.items, root, False, choices={sid: ss.NEW})
    assert fresh.session_dir(fresh.segments[0]).name == "Session_2026-12-03_SharpStar854"


def test_noche_seguida_continua_sesion_y_flats_posteriores(tmp_path, root):
    usb1, usb2, usb3 = tmp_path / "u1", tmp_path / "u2", tmp_path / "u3"
    light(usb1, "M_31", "2026-12-01")
    run(usb1, root)
    light(usb2, "M_33", "2026-12-02")
    plan, _rep = run(usb2, root)
    assert [s.path.name for s in plan.segments] == ["Session_2026-12-01_SharpStar854"]
    calib(usb3, "Flat", "2027-01-15")                          # un mes y medio después: a la anterior, avisando
    plan, _rep = run(usb3, root)
    assert any(w.code == "flats_previous" for w in plan.warnings)
    assert (root / "ATR2600C/2026/Session_2026-12-01_SharpStar854/Flats/Flat_2027-01-15_0.fits").is_file()
    # el usuario puede pedir una sesión nueva
    scan = im.scan_paths([usb3], tz=timezone.utc)
    again = im.build_plan(scan.items, root, False, choices={plan.segments[0].sid: ss.NEW})
    assert again.session_dir(again.segments[0]).name == "Session_2027-01-15_SharpStar854"


def test_equipo_a_confirmar_y_recordado(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01", focal=600)                 # ningún tubo casa
    light(usb, "M_33", "2026-12-01", focal=None)                # sin FOCALLEN
    scan = im.scan_paths([usb], tz=timezone.utc)
    plan = im.build_plan(scan.items, root, False)
    assert not plan.ok and [g.choice for g in plan.trains] == [None, None]
    c = cat.Catalog(root)
    c.add_telescope("Nuevo600", 600)
    plan = im.build_plan(scan.items, root, False, trains={"ATR2600C|?": ("Samyang135", None)})
    assert plan.ok, plan.blockers
    im.execute_plan(plan)
    again = im.build_plan(scan.items, root, False)               # recordado: ya no pregunta
    assert again.ok and {g.choice for g in again.trains} == {("Nuevo600", None), ("Samyang135", None)}
    assert not again.to_write


def test_ambiguedad_no_se_adivina(tmp_path, root):
    cat.Catalog(root).add_telescope("Otro854", 860)
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01")
    plan = im.build_plan(im.scan_paths([usb]).items, root, False)
    assert not plan.ok and len(plan.trains[0].candidates) == 2


def test_repetidos_no_se_sobrescriben(tmp_path, root):
    usb1, usb2 = tmp_path / "u1", tmp_path / "u2"
    first = light(usb1, "M_31", "2026-12-01")
    run(usb1, root)
    other = usb2 / "sequence" / "M_31" / "Light" / first.name       # mismo nombre y tamaño, otra imagen
    make_fits(other, date_obs="2026-12-01T23:00:00", filt="LPRO", FOCALLEN=854, **OSC)
    assert other.stat().st_size == first.stat().st_size
    _plan, rep = run(usb2, root)
    assert rep.renamed == 1 and rep.copied == 1
    _plan, rep = run(usb1, root)
    assert rep.skipped == 1 and rep.copied == 0
    assert len(tree(root)) == 2


def test_library_db_reconstruible(tmp_path, root):
    cat.Catalog(root).add_reducer("0.8x", 0.8)
    usb, more = tmp_path / "usb", tmp_path / "more"
    light(usb, "M_31", "2026-12-01")
    run(usb, root)
    light(more, "M_31", "2026-12-20", focal=683)
    cat.Catalog(root).remember("ATR2600C", 683, "SharpStar854", None)
    run(more, root)
    year = root / "ATR2600C" / "2026"                 # sesión de una versión anterior, con reductor en el nombre
    (year / "Session_2026-12-20_SharpStar854").rename(year / "Session_2026-12-20_SharpStar854_0.8x")
    before = {(t.slug, t.focal_mm) for t in cat.Catalog(root).telescopes()}
    cat.Catalog(root).path.unlink()
    scan = lib.scan_library(root)
    c = cat.Catalog(root)
    assert c.exists and not scan.errors
    assert ("SharpStar854", 854.0) in {(t.slug, t.focal_mm) for t in c.telescopes()} and before
    assert [(r.slug, r.factor) for r in c.reducers()] == [("0.8x", 0.8)]
    assert len(c._query("SELECT * FROM sessions")) == 2 and len(c._query("SELECT * FROM objects")) == 2


def test_biblioteca_lee_la_estructura(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01", filt="Ha")
    light(usb, "M_31", "2026-12-01", 1, filt="OIII")
    calib(usb, "Flat", "2026-12-01")
    calib(usb, "Dark", "2026-12-01")
    run(usb, root)
    scan = lib.scan_library(root)
    (obj,) = scan.objects
    assert (obj.camera, obj.year, obj.name, obj.session) == \
        ("ATR2600C", "2026", "M31", "Session_2026-12-01_SharpStar854")
    assert sorted(obj.filters) == ["Ha", "OIII"] and obj.total.frames == 2 and not obj.prepared
    assert scan.sessions[0].flats == 1 and not scan.other_folders
    assert [(b.kind, b.name, b.files) for b in scan.calibration] == [("Dark", "ATR2600C · 2026-12", 1)]
    assert not lib.is_object_folder(root)


def _object(tmp_path, root):
    usb = tmp_path / "usb"
    for i, filt in enumerate(("Ha", "Ha", "OIII")):
        light(usb, "M_31", "2026-12-01", i, filt=filt)
    _plan, rep = run(usb, root)
    return rep.objects["M31"]


def test_all_preparar_y_restaurar(tmp_path, root):
    obj = _object(tmp_path, root)
    (obj / "stacked" / "master.fits").write_bytes((obj / "light/Ha").glob("*.fits").__next__().read_bytes())
    before = digest(obj)
    rep = ops.move_objects(ops.load_objects([obj]), fo.MODE_ALL)
    assert not rep.errors and rep.moved == 3
    assert len(list((obj / "all").glob("*.fits"))) == 3 and (obj / fo.ALL_JOURNAL).is_file() and fo.is_prepared(obj)
    assert lib.scan_object(obj).total.frames == 3 and lib.scan_object(obj).prepared      # sin contar dos veces
    shutil.copy2(next((obj / "all").glob("*.fits")), obj / "light")                     # copia suelta repetida
    assert lib.scan_object(obj).total.frames == 3
    next((obj / "light").glob("*.fits")).unlink()
    res = fo.restore_all(obj)
    assert not res.errors and res.moved == 3 and not fo.is_prepared(obj) and not (obj / fo.ALL_JOURNAL).exists()
    after = {k: v for k, v in digest(obj).items() if k.endswith(".fits")}
    assert after == {k: v for k, v in before.items() if k.endswith(".fits")}


def test_all_cierre_a_medias(tmp_path, root, monkeypatch):
    obj = _object(tmp_path, root)
    state = ops.load_object(obj)
    real, calls = shutil.move, []

    def crash(a, b):
        if len(calls) == 1:
            raise KeyboardInterrupt
        calls.append(a)
        return real(a, b)

    monkeypatch.setattr(fo.shutil, "move", crash)
    with pytest.raises(KeyboardInterrupt):
        fo.apply_layout(state.subs, obj, fo.MODE_ALL)
    monkeypatch.setattr(fo.shutil, "move", real)
    assert len(list((obj / "all").glob("*.fits"))) == 1 and len(fo.read_all_journal(obj)) == 3
    assert lib.scan_object(obj).total.frames == 3
    res = fo.restore_all(obj)
    assert not res.errors and res.moved == 1 and len(list(obj.glob("light/*/*.fits"))) == 3


def test_all_sin_registro_y_nombres_repetidos(tmp_path, root):
    obj = _object(tmp_path, root)
    twin = obj / "light" / "OIII" / next((obj / "light" / "Ha").glob("*.fits")).name
    make_fits(twin, filt="OIII", date_obs="2026-12-01T23:30:00", naxis=(80, 48), FOCALLEN=854, **OSC)
    state = ops.load_object(obj)
    fo.apply_layout(state.subs, obj, fo.MODE_ALL)
    assert len(list((obj / "all").glob("*.fits"))) == 4
    res = fo.restore_all(obj)
    assert not res.errors and twin.is_file() and len(list(obj.glob("light/*/*.fits"))) == 4
    state = ops.load_object(obj)
    fo.apply_layout(state.subs, obj, fo.MODE_ALL)
    (obj / fo.ALL_JOURNAL).unlink()                          # sin registro: al filtro de su encabezado
    assert fo.is_prepared(obj)
    res = fo.restore_all(obj)
    assert not res.errors and not fo.is_prepared(obj) and len(list((obj / "light" / "OIII").glob("*.fits"))) == 2


def test_organizar_disposicion_anterior(tmp_path):
    obj = tmp_path / "M31"
    make_fits(obj / "organized" / "Ha" / "a.fits", filt="Ha")
    fo.apply_layout(ops.load_object(obj).subs, obj, fo.MODE_ORGANIZED)
    assert (obj / "light" / "Ha" / "a.fits").is_file() and not (obj / "organized").exists()


