"""Regresión del motor de rechazo con métricas reales guardadas (sin leer FITS, sin Qt).

Usa fixtures en formato de sesión (fits_organizer_session.json / antiguo fits_analysis.json) reducido (tests/data/, generados con las sesiones reales):
- ic342_cache_min.json: IC342, ATR2600C OSC + 854 mm + ANTQUAD, 425 tomas (la sesión de CALIBRATION_IC342.md).
- m50_cache_min.json: M 50, ASI2600MM + Samyang 135 (coma de campo), 80 tomas Ha/OIII/SII.
- m78_cache_min.json: M_78, ATR2600C + 854 mm + L-Pro, 60 tomas con la métrica ``doubles`` (v3); la usa
  tests/test_double_stars.py.

Uso:  python tests/test_rejection_json.py <carpeta app> [fits_organizer_session.json extra ...]
Con JSON extra (p. ej. el de una carpeta real) imprime el desglose por nivel y regla sin afirmar nada.

Qué protege:
- 2026-12-07: field_check.diagnose decidía «guiado de la sesión» con la muestra de tomas de coherencia < 0.6
  (sesgada: en IC342 eran las tomas con nubes) y marcaba «Trazas en una dirección» al 87 % de las tomas en
  TODOS los niveles (98 % rechazadas en Muy permisivo).
- La regla SNR baja sin suelo relativo añadía un 4–5 % en todos los niveles.
"""
import collections, json, re, sys
from pathlib import Path

APP = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
DATA = Path(__file__).resolve().parent / "data"

from fits_organizer.fits_processor import FrameInfo          # noqa: E402
from fits_organizer import field_check as fc                      # noqa: E402
from fits_organizer import rejection as rj                        # noqa: E402
from fits_organizer.filter_names import canonical_filter_name  # noqa: E402

METRICS = ("fwhm", "eccentricity", "background", "bg_rate", "star_count", "snr", "ecc_std", "bg_noise",
           "regions", "zones", "doubles")


def load(path) -> list:
    """FrameInfo desde un JSON de sesión (completo de la app o fixture reducido)."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    common = d.get("header") or {}
    seen, frames = set(), []
    for e in d["frames"]:
        name = e.get("name") or Path(e["rel_path"]).name
        if name in seen:          # misma toma en dos carpetas (organized/ y rejected/): una sola vez
            continue
        seen.add(name)
        h = {**common, **(e.get("header") or {})}
        f = FrameInfo(path=Path(e.get("rel_path") or name))
        for k, v in h.items():
            if hasattr(f, k) and k != "filter_name":
                setattr(f, k, v)
        f.filter_name = canonical_filter_name(h.get("filter_name") or f.filter_name)
        m = e.get("metrics") or {}
        if any(m.get(k) is not None for k in METRICS):
            for k in METRICS:
                setattr(f, k, m.get(k))
            if f.star_count is not None:
                f.star_count = int(f.star_count)
            f.analyzed = not m.get("error")
        frames.append(f)
    return frames


def levels(frames, cfg=None) -> list[tuple[int, int, collections.Counter]]:
    cfg = cfg or rj.RejectionConfig()
    out = []
    for lvl in range(5):
        res = rj.run(frames, cfg, level=lvl)
        rules = collections.Counter(re.sub(r"[\d.]+", "#", r) for v in res.values() for r in set(v))
        out.append((sum(1 for v in res.values() if v), len(res), rules))
    return out


def show(title, rows):
    print(f"\n{title}")
    for (rej, n, rules), name in zip(rows, rj.level_names()):
        print(f"  {name:14s} {rej:4d}/{n} = {100 * rej / max(n, 1):5.1f} %")
        for k, v in rules.most_common(4):
            print(f"      {v:4d}  {k}")


def test_ic342():
    fc.set_optics_settings(fc.OpticsSettings())
    frames = load(DATA / "ic342_cache_min.json")
    assert len(frames) == 425
    rows = levels(frames)
    show("IC342 (425 tomas)", rows)
    pct = [100 * r / n for r, n, _ in rows]
    # Calibrado (CALIBRATION_IC342.md): 12 / 13 / 20 / 33 / 53 %. Margen ±4 puntos.
    for got, ref in zip(pct, (12, 13, 20, 33, 53)):
        assert abs(got - ref) <= 4, (pct, "lejos de la calibración")
    assert all(a <= b for a, b in zip(pct, pct[1:])), ("los niveles deben ser monótonos", pct)
    for _, _, rules in rows:
        assert not any(k.startswith("Trazas") for k in rules), "sesión con elongación común: no es toma a toma"
    diag = fc.diagnose("ANTQUAD", frames)
    assert diag.status == "guiado" and not diag.guided_uids, diag


def test_m50():
    fc.set_optics_settings(fc.OpticsSettings.from_dict(
        {"trains": {"129mm|ZWO ASI2600MM PRO|ZWO AM3": {"corrector": True}}, "central_pct": 50}))
    frames = load(DATA / "m50_cache_min.json")
    rows = levels(frames)
    show("M 50 (80 tomas, corrector = sí)", rows)
    rej, n, _ = rows[rj.DEFAULT_LEVEL]
    assert n == 80 and n - rej >= 70, ("M 50 Normal debe aceptar ~73/80", rej, n)
    modes = {}
    rj.run(frames, rj.RejectionConfig(), modes_out=modes)
    assert all(m.diagnosis.status == "coma" for m in modes.values()), modes
    fc.set_optics_settings(fc.OpticsSettings())


def test_guided_bias_synthetic():
    """La mayoría alargada en la misma dirección + unas pocas casi redondas (nubes): no es toma a toma."""
    def fr(coh, ecc):
        f = FrameInfo(path=Path(f"x{coh}_{ecc}.fits"), filter_name="L")
        f.analyzed, f.fwhm, f.eccentricity, f.star_count = True, 4.0, ecc, 1000
        f.zones = {"coherence": coh, "ecc_center": ecc, "ecc_edge": ecc, "fwhm_center": 4.0, "fwhm_edge": 4.0,
                   "radial": 0.0}
        return f
    frames = [fr(0.8, 0.5) for _ in range(40)] + [fr(0.3, 0.15) for _ in range(6)]
    d = fc.diagnose("L", frames)
    assert d.status == "guiado" and not d.guided_uids, (d.status, len(d.guided_uids))
    # Sesión normal (coherencia baja) con 2 tomas sueltas con trazas: esas sí se marcan
    frames = [fr(0.3, 0.45) for _ in range(30)] + [fr(0.85, 0.7), fr(0.9, 0.72)]
    d = fc.diagnose("L", frames)
    assert d.status != "guiado" and len(d.guided_uids) == 2, (d.status, d.guided_uids)


if __name__ == "__main__":
    extra = sys.argv[2:]
    if extra:
        fc.set_optics_settings(fc.OpticsSettings())
        for p in extra:
            show(p, levels(load(p)))
    else:
        test_guided_bias_synthetic()
        test_ic342()
        test_m50()
        print("\nOK")
