@echo off
rem ============================================================
rem  Fits Organizer - lanzador portable (Windows)
rem  Doble clic para abrir la app. La primera vez crea .venv\
rem  dentro de esta carpeta e instala las dependencias ahi.
rem  Uso:  run.bat [carpeta]           abre la app (sin consola)
rem        run.bat --console [carpeta] abre con consola para ver errores
rem        run.bat --reinstall         borra .venv y lo vuelve a crear
rem ============================================================
setlocal EnableExtensions
title Fits Organizer
cd /d "%~dp0"

set "APP_DIR=%~dp0"
set "VENV=%APP_DIR%.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "VPYW=%VENV%\Scripts\pythonw.exe"
set "STAMP=%VENV%\requirements.installed.txt"
rem Todo queda dentro de la carpeta de la app: cache de pip incluida.
set "PIP_CACHE_DIR=%APP_DIR%.cache\pip"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PYTHONNOUSERSITE=1"
set "CHECK=import PySide6, pyqtgraph, numpy, astropy, sep, send2trash"

set "CONSOLE=0"
set "REINSTALL=0"
set "ARGS="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--console" (set "CONSOLE=1") else if /i "%~1"=="--reinstall" (set "REINSTALL=1") else set ARGS=%ARGS% "%~1"
shift
goto parse
:parsed

if not exist "fits_organizer\__main__.py" (
    echo [ERROR] No se encuentra la carpeta fits_organizer junto a run.bat.
    goto fail
)

if "%REINSTALL%"=="1" if exist "%VENV%" (
    echo Borrando .venv para reinstalar...
    rmdir /s /q "%VENV%"
)

if not exist "%VPY%" goto create_venv
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken_venv
goto check_deps

:broken_venv
echo [!] El entorno .venv no funciona (por ejemplo, la carpeta viene de otro PC
echo     o se desinstalo el Python con el que se creo). Se va a recrear.
rmdir /s /q "%VENV%"
goto create_venv

:create_venv
call :find_python
if not defined BASEPY goto no_python
echo.
echo === Primera ejecucion: creando entorno en .venv con "%BASEPY%" ===
%BASEPY% -m venv "%VENV%"
if errorlevel 1 (
    echo [ERROR] No se pudo crear el entorno virtual.
    goto fail
)
"%VPY%" -m pip install --upgrade pip
goto install

:check_deps
rem Reinstala si requirements.txt cambio o si falta algun paquete.
if not exist "%STAMP%" goto install
fc /b "requirements.txt" "%STAMP%" >nul 2>&1
if errorlevel 1 goto install
"%VPY%" -c "%CHECK%" >nul 2>&1
if errorlevel 1 goto install
goto launch

:install
echo.
echo === Instalando dependencias en .venv (solo la primera vez, puede tardar unos minutos) ===
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Fallo la instalacion de dependencias. Revisa tu conexion a internet.
    goto fail
)
"%VPY%" -c "%CHECK%"
if errorlevel 1 (
    echo [ERROR] Las dependencias se instalaron pero no se pueden importar.
    goto fail
)
copy /y "requirements.txt" "%STAMP%" >nul
echo Dependencias listas.
goto launch

:launch
if "%CONSOLE%"=="1" goto launch_console
if not exist "%VPYW%" goto launch_console
start "" "%VPYW%" -m fits_organizer %ARGS%
exit /b 0

:launch_console
"%VPY%" -m fits_organizer %ARGS%
if errorlevel 1 (
    echo.
    echo [ERROR] La app termino con un error, ver el mensaje de arriba.
    pause
    exit /b 1
)
exit /b 0

:find_python
rem Prefiere versiones con wheels seguros para PySide6/sep; luego cualquier 3.10+.
set "BASEPY="
for %%V in (3.12 3.13 3.11 3.10) do (
    if not defined BASEPY (
        py -%%V -c "import sys" >nul 2>&1 && set "BASEPY=py -%%V"
    )
)
if defined BASEPY goto :eof
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASEPY=py -3"
if defined BASEPY goto :eof
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASEPY=python"
goto :eof

:no_python
echo.
echo [ERROR] No se encontro Python 3.10 o superior en este equipo.
echo   Instalalo desde https://www.python.org/downloads/windows/
echo   (marca "Add python.exe to PATH" o deja instalado el "py launcher"),
echo   o en una terminal:  winget install Python.Python.3.12
echo   Luego vuelve a abrir run.bat.
goto fail

:fail
echo.
pause
exit /b 1
