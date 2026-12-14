"""Mover con repetidos: se comparan byte a byte antes de borrarlos, con avance, cancelables y sin que los renombrados
(instantáneos) falseen la velocidad. Núcleo sin Qt.

Uso: python tests/test_import_verify.py <carpeta_app>
"""
import shutil
import sys
import tempfile
from pathlib import Path

app_dir = str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())
sys.path.insert(0, app_dir)
sys.path.insert(0, str(Path(app_dir) / "tests"))

from make_fits import make_fits                                   # noqa: E402
from fits_organizer import catalog as cat, importer as im, i18n   # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


tmp = Path(tempfile.mkdtemp(prefix="verify_"))
MB = 1024 * 1024


def frame(path, hour, fill=0):
    """Light de más de 4 MB: el centro no entra en la huella (primer y último MB)."""
    make_fits(path, FOCALLEN=854, date_obs=f"2026-12-01T{hour:02d}:00:00")
    with open(path, "ab") as f:
        f.write(bytes([fill]) * (5 * MB))
    return path


def setup(name):
    """Dos tomas ya en la librería y las mismas en el origen, más una nueva."""
    root = tmp / name
    usb, base = root / "usb" / "IC_342" / "Light", root / "base"
    base.mkdir(parents=True)
    catalog = cat.Catalog(base)
    catalog.add_telescope("T854", 854)
    old = [frame(usb / f"Light_IC_342_{i}.fits", i) for i in (1, 2)]
    items = im.scan_paths([root / "usb"]).items
    slug = catalog.telescopes()[0].slug
    trains = {g.key: (slug, None) for g in im.build_plan(items, base, move=False).trains}
    first = im.execute_plan(im.build_plan(items, base, move=False, trains=trains))
    assert first.copied == 2 and not first.errors, first.errors
    new = frame(usb / "Light_IC_342_3.fits", 3)
    items = im.scan_paths([root / "usb"]).items
    plan = im.build_plan(items, base, move=True, trains=trains)
    choices = {s.sid: str(im.sessions_for(plan, s)[0].path) for s in plan.segments}
    plan = im.build_plan(items, base, move=True, trains=trains, choices=choices)
    return old, new, base, plan


def run(plan, cancelled=lambda: False):
    seen = []

    def progress(p):
        seen.append((p.verifying, p.done_files, p.done_bytes, p.total_bytes, p.current))

    return im.execute_plan(plan, progress=progress, cancelled=cancelled), seen


print("mover con repetidos")
old, new, base, plan = setup("ok")
size = old[0].stat().st_size
check(len(plan.skipped) == 2 and len(plan.to_write) == 1, f"2 repetidas y 1 nueva {len(plan.skipped)}/{len(plan.to_write)}")
for lang, word in (("es", "byte a byte"), ("en", "byte by byte")):
    i18n.set_language(lang)
    check(any(word in w.text() and "2 " in w.text() for w in plan.warnings), f"el resumen avisa ({lang})")
i18n.set_language("es")
rep, seen = run(plan)
check(rep.skipped == 2 and rep.moved == 1 and rep.deleted == 3 and not rep.errors, f"informe {rep.errors}")
check(not any(p.exists() for p in old + [new]), "el origen queda vacío")
check(seen[-1][2] == seen[-1][3] == 2 * size, f"solo cuentan los bytes comprobados {seen[-1][2:4]} {2 * size}")
check([s[1] for s in seen if s[0]] and any(s[0] for s in seen) and not seen[-1][0], "avisa de que está comprobando")

print("repetido con la misma huella y otro contenido en el centro")
old, new, base, plan = setup("diff")
dest = plan.skipped[0].dest
data = bytearray(dest.read_bytes())
data[len(data) // 2] ^= 0xFF
dest.write_bytes(bytes(data))
source = plan.skipped[0].item.path
rep, _ = run(plan)
check(source.exists() and rep.kept == 1 and dest.read_bytes() == bytes(data), "no se borra del origen ni se toca el destino")

print("cancelar mientras comprueba")
old, new, base, plan = setup("cancel")
calls = []
rep, _ = run(plan, cancelled=lambda: calls.append(1) or len(calls) > 2)
check(rep.cancelled and all(p.exists() for p in old) and not rep.deleted, f"cancelado sin borrar nada ({rep.deleted})")

print("copiar no compara")
old, new, base, plan = setup("copy")
items = [e.item for e in plan.entries]
check(not any(w.code == "verify_repeated" for w in
              im.build_plan(items, base, move=False).warnings), "sin aviso al copiar")

shutil.rmtree(tmp, ignore_errors=True)
print("\nTODO OK" if not fails else f"\n{len(fails)} FALLOS: {fails}")
sys.exit(1 if fails else 0)
