"""
session_cache.py
================

Remembers what reading the FITS headers of each ``Session_...`` folder found (first night, last night, focal length,
frames per object), so Import does not have to open every frame of the library each time. No Qt.

A session is trusted again only while its folder fingerprint (``scan_snapshot.fingerprint``: relative names, sizes and
modification times, never opening a file) is the same as when it was read. Anything else is read again. The cache lives
in the app's user folder (``scan_snapshot.CACHE_DIR``), not in the library, and it is only a cache: deleting it, or any
parse / version mismatch, just means the sessions are read again.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Callable, Optional

from . import scan_snapshot as snap

CACHE_VERSION = 1


def cache_path(root: Path) -> Path:
    key = os.path.normcase(os.path.abspath(str(root)))
    return snap.CACHE_DIR / f"session_meta_{hashlib.sha1(key.encode('utf-8', 'surrogatepass')).hexdigest()[:16]}.json"


def key_of(camera: str, year: str, name: str) -> str:
    return f"{camera}/{year}/{name}".casefold()


def load(root: Path) -> dict:
    """``{key: {"fp", "first", "last", "focal", "objects"}}`` (empty if missing or unreadable)."""
    try:
        data = json.loads(cache_path(root).read_text(encoding="utf-8"))
        if data.get("version") == CACHE_VERSION and isinstance(data.get("sessions"), dict):
            return data["sessions"]
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def save(root: Path, entries: dict) -> None:
    path = cache_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": CACHE_VERSION, "sessions": entries}, fh)
        os.replace(tmp, path)
    except OSError:
        pass                                   # read-only user folder: it is just not remembered


def entry_of(fingerprint: str, session) -> dict:
    return {"fp": fingerprint, "first": session.first_night, "last": session.last_night, "focal": session.focal,
            "objects": dict(session.objects)}


def fresh(entry: Optional[dict], fingerprint: str) -> bool:
    return bool(entry) and bool(fingerprint) and entry.get("fp") == fingerprint \
        and isinstance(entry.get("objects"), dict) and isinstance(entry.get("first"), str) \
        and isinstance(entry.get("last"), str)


def select(folders: list, recent: Optional[int], nights: Optional[list] = None, gap: int = 7) -> list:
    """Which session folders of ONE camera are worth reading.

    ``folders`` = ``[(start_date "YYYY-MM-DD", item)]``. ``recent=None`` keeps all. Otherwise: the ``recent`` newest
    sessions, plus every session whose span (its start date up to the start of the next one) comes within ``gap`` days
    of the imported ``nights``. Dates come from the folder names, so no header is read to decide."""
    from datetime import date, timedelta
    ordered = sorted(folders, key=lambda f: f[0])
    if recent is None or len(ordered) <= recent:
        return [i for _d, i in ordered]
    keep = {id(i) for _d, i in ordered[-max(recent, 0):]} if recent > 0 else set()
    if nights:
        try:
            low = date.fromisoformat(min(nights)) - timedelta(days=gap)
            high = date.fromisoformat(max(nights)) + timedelta(days=gap)
        except ValueError:
            low = high = None
        if low is not None:
            for n, (start, item) in enumerate(ordered):
                try:
                    begins = date.fromisoformat(start)
                    ends = date.fromisoformat(ordered[n + 1][0]) if n + 1 < len(ordered) else None
                except ValueError:
                    keep.add(id(item))         # a name that is not a date: do not risk hiding it
                    continue
                if begins <= high and (ends is None or ends >= low):
                    keep.add(id(item))
    return [i for _d, i in ordered if id(i) in keep]
