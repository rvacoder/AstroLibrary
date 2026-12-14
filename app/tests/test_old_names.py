"""La app antes se llamaba «Fits Organizer»: sus ajustes pasan al nombre nuevo sin perder nada. Carpetas temporales.

Uso: python tests/test_old_names.py <carpeta_app>
"""
import sys, tempfile
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))

import fits_organizer as app_pkg  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="nombres_"))
    new_name, old_name = app_pkg.SETTINGS_FILE, app_pkg.OLD_SETTINGS_FILE

    print("ajustes en la misma carpeta")
    path = tmp / new_name
    app_pkg.adopt_old_settings(path)
    check(not path.exists(), "sin nada antiguo no crea nada")
    (tmp / old_name).write_text('{"library_base": "X"}', encoding="utf-8")
    app_pkg.adopt_old_settings(path)
    check(path.read_text(encoding="utf-8") == '{"library_base": "X"}' and (tmp / old_name).is_file(),
          "se copian y el antiguo queda")
    path.write_text('{"library_base": "Y"}', encoding="utf-8")
    app_pkg.adopt_old_settings(path)
    check("Y" in path.read_text(encoding="utf-8"), "si ya hay nuevos, mandan")

    print("datos guardados en la raíz por la disposición anterior")
    root, app = tmp / "project", tmp / "project" / "app"
    (root / "backups" / "lib").mkdir(parents=True)
    (root / "data").mkdir()
    (app / "data").mkdir(parents=True)
    (root / new_name).write_text('{"library_base": "Z"}', encoding="utf-8")
    (root / "data" / "user_filters.json").write_text("mine", encoding="utf-8")
    (root / "backups" / "lib" / "library.db").write_bytes(b"db")
    app_pkg.adopt_root_layout(app)
    check((app / new_name).is_file() and (app / "data" / "user_filters.json").read_text(encoding="utf-8") == "mine"
          and (app / "backups" / "lib" / "library.db").read_bytes() == b"db", "copia ajustes, filtros y respaldos")
    check((root / new_name).is_file() and (root / "backups" / "lib" / "library.db").is_file(), "la raíz no se toca")
    (app / "backups" / "lib" / "library.db").unlink()
    app_pkg.adopt_root_layout(app)
    check(not (app / "backups" / "lib" / "library.db").exists(), "no se repite: lo borrado no reaparece")

    print("raíz del proyecto")
    project = APP.parent
    launchers = ["create_desktop_shortcut.bat", "create_desktop_shortcut.command", "run.bat", "run.command"]
    check(all((project / n).is_file() for n in launchers), "están los cuatro lanzadores")
    check((APP / "LICENSE").is_file() and (APP / "requirements.txt").is_file(), "licencia y dependencias en app/")

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
