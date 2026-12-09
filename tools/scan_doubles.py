"""Mide solo la métrica de estrellas dobles (batch_analyzer._double_metrics) en sesiones reales.

Solo LEE los FITS (nunca los mueve ni escribe en la carpeta de datos). Recorre las tomas listadas en el
``fits_organizer_session.json`` (o el antiguo ``fits_analysis.json``) de cada carpeta (o todos los .fit/.fits si no hay caché) y escribe un JSON
``{rel_path: doubles}`` por carpeta en ``--out`` (por defecto tools/out/ de la app).

Uso:  python tools/scan_doubles.py "<sesión 1>" ["<sesión 2>" ...] [--out carpeta] [--jobs N]

Después, ``tests/test_rejection_json.py`` puede mezclar esos valores
con el caché para ver si la regla «Estrellas dobles» cambia algún rechazo.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import numpy as np          # noqa: E402
import sep                  # noqa: E402

from fits_organizer import batch_analyzer as ba                                     # noqa: E402
from fits_organizer.fits_processor import cfa_luminance, load_image_data       # noqa: E402
from fits_organizer.rejection import DOUBLE_STARS_MIN_FRACTION                 # noqa: E402


def doubles_of(path: str, bayer):
    try:
        data = load_image_data(Path(path))
        scale = 1.0
        if data.ndim == 3:
            data = data.mean(axis=-1, dtype=np.float32)
        elif bayer:
            data = cfa_luminance(data)
            scale = 2.0
        data = np.ascontiguousarray(data, dtype=np.float32)
        # Mismos pasos que batch_analyzer.analyze_path hasta sep.extract
        bkg = sep.Background(data, bw=64, bh=64, fw=3, fh=3)
        sub = data - bkg.back()
        objects = ba._extract(sub, float(bkg.globalrms))
        if len(objects) == 0 or "a" not in objects.dtype.names:
            return None
        h, w = data.shape
        return ba._double_metrics(objects, w, h, scale)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def frames_of(root: Path):
    cache = root / "fits_organizer_session.json"
    if not cache.is_file():
        cache = root / "fits_analysis.json"          # nombre anterior al 2026-12-08
    if cache.is_file():
        d = json.loads(cache.read_text(encoding="utf-8"))
        seen, out = set(), []
        for e in d.get("frames", []):
            if e["rel_path"] in seen or not (root / e["rel_path"]).is_file():
                continue
            seen.add(e["rel_path"])
            out.append((e["rel_path"], (e.get("header") or {}).get("bayer_pattern")))
        return out
    return [(str(p.relative_to(root)).replace("\\", "/"), None)
            for p in sorted(root.rglob("*")) if p.suffix.lower() in (".fit", ".fits")]


def _job(args):
    root, rel, bayer = args
    return rel, doubles_of(str(Path(root) / rel), bayer)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--out", default=str(APP / "tools" / "out"))
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for folder in a.folders:
        root = Path(folder)
        items = frames_of(root)
        t0 = time.time()
        res = {}
        with ProcessPoolExecutor(a.jobs) as ex:
            for i, (rel, m) in enumerate(ex.map(_job, [(str(root), r, b) for r, b in items]), 1):
                res[rel] = m
                if i % 25 == 0:
                    print(f"  {root.name}: {i}/{len(items)}", flush=True)
        name = root.name.replace(" ", "_")
        (out_dir / f"doubles_{name}.json").write_text(json.dumps(res, indent=0), encoding="utf-8")
        fr = sorted(((m or {}).get("frac") or 0.0, rel) for rel, m in res.items())
        hits = [(f, r) for f, r in fr if f >= DOUBLE_STARS_MIN_FRACTION]
        rest = [f for f, _ in fr if f < DOUBLE_STARS_MIN_FRACTION]
        print(f"{root}: {len(res)} tomas en {time.time() - t0:.0f} s · con dobles (≥ {DOUBLE_STARS_MIN_FRACTION:.0%}):"
              f" {len(hits)} · máx. del resto {max(rest) if rest else 0:.3f}")
        for f, r in hits:
            print(f"    {f:.2f}  {r}")


if __name__ == "__main__":
    main()
