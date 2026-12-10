"""Renombrar con la carpeta en uso (Windows): carpetas abiertas por dentro se resuelven; un archivo abierto, no, y
no queda nada a medias. Datos sintéticos.

Uso: python tests/test_folder_move.py <carpeta_app>
"""
import ctypes
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()))
from fits_organizer import aliases as al, folder_move as fm, i18n                    # noqa: E402

fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def tree(folder: Path) -> list:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def hold(path: Path):
    """Abre una carpeta como lo hace el Explorador (compartiendo lectura, escritura y borrado)."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                                   ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 1, 7, None, 3, 0x02000000, None)
    return lambda: kernel.CloseHandle(ctypes.c_void_p(handle))


i18n.set_language("es")
fm.RETRIES = (0.01,)
base = Path(tempfile.mkdtemp(prefix="mover_test_"))
obj = base / "IC1805"
for rel in ("light/Ha/a.fits", "all/b.fits", "fits_organizer_session.json"):
    (obj / rel).parent.mkdir(parents=True, exist_ok=True)
    (obj / rel).write_bytes(rel.encode())
before = tree(obj)

fm.rename(obj, base / "Melotte 15")
check(tree(base / "Melotte 15") == before and not obj.exists(), "sin nada abierto")
fm.rename(base / "Melotte 15", obj)

if sys.platform == "win32":
    closers = [hold(obj), hold(obj / "all"), hold(obj / "light"), hold(obj / "light" / "Ha")]
    fm.rename(obj, base / "Melotte 15")
    check(tree(base / "Melotte 15") == before and not obj.exists(), "con carpetas abiertas dentro (Explorador)")
    for close in closers:
        close()
    fm.rename(base / "Melotte 15", obj)

    with open(obj / "light" / "Ha" / "a.fits", "rb"):                 # un archivo abierto sin permitir moverlo
        try:
            fm.rename(obj, base / "Melotte 15")
            check(False, "con un archivo abierto debía fallar")
        except PermissionError as exc:
            check(tree(obj) == before and not (base / "Melotte 15").exists(), "falla sin dejar nada a medias")
            check("Fits Organizer" in fm.blockers(obj), f"dice quién la usa {fm.blockers(obj)}")
            text = al._rename_error(obj, exc)
            check("la está usando" in text and "Fits Organizer" in text, text)

(base / "otra").mkdir()
try:
    fm.rename(obj, base / "otra")
    check(False, "no debía sobrescribir")
except FileExistsError:
    check(tree(obj) == before, "no sobrescribe ni fusiona")

print("\nTODO OK" if not fails else "\nFALLOS: " + "; ".join(fails))
sys.exit(1 if fails else 0)
