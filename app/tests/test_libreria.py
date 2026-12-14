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
    assert st.parse_session_name(name, "2026") == ("2026-12-02", "Askar107PHQ", "0.8x")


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
    session = "ATR2600C/2026/Session_1202_SharpStar854"
    files = tree(root)
    assert f"{session}/NGC5139/light/Ha/Light_NGC_5139_20261202_0000.fits" in files
    assert f"{session}/NGC5139/light/OIII/Light_NGC_5139_20261203_0000.fits" in files
    assert f"{session}/M31/light/LPRO/Light_M_31_20261204_0000.fits" in files
    assert f"{session}/Flats/Flat_2026-12-03_0.fits" in files
    assert f"{session}/DarkFlats/DarkFlat_2026-12-03_0.fits" in files
    assert "ATR2600C/00_MASTER_CALIBRATION/2026-11/Darks/Dark_2026-12-01_0.fits" in files
    assert "ATR2600C/00_MASTER_CALIBRATION/2026-12/Bias/Bias_2026-12-01_0.fits" in files
    assert any(f.startswith("ASI2600MM/2026/Session_1204_SharpStar854/M45/light/L/") for f in files)
    assert sorted(p.name for p in (root / session / "M31").iterdir()) == sorted(st.OBJECT_SUBDIRS)
    assert len(plan.segments) == 2 and len(rep.objects) == 3
    assert sorted(w.params["filter"] for w in plan.warnings if w.code == "missing_flats") == ["Ha", "L", "OIII"]


def test_una_sesion_por_camara_aunque_haya_dos_focales(tmp_path, root):
    cat.Catalog(root).add_telescope("Otro600", 600)
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-11-01")
    light(usb, "M_31", "2026-11-02", focal=600)
    light(usb, "M_31", "2026-11-03", 1)
    light(usb, "M_31", "2026-11-25", 2)                         # un grupo de flats puede durar semanas
    plan, _rep = run(usb, root)
    assert [p.name for p in (root / "ATR2600C" / "2026").iterdir()] == ["Session_1101_SharpStar854"]
    assert [w.code for w in plan.warnings if w.code == "mixed_focal"] == ["mixed_focal"]


def test_se_ofrecen_las_de_la_camara_y_el_ano(tmp_path, root):
    for night in ("2025-03-01", "2026-12-30"):
        usb = tmp_path / night
        light(usb, "M_31", night)
        run(usb, root, choices={"ATR2600C": ss.NEW})

    def offered(night, i, cam=OSC):
        usb = tmp_path / f"o{i}"
        light(usb, "M_33", night, i, cam=cam)
        plan = im.build_plan(im.scan_paths([usb], tz=timezone.utc).items, root, False)
        return plan, [s.name for s in im.sessions_for(plan, plan.segments[0])]

    plan, names = offered("2025-05-01", 1)
    assert names == ["Session_0301_SharpStar854"] and not plan.ok
    plan, names = offered("2027-01-02", 2)                      # la de diciembre sigue en enero
    assert names == ["Session_1230_SharpStar854"]
    plan, names = offered("2027-03-02", 3)                      # ninguna de ese año: nueva sin preguntar
    assert names == [] and plan.ok and plan.segments[0].new
    plan, names = offered("2026-05-01", 4, cam=MONO)            # otra cámara
    assert names == [] and plan.ok and plan.segments[0].new


def test_nombre_corto_del_telescopio():
    from fits_organizer import equipment as eq
    for name, short in (("William Optics – RedCat 51", "WORedCat51"), ("William Optics RedCat 51", "WORedCat51"),
                        ("ZWO – Seestar S50", "ZWOSeestarS50"), ("Sigma – 14mm Art", "Sigma14mmArt"),
                        ("Sky-Watcher – Heliostar 76Ha", "SkyWatcherHeliostar76Ha"),
                        ("Askar – 103APO 0.8x", "Askar103APO0.8x"), ("SharpStar – 61EDPH II / III", "SharpStar61EDPHII-III"),
                        ("William Optics – Gran Turismo 71 (GT71)", "WOGranTurismo71"), ("SharpStar854", "SharpStar854")):
        assert eq.short_name(name) == short, name
    for label, _focal in eq.telescope_catalog():                # válidos como carpeta en Windows y macOS
        short = eq.short_name(label)
        assert short and not set(short) & set('<>:"/\\|?*_ ') and not short.endswith("."), label


def test_se_propone_el_nombre_corto(tmp_path, root):
    cat.Catalog(root).add_telescope("William Optics – RedCat 51", 250)
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01", focal=250)
    run(usb, root)
    (session,) = cat.find_sessions(root)
    assert session.name == "Session_1201_WORedCat51" and session.telescope == "WilliamOpticsRedCat51"


def test_nombre_de_sesion_elegido(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01")
    scan = im.scan_paths([usb], tz=timezone.utc)
    sid = im.build_plan(scan.items, root, False).segments[0].sid
    plan, _rep = run(usb, root, names={sid: "Mi cielo de otoño"})
    folder = root / "ATR2600C" / "2026" / "Session_1201_Micielodeotono"
    assert folder.is_dir() and plan.session_dir(plan.segments[0]) == folder
    (session,) = cat.find_sessions(root)
    assert session.telescope == "SharpStar854" and session.date == "2026-12-01"     # no el nombre escrito
    assert "Micielodeotono" not in {t.slug for t in cat.Catalog(root).telescopes()}
    more = tmp_path / "more"
    light(more, "M_33", "2026-12-01")
    scan = im.scan_paths([more], tz=timezone.utc)
    taken = im.build_plan(scan.items, root, False, choices={sid: ss.NEW}, names={sid: "micielodeotono"})
    assert not taken.ok and any("Ya existe" in t or "already exists" in t for t in taken.blockers), taken.blockers
    empty = im.build_plan(scan.items, root, False, choices={sid: ss.NEW}, names={sid: "  "})
    assert not empty.ok
    assert im.build_plan(scan.items, root, False, choices={sid: str(folder)}).ok


def test_mismo_nombre_en_anos_distintos_y_sesion_que_cruza_de_ano(tmp_path, root):
    first, second, cross = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    light(first, "M_31", "2025-01-04")
    run(first, root)
    light(second, "M_31", "2026-01-04", 1)
    plan, _rep = run(second, root)                              # no choca con la de 2025
    assert plan.segments[0].path is None
    light(cross, "M_42", "2026-12-30")
    light(cross, "M_42", "2027-01-02", 1)
    run(cross, root, choices={"ATR2600C": ss.NEW})
    camera = root / "ATR2600C"
    assert sorted(p.relative_to(camera).as_posix() for p in camera.glob("*/Session_*")) == [
        "2025/Session_0104_SharpStar854", "2026/Session_0104_SharpStar854", "2026/Session_1230_SharpStar854"]
    nights = {(s.year, s.name): (s.date, s.last_night) for s in cat.find_sessions(root)}
    assert nights["2026", "Session_1230_SharpStar854"] == ("2026-12-30", "2027-01-02")
    assert nights["2025", "Session_0104_SharpStar854"][0] == "2025-01-04"


def test_habiendo_sesiones_del_ano_hay_que_elegir(tmp_path, root):
    old = root / "ATR2600C" / "2026" / "Session_2026-12-01_SharpStar854"
    light(old, "M_31", "2026-12-01")
    usb = tmp_path / "usb"
    light(usb, "M_33", "2026-12-01", 1)
    plan = im.build_plan(im.scan_paths([usb], tz=timezone.utc).items, root, False)
    assert not plan.ok and not plan.segments[0].ready, plan.blockers      # existente o nueva: lo decide el usuario
    items = im.scan_paths([usb], tz=timezone.utc).items
    assert im.build_plan(items, root, False, choices={"ATR2600C": str(old)}).ok
    new = im.build_plan(items, root, False, choices={"ATR2600C": ss.NEW})
    assert not new.ok and any("Ya existe" in t or "already exists" in t for t in new.blockers), new.blockers


def test_tarjeta_con_noches_ya_importadas(tmp_path, root):
    usb = tmp_path / "usb"
    light(usb, "M_31", "2026-12-01")
    run(usb, root)
    light(usb, "M_31", "2026-12-09", 1)                         # la tarjeta conserva la noche anterior
    plan, rep = run(usb, root, choices={"ATR2600C": ss.NEW})
    assert rep.copied == 1 and rep.skipped == 1
    assert sorted(p.name for p in (root / "ATR2600C" / "2026").iterdir()) == [
        "Session_1201_SharpStar854", "Session_1209_SharpStar854"]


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
    (year / "Session_1201_SharpStar854").rename(old)
    more = tmp_path / "more"
    light(more, "M_33", "2026-12-02")
    scan = im.scan_paths([more], tz=timezone.utc)
    sid = im.build_plan(scan.items, root, False).segments[0].sid
    plan, _rep = run(more, root, choices={sid: str(old)})
    assert [s.path for s in plan.segments] == [old] and sorted(p.name for p in year.iterdir()) == [old.name]


def test_sesion_nueva_o_flats_en_la_que_se_elija(tmp_path, root):
    usb1, usb2, usb3 = tmp_path / "u1", tmp_path / "u2", tmp_path / "u3"
    light(usb1, "M_31", "2026-12-01")
    run(usb1, root)
    light(usb2, "M_33", "2026-12-02")
    plan, _rep = run(usb2, root, choices={"ATR2600C": ss.NEW})
    assert [plan.session_dir(s).name for s in plan.segments] == ["Session_1202_SharpStar854"]
    calib(usb3, "Flat", "2027-01-15")
    scan = im.scan_paths([usb3], tz=timezone.utc)
    sid = im.build_plan(scan.items, root, False).segments[0].sid
    first = root / "ATR2600C" / "2026" / "Session_1201_SharpStar854"
    plan, _rep = run(usb3, root, choices={sid: str(first)})
    assert any(w.code == "session_nights" for w in plan.warnings)
    assert (first / "Flats" / "Flat_2027-01-15_0.fits").is_file()
    assert not (root / "ATR2600C" / "2027").exists()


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
    again = {"ATR2600C": str(root / "ATR2600C" / "2026" / "Session_1201_SharpStar854")}
    _plan, rep = run(usb2, root, choices=again)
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
    run(more, root, choices={"ATR2600C": ss.NEW})
    year = root / "ATR2600C" / "2026"                 # sesión de una versión anterior, con reductor en el nombre
    (year / "Session_1220_SharpStar854").rename(year / "Session_2026-12-20_SharpStar854_0.8x")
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
        ("ATR2600C", "2026", "M31", "Session_1201_SharpStar854")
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


