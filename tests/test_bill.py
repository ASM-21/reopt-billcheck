"""Hand-computed checks for the calculator. Each expected number is worked out in
the comment next to it, not taken from REopt or from the code under test."""
import numpy as np
import pytest

from billcheck import TARIFF, Conventions, load, reopt, year_one_bill
from billcheck.bill import billed_flat_demand, fill, tier_caps
from billcheck.calendar import timeline
from billcheck.urdb import INF, Tier

FLAT_SCHED = [[0] * 24] * 12


def monthly_flat_load(kwh_per_month, year=2023):
    tl = timeline(year)
    out = np.zeros(tl.n_steps)
    for m in range(1, 13):
        sel = tl.month == m
        out[sel] = kwh_per_month / sel.sum()
    return out


def rate(**kw):
    d = {"energyratestructure": [[{"rate": 0.1}]], "energyweekdayschedule": FLAT_SCHED,
         "energyweekendschedule": FLAT_SCHED}
    d.update(kw)
    return load(d)


# ---- tiers -----------------------------------------------------------------
def test_cumulative_caps_are_block_sizes():
    tiers = [Tier(500, 0), Tier(700, 0), Tier(INF, 0)]
    assert tier_caps(tiers, "cumulative") == [500, 200, INF]
    assert tier_caps(tiers, "width") == [500, 700, INF]


def test_fill_is_sequential():
    assert fill(1000, [500, 200, INF]) == ([500, 200, 300], 0.0)


AVEC = {"energyratestructure": [[{"max": 500, "rate": 0.1953}, {"max": 700, "rate": 0.6128},
                                 {"rate": 0.5128}]]}


def test_three_tier_cumulative_bill():
    # 500*0.1953 + 200*0.6128 + 300*0.5128 = 97.65 + 122.56 + 153.84 = 374.05 per month
    b = year_one_bill(rate(**AVEC), monthly_flat_load(1000), 2023)
    assert b["energy"] == pytest.approx(12 * 374.05)


def test_three_tier_width_reading_overcharges_this_rate():
    # REopt reads max 700 as a 700 kWh block: 500*0.1953 + 500*0.6128 = 404.05 per month
    b = year_one_bill(rate(**AVEC), monthly_flat_load(1000), 2023, conventions=reopt())
    assert b["energy"] == pytest.approx(12 * 404.05)


def test_two_tier_rates_are_unaffected_by_reading():
    r = rate(energyratestructure=[[{"max": 1000, "rate": 0.1}, {"rate": 0.2}]])
    a = year_one_bill(r, monthly_flat_load(1500), 2023)["energy"]
    b = year_one_bill(r, monthly_flat_load(1500), 2023, conventions=reopt())["energy"]
    assert a == pytest.approx(b) == pytest.approx(12 * (100 + 100))


# ---- TOU energy ----------------------------------------------------------------
def test_weekend_and_weekday_periods():
    # Period 1 on weekdays, period 0 on weekends, 1 kW flat. January 2023 has
    # 22 weekdays and 9 weekend days: 22*24*0.2 + 9*24*0.1 = 105.6 + 21.6 = 127.2
    r = rate(energyratestructure=[[{"rate": 0.1}], [{"rate": 0.2}]],
             energyweekdayschedule=[[1] * 24] * 12)
    b = year_one_bill(r, np.ones(8760), 2023)
    assert b["monthly"]["energy"][0] == pytest.approx(127.2)


def test_leap_year_keeps_feb29_and_drops_dec31():
    tl = timeline(2024)
    assert tl.n_steps == 8760
    assert (tl.month == 2).sum() == 29 * 24
    assert (tl.month == 12).sum() == 30 * 24
    # Feb 29 2024 was a Thursday, so it is a weekday
    feb29 = (31 + 28) * 24
    assert not tl.weekend[feb29]


# ---- demand and ratchets ---------------------------------------------------------
def ratchet_load():
    # REopt test "Lookback Demand Charges" cases 2 and 3
    kw = np.full(8760, 100.0)
    kw[21], kw[2402], kw[4087], kw[8332] = 200, 400, 500, 300
    return kw


def test_lookback_range_matches_reopt_test_case_3():
    r = rate(flatdemandstructure=[[{"rate": 10}]], flatdemandmonths=[0] * 12,
             lookbackpercent=0.75, lookbackrange=6)
    tl = timeline(2022)
    peaks = np.array([ratchet_load()[tl.month == m].max() for m in range(1, 13)])
    billed = billed_flat_demand(r, peaks, TARIFF)
    assert billed.tolist() == [225, 225, 225, 400, 300, 500, 375, 375, 375, 375, 375, 375]


def test_lookback_months_matches_reopt_test_case_2():
    r = rate(flatdemandstructure=[[{"rate": 10}]], flatdemandmonths=[0] * 12,
             lookbackpercent=0.75, lookbackmonths=[1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1])
    tl = timeline(2022)
    peaks = np.array([ratchet_load()[tl.month == m].max() for m in range(1, 13)])
    billed = billed_flat_demand(r, peaks, TARIFF)
    assert billed.tolist() == [300, 300, 300, 400, 300, 500, 300, 300, 300, 300, 300, 300]


def test_backward_only_window_does_not_wrap():
    r = rate(flatdemandstructure=[[{"rate": 10}]], flatdemandmonths=[0] * 12,
             lookbackpercent=0.75, lookbackrange=6)
    peaks = np.array([200, 100, 100, 400, 100, 500, 100, 100, 100, 100, 100, 300], float)
    billed = billed_flat_demand(r, peaks, Conventions(lookback_wrap="backward"))
    assert billed[0] == 200  # nothing before January in a single-year window


def test_three_tier_flat_demand():
    # 120 kW peak: 50*5 + 50*10 + 20*20 = 250 + 500 + 400 = 1150 per month (cumulative)
    # width reading: tier 2 holds 100 kW, so 50*5 + 70*10 = 950 per month
    r = rate(energyratestructure=[[{"rate": 0}]],
             flatdemandstructure=[[{"max": 50, "rate": 5}, {"max": 100, "rate": 10}, {"rate": 20}]],
             flatdemandmonths=[0] * 12)
    kw = np.full(8760, 120.0)
    assert year_one_bill(r, kw, 2023)["demand"] == pytest.approx(12 * 1150)
    assert year_one_bill(r, kw, 2023, conventions=reopt())["demand"] == pytest.approx(12 * 950)


# ---- fixed and minimum charges -----------------------------------------------------
def test_daily_fixed_charge_calendar_vs_average():
    r = rate(energyratestructure=[[{"rate": 0}]], fixedchargefirstmeter=1.0, fixedchargeunits="$/day")
    kw = np.zeros(8760)
    tariff = year_one_bill(r, kw, 2023)
    assert tariff["fixed"] == pytest.approx(365)
    assert tariff["monthly"]["fixed"][1] == pytest.approx(28)
    assert year_one_bill(r, kw, 2023, conventions=reopt())["fixed"] == pytest.approx(365.25)
    assert year_one_bill(r, kw, 2024)["fixed"] == pytest.approx(366)  # billed days, not profile days


def test_monthly_minimum_floors_each_month():
    # $0.10/kWh; 500 kWh in Jan, 0 in Feb, 100 kWh in other months; $25 monthly minimum.
    # Jan 50 (no adder), Feb 0 (adder 25), others 10 (adder 15 each, 10 months).
    tl = timeline(2023)
    kw = np.zeros(8760)
    for m, e in zip(range(1, 13), [500, 0] + [100] * 10):
        sel = tl.month == m
        kw[sel] = e / sel.sum()
    r = rate(mincharge=25, minchargeunits="$/month")
    b = year_one_bill(r, kw, 2023)
    assert b["min_charge_adder"] == pytest.approx(25 + 10 * 15)
    # Annual reading: 12*25 = 300 against 150 billed, adder 150
    a = year_one_bill(r, kw, 2023, conventions=Conventions(min_charge_basis="annual"))
    assert a["min_charge_adder"] == pytest.approx(150)


def test_reopt_min_charge_against_lifecycle_cost():
    # REopt: adder_lifecycle = max(0, 300 - pwf*150); year-one adder = that / pwf.
    # With pwf = 12, 300 - 1800 < 0, so no adder at all.
    tl = timeline(2023)
    kw = np.zeros(8760)
    for m, e in zip(range(1, 13), [500, 0] + [100] * 10):
        sel = tl.month == m
        kw[sel] = e / sel.sum()
    r = rate(mincharge=25, minchargeunits="$/month")
    assert year_one_bill(r, kw, 2023, conventions=reopt(12.0))["min_charge_adder"] == 0.0


# ---- loader -----------------------------------------------------------------------
def test_api_wrapper_and_boolean_months_are_accepted():
    r = load({"items": [{"energyratestructure": [[{"rate": 0.1}]], "energyweekdayschedule": FLAT_SCHED,
                         "energyweekendschedule": FLAT_SCHED, "lookbackmonths": [True] + [False] * 11}]})
    assert r.lookback_months == [1] + [0] * 11


def test_bad_schedule_is_rejected():
    with pytest.raises(ValueError):
        load({"energyratestructure": [[{"rate": 0.1}]], "energyweekdayschedule": [[1] * 24] * 12,
              "energyweekendschedule": FLAT_SCHED})


# ---- REopt's optimizer view of tiers ----------------------------------------------
DECLINING = {"energyratestructure": [[{"max": 500, "rate": 0.20}, {"max": 1500, "rate": 0.15}, {"rate": 0.05}]]}


def test_declining_block_hourly_under_reopt_conventions():
    # Width reading, fill order enforced in kWh: 500*0.20 + 1500*0.15 + 1000*0.05 = 375
    # Tariff: 500*0.20 + 1000*0.15 + 1500*0.05 = 325
    r = rate(**DECLINING)
    kw = monthly_flat_load(3000)
    assert year_one_bill(r, kw, 2023)["energy"] == pytest.approx(12 * 325)
    assert year_one_bill(r, kw, 2023, conventions=reopt())["energy"] == pytest.approx(12 * 375)


def test_declining_block_15_minute_fill_check_counts_kw():
    # At 4 steps per hour REopt's fill check (10c) sees a tier as full at a quarter
    # of its size: 125*0.20 + 375*0.15 + 2500*0.05 = 25 + 56.25 + 125 = 206.25
    r = rate(**DECLINING)
    kw = np.repeat(monthly_flat_load(3000), 4)
    assert year_one_bill(r, kw, 2023, 4)["energy"] == pytest.approx(12 * 325)
    assert year_one_bill(r, kw, 2023, 4, conventions=reopt())["energy"] == pytest.approx(12 * 206.25)


def test_attribution_sums_to_the_whole_gap():
    from billcheck import attribute
    r = rate(**DECLINING, fixedchargefirstmeter=1.0, fixedchargeunits="$/day")
    kw = np.repeat(monthly_flat_load(3000), 4)
    a = attribute(r, kw, 2023, 4, pwf_e=15.0)
    assert sum(a["effects"].values()) == pytest.approx(a["reopt_convention_total"] - a["tariff_total"])
    assert a["effects"]["daily_charge_days"] == pytest.approx(0.25)


# ---- daily tiers (REopt #540) ------------------------------------------------------
def test_kwh_daily_limits_scale_with_profile_days():
    # 0-10 kWh/day at 0.30, above at 0.40; 15 kWh/day all year in 2024.
    # Every profile day bills 10*0.30 + 5*0.40 = 5.00, and the 2024 profile has 365 days
    # (Feb 29 kept, Dec 31 dropped): 1825.00. February alone: 29 * 5.00 = 145.00.
    r = rate(energyratestructure=[[{"max": 10, "rate": 0.30, "unit": "kWh daily"},
                                   {"rate": 0.40, "unit": "kWh daily"}]])
    b = year_one_bill(r, np.full(8760, 15 / 24), 2024)
    assert b["energy"] == pytest.approx(1825.0)
    assert b["monthly"]["energy"][1] == pytest.approx(145.0)


def test_demand_normalized_energy_tiers_are_refused():
    r = rate(energyratestructure=[[{"max": 200, "rate": 0.10, "unit": "kWh/kW"}, {"rate": 0.06, "unit": "kWh/kW"}]])
    with pytest.raises(ValueError):
        year_one_bill(r, np.ones(8760), 2023)
