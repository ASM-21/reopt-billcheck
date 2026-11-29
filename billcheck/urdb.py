"""Load and normalize a URDB rate record (API v7/v8 field names).

Only the fields that affect a bill are parsed. Everything here is a plain
reading of the URDB documentation; no modelling convention is applied yet.
Conventions (how tiers stack, how daily charges become monthly) live in
`bill.Conventions` so they can be switched one at a time.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

INF = math.inf


@dataclass(frozen=True)
class Tier:
    max: float          # upper bound as written in URDB (INF when absent)
    price: float        # rate + adj
    unit: str = "kWh"
    sell: float = 0.0


@dataclass
class Rate:
    label: str
    name: str
    utility: str
    energy: list[list[Tier]]
    energy_weekday: list[list[int]]
    energy_weekend: list[list[int]]
    flat_demand: list[list[Tier]] = field(default_factory=list)
    flat_demand_months: list[int] = field(default_factory=list)
    tou_demand: list[list[Tier]] = field(default_factory=list)
    demand_weekday: list[list[int]] = field(default_factory=list)
    demand_weekend: list[list[int]] = field(default_factory=list)
    fixed_charge: float = 0.0
    fixed_units: str = ""
    fixed_monthly_field: float = 0.0   # legacy "fixedmonthlycharge"
    min_charge: float = 0.0
    min_units: str = ""
    lookback_percent: float = 0.0
    lookback_range: int = 0
    lookback_months: list[int] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)

    # ---- structure queries used by the report -------------------------
    def periods_in_month(self, m: int) -> set[int]:
        return set(self.energy_weekday[m - 1]) | set(self.energy_weekend[m - 1])

    def n_energy_tiers(self) -> int:
        return max(len(p) for p in self.energy)

    def tier_limits_differ_within_month(self) -> list[int]:
        """Months whose periods carry different tier ladders (REopt #538)."""
        out = []
        for m in range(1, 13):
            ladders = {tuple(t.max for t in self.energy[p][:-1]) for p in self.periods_in_month(m)}
            if len(ladders) > 1:
                out.append(m)
        return out


def _num(x: Any, default: float = 0.0) -> float:
    if x is None or x == "":
        return default
    return float(x)


def _tiers(structure: list, kind: str) -> list[list[Tier]]:
    out = []
    for period in structure or []:
        tiers = []
        for t in period:
            price = _num(t.get("rate")) + _num(t.get("adj"))
            tiers.append(Tier(max=_num(t.get("max"), INF), price=price,
                              unit=str(t.get("unit", "kWh" if kind == "energy" else "kW")),
                              sell=_num(t.get("sell"))))
        out.append(tiers)
    return out


def _schedule(s: Any) -> list[list[int]]:
    if s is None:
        return []
    return [[int(v) for v in row] for row in s]


def load(source: str | Path | dict) -> Rate:
    """Accept a path, a JSON string, a bare URDB record, or an API response."""
    if isinstance(source, dict):
        d = source
    else:
        p = Path(source)
        d = json.loads(p.read_text()) if p.exists() else json.loads(str(source))
    if "items" in d:
        d = d["items"][0]
    d = dict(d)

    lb_months = d.get("lookbackmonths") or []
    lb_months = [int(bool(v)) for v in lb_months]

    r = Rate(
        label=str(d.get("label", "")),
        name=str(d.get("name", "")),
        utility=str(d.get("utility", "")),
        energy=_tiers(d.get("energyratestructure"), "energy"),
        energy_weekday=_schedule(d.get("energyweekdayschedule")),
        energy_weekend=_schedule(d.get("energyweekendschedule")),
        flat_demand=_tiers(d.get("flatdemandstructure"), "demand"),
        flat_demand_months=[int(v) for v in (d.get("flatdemandmonths") or [])],
        tou_demand=_tiers(d.get("demandratestructure"), "demand"),
        demand_weekday=_schedule(d.get("demandweekdayschedule")),
        demand_weekend=_schedule(d.get("demandweekendschedule")),
        fixed_charge=_num(d.get("fixedchargefirstmeter")),
        fixed_units=str(d.get("fixedchargeunits", "")),
        fixed_monthly_field=_num(d.get("fixedmonthlycharge")),
        min_charge=_num(d.get("mincharge")),
        min_units=str(d.get("minchargeunits", "")),
        lookback_percent=_num(d.get("lookbackpercent")),
        lookback_range=int(_num(d.get("lookbackrange"))),
        lookback_months=lb_months,
        raw=d,
    )
    _validate(r)
    return r


def api_shape(record: dict) -> dict:
    """URDB's CSV export (and archives built from it) writes dates as strings; the API,
    which is what REopt downloads, returns Unix timestamps. Convert back."""
    import datetime as dt
    r = dict(record)
    for k in ("startdate", "enddate"):
        if isinstance(r.get(k), str):
            day = dt.datetime.fromisoformat(r[k].split(" ")[0]).replace(tzinfo=dt.timezone.utc)
            r[k] = int(day.timestamp())
    r.pop("latest_update", None)
    if "name" in r:
        r["name"] = str(r["name"])
    return r


def _validate(r: Rate) -> None:
    if not r.energy:
        raise ValueError(f"{r.label}: no energyratestructure")
    for name, sched, struct in (("energy", r.energy_weekday, r.energy),
                                ("energy", r.energy_weekend, r.energy),
                                ("demand", r.demand_weekday, r.tou_demand),
                                ("demand", r.demand_weekend, r.tou_demand)):
        if not struct:
            continue
        if len(sched) != 12 or any(len(row) != 24 for row in sched):
            raise ValueError(f"{r.label}: {name} schedule is not 12x24")
        bad = {v for row in sched for v in row if v >= len(struct)}
        if bad:
            raise ValueError(f"{r.label}: {name} schedule refers to missing periods {sorted(bad)}")
