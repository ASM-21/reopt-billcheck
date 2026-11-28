"""Summarize archive_impact.csv: how many residential URDB rates each REopt convention
moves, and by how much. Writes archive_summary.json and prints a table.

Usage: python -I scripts/summarize_archive.py <out dir containing archive_impact.csv>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

OUT = Path(sys.argv[1])
csv = OUT / "archive_impact.csv"
df = pd.read_csv(csv if csv.exists() else OUT / "archive_impact.csv.gz")
meta = json.loads((OUT / "archive_impact_meta.json").read_text())
effects = [c for c in df.columns if c.startswith("effect_")]
df[effects] = df[effects].fillna(0.0)

summary = {"meta": meta, "by_load": {}}
for load, g in df.groupby("load"):
    n = len(g)
    s = {"rates": n,
         "median_tariff_bill": round(float(g["tariff"].median()), 2),
         "rates_gap_over_1pct": int((g["gap_pct"].abs() > 1).sum()),
         "rates_gap_over_5pct": int((g["gap_pct"].abs() > 5).sum()),
         "rates_gap_over_1_dollar": int((g["gap"].abs() > 1).sum()),
         "max_abs_gap_pct": round(float(g["gap_pct"].abs().max()), 2),
         "conventions": {}}
    for e in effects:
        moved = g[g[e].abs() > 1.0]
        if moved.empty:
            continue
        pct = 100 * moved[e] / moved["tariff"]
        s["conventions"][e.removeprefix("effect_")] = {
            "rates_moved_over_1_dollar": int(len(moved)),
            "share_of_rates_pct": round(100 * len(moved) / n, 1),
            "rates_over_1pct": int((pct.abs() > 1).sum()),
            "rates_over_5pct": int((pct.abs() > 5).sum()),
            "median_effect_dollars": round(float(moved[e].median()), 2),
            "median_effect_pct": round(float(pct.median()), 2),
            "p90_abs_effect_pct": round(float(pct.abs().quantile(0.9)), 2),
            "max_abs_effect_pct": round(float(pct.abs().max()), 2),
            "undercharged": int((moved[e] < 0).sum()),
            "overcharged": int((moved[e] > 0).sum()),
        }
    summary["by_load"][load] = s

rates = df.drop_duplicates("file")
summary["structure"] = {
    "rates": int(len(rates)),
    "three_plus_tiers": int((rates["n_tier_max"] >= 2).sum()),
    "ladder_differs_within_month": int(rates["ladder_differs"].sum()),
    "daily_fixed_charge": int((rates["fixed_units"] == "$/day").sum()),
    "monthly_min_charge": int((rates["min_units"] == "$/month").sum()),
    "annual_min_charge": int((rates["min_units"] == "$/year").sum()),
}
(OUT / "archive_summary.json").write_text(json.dumps(summary, indent=1))

print(json.dumps(summary["structure"]), "\n", json.dumps(meta["skipped"]))
for load, s in summary["by_load"].items():
    print(f"\n{load}: {s['rates']} rates, median bill ${s['median_tariff_bill']}, "
          f"|gap|>1%: {s['rates_gap_over_1pct']}, >5%: {s['rates_gap_over_5pct']}, max {s['max_abs_gap_pct']}%")
    for k, v in s["conventions"].items():
        print(f"  {k:26s} {v['rates_moved_over_1_dollar']:5d} rates ({v['share_of_rates_pct']:4.1f}%)  "
              f"median {v['median_effect_dollars']:8.2f} $ ({v['median_effect_pct']:6.2f}%)  "
              f"p90 |{v['p90_abs_effect_pct']:5.2f}%|  max |{v['max_abs_effect_pct']:6.2f}%|  "
              f"under {v['undercharged']} / over {v['overcharged']}  >1%: {v['rates_over_1pct']} >5%: {v['rates_over_5pct']}")
