#!/bin/bash
# ============================================================
#  Fits Organizer - lanzador portable (macOS, Intel y Apple Silicon)
#  Doble clic en el Finder para abrir la app. La primera vez crea .venv/
#  dentro de esta carpeta e instala las dependencias ahí (equivalente a run.bat).
#  Uso:  ./run.command [carpeta]            abre la app (la Terminal se puede cerrar)
#        ./run.command --console [carpeta]  la deja en primer plano para ver errores
#        ./run.command --reinstall          borra .venv y lo vuelve a crear
#  Si macOS no deja abrirlo: chmod +x run.command  (o: bash run.command)
# ============================================================
set -u

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$APP_DIR" || exit 1

VENV="$APP_DIR/.venv"
VPY="$VENV/bin/python"
STAMP="$VENV/requirements.installed.txt"
LOG="$APP_DIR/.cache/fits_organizer.log"
# Todo queda dentro de la carpeta de la app: caché de pip incluida.
export PIP_CACHE_DIR="$APP_DIR/.cache/pip"
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PYTHONNOUSERSITE=1
CHECK="import PySide6, pyqtgraph, numpy, astropy, sep, send2trash"

CONSOLE=0
REINSTALL=0
ARGS=()
for a in "$@"; do
    case "$a" in
        --console)   CONSOLE=1 ;;
        --reinstall) REINSTALL=1 ;;
        *)           ARGS+=("$a") ;;
    esac
done

fail() {
    echo
    echo "[ERROR] $*"
    echo
    read -r -p "Pulsa Enter para cerrar..." _ || true
    exit 1
}

[ -f "fits_organizer/__main__.py" ] || fail "No se encuentra la carpeta fits_organizer junto a run.command."

# Archivos descargados de internet: quita la marca de cuarentena de la carpeta de la app para que
# macOS no vuelva a bloquear crear_acceso_directo.command ni el entorno. No toca nada fuera de ella.
if command -v xattr >/dev/null 2>&1 && \
   xattr "$APP_DIR/run.command" "$APP_DIR/crear_acceso_directo.command" 2>/dev/null | grep -q com.apple.quarantine; then
    xattr -dr com.apple.quarantine "$APP_DIR" 2>/dev/null || true
fi

# Busca un Python 3.10+ con wheels de todas las dependencias (sep aún no tiene para 3.14).
# No usa /usr/bin/python3: es 3.9 y, sin las Command Line Tools, abre el diálogo de instalarlas.
version_ok() {   # $1 = ejecutable; 0 si es 3.10 a 3.13
    "$1" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)' >/dev/null 2>&1
}
find_python() {
    BASEPY=""
    local v d cand
    for v in 3.12 3.13 3.11 3.10; do
        for cand in "$(command -v "python$v" 2>/dev/null)" \
                    "/Library/Frameworks/Python.framework/Versions/$v/bin/python$v" \
                    "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v"; do
            if [ -n "$cand" ] && [ -x "$cand" ] && version_ok "$cand"; then BASEPY="$cand"; return 0; fi
        done
    done
    for d in "" /opt/homebrew/bin /usr/local/bin; do
        if [ -z "$d" ]; then cand="$(command -v python3 2>/dev/null)"; else cand="$d/python3"; fi
        [ "$cand" = "/usr/bin/python3" ] && continue
        if [ -n "$cand" ] && [ -x "$cand" ] && version_ok "$cand"; then BASEPY="$cand"; return 0; fi
    done
    return 1
}

no_python() {
    echo
    echo "[ERROR] No se encontró Python 3.10 a 3.13 en este Mac."
    echo "  Opción 1 (recomendada): instala Python 3.12 desde"
    echo "      https://www.python.org/downloads/macos/"
    echo "    (instalador «macOS 64-bit universal2»: vale para Intel y Apple Silicon)."
    echo "  Opción 2, con Homebrew (https://brew.sh):"
    echo "      brew install python@3.12"
    echo "  Luego vuelve a abrir run.command."
    if command -v python3.14 >/dev/null 2>&1; then
        echo "  (Tienes Python 3.14, pero «sep» aún no publica paquetes para 3.14.)"
    fi
    fail "Falta Python."
}

if [ "$REINSTALL" = 1 ] && [ -d "$VENV" ]; then
    echo "Borrando .venv para reinstalar..."
    rm -rf "$VENV"
fi

if [ -x "$VPY" ] && ! "$VPY" -c "import sys" >/dev/null 2>&1; then
    echo "[!] El entorno .venv no funciona (la carpeta viene de otro equipo o se desinstaló"
    echo "    el Python con el que se creó). Se va a recrear."
    rm -rf "$VENV"
fi

NEED_INSTALL=0
if [ ! -x "$VPY" ]; then
    find_python || no_python
    echo
    echo "=== Primera ejecución: creando entorno en .venv con $BASEPY ($("$BASEPY" -V 2>&1)) ==="
    "$BASEPY" -m venv "$VENV" || fail "No se pudo crear el entorno virtual."
    "$VPY" -m pip install --upgrade pip
    NEED_INSTALL=1
elif [ ! -f "$STAMP" ] || ! cmp -s "requirements.txt" "$STAMP"; then
    NEED_INSTALL=1                          # requirements.txt cambió
elif ! "$VPY" -c "$CHECK" >/dev/null 2>&1; then
    NEED_INSTALL=1                          # falta algún paquete
fi

if [ "$NEED_INSTALL" = 1 ]; then
    echo
    echo "=== Instalando dependencias en .venv (solo la primera vez, puede tardar unos minutos) ==="
    "$VPY" -m pip install -r requirements.txt || fail "Falló la instalación de dependencias. Revisa tu conexión a internet."
    "$VPY" -c "$CHECK" || fail "Las dependencias se instalaron pero no se pueden importar."
    cp "requirements.txt" "$STAMP"
    echo "Dependencias listas."
fi

if [ "$CONSOLE" = 1 ]; then
    "$VPY" -m fits_organizer ${ARGS[@]+"${ARGS[@]}"}
    rc=$?
    if [ $rc -ne 0 ]; then
        fail "La app terminó con un error (código $rc), ver el mensaje de arriba."
    fi
    exit 0
fi

# Modo normal: la app sigue abierta aunque se cierre esta ventana de la Terminal.
mkdir -p "$APP_DIR/.cache"
nohup "$VPY" -m fits_organizer ${ARGS[@]+"${ARGS[@]}"} >"$LOG" 2>&1 </dev/null &
disown 2>/dev/null || true
echo
echo "Fits Organizer se está abriendo. Ya puedes cerrar esta ventana."
echo "(Si no aparece, ábrelo con:  ./run.command --console  para ver el error; registro en .cache/fits_organizer.log)"
exit 0
