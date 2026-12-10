"""La app antes se llamaba «Fits Organizer»: sus ajustes pasan al nombre nuevo sin perder nada. Carpetas temporales.

Uso: python tests/test_old_names.py <carpeta_app>
"""
import re, sys, tempfile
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

    print("carpeta de datos del usuario")
    roaming = tmp / "Roaming"
    old, new = roaming / "Fits Organizer", roaming / "Astro Library"
    (old / "data").mkdir(parents=True)
    (old / "backups" / "lib").mkdir(parents=True)
    (old / old_name).write_text("{}", encoding="utf-8")
    (old / "data" / "user_filters.json").write_text("viejo", encoding="utf-8")
    (old / "backups" / "lib" / "library.db").write_bytes(b"db")
    (new / "data").mkdir(parents=True)                       # ya existen las dos, la nueva sin ajustes
    (new / "data" / "user_filters.json").write_text("nuevo", encoding="utf-8")
    app_pkg.adopt_old_user_folder(new)
    check((new / old_name).is_file() and (new / "backups" / "lib" / "library.db").read_bytes() == b"db",
          "copia ajustes y respaldos")
    check((new / "data" / "user_filters.json").read_text(encoding="utf-8") == "nuevo", "no sobrescribe")
    check((old / "backups" / "lib" / "library.db").is_file() and (old / old_name).is_file(), "la antigua no se toca")
    app_pkg.adopt_old_settings(new / new_name)
    check((new / new_name).is_file(), "y de ahí al nombre nuevo")
    (new / "backups" / "lib" / "library.db").unlink()
    app_pkg.adopt_old_user_folder(new)
    check(not (new / "backups" / "lib" / "library.db").exists(), "no se repite: lo borrado no reaparece")

    print("empaquetado")
    spec = (APP / "packaging" / "astro_library.spec").read_text(encoding="utf-8")
    inputs = re.findall(r'ROOT / "([^"]+)"(?: / "([^"]+)")?', spec)
    missing = [p for p in ("/".join(filter(None, parts)) for parts in inputs) if not (APP / p).exists()]
    check(inputs and not missing, f"todo lo que pide el .spec existe {missing}")
    for name in (".github/workflows/release.yml", "packaging/build_windows.bat"):
        text = (APP / name).read_text(encoding="utf-8")
        check("astro_library.spec" in text and "third_party_licenses" in text and "AstroLibrary-" in text
              and "fits_organizer.spec" not in text, name)

    print("\nTODO OK" if not FAILS else f"\n{len(FAILS)} FALLOS: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
