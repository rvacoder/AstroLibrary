#!/bin/bash
# ============================================================
#  Fits Organizer - crea «Fits Organizer.app» en el Escritorio (macOS)
#  Es una app mínima con el icono (assets/fits_organizer.icns) que abre la app de esta
#  carpeta sin ventana de Terminal. Si falta instalar o actualizar las dependencias,
#  abre run.command en la Terminal para que se vea el progreso.
#  Se puede arrastrar al Dock o a Aplicaciones. Vuelve a ejecutar esto si mueves la carpeta.
# ============================================================
set -u

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
DEST="$HOME/Desktop/Fits Organizer.app"
ICNS="$APP_DIR/assets/fits_organizer.icns"

fail() {
    echo "[ERROR] $*"
    read -r -p "Pulsa Enter para cerrar..." _ || true
    exit 1
}

[ -f "$APP_DIR/fits_organizer/__main__.py" ] || fail "No se encuentra la carpeta fits_organizer junto a este archivo."
[ -f "$APP_DIR/run.command" ] || fail "No se encuentra run.command junto a este archivo."
chmod +x "$APP_DIR/run.command" 2>/dev/null || true

rm -rf "$DEST"
mkdir -p "$DEST/Contents/MacOS" "$DEST/Contents/Resources" || fail "No se pudo crear $DEST"
[ -f "$ICNS" ] && cp "$ICNS" "$DEST/Contents/Resources/fits_organizer.icns"

cat > "$DEST/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>            <string>Fits Organizer</string>
    <key>CFBundleDisplayName</key>     <string>Fits Organizer</string>
    <key>CFBundleIdentifier</key>      <string>local.fitsorganizer.launcher</string>
    <key>CFBundleExecutable</key>      <string>FitsOrganizer</string>
    <key>CFBundleIconFile</key>        <string>fits_organizer</string>
    <key>CFBundlePackageType</key>     <string>APPL</string>
    <key>CFBundleVersion</key>         <string>1.0</string>
    <key>CFBundleShortVersionString</key> <string>1.0</string>
    <key>LSMinimumSystemVersion</key>  <string>11.0</string>
    <key>NSHighResolutionCapable</key> <true/>
</dict>
</plist>
PLIST

{
    echo '#!/bin/bash'
    echo "# Generado por crear_acceso_directo.command: abre Fits Organizer de esta carpeta."
    printf 'APP_DIR=%q\n' "$APP_DIR"
    cat <<'LAUNCHER'
VPY="$APP_DIR/.venv/bin/python"
if [ ! -f "$APP_DIR/fits_organizer/__main__.py" ]; then
    /usr/bin/osascript -e 'display alert "Fits Organizer" message "No se encuentra la carpeta de la app (¿la has movido?). Vuelve a ejecutar crear_acceso_directo.command desde su nueva ubicación." as critical' >/dev/null 2>&1
    exit 1
fi
cd "$APP_DIR" || exit 1
# Entorno listo y al día (mismas comprobaciones que run.command): abre sin Terminal.
if [ -x "$VPY" ] && cmp -s "$APP_DIR/requirements.txt" "$APP_DIR/.venv/requirements.installed.txt" \
   && "$VPY" -c "import PySide6, pyqtgraph, numpy, astropy, sep, send2trash" >/dev/null 2>&1; then
    export PYTHONNOUSERSITE=1
    mkdir -p "$APP_DIR/.cache"
    exec "$VPY" -m fits_organizer "$@" >"$APP_DIR/.cache/fits_organizer.log" 2>&1
fi
# Primera vez o requirements.txt cambió: instala viendo el progreso en la Terminal.
exec /usr/bin/open -a Terminal "$APP_DIR/run.command"
LAUNCHER
} > "$DEST/Contents/MacOS/FitsOrganizer"
chmod +x "$DEST/Contents/MacOS/FitsOrganizer"
touch "$DEST"     # que el Finder recoja el icono

echo "Creado «Fits Organizer.app» en el Escritorio."
echo "Puedes arrastrarlo al Dock o a la carpeta Aplicaciones."
echo "Si mueves la carpeta de la app, vuelve a ejecutar este archivo."
sleep 3
exit 0
