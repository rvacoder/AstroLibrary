@echo off
rem ============================================================
rem  Construye el ejecutable de Windows (PyInstaller, onedir) y lo comprime.
rem  Uso:  packaging\build_windows.bat [etiqueta]     (por defecto: dev)
rem  Requiere un Python 3.10-3.13 con las dependencias de requirements.txt y requirements-build.txt
rem  (mejor en un venv fuera del repo). Resultado: dist\Astro Library\ y AstroLibrary-<etiqueta>-windows.zip
rem ============================================================
setlocal
cd /d "%~dp0\.."
set "TAG=%~1"
if "%TAG%"=="" set "TAG=dev"
python -m PyInstaller packaging\fits_organizer.spec --noconfirm --clean || exit /b 1
rem La licencia y las de terceros, tambien a la vista junto al .exe
copy /y LICENSE "dist\Astro Library\LICENSE.txt" >nul || exit /b 1
xcopy /e /i /y /q third_party_licenses "dist\Astro Library\third_party_licenses" >nul || exit /b 1
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Astro Library' -DestinationPath 'AstroLibrary-%TAG%-windows.zip' -CompressionLevel Optimal -Force" || exit /b 1
echo Listo: AstroLibrary-%TAG%-windows.zip
