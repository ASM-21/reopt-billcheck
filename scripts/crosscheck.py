"""Compare REopt's year-one bill with billcheck, under the tariff's reading and under
REopt's own conventions, and attribute every gap to a named convention.

Usage: python -I scripts/crosscheck.py <cases dir> <out dir> [results file] [master|patched]

"patched" compares against the conventions of the tariff-fixes branch, so a clean run
shows each fix does what it claims and nothing else moved.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from billcheck import TARIFF, attribute, load, reopt, reopt_patched, year_one_bill  # noqa: E402

CASES, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
manifest = json.loads((CASES / "manifest.json").read_text())
RESULTS = sys.argv[3] if len(sys.argv) > 3 else "reopt_results.json"
MODE = sys.argv[4] if len(sys.argv) > 4 else "master"
results = json.loads((CASES / RESULTS).read_text())

COMPONENTS = {
    "energy": "year_one_energy_cost_before_tax",
    "demand": "year_one_demand_cost_before_tax",
    "fixed": "year_one_fixed_cost_before_tax",
    "min_charge_adder": "year_one_min_charge_adder_before_tax",
}

rows = []
for c in manifest:
    r = results.get(c["id"], {})
    rate = load(CASES / c["rate"])
    kw = np.array(json.loads((CASES / c["load"]).read_text()))
    row = {"id": c["id"], "why": c["why"], "utility": c["utility"], "name": c["name"][:60],
           "label": c["label"], "year": c["year"], "sph": c["time_steps_per_hour"],
           "reopt_status": r.get("status", "missing")}
    try:
        t = year_one_bill(rate, kw, c["year"], c["time_steps_per_hour"], TARIFF)
    except Exception as e:  # noqa: BLE001
        row["billcheck_error"] = str(e)
        rows.append(row)
        continue
    row["tariff_total"] = round(t["total"], 2)
    for k in COMPONENTS:
        row[f"tariff_{k}"] = round(t[k], 2)
    if row["reopt_status"] == "optimal":
        pwf = float(r["pwf_e"])
        conv = reopt(pwf) if MODE == "master" else reopt_patched()
        e = year_one_bill(rate, kw, c["year"], c["time_steps_per_hour"], conv)
        row["emulated_total"] = round(e["total"], 2)
        reopt_total = 0.0
        for k, rk in COMPONENTS.items():
            v = float(r.get(rk, 0.0))
            row[f"reopt_{k}"] = v
            row[f"emulated_{k}"] = round(e[k], 2)
            reopt_total += v
        row["reopt_total"] = round(reopt_total, 2)
        row["gap_reopt_minus_tariff"] = round(reopt_total - t["total"], 2)
        row["gap_pct"] = round(100 * (reopt_total - t["total"]) / t["total"], 3) if t["total"] else None
        # REopt rounds the fixed charge to whole dollars, so allow $0.51 there.
        row["emulation_residual"] = round(reopt_total - e["total"], 2)
        if MODE == "master":
            a = attribute(rate, kw, c["year"], c["time_steps_per_hour"], pwf)
            for f, v in a["effects"].items():
                row[f"effect_{f}"] = round(v, 2)
    else:
        row["reopt_error"] = r.get("error", "")[:200]
    rows.append(row)

fields = sorted({k for row in rows for k in row}, key=lambda k: (not k[0].isalpha(), k))
lead = ["id", "why", "utility", "name", "label", "year", "sph", "reopt_status", "tariff_total",
        "reopt_total", "emulated_total", "gap_reopt_minus_tariff", "gap_pct", "emulation_residual"]
fields = lead + [f for f in fields if f not in lead]
with open(OUT / f"crosscheck_{MODE}.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
(OUT / f"crosscheck_{MODE}.json").write_text(json.dumps(rows, indent=1))

ok = [r for r in rows if "reopt_total" in r]
print(f"{len(rows)} cases, {len(ok)} solved by REopt, "
      f"{sum(1 for r in rows if r['reopt_status'] != 'optimal')} did not solve to optimality")
print(f"{'case':40s} {'tariff':>11s} {'REopt':>11s} {'gap':>9s} {'gap%':>7s} {'emul.resid':>10s}")
for r in rows:
    if "reopt_total" in r:
        print(f"{r['id']:40s} {r['tariff_total']:11.2f} {r['reopt_total']:11.2f} "
              f"{r['gap_reopt_minus_tariff']:9.2f} {r['gap_pct']:7.2f} {r['emulation_residual']:10.2f}")
    else:
        print(f"{r['id']:40s} REopt: {r['reopt_status']} {r.get('reopt_error', r.get('billcheck_error', ''))[:80]}")
