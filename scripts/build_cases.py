"""Build the cross-check case set: real URDB rates plus targeted synthetic cases.

Rates come from two public, GitHub-hosted sources (OpenEI itself is not reachable
from the build machine):
  * REopt.jl and REopt_API test fixtures (commercial rates with demand charges)
  * OpenStudio-HPXML's openei_rates.zip, 5,357 residential URDB records
Loads are REopt's own DOE reference building shapes for Baltimore, scaled.

Usage: python -I scripts/build_cases.py <REopt.jl dir> <REopt_API dir> <openei_rates dir> <out dir>
PPL Electric Utilities rates are excluded on purpose (author's employer).
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from billcheck import load  # noqa: E402
from billcheck.calendar import timeline  # noqa: E402

REOPT, REOPT_API, ARCHIVE, OUT = (Path(a) for a in sys.argv[1:5])
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "rates").mkdir(exist_ok=True)
(OUT / "loads").mkdir(exist_ok=True)
EXCLUDE = ("PPL Electric",)


def shape(name: str) -> np.ndarray:
    f = REOPT / "data" / "load_profiles" / "electric" / f"crb8760_norm_Baltimore_{name}.dat"
    return np.loadtxt(f)


def scaled(name: str, annual_kwh: float, month_factors=None, year=2023) -> np.ndarray:
    s = shape(name) * annual_kwh
    if month_factors is not None:
        tl = timeline(year)
        s = s * np.array(month_factors)[tl.month - 1]
        s = s * annual_kwh / s.sum()
    return s


def fixture_rate(path: Path, *keys) -> dict:
    d = json.loads(path.read_text())
    for k in keys:
        d = d[k]
    return d


cases, loads_written = [], {}


def api_shape(rate: dict) -> dict:
    """The archive is built from URDB's CSV export, which writes dates as strings.
    The API (what REopt downloads) returns Unix timestamps, so convert back."""
    import datetime as dt
    r = dict(rate)
    for k in ("startdate", "enddate"):
        if isinstance(r.get(k), str):
            r[k] = int(dt.datetime.fromisoformat(r[k].split(" ")[0]).replace(tzinfo=dt.timezone.utc).timestamp())
    r.pop("latest_update", None)
    if "name" in r:
        r["name"] = str(r["name"])
    return r


def add(cid, rate: dict, load_name, load_kw, year=2023, sph=1, why="", source=""):
    if any(x in rate.get("utility", "") for x in EXCLUDE):
        return
    rate = api_shape(rate)
    rp = OUT / "rates" / f"{cid}.json"
    rp.write_text(json.dumps(rate))
    if load_name not in loads_written:
        (OUT / "loads" / f"{load_name}.json").write_text(json.dumps([round(float(x), 6) for x in load_kw]))
        loads_written[load_name] = True
    cases.append({"id": cid, "rate": f"rates/{cid}.json", "load": f"loads/{load_name}.json",
                  "year": year, "time_steps_per_hour": sph, "why": why, "source": source,
                  "label": rate.get("label", ""), "utility": rate.get("utility", ""), "name": rate.get("name", "")})


# ---- loads -----------------------------------------------------------------
res = scaled("MidriseApartment", 10_800)                       # 900 kWh/month average
res_low_summer = scaled("MidriseApartment", 4_000, [1, 1, .9, .5, .15, .1, .1, .1, .15, .5, .9, 1])
office = scaled("MediumOffice", 1_200_000)
retail = scaled("RetailStore", 350_000)
hospital = scaled("Hospital", 9_000_000)
large_office = scaled("LargeOffice", 6_000_000)

# ---- REopt fixture rates (real URDB entries with demand charges) -----------
T = REOPT / "test" / "scenarios"
A = REOPT_API / "reo" / "tests" / "posts"
add("sce_tou_gs", fixture_rate(T / "incentives.json", "ElectricTariff", "urdb_response"),
    "office", office, why="TOU energy, TOU and flat demand", source="REopt.jl test/scenarios/incentives.json")
add("entergy_ar_lps_tou", fixture_rate(T / "re_emissions_elec_only.json", "ElectricTariff", "urdb_response"),
    "large_office", large_office, why="TOU energy and TOU demand", source="REopt.jl test/scenarios/re_emissions_elec_only.json")
add("pge_e19", fixture_rate(A / "test_cold_POST.json", "Scenario", "Site", "ElectricTariff", "urdb_response"),
    "office", office, why="$/day fixed charge, TOU demand", source="REopt_API reo/tests/posts/test_cold_POST.json")
add("peco_gs_ht", fixture_rate(REOPT_API / "proforma" / "tests" / "test_data.json", "Scenario", "Site", "ElectricTariff", "urdb_response"),
    "hospital", hospital, why="flat demand, PA utility", source="REopt_API proforma/tests/test_data.json")
add("psco_rd", fixture_rate(REOPT_API / "proforma" / "tests" / "wind_bug.json", "Scenario", "Site", "ElectricTariff", "urdb_response"),
    "res", res, why="residential flat demand", source="REopt_API proforma/tests/wind_bug.json")
add("reopt_multi_tier", fixture_rate(T / "multi_tier_urdb_response.json"),
    "retail", retail, why="tiers differ by period, $/day fixed", source="REopt.jl test/scenarios/multi_tier_urdb_response.json")
add("reopt_tiered_tou_demand", fixture_rate(T / "tiered_tou_demand.json", "ElectricTariff", "urdb_response"),
    "retail", retail, why="tiered TOU demand", source="REopt.jl test/scenarios/tiered_tou_demand.json")
add("reopt_tiered_energy_demand", fixture_rate(T / "tiered_energy_demand.json", "ElectricTariff", "urdb_response"),
    "retail", retail, why="tiered energy and demand", source="REopt.jl test/scenarios/tiered_energy_demand.json")
leap = fixture_rate(T / "leap_year.json", "ElectricTariff", "urdb_response")
add("reopt_leap_2023", leap, "office", office, year=2023, why="leap-year fixture rate, non-leap year", source="REopt.jl test/scenarios/leap_year.json")

# ---- residential archive (real URDB entries) -------------------------------
recs = {}
for f in sorted(ARCHIVE.glob("*.json")):
    it = json.loads(f.read_text())["items"][0]
    if any(x in it.get("utility", "") for x in EXCLUDE):
        continue
    recs[f.name] = it


def pick(pred, n, seed):
    keys = sorted(k for k, it in recs.items() if pred(it))
    random.Random(seed).shuffle(keys)
    return keys[:n]


def ntiers_with_max(it):
    return max(sum(1 for t in p if "max" in t) for p in it["energyratestructure"])


def units(it):
    return {t.get("unit", "kWh") for p in it["energyratestructure"] for t in p}


def kwh_only(it):
    return units(it) <= {"kWh"}


groups = {
    "three_plus_tiers": (lambda it: ntiers_with_max(it) >= 2 and kwh_only(it), 6),
    "monthly_min_charge": (lambda it: it.get("minchargeunits") == "$/month" and float(it.get("mincharge", 0)) > 0 and kwh_only(it), 4),
    "daily_fixed": (lambda it: it.get("fixedchargeunits") == "$/day" and kwh_only(it), 2),
    "ladder_differs_by_period": (lambda it: kwh_only(it) and len(load(it).tier_limits_differ_within_month()) > 0, 2),
    "kwh_daily_units": (lambda it: "kWh daily" in units(it), 1),
    "random": (lambda it: kwh_only(it), 6),
}
named = {
    "avec_alakanuk": "Alaska Village Elec Coop Inc - Residential Rate Alakanuk Village (Effective 2013-10-01).json",
    "pa_grove_city": "Borough of Grove City Pennsylvania Utility Company - Residential Service (Effective 2011-12-19).json",
    "pa_duquesne_rs": "Duquesne Light Co - Residential Service (Effective 2025-08-31).json",
    "pa_meted_tou": "Metropolitan Edison Co Pennsylvania - Residential Service Rate Time of Use Service (Effective 2018-09-01).json",
}
for cid, fname in named.items():
    match = [k for k in recs if k.startswith(fname[:60])]
    if match:
        add(cid, recs[match[0]], "res", res, why="named", source=f"openei_rates.zip: {match[0]}")
used = set()
for g, (pred, n) in groups.items():
    for i, k in enumerate(pick(lambda it: pred(it), n + 5, seed=len(g))):
        if k in used or len([c for c in cases if c["why"] == g]) >= n:
            continue
        used.add(k)
        ld, ln = (res_low_summer, "res_low_summer") if g == "monthly_min_charge" else (res, "res")
        add(f"{g}_{i}", recs[k], ln, ld, why=g, source=f"openei_rates.zip: {k}")

# ---- targeted synthetic cases ------------------------------------------------
def flat_rate(price=0.1):
    return {"energyratestructure": [[{"rate": price, "unit": "kWh"}]],
            "energyweekdayschedule": [[0] * 24] * 12, "energyweekendschedule": [[0] * 24] * 12}

# Leap-year December TOU demand. 2-7 pm is the only demand-charged period. Base load
# is 1 kW; each load has a single 100 kW hour.
def tou_rate(weekends_too: bool, label: str):
    r = flat_rate(0.0)
    peak = [[0] * 14 + [1] * 5 + [0] * 5] * 12
    r.update({"demandratestructure": [[{"rate": 0.0}], [{"rate": 10.0}]],
              "demandweekdayschedule": peak,
              "demandweekendschedule": peak if weekends_too else [[0] * 24] * 12, "label": label})
    return r


def spike_at(day_of_year0: int, hour: int) -> np.ndarray:
    s = np.full(8760, 1.0)
    s[day_of_year0 * 24 + hour] = 100.0
    return s


# 2024 is a leap year; REopt keeps Feb 29 and drops Dec 31, so Nov 30 is profile day 334.
NOV30_2024, DEC6_2024 = 334, 340
# (a) Every day on-peak; spike on Sat Nov 30. The tariff bills it in November only.
add("synthetic_leap_nov30_everyday_2024", tou_rate(True, "synthetic-tou-everyday"), "spike_nov30_2024",
    spike_at(NOV30_2024, 15), year=2024, why="leap-year Dec TOU window overlaps Nov 30", source="synthetic")
# (b) Weekday on-peak only; spike on Fri Dec 6. The tariff bills it in December.
add("synthetic_leap_dec6_weekday_2024", tou_rate(False, "synthetic-tou-weekday"), "spike_dec6_2024",
    spike_at(DEC6_2024, 15), year=2024, why="leap-year Dec TOU weekday labels shifted", source="synthetic")
# Controls: the same loads in 2023, where December needs no truncation.
add("synthetic_leap_nov30_everyday_2023", tou_rate(True, "synthetic-tou-everyday"), "spike_nov30_2024",
    spike_at(NOV30_2024, 15), year=2023, why="non-leap control", source="synthetic")
add("synthetic_leap_dec6_weekday_2023", tou_rate(False, "synthetic-tou-weekday"), "spike_dec6_2024",
    spike_at(DEC6_2024, 15), year=2023, why="non-leap control", source="synthetic")

# Monthly minimum bill with a customer whose summer usage is near zero.
mn = flat_rate(0.12)
mn.update({"fixedchargefirstmeter": 10.0, "fixedchargeunits": "$/month", "mincharge": 25.0,
           "minchargeunits": "$/month", "label": "synthetic-monthly-min"})
add("synthetic_monthly_min", mn, "res_low_summer", res_low_summer, why="monthly minimum charge", source="synthetic")
# A customer who is under the minimum every month: 50 kWh/month, $6 energy + $10 fixed
# = $16 < $25. The tariff bills $25 x 12 = $300. Even an annual comparison bills $300.
tiny = scaled("MidriseApartment", 600)
add("synthetic_min_every_month", mn, "res_tiny", tiny, why="under the minimum every month", source="synthetic")

# Declining block with three tiers, hourly and 15-minute.
db = {"energyratestructure": [[{"max": 500, "rate": 0.20}, {"max": 1500, "rate": 0.15}, {"rate": 0.05}]],
      "energyweekdayschedule": [[0] * 24] * 12, "energyweekendschedule": [[0] * 24] * 12,
      "label": "synthetic-declining-3tier"}
add("synthetic_declining_3tier_hourly", db, "retail", retail, why="declining 3-tier block, hourly", source="synthetic")
retail15 = np.repeat(retail, 4)
add("synthetic_declining_3tier_15min", db, "retail_15min", retail15, sph=4, why="declining 3-tier block, 15-minute", source="synthetic")
inc = {"energyratestructure": [[{"max": 500, "rate": 0.10}, {"max": 1500, "rate": 0.15}, {"rate": 0.25}]],
       "energyweekdayschedule": [[0] * 24] * 12, "energyweekendschedule": [[0] * 24] * 12,
       "label": "synthetic-inclining-3tier"}
add("synthetic_inclining_3tier", inc, "retail", retail, why="inclining 3-tier block", source="synthetic")
# Three-tier monthly (flat) demand: 0-50 kW, 50-100 kW, over 100 kW.
dem = flat_rate(0.0)
dem.update({"flatdemandstructure": [[{"max": 50, "rate": 5.0}, {"max": 100, "rate": 10.0}, {"rate": 20.0}]],
            "flatdemandmonths": [0] * 12, "label": "synthetic-3tier-flat-demand"})
add("synthetic_3tier_flat_demand", dem, "retail", retail, why="3-tier flat demand", source="synthetic")

(OUT / "manifest.json").write_text(json.dumps(cases, indent=1))
print(f"{len(cases)} cases written to {OUT}")
for c in cases:
    print(f"  {c['id']:40s} {c['why']:28s} {c['utility'][:40]}")
