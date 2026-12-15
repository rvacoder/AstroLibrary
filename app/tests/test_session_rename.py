"""Quitar los guiones de la fecha en las sesiones: plan, respaldo, ``library.db``, ajustes, deshacer y diálogo.
Librería sintética.

Con un segundo argumento guarda capturas ahí.
Uso (offscreen): QT_QPA_PLATFORM=offscreen python tests/test_session_rename.py <carpeta_app> [carpeta_capturas]
"""
import json, os, sys, tempfile, time
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
if os.path.isdir("C:/Windows/Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from make_fits import make_fits  # noqa: E402

from astro_library import catalog as cat  # noqa: E402
from astro_library import object_names as _on; _on.ENABLED = False   # estas pruebas fijan nombres de carpeta  # noqa: E402,E702
from astro_library import catalog_backup as bk  # noqa: E402
from astro_library import folder_move as fm  # noqa: E402
from astro_library import session_rename as sr  # noqa: E402
from astro_library import structure as st  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def library(tmp: Path) -> tuple:
    base = tmp / "lib"
    year = base / "ATR2600C" / "2026"
    for name, obj in (("Session_2026-11-01_RC8", "M31"), ("Session_2026-12-01_T854_0.8x", "M42"),
                      ("Session_20261205_Nueva", "M45"), ("Session_2026-12-09_Ocupada", "M1"),
                      ("Session_20261209_Ocupada", "M2")):
        make_fits(year / name / obj / "light" / "Ha" / f"Light_{obj}.fits", filt="Ha")
    c = cat.Catalog(base)
    c.add_telescope("RC8", 1624)
    c.refresh()
    c.set_alias("M31", "Andromeda")
    c.set_alias_folder("ATR2600C/2026/Session_2026-11-01_RC8/M31", "M31")
    c.set_session_scope("ATR2600C/2026/Session_2026-11-01_RC8", "RC8")
    return base, year


def names(year: Path) -> list:
    return sorted(p.name for p in year.iterdir())


def digest(base: Path) -> list:
    return sorted((p.relative_to(base).parts[-4:], p.stat().st_size) for p in base.rglob("*.fits"))


def core() -> None:
    check(st.parse_session_name("Session_0105_RC8", "2026") == ("2026-01-05", "RC8", None)
          and st.parse_session_name("Session_20260105_RC8") == ("2026-01-05", "RC8", None)
          and st.parse_session_name("Session_2026-01-05_T854_0.8x") == ("2026-01-05", "T854", "0.8x")
          and st.parse_session_name("Session_2026-0105_RC8") is None
          and st.parse_session_name("Session_1330_RC8") is None, "se leen los tres formatos")
    check(st.session_name("2026-01-05", "RC8") == "Session_0105_RC8", "las nuevas, solo mes y día")
    base, year = library(Path(tempfile.mkdtemp(prefix="renombrar_")))
    make_fits(base / "ATR2600C" / "2025" / "Session_2025-11-01_RC8" / "M31" / "light" / "Ha" / "a.fits", filt="Ha")
    make_fits(base / "ATR2600C" / "2025" / "Session_2024-12-31_Rara" / "M31" / "light" / "Ha" / "a.fits", filt="Ha")
    before = names(year)
    job = sr.plan(base)
    check([(o.parent.name, o.name, n.name) for o, n in job.renames] == [
        ("2025", "Session_2025-11-01_RC8", "Session_1101_RC8"),
        ("2026", "Session_2026-11-01_RC8", "Session_1101_RC8"),
        ("2026", "Session_2026-12-01_T854_0.8x", "Session_1201_T854_0.8x"),
        ("2026", "Session_2026-12-09_Ocupada", "Session_1209_Ocupada"),
        ("2026", "Session_20261205_Nueva", "Session_1205_Nueva"),
        ("2026", "Session_20261209_Ocupada", "Session_1209_Ocupada-2")] or sorted(
        (o.parent.name, n.name) for o, n in job.renames) == [
        ("2025", "Session_1101_RC8"), ("2026", "Session_1101_RC8"), ("2026", "Session_1201_T854_0.8x"),
        ("2026", "Session_1205_Nueva"), ("2026", "Session_1209_Ocupada"), ("2026", "Session_1209_Ocupada-2")],
        f"plan {[(o.name, n.name) for o, n in job.renames]}")
    check([n.name for _o, n in job.suffixed] == ["Session_1209_Ocupada-2"], "misma fecha y nombre: la segunda lleva -2")
    check([p.name for p in job.skipped] == ["Session_2024-12-31_Rara"], "año distinto al de su carpeta: no se toca")
    check(names(year) == before, "el plan no cambia nada")

    # un fallo a medias lo deja todo como estaba
    real = fm.rename

    def broken(a, b):
        if Path(a).name == "Session_2026-12-01_T854_0.8x":
            raise PermissionError("en uso")
        real(a, b)

    sr.fm.rename = broken
    result = sr.execute(job)
    sr.fm.rename = real
    check(result.error and not result.renamed and names(year) == before and not sr._pending(base).exists(),
          f"fallo: todo como estaba ({names(year)})")

    files = digest(base)
    result = sr.execute(job)
    check(not result.error and len(result.renamed) == 6, f"renombradas {result.error}")
    check(names(year) == ["Session_1101_RC8", "Session_1201_T854_0.8x", "Session_1205_Nueva", "Session_1209_Ocupada",
                          "Session_1209_Ocupada-2"], f"{names(year)}")
    check((base / "ATR2600C" / "2025" / "Session_1101_RC8").is_dir(), "el mismo nombre en otro año")
    found = {(s.year, s.name): (s.date, s.telescope) for s in cat.find_sessions(base)}
    check(found[("2025", "Session_1101_RC8")][0] == "2025-11-01"
          and found[("2026", "Session_1101_RC8")][0] == "2026-11-01"
          and found[("2026", "Session_1209_Ocupada-2")][1] == "Ocupada", f"fecha y telescopio de cada una {found}")
    check(len(digest(base)) == len(files) and [s for _p, s in digest(base)].count(0) == 0, "ningún archivo perdido")
    c = cat.Catalog(base)
    rel = "ATR2600C/2026/Session_1101_RC8"
    check(c.alias_folders() == {f"{rel}/M31": "M31"}, f"alias {c.alias_folders()}")
    check(c.session_scopes() == {rel: "RC8", "ATR2600C/2026/Session_1209_Ocupada-2": "Ocupada"}, f"telescopio de la sesión {c.session_scopes()}")
    paths = [r[0] for r in c._query("SELECT path FROM sessions")] + [r[0] for r in c._query("SELECT session FROM objects")]
    check(rel in paths and not any("Session_2026-11" in p for p in paths), "library.db al día")
    check(bk.list_backups(base), "library.db respaldada antes")
    check(Path(result.log).is_file() and len(json.loads(Path(result.log).read_text(encoding="utf-8"))) == 6, "registro")
    check(not sr.plan(base).renames, "repetir no hace nada")

    old, new = next(p for p in result.renamed if p[0].name == "Session_2026-11-01_RC8")
    saved = {"library_last_viewed": str(old / "M31"), "last_root": (old / "M31").as_posix(),
             "x": {"abiertas": [str(old), str(old) + "_otra", 3]}}
    out = sr.remap(saved, result.renamed)
    check(out == {"library_last_viewed": str(new / "M31"), "last_root": (new / "M31").as_posix(),
                  "x": {"abiertas": [str(new), str(old) + "_otra", 3]}}, f"ajustes {out}")

    # cierre a medias: al abrir se pone al día lo que sí se renombró
    base, year = library(Path(tempfile.mkdtemp(prefix="medias_")))
    job = sr.plan(base)
    pending = sr._pending(base)
    pending.write_text(json.dumps(sr._relative(base, job.renames)), encoding="utf-8")
    fm.rename(*job.renames[0])
    done = sr.resume(base)
    check([n.name for _o, n in done] == ["Session_1101_RC8"] and not pending.exists()
          and cat.Catalog(base).alias_folders() == {"ATR2600C/2026/Session_1101_RC8/M31": "M31"}, f"reanudar {done}")


def window() -> None:
    from PySide6.QtWidgets import QApplication, QDialog

    from astro_library import i18n
    from astro_library import library_window as L
    from astro_library import main as M

    app = QApplication.instance() or QApplication([])
    M.apply_dark_theme(app)

    def wait(cond, secs=60):
        t = time.time()
        while not cond() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        return cond()

    for lang in ("es", "en"):
        i18n.set_language(lang)
        print(f"[{lang}]")
        tmp = Path(tempfile.mkdtemp(prefix=f"ventana_{lang}_"))
        M.SETTINGS_PATH = tmp / "settings.json"
        base, year = library(tmp)
        watched = year / "Session_2026-11-01_RC8" / "M31"
        M.save_settings(library_base=str(base), library_last_viewed=str(watched))
        win = L.LibraryWindow(str(base))
        win.offer_restore = False
        win.resize(1400, 800)
        win.show()
        check(wait(lambda: not win._busy()), "escaneo")
        check(names(year)[0].startswith("Session_2026"), "abrir la librería no renombra nada")
        answer = [QDialog.Rejected]
        shown = []

        def dialog(job, real=win.session_rename_dialog):
            dlg = real(job)
            shown.append(len(job.renames))

            def run():
                if OUT and lang == "es" and not (OUT / "renombrar.png").exists():
                    OUT.mkdir(parents=True, exist_ok=True)
                    dlg.show()
                    app.processEvents()
                    dlg.grab().save(str(OUT / "renombrar.png"))
                    dlg.hide()
                return answer[0]

            dlg.exec = run
            return dlg

        win.session_rename_dialog = dialog
        before = names(year)
        win.offer_session_rename()
        check(shown == [5] and names(year) == before, "«Ahora no»: no cambia nada")
        answer[0] = QDialog.Accepted
        win.rename_sessions()
        check(wait(lambda: not win._busy()), "reescaneo")
        new = year / "Session_1101_RC8" / "M31"
        check(new.is_dir() and M.load_settings()["library_last_viewed"] == str(new), "ajustes al nombre nuevo")
        check(win.item_for(new) is not None and win.item_for(new).isSelected(), "el árbol sigue en el mismo objeto")
        win.close()


core()
window()
print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
sys.exit(1 if FAILS else 0)
