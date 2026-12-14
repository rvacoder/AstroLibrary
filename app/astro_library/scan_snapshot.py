"""
scan_snapshot.py
================

**Fast start of the Library.** Remembers what the last scan of a library found, so the next launch can show it
without touching the disk, and checks later (in the background) what really changed. No Qt.

Three pieces:

* ``fingerprint(folder)``: a cheap signature of one object folder (relative name, size and modification time of
  every file under it, taken from ``os.scandir``; no FITS is opened). Same signature = same result as last time.
* ``save(scan)`` / ``load(base)``: the last ``LibraryScan`` as a gzip JSON file in ``CACHE_DIR`` (the app's
  user folder, **not** the library, so it can be read even when the library's disk is unplugged).
* ``LibraryScan.fingerprints`` holds the signature each object had when it was read; ``library.verify_scan`` compares
  them and re-reads only the objects that differ.

The snapshot is only a cache: deleting it, or any parse / version mismatch, just means the next start does a normal
full scan. The JSON session of each object stays the single source of truth.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
from dataclasses import fields
from pathlib import Path
from typing import Callable, Optional

from . import USER_DIR

SNAPSHOT_VERSION = 1
CACHE_DIR = USER_DIR / "scan_cache"          # tests point it elsewhere


def _never() -> bool:
    return False


# ------------------------------------------------------------------ fingerprint #
def fingerprint(folder: Path, cancelled: Callable[[], bool] = _never) -> str:
    """Signature of everything under ``folder``: ``(relative path, size, mtime)`` of each file, hashed.
    Uses only directory listings (``os.scandir``), never opens a file. Empty string if the folder cannot be read."""
    folder = Path(folder)
    entries: list = []
    stack = [(str(folder), "")]
    try:
        while stack:
            if cancelled():
                return ""
            top, rel = stack.pop()
            with os.scandir(top) as it:
                for e in it:
                    name = f"{rel}{e.name}"
                    try:
                        if e.is_dir(follow_symlinks=False):
                            entries.append((name + "/", 0, 0))
                            stack.append((e.path, name + "/"))
                        else:
                            info = e.stat(follow_symlinks=False)
                            entries.append((name, info.st_size, info.st_mtime_ns))
                    except OSError:
                        entries.append((name, -1, -1))
    except OSError:
        return ""
    entries.sort()
    digest = hashlib.blake2b(digest_size=16)
    for name, size, mtime in entries:
        digest.update(f"{name}\0{size}\0{mtime}\n".encode("utf-8", "surrogatepass"))
    return f"{len(entries)}:{digest.hexdigest()}"


def is_available(base: Path) -> bool:
    """¿Se puede leer la carpeta base? (disco conectado). Puede tardar en una unidad de red caída: no usar en la UI."""
    try:
        return Path(base).is_dir()
    except OSError:
        return False


# ------------------------------------------------------------------ files #
def snapshot_path(base: Path) -> Path:
    key = os.path.normcase(os.path.abspath(str(base)))
    return CACHE_DIR / f"library_scan_{hashlib.sha1(key.encode('utf-8', 'surrogatepass')).hexdigest()[:16]}.json.gz"


def _stats_to(stats) -> dict:
    return {"frames": stats.frames, "seconds": stats.seconds, "accepted": stats.accepted,
            "accepted_seconds": stats.accepted_seconds, "rejected": stats.rejected,
            "unanalyzed": stats.unanalyzed, "nights": sorted(stats.nights)}


def _stats_from(lib, data: dict):
    return lib.Stats(data["frames"], data["seconds"], data["accepted"], data["accepted_seconds"],
                     data["rejected"], data["unanalyzed"], set(data["nights"]))


_PLAIN_OBJECT_FIELDS = ("name", "calibration_inside", "ignored", "has_session", "session_error", "layout", "camera",
                        "year", "session", "gear", "prepared", "calibration_bytes", "unreadable_reasons",
                        "ignored_kinds", "calibration_files",
                        "reanalysis")


def _object_to(obj) -> dict:
    data = {k: getattr(obj, k) for k in _PLAIN_OBJECT_FIELDS}
    data["path"] = str(obj.path)
    data["total"] = _stats_to(obj.total)
    data["filters"] = {k: _stats_to(v) for k, v in obj.filters.items()}
    data["unreadable"] = [str(p) for p in obj.unreadable]
    data["columns"] = [[k[0], k[1], k[2], [c.filter, c.exptime, c.width, c.height]] for k, c in obj.columns.items()]
    data["shots"] = [[getattr(s, f.name) for f in fields(s)] for s in obj.shots]
    return data


def _object_from(lib, data: dict):
    obj = lib.LibraryObject(data["name"], Path(data["path"]))
    for k in _PLAIN_OBJECT_FIELDS[1:]:
        setattr(obj, k, data.get(k) if k == "reanalysis" else data[k])     # lecturas anteriores no lo traen
    obj.total = _stats_from(lib, data["total"])
    obj.filters = {k: _stats_from(lib, v) for k, v in data["filters"].items()}
    obj.unreadable = [Path(p) for p in data["unreadable"]]
    obj.columns = {(p, m, s): lib.FrameColumns(*c) for p, m, s, c in data["columns"]}
    obj.shots = [lib.Shot(*row) for row in data["shots"]]
    return obj


def _node_to(node) -> list:
    return [node.name, str(node.path), node.kind, node.files, str(node.obj) if node.obj is not None else None,
            node.readonly, node.shown, [_node_to(c) for c in node.children]]


def _node_from(lib, data: list):
    name, path, kind, files, obj, readonly, shown, children = data
    return lib.Node(name, Path(path), kind, files, Path(obj) if obj is not None else None, readonly, shown,
                    [_node_from(lib, c) for c in children])


def to_dict(scan) -> dict:
    from . import analysis_cache as ac
    return {
        "version": SNAPSHOT_VERSION, "analysis_version": ac.ANALYSIS_VERSION, "base": str(scan.base),
        "objects": [_object_to(o) for o in scan.objects],
        "calibration": [[b.kind, b.name, str(b.path), b.files, b.bytes] for b in scan.calibration],
        "other_folders": list(scan.other_folders), "loose_files": scan.loose_files,
        "errors": [list(e) for e in scan.errors],
        "sessions": [[s.camera, s.year, s.name, str(s.path), s.flats, s.darkflats] for s in scan.sessions],
        "ignored_kinds": dict(scan.ignored_kinds), "fingerprints": dict(scan.fingerprints),
        "tree": None if scan.tree is None else [_node_to(n) for n in scan.tree],
    }


def from_dict(data: dict):
    from . import analysis_cache as ac
    from . import library as lib
    if data.get("version") != SNAPSHOT_VERSION or data.get("analysis_version") != ac.ANALYSIS_VERSION:
        raise ValueError("snapshot of another version")
    scan = lib.LibraryScan(Path(data["base"]))
    scan.objects = [_object_from(lib, o) for o in data["objects"]]
    scan.calibration = [lib.CalibBatch(k, n, Path(p), f, b) for k, n, p, f, b in data["calibration"]]
    scan.other_folders = list(data["other_folders"])
    scan.loose_files = data["loose_files"]
    scan.errors = [tuple(e) for e in data["errors"]]
    scan.sessions = [lib.SessionRow(c, y, n, Path(p), f, d) for c, y, n, p, f, d in data["sessions"]]
    scan.ignored_kinds = dict(data["ignored_kinds"])
    scan.fingerprints = dict(data["fingerprints"])
    if data.get("tree") is None:
        raise ValueError("snapshot without folder tree")
    scan.tree = [_node_from(lib, n) for n in data["tree"]]
    scan.from_snapshot = True
    return scan


def save(scan) -> bool:
    """Writes the snapshot of ``scan`` (atomically). Never raises: a cache that cannot be written is only slower."""
    if scan.cancelled or scan.offline or scan.tree is None:
        return False
    path = snapshot_path(scan.base)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = gzip.compress(json.dumps(to_dict(scan), ensure_ascii=False, separators=(",", ":"))
                                .encode("utf-8", "surrogatepass"), compresslevel=3)
        fd, tmp = tempfile.mkstemp(prefix="scan_", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except (OSError, TypeError, ValueError):
        return False
    return True


def load(base: Path):
    """The last snapshot of ``base`` or ``None`` (missing, damaged, another version or another library)."""
    path = snapshot_path(base)
    try:
        with gzip.open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8", "surrogatepass"))
        scan = from_dict(data)
    except (OSError, EOFError, ValueError, KeyError, TypeError, IndexError):
        return None
    if os.path.normcase(os.path.abspath(str(scan.base))) != os.path.normcase(os.path.abspath(str(base))):
        return None
    scan.base = Path(base)
    return scan


def forget(base: Path) -> None:
    try:
        snapshot_path(base).unlink()
    except OSError:
        pass
