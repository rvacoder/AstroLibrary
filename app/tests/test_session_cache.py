"""Import reads fewer sessions: per-session cache + «newest N plus nearby» limit (offscreen, synthetic FITS).

Usage: QT_QPA_PLATFORM=offscreen python tests/test_session_cache.py <app folder>
"""
import os
import sys
import tempfile
from functools import partial
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
from make_fits import make_fits as _make_fits                    # noqa: E402
from fits_organizer import catalog as cat, importer as im        # noqa: E402
from fits_organizer import scan_snapshot as snap, session_cache as sc   # noqa: E402

make_fits = partial(_make_fits, FOCALLEN=854)
fails = []


def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


tmp = Path(tempfile.mkdtemp(prefix="sc_"))
snap.CACHE_DIR = tmp / "cache"
base = tmp / "base"
cam = base / "Camera-Mono" / "2025"
dates = ["2025-01-10", "2025-02-10", "2025-03-10", "2025-04-10", "2025-05-10", "2025-06-10"]
for d in dates:
    s = cam / f"Session_{d}_T854"
    for i in range(2):
        make_fits(s / "M31" / "light" / "LPRO" / f"Light_{d}_{i}.fits", date_obs=f"{d}T22:0{i}:00")

reads: list = []
real = cat.read_header
cat.read_header = lambda p, *a, **k: (reads.append(p), real(p, *a, **k))[1]

# 1. first time: everything is read; second time nothing
sessions = cat.find_sessions(base)
check(len(sessions) == 6 and len(reads) == 12, f"first pass reads all frames ({len(reads)})")
reads.clear()
again = cat.find_sessions(base)
check(not reads, "second pass reads no header (cache)")
check([(s.first_night, s.last_night, s.focal, s.objects) for s in again]
      == [(s.first_night, s.last_night, s.focal, s.objects) for s in sessions], "cached sessions are identical")

# 2. a changed folder is read again, the others not
make_fits(cam / "Session_2025-03-10_T854" / "M31" / "light" / "LPRO" / "Light_new.fits", date_obs="2025-03-12T22:00:00")
again = cat.find_sessions(base)
check(len(reads) == 3, f"only the changed session is read again ({len(reads)})")
check(next(s for s in again if "03-10" in s.name).last_night == "2025-03-12", "its new last night is seen")
reads.clear()

# 3. limit: newest 3, no nights
got = cat.find_sessions(base, recent=3)
check(len(got) == 6 and [s.date for s in got if s.loaded] == dates[3:], "recent=3 reads the newest three, lists all")
# 4. nearby old session is kept
got = cat.find_sessions(base, recent=2, nights=["2025-02-12"], gap=7)
check({s.date for s in got if s.loaded} == {"2025-01-10", "2025-02-10", "2025-05-10", "2025-06-10"}, "near sessions are read")
got = cat.find_sessions(base, recent=2, nights=["2025-03-20"], gap=7)
check("2025-03-10" in {s.date for s in got if s.loaded}, "session whose span covers the nights is read")
check(sc.select([], 3) == [], "select on empty")
# 5. the limit never drops the cache of unread sessions
cat.find_sessions(base, recent=1)
reads.clear()
cat.find_sessions(base)
check(not reads, "cache of sessions skipped by the limit is still valid")

# 6. corrupt cache file -> just reads again
sc.cache_path(base).write_text("{not json", encoding="utf-8")
cat.find_sessions(base)
check(len(reads) == 13, f"corrupt cache is ignored ({len(reads)})")

# 7. build_plan: duplicate of a frame in an OLD session (outside the limit) is still detected
cat.RECENT_SESSIONS = 2
src = tmp / "usb"
dup = base / "Camera-Mono" / "2025" / "Session_2025-01-10_T854" / "M31" / "light" / "LPRO" / "Light_2025-01-10_0.fits"
data = dup.read_bytes()
out = src / "sequence" / "M_31" / "Light" / "Light_2025-01-10_0.fits"
out.parent.mkdir(parents=True)
out.write_bytes(data)
scan = im.scan_paths([src])
items = scan.items
check(len(items) == 1, "source has one frame")
lim = im.session_limits(items)
check(lim["recent"] == 2 and lim["nights"] == ["2025-01-10"], f"session_limits {lim}")
cat.Catalog(base).add_telescope("T854", 854)
plan = im.build_plan(items, base, False, scan=scan)
check(len(plan.entries) == 1 and plan.entries[0].existing, "old duplicate is still detected with the limit")
check(any(s.date == "2025-01-10" and s.loaded for s in plan.sessions), "old session near the nights is read")
# unread sessions are listed, and read for real once chosen
old = [s for s in plan.sessions if s.date == "2025-03-10"][0]
check(not old.loaded, "far session listed without reading")
reads.clear()
make_fits(src / "sequence" / "M_31" / "Light" / "Light_new_0.fits", date_obs="2025-01-11T22:00:00")
scan2 = im.scan_paths([src / "sequence" / "M_31" / "Light" / "Light_new_0.fits"])
plan = im.build_plan(scan2.items, base, False, scan=scan2, choices={"Camera-Mono": old.path})
chosen = [s for s in plan.sessions if s.path == old.path][0]
check(chosen.loaded and chosen.last_night == "2025-03-12" and chosen.objects, "chosen unread session is read for real")
# results ignore the limit
class R: kind = im.KIND_STACKED; night = "2025-01-10"
check(im.session_limits([R()]) == {}, "results are never limited")

print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
