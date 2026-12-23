"""Size each REopt convention across every residential rate in the OpenStudio-HPXML
URDB archive, using the REopt emulation that the cross-check validated.

For each rate and load: the bill under the tariff's reading, the bill under REopt's
conventions, and the step-by-step attribution when they differ by more than $1.

Usage: python -I scripts/archive_impact.py <openei_rates dir> <REopt.jl dir> <out dir> [pwf_e]
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from billcheck import TARIFF, attribute, load, reopt, year_one_bill  # noqa: E402
from billcheck.calendar import timeline  # noqa: E402
from billcheck.exclude import is_excluded_utility  # noqa: E402

ARCHIVE, REOPT, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
PWF = float(sys.argv[4]) if len(sys.argv) > 4 else 16.94191  # REopt default Financial inputs
OUT.mkdir(parents=True, exist_ok=True)
YEAR = 2023

shape = np.loadtxt(REOPT / "data/load_profiles/electric/crb8760_norm_Baltimore_MidriseApartment.dat")
tl = timeline(YEAR)
low = np.array([1, 1, .9, .5, .15, .1, .1, .1, .15, .5, .9, 1])[tl.month - 1] * shape
LOADS = {
    "typical_10800": shape * 10_800,                 # 900 kWh/month average
    "high_18000": shape * 18_000,                    # 1,500 kWh/month average
    "low_summer_4000": low / low.sum() * 4_000,      # stand-in for net purchases with rooftop PV
}

rows, skipped = [], {"excluded_utility": 0, "non_kwh_units": 0, "parse_error": 0}
t0 = time.time()
files = sorted(ARCHIVE.glob("*.json"))
for i, f in enumerate(files):
    it = json.loads(f.read_text())["items"][0]
    if is_excluded_utility(it.get("utility", "")):
        skipped["excluded_utility"] += 1
        continue
    units = {t.get("unit", "kWh") for p in it["energyratestructure"] for t in p}
    if not units <= {"kWh"}:
        skipped["non_kwh_units"] += 1   # REopt stops on these (urdb.jl L301); counted separately
        continue
    try:
        r = load(it)
    except ValueError:
        skipped["parse_error"] += 1
        continue
    n_max = max(sum(1 for t in p if "max" in t) for p in it["energyratestructure"])
    base = {"file": f.name, "label": r.label, "utility": r.utility, "name": r.name[:80],
            "n_tiers": r.n_energy_tiers(), "n_tier_max": n_max,
            "ladder_differs": bool(r.tier_limits_differ_within_month()),
            "fixed_units": r.fixed_units, "min_units": r.min_units if r.min_charge > 0 else ""}
    for lname, kw in LOADS.items():
        t = year_one_bill(r, kw, YEAR, 1, TARIFF)["total"]
        e = year_one_bill(r, kw, YEAR, 1, reopt(PWF))["total"]
        row = dict(base, load=lname, tariff=round(t, 2), reopt=round(e, 2), gap=round(e - t, 2),
                   gap_pct=round(100 * (e - t) / t, 3) if t else None)
        if abs(e - t) > 1.0:
            for k, v in attribute(r, kw, YEAR, 1, PWF)["effects"].items():
                row[f"effect_{k}"] = round(v, 2)
        rows.append(row)
    if i % 500 == 0:
        print(f"{i}/{len(files)}  {time.time() - t0:.0f}s", flush=True)

fields = list(dict.fromkeys(k for row in rows for k in row))
with open(OUT / "archive_impact.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
(OUT / "archive_impact_meta.json").write_text(json.dumps(
    {"files": len(files), "skipped": skipped, "rates_evaluated": len(rows) // len(LOADS),
     "pwf_e": PWF, "year": YEAR, "loads_kwh": {k: round(float(v.sum())) for k, v in LOADS.items()}}, indent=1))
print("done", len(rows), skipped, f"{time.time() - t0:.0f}s")
