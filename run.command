#!/bin/bash
# ============================================================
#  Astro Library - portable launcher (macOS, Intel and Apple Silicon)
#  Double-click it in Finder to open the app. The first time it creates app/.venv/
#  and installs the dependencies there (same as run.bat on Windows).
#  Usage:  ./run.command [folder]            opens the app (Terminal can be closed)
#          ./run.command --console [folder]  keeps it in the foreground to see errors
#          ./run.command --reinstall         deletes .venv and creates it again
#  If macOS does not let you open it: chmod +x run.command  (or: bash run.command)
# ============================================================
set -u

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
APP_DIR="$ROOT_DIR/app"
START_DIR="$PWD"

VENV="$APP_DIR/.venv"
VPY="$VENV/bin/python"
STAMP="$VENV/requirements.installed.txt"
LOG="$APP_DIR/.cache/astro_library.log"
# Everything stays inside the app folder, pip cache included.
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
        /*)          ARGS+=("$a") ;;
        *)           ARGS+=("$START_DIR/$a") ;;     # relative to where it was launched from
    esac
done

fail() {
    echo
    echo "[ERROR] $*"
    echo
    read -r -p "Press Enter to close..." _ || true
    exit 1
}

[ -f "$APP_DIR/fits_organizer/__main__.py" ] || fail "The 'app' folder is missing next to run.command. Extract the whole .zip first."
cd "$APP_DIR" || exit 1

# Files downloaded from the internet: remove the quarantine flag from this folder so macOS does not
# block create_desktop_shortcut.command or the environment again. Nothing outside it is touched.
if command -v xattr >/dev/null 2>&1 && \
   xattr "$ROOT_DIR/run.command" "$ROOT_DIR/create_desktop_shortcut.command" 2>/dev/null | grep -q com.apple.quarantine; then
    xattr -dr com.apple.quarantine "$ROOT_DIR" 2>/dev/null || true
fi

# Look for a Python 3.10+ with prebuilt packages for every dependency (sep has none for 3.14 yet).
# /usr/bin/python3 is not used: it is 3.9 and, without the Command Line Tools, it asks to install them.
version_ok() {   # $1 = executable; 0 if it is 3.10 to 3.13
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
    echo "[ERROR] Python 3.10 to 3.13 was not found on this Mac."
    echo "  Option 1 (recommended): install Python 3.12 from"
    echo "      https://www.python.org/downloads/macos/"
    echo "    (the 'macOS 64-bit universal2' installer works on Intel and Apple Silicon)."
    echo "  Option 2, with Homebrew (https://brew.sh):"
    echo "      brew install python@3.12"
    echo "  Then open run.command again."
    if command -v python3.14 >/dev/null 2>&1; then
        echo "  (You have Python 3.14, but 'sep' does not publish packages for 3.14 yet.)"
    fi
    fail "Python is missing."
}

if [ "$REINSTALL" = 1 ] && [ -d "$VENV" ]; then
    echo "Deleting .venv to reinstall..."
    rm -rf "$VENV"
fi

if [ -x "$VPY" ] && ! "$VPY" -c "import sys" >/dev/null 2>&1; then
    echo "[!] The .venv environment does not work (the folder comes from another computer or"
    echo "    its Python was uninstalled). It will be created again."
    rm -rf "$VENV"
fi

NEED_INSTALL=0
if [ ! -x "$VPY" ]; then
    find_python || no_python
    echo
    echo "=== First run: creating the environment in app/.venv with $BASEPY ($("$BASEPY" -V 2>&1)) ==="
    "$BASEPY" -m venv "$VENV" || fail "Could not create the virtual environment."
    "$VPY" -m pip install --upgrade pip
    NEED_INSTALL=1
elif [ ! -f "$STAMP" ] || ! cmp -s "requirements.txt" "$STAMP"; then
    NEED_INSTALL=1                          # requirements.txt changed
elif ! "$VPY" -c "$CHECK" >/dev/null 2>&1; then
    NEED_INSTALL=1                          # a package is missing
fi

if [ "$NEED_INSTALL" = 1 ]; then
    echo
    echo "=== Installing dependencies (only the first time, it may take a few minutes) ==="
    "$VPY" -m pip install -r requirements.txt || fail "The dependencies could not be installed. Check your internet connection."
    "$VPY" -c "$CHECK" || fail "The dependencies were installed but cannot be imported."
    cp "requirements.txt" "$STAMP"
    echo "Dependencies ready."
fi

if [ "$CONSOLE" = 1 ]; then
    "$VPY" -m fits_organizer ${ARGS[@]+"${ARGS[@]}"}
    rc=$?
    if [ $rc -ne 0 ]; then
        fail "The app ended with an error (code $rc), see the message above."
    fi
    exit 0
fi

# Normal mode: the app stays open even if this Terminal window is closed.
mkdir -p "$APP_DIR/.cache"
nohup "$VPY" -m fits_organizer ${ARGS[@]+"${ARGS[@]}"} >"$LOG" 2>&1 </dev/null &
disown 2>/dev/null || true
echo
echo "Astro Library is opening. You can close this window."
echo "(If it does not show up, run  ./run.command --console  to see the error; log in app/.cache/astro_library.log)"
exit 0
