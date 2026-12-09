import sys, os
import tempfile
sys.path.insert(0, os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")); os.chdir(tempfile.gettempdir())
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from fits_organizer import main as m
app = QApplication([]); ic = m.app_icon()
assert not ic.isNull(), "icono vacío"
app.setWindowIcon(ic)
w = m.MainWindow(); w.show()
sizes = [ (s.width(), s.height()) for s in ic.availableSizes()]
print("sizes", sizes)
assert not w.windowIcon().isNull()
print("window icon ok", w.windowIcon().pixmap(64,64).size())
# sin assets -> icono vacío, sin excepciones
m.ASSETS_DIR = m.ASSETS_DIR.parent / "no_existe"
assert m.app_icon().isNull()
m._set_windows_app_id()
print("OK")
