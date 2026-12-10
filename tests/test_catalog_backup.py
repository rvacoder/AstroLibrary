"""Catálogo (library.db): migración a _catalogo/, respaldos, rotación y recuperación. pytest, sin Qt.

Uso: python -m pytest tests/test_catalog_backup.py
"""
import contextlib
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

from fits_organizer import catalog as cat, catalog_backup as bk, library as lib      # noqa: E402

T0 = datetime(2026, 12, 9, 12, 0)


@pytest.fixture(autouse=True)
def mirror(tmp_path, monkeypatch):
    folder = tmp_path / "app" / "backups"
    monkeypatch.setattr(bk, "MIRROR_ROOT", folder)
    bk.notices.clear()
    return folder


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "MiLibreria"
    folder.mkdir()
    return folder


def names(root):
    return sorted(t.name for t in cat.Catalog(root).telescopes())


def add(root, name, focal=500):
    cat.Catalog(root).add_telescope(name, focal)


def damage(root):
    bk.catalog_dir(root).joinpath(bk.DB_NAME).write_bytes(b"esto no es sqlite" * 100)


def old_style_db(root, telescope):
    add(root, telescope)
    shutil.move(bk.catalog_dir(root) / bk.DB_NAME, root / bk.DB_NAME)
    shutil.rmtree(bk.catalog_dir(root))


def test_base_nueva_en_catalogo(root):
    add(root, "Tubo A")
    assert (root / "_catalogo" / "library.db").is_file() and not (root / "library.db").exists()


def test_migracion_sin_perder_datos(root):
    old_style_db(root, "Antiguo")
    assert names(root) == ["Antiguo"]
    assert not (root / "library.db").exists() and (root / "_catalogo" / "library.db").is_file()


def test_migracion_con_las_dos_une_equipos(root):
    old_style_db(root, "Antiguo")
    shutil.move(root / bk.DB_NAME, root.parent / "aparte.db")
    add(root, "Actual")
    shutil.move(root.parent / "aparte.db", root / bk.DB_NAME)        # lo recreó una versión anterior
    assert names(root) == ["Actual", "Antiguo"]
    assert not (root / "library.db").exists() and list(bk.catalog_dir(root).glob("library_raiz_*.db"))


def test_respaldo_en_las_dos_carpetas_solo_si_cambia_y_una_por_hora(root, mirror):
    add(root, "A")
    made = bk.backup(root, T0)
    assert [p.parent for p in made] == [bk.backups_dir(root), mirror / "MiLibreria"]
    assert made[0].name == "library_2026-12-09_1200.db" and bk.check(made[0]) == bk.OK
    add(root, "B")
    assert bk.backup(root, T0 + timedelta(minutes=59)) == []          # menos de una hora
    assert len(bk.backup(root, T0 + timedelta(hours=1))) == 2
    cat.Catalog(root).refresh()                                       # reescribe lo mismo
    assert bk.backup(root, T0 + timedelta(hours=5)) == []


def test_rotacion(root):
    folder = bk.backups_dir(root)
    folder.mkdir(parents=True)
    stamps = [T0 - timedelta(days=d, hours=h) for d in range(10) for h in range(3)]
    for s in stamps:
        (folder / f"library_{s:%Y-%m-%d_%H%M}.db").write_bytes(b"x")
    (folder / "notas.txt").write_text("no se toca")
    gone = {b.path.name for b in bk.to_remove(bk.list_backups(root), T0)}
    left = sorted(p.name for p in folder.glob("*.db") if p.name not in gone)
    recent = [f"library_{s:%Y-%m-%d_%H%M}.db" for s in sorted(stamps, reverse=True)[:10]]
    daily = [f"library_{T0 - timedelta(days=d):%Y-%m-%d_%H%M}.db" for d in range(7)]
    assert left == sorted(set(recent) | set(daily))


def test_el_respaldo_rota_de_verdad(root, mirror):
    for i in range(20):
        add(root, f"T{i}")
        bk.backup(root, T0 + timedelta(hours=2 * i))
    for folder in (bk.backups_dir(root), mirror / "MiLibreria"):
        kept = sorted(folder.glob("library_*.db"))
        assert 10 <= len(kept) <= 17 and not list(folder.glob("*.tmp"))


def test_base_danada_no_se_respalda_y_se_restaura_la_ultima_buena(root):
    add(root, "A")
    bk.backup(root, T0)
    add(root, "B")
    bk.backup(root, T0 + timedelta(hours=2))
    damage(root)
    assert bk.backup(root, T0 + timedelta(hours=4)) == []
    assert cat.Catalog(root).recover() == bk.RESTORED
    assert names(root) == ["A", "B"] and bk.notices == [(bk.RESTORED, "library_2026-12-09_1400.db")]
    assert list(bk.catalog_dir(root).glob("library.db.corrupt-*"))


def test_se_salta_las_copias_que_no_abren(root, mirror):
    add(root, "A")
    bk.backup(root, T0)
    bk.backups_dir(root).joinpath("library_2026-12-09_1800.db").write_bytes(b"rota" * 100)
    bk.backups_dir(root).joinpath("library_2026-12-09_1900.db").write_bytes(b"")
    damage(root)
    assert names(root) == ["A"]                                       # al usarla, sin pasar por el escaneo


def test_se_recupera_de_la_copia_junto_a_la_app(root):
    add(root, "A")
    bk.backup(root, T0)
    shutil.rmtree(bk.catalog_dir(root))
    (root / "CAM" / "2026" / "Session_2026-12-01_T").mkdir(parents=True)
    scan = lib.scan_library(root)
    assert not scan.errors and names(root) == ["A"] and bk.notices[0][0] == bk.RESTORED


def test_sin_copias_se_reconstruye_reescaneando(root, monkeypatch):
    monkeypatch.setattr(bk, "MIRROR_ROOT", None)
    (root / "CAM" / "2026" / "Session_2026-12-01_T").mkdir(parents=True)
    add(root, "A")
    damage(root)
    scan = lib.scan_library(root)
    c = cat.Catalog(root)
    assert not scan.errors and c.exists and len(c._query("SELECT * FROM sessions")) == 1
    assert bk.notices == [(bk.REBUILT, "")]


def test_libreria_que_nunca_tuvo_catalogo_no_avisa(root):
    (root / "CAM" / "2026" / "Session_2026-12-01_T").mkdir(parents=True)
    lib.scan_library(root)
    assert bk.notices == [] and cat.Catalog(root).exists


def test_restaurar_a_mano_guarda_la_actual(root):
    add(root, "A")
    first = bk.backup(root, T0)[0]
    add(root, "B")
    kept = bk.restore(root, first)
    assert names(root) == ["A"] and kept.is_file()
    with contextlib.closing(sqlite3.connect(kept)) as con:
        assert con.execute("SELECT COUNT(*) FROM telescopes").fetchone()[0] == 2
    with pytest.raises(sqlite3.DatabaseError):
        bk.restore(root, root / "no_existe.db")


def test_libreria_desconectada(tmp_path):
    gone = tmp_path / "USB_desconectado"
    assert bk.backup(gone) == [] and not gone.exists() and bk.MIRROR_ROOT is not None
    assert not bk.MIRROR_ROOT.exists()
