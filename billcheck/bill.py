"""Year-one utility bill from a URDB rate and an interval load profile.

The calculator is written from the URDB field definitions, not from REopt's
code. Every place where a tool has to choose an interpretation is a field of
`Conventions`. `TARIFF` is the reading of the tariff itself; `reopt(pwf_e)`
switches on the conventions REopt.jl v1.0.1 uses, so each REopt discrepancy
can be reproduced, and attributed, one convention at a time.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import linprog

from .calendar import Timeline, is_leap, timeline
from .urdb import INF, Rate, Tier

AVG_DAYS_PER_MONTH = 30.4375  # 365.25 / 12, the factor in REopt urdb.jl L512 and L525


@dataclass(frozen=True)
class Conventions:
    # How a tier's `max` is read. URDB writes a cumulative ceiling: tiers
    # [max 500, max 700, -] mean 0-500, 501-700, over 700. "width" reads each
    # max as the size of its own block, which is what REopt's tier bigM does.
    tier_limits: str = "cumulative"           # "cumulative" | "width"
    # Which period's ladder sets a month's tier limits when periods differ.
    tier_ladder: str = "per_period"           # "per_period" | "first_weekday_hour"
    # How kWh in a tier are split across TOU periods.
    tier_allocation: str = "proportional"     # "proportional" | "least_cost"
    # The rule that tier k-1 must be full before tier k is used. REopt compares
    # the kWh limit with a sum of kW over time steps (urdb constraint 10c), so
    # with 4 steps per hour a tier counts as full at a quarter of its size.
    tier_fill_check: str = "kwh"              # "kwh" | "kw_sum"
    # Days used to turn a $/day charge into a monthly one.
    daily_charge_days: str = "calendar"       # "calendar" | "average"
    # Whether a monthly minimum floors each month or the annual total.
    min_charge_basis: str = "monthly"         # "monthly" | "annual"
    # REopt compares the (one-year) minimum against lifecycle charges, i.e.
    # pwf_e times the annual bill. 1.0 means a plain one-year comparison.
    min_charge_pwf: float = 1.0
    # REopt builds leap-year December TOU demand windows one day early.
    leap_december_tou_shift: bool = False
    # Rolling ratchet window: "cyclic" treats the year as steady state
    # (January looks back into December), as REopt does.
    lookback_wrap: str = "cyclic"             # "cyclic" | "backward"


TARIFF = Conventions()


def reopt(pwf_e: float = 1.0) -> Conventions:
    """Conventions of REopt.jl v1.0.1 (master 274cf686)."""
    return Conventions(tier_limits="width", tier_ladder="first_weekday_hour",
                       tier_allocation="least_cost", tier_fill_check="kw_sum",
                       daily_charge_days="average",
                       min_charge_basis="annual", min_charge_pwf=pwf_e,
                       leap_december_tou_shift=True, lookback_wrap="cyclic")


# --------------------------------------------------------------------------
# tier helpers
# --------------------------------------------------------------------------
def _extend(tiers: list[Tier], n: int) -> list[Tier]:
    """Repeat the last tier so a period has n tiers (REopt urdb.jl L376)."""
    return list(tiers) + [tiers[-1]] * (n - len(tiers))


def tier_caps(tiers: list[Tier], semantics: str) -> list[float]:
    """Capacity of each tier, in the unit of the tier limits."""
    maxes = [t.max for t in tiers]
    if semantics == "width":
        return maxes
    caps, prev = [], 0.0
    for mx in maxes:
        caps.append(max(mx - prev, 0.0) if mx != INF else INF)
        prev = mx if mx != INF else prev
    return caps


def fill(total: float, caps: list[float]) -> tuple[list[float], float]:
    """Fill tiers in order. Returns amounts and any overflow past the last cap."""
    out, rem = [], float(total)
    for c in caps:
        x = min(rem, c)
        out.append(x)
        rem -= x
    return out, max(rem, 0.0)


def _priced_fill(total: float, tiers: list[Tier], semantics: str, notes: list, where: str) -> float:
    amounts, overflow = fill(total, tier_caps(tiers, semantics))
    if overflow > 1e-9:
        notes.append(f"{where}: {overflow:.3f} above the last tier's max, billed at the last tier")
        amounts[-1] += overflow
    return sum(a * t.price for a, t in zip(amounts, tiers))


# --------------------------------------------------------------------------
# energy
# --------------------------------------------------------------------------
def _period_index(rate: Rate, tl: Timeline, weekday_sched, weekend_sched) -> np.ndarray:
    wk = np.array(weekday_sched)
    we = np.array(weekend_sched)
    m = tl.month - 1
    return np.where(tl.weekend, we[m, tl.hour], wk[m, tl.hour])


def _monthly_limits(tiers: list[Tier], days: int) -> list[Tier]:
    """'kWh daily' limits apply every day, so a month's limit is the daily one times
    the days that month has in the load profile (30 for a leap-year December)."""
    return [replace(t, max=t.max * days) if t.unit == "kWh daily" and t.max != INF else t for t in tiers]


def energy_charges(rate: Rate, load_kw: np.ndarray, tl: Timeline, c: Conventions, notes: list):
    period = _period_index(rate, tl, rate.energy_weekday, rate.energy_weekend)
    bad = {t.unit for p in rate.energy for t in p} - {"kWh", "kWh daily"}
    if bad:
        raise ValueError(f"energy tier units {sorted(bad)} are not modelled")
    kwh = load_kw * tl.hours_per_step
    n_tiers = rate.n_energy_tiers()
    monthly = np.zeros(12)
    for m in range(1, 13):
        sel = tl.month == m
        days = int(sel.sum()) // (24 * tl.steps_per_hour)
        energy = [_monthly_limits(p, days) for p in rate.energy]
        E = {int(p): float(kwh[sel & (period == p)].sum()) for p in np.unique(period[sel])}
        T = sum(E.values())
        if T <= 0:
            continue
        if n_tiers == 1:
            monthly[m - 1] = sum(e * energy[p][0].price for p, e in E.items())
            continue

        if c.tier_ladder == "first_weekday_hour":
            ladder_p = rate.energy_weekday[m - 1][0]
            ladder = _extend(energy[ladder_p], n_tiers)
            caps = tier_caps(ladder, c.tier_limits)
            prices = {p: [t.price for t in _extend(energy[p], n_tiers)] for p in E}
            if c.tier_allocation == "least_cost":
                divisor = tl.steps_per_hour if c.tier_fill_check == "kw_sum" else 1
                monthly[m - 1] = _optimizer_tiers(E, caps, prices, divisor, notes, m)
            else:
                amounts, overflow = fill(T, caps)
                amounts[-1] += overflow
                monthly[m - 1] = _allocate(E, amounts, prices, "proportional")
        else:
            # Each period's own ladder applied to the month's total usage.
            cost = 0.0
            for p, e in E.items():
                tiers = energy[p]
                amounts, overflow = fill(T, tier_caps(tiers, c.tier_limits))
                amounts[-1] += overflow
                cost += e / T * sum(a * t.price for a, t in zip(amounts, tiers))
            monthly[m - 1] = cost
    return monthly


def _optimizer_tiers(E: dict, caps: list[float], prices: dict, divisor: int, notes: list, m: int) -> float:
    """Cheapest assignment of the month's kWh to (period, tier) that an optimizer
    can reach under REopt's energy tier constraints (10a)-(10c):

      kWh in tier k       <= cap_k                 if tier k is used
      kWh in tier k-1     >= cap_{k-1} / divisor   if tier k is used

    divisor is 1 when the fill check is in kWh, and the steps per hour when it
    compares kWh with a sum of kW. Enumerates the highest tier used.
    """
    ps = list(E)
    best = None
    for K in range(1, len(caps) + 1):
        # A tier with no max gets REopt's big-M as its size, which is twice the month's
        # load, so it can never count as full: no tier above it can be used.
        if any(c == INF for c in caps[:K - 1]):
            break
        nv = len(ps) * K
        cost = [prices[p][k] for p in ps for k in range(K)]
        A_eq = []
        for i in range(len(ps)):
            row = [0.0] * nv
            for k in range(K):
                row[i * K + k] = 1.0
            A_eq.append(row)
        b_eq = [E[p] for p in ps]
        A_ub, b_ub = [], []
        for k in range(K):
            col = [0.0] * nv
            for i in range(len(ps)):
                col[i * K + k] = 1.0
            if caps[k] != INF:
                A_ub.append(col); b_ub.append(caps[k])
            if k < K - 1 and caps[k] != INF:
                A_ub.append([-v for v in col]); b_ub.append(-caps[k] / divisor)
        res = linprog(cost, A_ub=A_ub or None, b_ub=b_ub or None, A_eq=A_eq, b_eq=b_eq,
                      bounds=(0, None), method="highs")
        if res.success and (best is None or res.fun < best):
            best = float(res.fun)
    if best is None:
        notes.append(f"energy month {m}: usage exceeds every tier cap; REopt would be infeasible")
        T = sum(E.values())
        amounts, overflow = fill(T, caps)
        amounts[-1] += overflow
        return _allocate(E, amounts, prices, "proportional")
    return best


def _allocate(E: dict, amounts: list[float], prices: dict, how: str) -> float:
    """Assign tier quantities to periods. 'least_cost' is what an optimizer does."""
    T = sum(E.values())
    if how == "proportional" or len(E) == 1:
        return sum(e / T * sum(a * pr for a, pr in zip(amounts, prices[p])) for p, e in E.items())
    ps = list(E)
    K = len(amounts)
    cost = [prices[p][k] for p in ps for k in range(K)]
    A_eq, b_eq = [], []
    for i, p in enumerate(ps):          # each period's kWh fully assigned
        row = [0.0] * (len(ps) * K)
        for k in range(K):
            row[i * K + k] = 1.0
        A_eq.append(row); b_eq.append(E[p])
    for k in range(K - 1):              # tier totals fixed by the fill order
        row = [0.0] * (len(ps) * K)
        for i in range(len(ps)):
            row[i * K + k] = 1.0
        A_eq.append(row); b_eq.append(amounts[k])
    res = linprog(cost, A_eq=A_eq, b_eq=b_eq, bounds=(0, None), method="highs")
    if not res.success:
        raise RuntimeError(res.message)
    return float(res.fun)


# --------------------------------------------------------------------------
# demand
# --------------------------------------------------------------------------
def _monthly_peaks(load_kw: np.ndarray, tl: Timeline) -> np.ndarray:
    return np.array([load_kw[tl.month == m].max() for m in range(1, 13)])


def billed_flat_demand(rate: Rate, peaks: np.ndarray, c: Conventions) -> np.ndarray:
    """Monthly billed kW after any lookback (ratchet)."""
    pct = rate.lookback_percent
    if pct <= 0:
        return peaks.copy()
    billed = peaks.copy()
    rng = rate.lookback_range
    if rng:
        for i in range(12):
            if c.lookback_wrap == "cyclic":
                window = [peaks[(i - k) % 12] for k in range(1, rng + 1)]
            else:
                window = [peaks[i - k] for k in range(1, rng + 1) if i - k >= 0]
            if window:
                billed[i] = max(peaks[i], pct * max(window))
    elif len(rate.lookback_months) == 12 and any(rate.lookback_months):
        ref = max(peaks[i] for i in range(12) if rate.lookback_months[i])
        billed = np.maximum(peaks, pct * ref)
    return billed


def flat_demand_charges(rate: Rate, load_kw, tl, c: Conventions, notes: list):
    monthly = np.zeros(12)
    if not rate.flat_demand or len(rate.flat_demand_months) != 12:
        return monthly, None
    n = max(len(p) for p in rate.flat_demand)
    peaks = _monthly_peaks(load_kw, tl)
    billed = billed_flat_demand(rate, peaks, c)
    for m in range(1, 13):
        tiers = rate.flat_demand[rate.flat_demand_months[m - 1]]
        if c.tier_limits == "width":
            tiers = _extend(tiers, n)
        monthly[m - 1] = _priced_fill(billed[m - 1], tiers, c.tier_limits, notes, f"flat demand month {m}")
    return monthly, billed


def tou_demand_windows(rate: Rate, tl: Timeline, c: Conventions):
    """Yield (month, period, step mask) for every TOU demand window."""
    period = _period_index(rate, tl, rate.demand_weekday, rate.demand_weekend)
    leap_shift = c.leap_december_tou_shift and is_leap(tl.year)
    if leap_shift:
        # REopt get_tou_demand_steps: December starts one profile day early
        # (plus_days -= 1) and walks all 31 calendar days of December.
        # Profile day k (0-based) is tested against December day k - 333.
        import datetime as dt
        sph = tl.steps_per_hour
        dec_mask = np.zeros(tl.n_steps, bool)
        dec_period = np.full(tl.n_steps, -1)
        wk = np.array(rate.demand_weekday); we = np.array(rate.demand_weekend)
        for d in range(1, 32):
            k = 333 + d
            weekend = dt.date(tl.year, 12, d).weekday() >= 5
            sl = slice(k * 24 * sph, (k + 1) * 24 * sph)
            hours = tl.hour[sl]
            dec_mask[sl] = True
            dec_period[sl] = (we if weekend else wk)[11, hours]
    for m in range(1, 13):
        if leap_shift and m == 12:
            msel, per = dec_mask, dec_period
        else:
            msel, per = tl.month == m, period
        for p in sorted(set(np.unique(per[msel]).tolist())):
            if p < 0:
                continue
            yield m, int(p), msel & (per == p)


def tou_demand_charges(rate: Rate, load_kw, tl, c: Conventions, notes: list):
    monthly = np.zeros(12)
    if not rate.tou_demand:
        return monthly
    n = max(len(p) for p in rate.tou_demand)
    for m, p, mask in tou_demand_windows(rate, tl, c):
        if not mask.any():
            continue
        peak = float(load_kw[mask].max())
        tiers = rate.tou_demand[p]
        if c.tier_limits == "width":
            tiers = _extend(tiers, n)
        monthly[m - 1] += _priced_fill(peak, tiers, c.tier_limits, notes, f"TOU demand month {m} period {p}")
    return monthly


# --------------------------------------------------------------------------
# fixed and minimum charges
# --------------------------------------------------------------------------
def _per_month(value: float, units: str, tl: Timeline, c: Conventions, what: str, notes: list) -> np.ndarray:
    out = np.zeros(12)
    if value == 0:
        return out
    for m in range(1, 13):
        if units == "$/month":
            out[m - 1] = value
        elif units == "$/day":
            days = tl.billing_days(m) if c.daily_charge_days == "calendar" else AVG_DAYS_PER_MONTH
            out[m - 1] = value * days
        elif units == "$/year":
            out[m - 1] = value / 12
        else:
            notes.append(f"{what}: units {units!r} not understood, ignored")
            return np.zeros(12)
    return out


def fixed_charges(rate: Rate, tl, c: Conventions, notes: list) -> np.ndarray:
    if rate.fixed_monthly_field:
        return np.full(12, rate.fixed_monthly_field)
    return _per_month(rate.fixed_charge, rate.fixed_units, tl, c, "fixed charge", notes)


def min_charge_adder(rate: Rate, monthly_bill: np.ndarray, tl, c: Conventions, notes: list):
    """Amount added so the bill meets the tariff's minimum. Returns (annual, monthly)."""
    zeros = np.zeros(12)
    if rate.min_charge <= 0:
        return 0.0, zeros
    if rate.min_units == "$/year":
        if c.min_charge_basis == "annual":
            total = max(0.0, rate.min_charge - c.min_charge_pwf * monthly_bill.sum()) / c.min_charge_pwf
        else:
            total = max(0.0, rate.min_charge - monthly_bill.sum())
        return total, zeros
    per_month = _per_month(rate.min_charge, rate.min_units, tl, c, "minimum charge", notes)
    if c.min_charge_basis == "annual":
        total = max(0.0, per_month.sum() - c.min_charge_pwf * monthly_bill.sum()) / c.min_charge_pwf
        return total, zeros
    adder = np.maximum(0.0, per_month - monthly_bill)
    return float(adder.sum()), adder


# --------------------------------------------------------------------------
def year_one_bill(rate: Rate, load_kw, year: int, steps_per_hour: int = 1,
                  conventions: Conventions = TARIFF) -> dict:
    load_kw = np.asarray(load_kw, dtype=float)
    tl = timeline(year, steps_per_hour)
    if len(load_kw) != tl.n_steps:
        raise ValueError(f"load has {len(load_kw)} steps, expected {tl.n_steps}")
    if (load_kw < 0).any():
        raise ValueError("net export is not modelled yet; pass grid purchases (>= 0)")
    notes: list[str] = []
    e = energy_charges(rate, load_kw, tl, conventions, notes)
    fd, billed = flat_demand_charges(rate, load_kw, tl, conventions, notes)
    td = tou_demand_charges(rate, load_kw, tl, conventions, notes)
    fx = fixed_charges(rate, tl, conventions, notes)
    pre_min = e + fd + td + fx
    adder, adder_monthly = min_charge_adder(rate, pre_min, tl, conventions, notes)
    return {
        "energy": float(e.sum()),
        "demand": float(fd.sum() + td.sum()),
        "demand_flat": float(fd.sum()),
        "demand_tou": float(td.sum()),
        "fixed": float(fx.sum()),
        "min_charge_adder": adder,
        "total": float(pre_min.sum() + adder),
        "monthly": {"energy": e.tolist(), "demand_flat": fd.tolist(), "demand_tou": td.tolist(),
                    "fixed": fx.tolist(), "min_charge_adder": adder_monthly.tolist()},
        "billed_flat_kw": None if billed is None else billed.tolist(),
        "notes": notes,
    }


def reopt_patched() -> Conventions:
    """REopt.jl with the tariff-fixes branch applied: tiers read as cumulative bounds,
    fill order checked in kWh, the minimum compared over one horizon, and leap-year
    December windows starting Dec 1. What it still approximates on purpose: one tier
    ladder per month (#538), least-cost tier allocation across periods, 30.4375-day
    months for $/day charges, and an annual rather than monthly minimum."""
    return Conventions(tier_limits="cumulative", tier_ladder="first_weekday_hour",
                       tier_allocation="least_cost", tier_fill_check="kwh",
                       daily_charge_days="average", min_charge_basis="annual",
                       min_charge_pwf=1.0, leap_december_tou_shift=False)


# Order in which REopt's conventions are switched on for attribution. Each step
# adds to the previous one, so the effects sum exactly to (REopt conventions -
# tariff). Grouped where one convention only matters in the presence of another.
ATTRIBUTION_STEPS = (
    ("tier_limits", {"tier_limits": "width"}),
    ("tier_ladder", {"tier_ladder": "first_weekday_hour"}),
    ("tier_allocation", {"tier_allocation": "least_cost"}),
    ("tier_fill_check", {"tier_fill_check": "kw_sum"}),
    ("daily_charge_days", {"daily_charge_days": "average"}),
    ("min_charge_basis", {"min_charge_basis": "annual"}),
    ("min_charge_pwf", None),  # filled with pwf_e
    ("leap_december_tou_shift", {"leap_december_tou_shift": True}),
)


def attribute(rate: Rate, load_kw, year: int, steps_per_hour: int = 1, pwf_e: float = 1.0) -> dict:
    """Switch REopt's conventions on one after another and report each step's effect."""
    conv = TARIFF
    prev = year_one_bill(rate, load_kw, year, steps_per_hour, conv)["total"]
    out = {"tariff_total": prev, "effects": {}}
    for name, change in ATTRIBUTION_STEPS:
        conv = replace(conv, **(change or {"min_charge_pwf": pwf_e}))
        total = year_one_bill(rate, load_kw, year, steps_per_hour, conv)["total"]
        out["effects"][name] = total - prev
        prev = total
    assert conv == reopt(pwf_e), "attribution path must end at REopt's conventions"
    out["reopt_convention_total"] = prev
    return out
