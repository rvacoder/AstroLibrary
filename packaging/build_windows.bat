@echo off
rem ============================================================
rem  Construye el ejecutable de Windows (PyInstaller, onedir) y lo comprime.
rem  Uso:  packaging\build_windows.bat [etiqueta]     (por defecto: dev)
rem  Requiere un Python 3.10-3.13 con las dependencias de requirements.txt y requirements-build.txt
rem  (mejor en un venv fuera del repo). Resultado: dist\Fits Organizer\ y FitsOrganizer-<etiqueta>-windows.zip
rem ============================================================
setlocal
cd /d "%~dp0\.."
set "TAG=%~1"
if "%TAG%"=="" set "TAG=dev"
python -m PyInstaller packaging\fits_organizer.spec --noconfirm --clean || exit /b 1
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Fits Organizer' -DestinationPath 'FitsOrganizer-%TAG%-windows.zip' -CompressionLevel Optimal -Force" || exit /b 1
echo Listo: FitsOrganizer-%TAG%-windows.zip
