@echo off
rem ============================================================
rem  Astro Library - creates a shortcut on the Desktop that runs
rem  run.bat with the app icon (app\assets\astro_library.ico).
rem  Run it again if you move the app folder.
rem ============================================================
setlocal
cd /d "%~dp0"
if not exist "app\assets\astro_library.ico" (
    echo [ERROR] app\assets\astro_library.ico is missing. Extract the whole .zip first.
    pause
    exit /b 1
)
set "ROOT_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop');" ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Astro Library.lnk'));" ^
  "$s.TargetPath=Join-Path $env:ROOT_DIR 'run.bat';" ^
  "$s.WorkingDirectory=$env:ROOT_DIR;" ^
  "$s.IconLocation=(Join-Path $env:ROOT_DIR 'app\assets\astro_library.ico')+',0';" ^
  "$s.WindowStyle=7;" ^
  "$s.Description='Astro Library';" ^
  "$s.Save()"
if errorlevel 1 (
    echo [ERROR] Could not create the shortcut.
    pause
    exit /b 1
)
echo The "Astro Library" shortcut was created on the Desktop.
echo To pin it: right-click the shortcut, Pin to Start.
timeout /t 4 >nul
exit /b 0
