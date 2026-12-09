@echo off
rem ============================================================
rem  Fits Organizer - crea un acceso directo en el Escritorio
rem  que abre run.bat con el icono de la app (assets\fits_organizer.ico).
rem  Se puede ejecutar de nuevo si mueves la carpeta de la app.
rem ============================================================
setlocal
cd /d "%~dp0"
if not exist "assets\fits_organizer.ico" (
    echo [ERROR] Falta assets\fits_organizer.ico junto a este archivo.
    pause
    exit /b 1
)
set "APP_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop');" ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Fits Organizer.lnk'));" ^
  "$s.TargetPath=Join-Path $env:APP_DIR 'run.bat';" ^
  "$s.WorkingDirectory=$env:APP_DIR;" ^
  "$s.IconLocation=(Join-Path $env:APP_DIR 'assets\fits_organizer.ico')+',0';" ^
  "$s.WindowStyle=7;" ^
  "$s.Description='Fits Organizer';" ^
  "$s.Save()"
if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    pause
    exit /b 1
)
echo Acceso directo "Fits Organizer" creado en el Escritorio.
echo Para anclarlo: clic derecho sobre el acceso directo, Anclar a Inicio.
timeout /t 4 >nul
exit /b 0
