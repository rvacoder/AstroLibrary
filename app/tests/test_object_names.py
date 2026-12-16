"""Nombre de catálogo en la carpeta del objeto (M33 → «M33 [Triangulum Galaxy]»): catálogo, idioma, importar y
Actualizar (planes de renombrado). Sin Qt, carpetas temporales.

Uso: python tests/test_object_names.py <carpeta_app>
"""
import json, sys, tempfile
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))

from astro_library import aliases as al, i18n, importer as im, object_names as on  # noqa: E402

FAILS = []


def check(ok, what):
    print(("  ok " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


def main():
    data = json.loads(on.CATALOG_PATH.read_text(encoding="utf-8"))["objects"]
    codes = [o["code"] for o in data]
    check(len(data) >= 340 and len(set(codes)) == len(codes), "catálogo de Astro Gallery: 344 objetos, códigos únicos")
    check(all(o["es"] and o["en"] for o in data), "todos con nombre en español e inglés")
    check(sum(1 for c in codes if c.startswith("M") and c[1:].isdigit()) == 110, "Messier completo (110)")

    print("nombres")
    on.ENABLED = True
    check(on.display_name("M33", "en") == "M33 [Triangulum Galaxy]", "M33 en inglés")
    check(on.display_name("M33", "es") == "M33 [Galaxia del Triángulo]", "M33 en español")
    check(on.display_name("NGC7000", "en") == "NGC7000 [North America Nebula]", "NGC7000 (ID sin espacio)")
    check(on.display_name("C20", "en") == "C20 [North America Nebula]", "designación alternativa (Caldwell)")
    check(on.display_name("Sh2-101", "en") == "Sh2-101 [Tulip Nebula]", "Sharpless")
    check(on.display_name("IC342", "en") == "IC342 [Hidden Galaxy]", "IC")
    check(on.display_name("Mi nebulosa") is None and on.display_name("NGC9999") is None, "lo que no es de catálogo, nada")
    check(on.display_name("NGC2169", "en") == "NGC2169 ['37' Cluster (Shopping Cart Cluster)]", "sin comillas en el nombre de carpeta")
    check(on.is_auto("M33", "M33 [Galaxia del Triángulo]") and on.is_auto("M33", "m33 [triangulum galaxy]"),
          "reconoce el nombre puesto por la app en los dos idiomas")
    check(not on.is_auto("M33", "Triángulo") and not on.is_auto("M33", "M33"), "un alias del usuario no es automático")
    i18n.set_language("en")
    check(on.auto_name("M31") == "M31 [Andromeda Galaxy]", "usa el idioma de la interfaz (en)")
    i18n.set_language("es")
    check(on.auto_name("M31") == "M31 [Galaxia de Andrómeda]", "usa el idioma de la interfaz (es)")
    on.ENABLED = False
    check(on.auto_name("M31") is None, "ajuste apagado: nada")
    on.ENABLED = True

    print("importar: carpeta nueva")
    tmp = Path(tempfile.mkdtemp(prefix="nombres_obj_"))
    session = tmp / "Session_0101_x"
    session.mkdir()
    book = al.Book(tmp)
    check(im.resolve_object_dir(session, "M33", book) == session / "M33 [Galaxia del Triángulo]", "objeto de catálogo nuevo")
    check(im.resolve_object_dir(session, "Mi objeto", book) == session / "Mi objeto", "otro nombre, igual")
    (session / "M33").mkdir()
    check(im.resolve_object_dir(session, "M33", book) == session / "M33", "una carpeta existente se reutiliza")
    book.names["M33"] = "Triángulo"
    check(im.resolve_object_dir(session, "M33", book) == session / "M33", "alias del usuario: no se pisa")
    (session / "M33").rmdir()
    check(im.resolve_object_dir(session, "M33", book) == session / "Triángulo", "alias del usuario manda sobre el catálogo")
    on.ENABLED = False
    check(im.resolve_object_dir(session, "M31", al.Book(tmp)) == session / "M31", "ajuste apagado: solo el ID")
    on.ENABLED = True

    print("actualizar: planes")
    lib = tmp / "lib"
    ses = lib / "CAM" / "2026" / "Session_0102_x"
    for name in ("M33", "NGC 7000", "Triángulo propio", "M31 [Andromeda Galaxy]"):
        (ses / name / "light").mkdir(parents=True)
    ses2 = lib / "CAM" / "2026" / "Session_0103_x"
    (ses2 / "M33" / "light").mkdir(parents=True)
    plans, skipped = al.plan_catalog_names(lib)
    names = {p.object_id: p.name for p in plans}
    check(names == {"M33": "M33 [Galaxia del Triángulo]", "NGC7000": "NGC7000 [Nebulosa Norteamérica]",
                    "M31": "M31 [Galaxia de Andrómeda]"}, f"M33, NGC7000 y M31 (otro idioma): {names}")
    check(sum(len(p.renames) for p in plans if p.object_id == "M33") == 2, "M33 en sus dos sesiones")
    errors = [e for p in plans for e in al.apply_rename(p)]
    check(not errors and (ses / "M33 [Galaxia del Triángulo]" / "light").is_dir() and not (ses / "M33").exists(),
          "se renombra y no queda la carpeta vieja")
    check(al.load(lib).names.get("M33") == "M33 [Galaxia del Triángulo]", "el nombre se recuerda como alias")
    check(al.load(lib).id_of(ses2 / "M33 [Galaxia del Triángulo]") == "M33", "la carpeta nueva sigue siendo M33")
    check(al.plan_catalog_names(lib) == ([], 0), "nada más que hacer")
    on.ENABLED = False
    (ses / "IC 342").mkdir()
    check(al.plan_catalog_names(lib) == ([], 0), "ajuste apagado: ningún plan")

    print("TODO OK" if not FAILS else f"FALLOS: {len(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
