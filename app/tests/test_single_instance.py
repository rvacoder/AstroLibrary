"""Una sola instancia de la app (single_instance.py) — pedido 2026-12-16.

1. La primera instancia obtiene el candado; una segunda (otro proceso) no lo obtiene y le avisa a la primera.
2. La primera recibe el aviso (``on_activate``).
3. Al liberar (o morir) la primera, otra instancia puede abrir.
Sin FITS ni ventanas (QCoreApplication). Uso: python tests/test_single_instance.py <carpeta_app>
"""
import subprocess
import sys
import tempfile
from pathlib import Path

def _app_arg() -> str:
    if "--app" in sys.argv:
        return sys.argv[sys.argv.index("--app") + 1]
    return sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "."


APP = Path(_app_arg()).resolve()
sys.path.insert(0, str(APP))

from PySide6.QtCore import QCoreApplication, QElapsedTimer  # noqa: E402

from astro_library.single_instance import SingleInstance  # noqa: E402


def child(folder: str) -> int:
    """Segunda instancia: 0 = pudo abrir (principal), 3 = ya había otra (avisó y sale)."""
    QCoreApplication(sys.argv)
    guard = SingleInstance(Path(folder))
    ok = guard.acquire()
    guard.release()
    return 0 if ok else 3


def run_child(folder: Path, app) -> int:
    proc = subprocess.Popen([sys.executable, __file__, "--child", str(folder), "--app", str(APP)])
    t = QElapsedTimer()
    t.start()
    while proc.poll() is None and t.elapsed() < 20000:
        app.processEvents()          # la primera instancia atiende el aviso mientras la segunda corre
    return proc.wait(timeout=5)


def main() -> None:
    app = QCoreApplication(sys.argv)
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        guard = SingleInstance(folder)
        activated = []
        guard.on_activate = lambda: activated.append(1)
        assert guard.acquire(), "la primera instancia debe poder abrir"
        print("1 primera instancia: candado y servidor listos")

        code = run_child(folder, app)
        assert code == 3, f"la segunda no debía abrir (código {code})"
        assert activated, "la primera no recibió el aviso de la segunda"
        print("2 segunda instancia: sale (código 3) y la primera recibe el aviso", len(activated))

        guard.release()
        code = run_child(folder, app)
        assert code == 0, f"liberada la primera, otra debe poder abrir (código {code})"
        print("3 tras cerrar la primera, otra instancia abre")
    print("OK")


if __name__ == "__main__":
    if "--child" in sys.argv:
        i = sys.argv.index("--child")
        sys.exit(child(sys.argv[i + 1]))
    main()
