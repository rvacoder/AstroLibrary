@echo off
rem ============================================================
rem  Astro Library - portable launcher (Windows)
rem  Double-click to open the app. The first time it creates
rem  app\.venv\ and installs the dependencies there.
rem  Usage:  run.bat [folder]            opens the app (no console)
rem          run.bat --console [folder]  keeps a console to see errors
rem          run.bat --reinstall         deletes .venv and creates it again
rem ============================================================
setlocal EnableExtensions
title Astro Library

set "CONSOLE=0"
set "REINSTALL=0"
set "ARGS="
rem Arguments are read before changing folder, so relative paths still work.
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--console" (set "CONSOLE=1") else if /i "%~1"=="--reinstall" (set "REINSTALL=1") else set ARGS=%ARGS% "%~f1"
shift /1
goto parse
:parsed

set "APP_DIR=%~dp0app\"
if not exist "%APP_DIR%fits_organizer\__main__.py" (
    echo [ERROR] The "app" folder is missing next to run.bat.
    echo         Extract the whole .zip before running it.
    goto fail
)
cd /d "%APP_DIR%"

set "VENV=%APP_DIR%.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "VPYW=%VENV%\Scripts\pythonw.exe"
set "STAMP=%VENV%\requirements.installed.txt"
rem Everything stays inside the app folder, pip cache included.
set "PIP_CACHE_DIR=%APP_DIR%.cache\pip"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PYTHONNOUSERSITE=1"
set "CHECK=import PySide6, pyqtgraph, numpy, astropy, sep, send2trash"

if "%REINSTALL%"=="1" if exist "%VENV%" (
    echo Deleting .venv to reinstall...
    rmdir /s /q "%VENV%"
)

if not exist "%VPY%" goto create_venv
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken_venv
goto check_deps

:broken_venv
echo [!] The .venv environment does not work (for example, the folder comes from
echo     another PC or its Python was uninstalled). It will be created again.
rmdir /s /q "%VENV%"
goto create_venv

:create_venv
call :find_python
if not defined BASEPY goto no_python
echo.
echo === First run: creating the environment in app\.venv with "%BASEPY%" ===
%BASEPY% -m venv "%VENV%"
if errorlevel 1 (
    echo [ERROR] Could not create the virtual environment.
    goto fail
)
"%VPY%" -m pip install --upgrade pip
goto install

:check_deps
rem Reinstall if requirements.txt changed or a package is missing.
if not exist "%STAMP%" goto install
fc /b "requirements.txt" "%STAMP%" >nul 2>&1
if errorlevel 1 goto install
"%VPY%" -c "%CHECK%" >nul 2>&1
if errorlevel 1 goto install
goto launch

:install
echo.
echo === Installing dependencies (only the first time, it may take a few minutes) ===
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] The dependencies could not be installed. Check your internet connection.
    goto fail
)
"%VPY%" -c "%CHECK%"
if errorlevel 1 (
    echo [ERROR] The dependencies were installed but cannot be imported.
    goto fail
)
copy /y "requirements.txt" "%STAMP%" >nul
echo Dependencies ready.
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
    echo [ERROR] The app ended with an error, see the message above.
    pause
    exit /b 1
)
exit /b 0

:find_python
rem Prefer versions with prebuilt PySide6/sep packages; then any 3.10+.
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
echo [ERROR] Python 3.10 or later was not found on this computer.
echo   Install it from https://www.python.org/downloads/windows/
echo   (tick "Add python.exe to PATH" or keep the "py launcher" installed),
echo   or from a terminal:  winget install Python.Python.3.12
echo   Then open run.bat again.
goto fail

:fail
echo.
pause
exit /b 1
