# -*- mode: python ; coding: utf-8 -*-
# Spec de PyInstaller (modo onedir, sin consola). Se ejecuta desde la raíz del repo:
#     pyinstaller packaging/fits_organizer.spec --noconfirm --clean
# Resultado: dist/Astro Library/  (Astro Library.exe + _internal/ + data/ y assets/ dentro de _internal).
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [(str(ROOT / "data" / "filters.json"), "data"),
         (str(ROOT / "data" / "cameras.json"), "data"),
         (str(ROOT / "data" / "telescopes.json"), "data"),
         (str(ROOT / "assets" / "fits_organizer.ico"), "assets"),
         (str(ROOT / "assets" / "fits_organizer.png"), "assets"),
         (str(ROOT / "assets" / "astrovandrac_logo.png"), "assets"),
         (str(ROOT / "LICENSE"), "."),
         (str(ROOT / "third_party_licenses"), "third_party_licenses")]
binaries = []
hiddenimports = collect_submodules("fits_organizer") + ["PySide6.QtSvg"]

# astropy carga módulos y datos (unidades, IERS, configuración) por nombre; sep es una extensión compilada.
for pkg in ("astropy", "astropy_iers_data", "sep"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:  # noqa: BLE001  (astropy_iers_data solo existe en astropy >= 6)
        continue
    datas += d
    binaries += b
    hiddenimports += h

# Lo que la app no usa: menos tamaño. (scipy / matplotlib no son dependencias; astropy los trata como opcionales.)
excludes = ["tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest", "sphinx", "setuptools", "pip",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
            "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation",
            "PySide6.Qt3DExtras", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets",
            "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts", "PySide6.QtDataVisualization",
            "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtSensors",
            "PySide6.QtSerialPort", "PySide6.QtWebSockets", "PySide6.QtWebChannel", "PySide6.QtPositioning",
            "PySide6.QtRemoteObjects", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtTest", "PySide6.QtSql",
            "PySide6.QtSpatialAudio"]

a = Analysis([str(ROOT / "packaging" / "entry.py")],
             pathex=[str(ROOT)],
             binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             hookspath=[], runtime_hooks=[], excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Astro Library",
          console=bool(os.environ.get("FO_CONSOLE")),   # FO_CONSOLE=1: con consola para depurar
           icon=str(ROOT / "assets" / "fits_organizer.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Astro Library")
