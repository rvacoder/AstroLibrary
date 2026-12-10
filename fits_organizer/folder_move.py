"""
folder_move.py
==============

Renombrar una carpeta aunque algo la esté mirando. Sin Qt.

En Windows (NTFS) no se puede renombrar una carpeta mientras otro programa tenga abierta **alguna carpeta de dentro**
(el Explorador lo hace al haber entrado en ella: ``[WinError 5] Acceso denegado``), aunque sí se puede mover lo que
contiene. ``rename`` lo intenta de una vez (con un reintento breve, por antivirus o indexado) y, si no, crea la
carpeta nueva, le pasa el contenido y quita la vieja. Nunca sobrescribe; si algo no se deja mover, deshace lo hecho.

``blockers`` dice qué programas tienen abierto algo de la carpeta, para explicar un fallo.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

RETRIES = (0.1, 0.3, 0.6)                 # segundos de espera entre intentos
_MAX_SCANNED = 2000                       # entradas que se miran al buscar qué bloquea


def _rename_retry(src: Path, dst: Path) -> None:
    for wait in (*RETRIES, None):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _move(src: Path, dst: Path, done: list) -> None:
    """Mueve ``src`` a ``dst`` (que no existe); una carpeta que no se deje renombrar se pasa por partes."""
    try:
        os.rename(src, dst)
        done.append((src, dst))
        return
    except PermissionError:
        if not src.is_dir() or src.is_symlink():
            _rename_retry(src, dst)
            done.append((src, dst))
            return
    dst.mkdir()
    done.append((None, dst))                              # carpeta creada
    for child in sorted(src.iterdir()):
        _move(child, dst / child.name, done)
    src.rmdir()
    done.append((src, None))                              # carpeta quitada


def _undo(done: list) -> None:
    for src, dst in reversed(done):
        try:
            if src is None:
                dst.rmdir()
            elif dst is None:
                src.mkdir(exist_ok=True)
            else:
                os.rename(dst, src)
        except OSError:
            pass


def rename(old: Path, new: Path) -> None:
    """Renombra la carpeta ``old`` a ``new``. Lanza ``OSError`` y no deja nada cambiado si no se puede."""
    old, new = Path(old), Path(new)
    same = new.exists() and os.path.samefile(old, new)    # solo cambian mayúsculas / minúsculas
    if new.exists() and not same:
        raise FileExistsError(str(new))
    try:
        _rename_retry(old, new)
        return
    except PermissionError:
        if sys.platform != "win32" or not old.is_dir():
            raise
    done: list = []
    try:
        if same:                                          # a través de un nombre temporal
            temp = old.with_name(old.name + ".renaming")
            if temp.exists():
                raise FileExistsError(str(temp))
            _move(old, temp, done)
            _move(temp, new, done)
        else:
            _move(old, new, done)
    except OSError:
        _undo(done)
        raise


# --------------------------------------------------------------------------- #
# Qué la bloquea (Windows)
# --------------------------------------------------------------------------- #

def _process_name(pid: int) -> str:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return f"PID {pid}"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        ok = kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buf, ctypes.byref(size))
        return Path(buf.value).name if ok else f"PID {pid}"
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _pids(path: str, kernel, ntdll) -> set:
    # FILE_READ_ATTRIBUTES, compartiendo todo; FILE_FLAG_BACKUP_SEMANTICS para poder abrir carpetas
    handle = kernel.CreateFileW(path, 0x80, 7, None, 3, 0x02000000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return set()
    try:
        status = (ctypes.c_void_p * 2)()
        buf = (ctypes.c_size_t * 512)()
        # FileProcessIdsUsingFileInformation (47)
        if ntdll.NtQueryInformationFile(ctypes.c_void_p(handle), status, buf, ctypes.sizeof(buf), 47) != 0:
            return set()
        count = buf[0] & 0xFFFFFFFF
        return {int(buf[i + 1]) for i in range(min(count, len(buf) - 1))}
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def blockers(folder: Path) -> list[str]:
    """Programas que tienen abierto algo dentro de ``folder`` (nombres de ejecutable). Vacío si no se sabe."""
    if sys.platform != "win32":
        return []
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll")
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                                       ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
        found: set = set()
        seen = 0
        for dirpath, _dirs, files in os.walk(folder):
            for path in [dirpath] + [os.path.join(dirpath, f) for f in files]:
                found |= _pids(path, kernel, ntdll)
                seen += 1
            if seen > _MAX_SCANNED:
                break
        names = {"Fits Organizer" if pid == os.getpid() else _process_name(pid) for pid in found}
        return sorted(names, key=str.lower)
    except OSError:
        return []
