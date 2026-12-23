# reopt-billcheck

[![DOI](https://zenodo.org/badge/1478446535.svg)](https://zenodo.org/badge/latest-doi/1478446535)

An independent year-one bill calculator for URDB utility rates, written from the URDB field definitions, used to check what REopt.jl bills on real tariffs.

> Personal project. Not affiliated with, reviewed by, or endorsed by any employer. Public data and synthetic loads only; no non-public, proprietary, customer, or utility-internal data. Not produced on employer time or systems.

## What it found

Run against REopt.jl master (274cf686, Nov 25, 2026) on 44 cases, 30 of them real URDB rates, with no technologies so the bill is REopt's reading of the tariff and nothing else:

| Finding | Where in REopt.jl | Measured |
| --- | --- | --- |
| Tier `max` read as tier size; URDB writes cumulative bounds | `get_electric_energy_tiers_bigM`, `get_electric_demand_tiers_bigM` | +5.9% (AVEC Alakanuk), -5.0% (Glendale CA), -5.0% on a 3-tier demand charge |
| Minimum charge compared with lifecycle charges | `add_mincharge_constraint` | a $300/yr minimum billed as $192 |
| Leap-year December TOU demand windows start Nov 30 | `get_tou_demand_steps` | $1,110 billed as $2,100, or as $120 |
| Sub-hourly tier fill check compares kWh with a sum of kW | constraint (10c) | same load and rate: $20,200 hourly, $18,175 at 15 minutes |
| Monthly minimum applied to the annual total | `add_elec_utility_expressions` | -2.3% (Progress Energy Florida, low-summer load) |
| One tier ladder per month (REopt #538) | `parse_urdb_energy_costs` L272 | -33.1% (Sterling MA), -8.7% (Green Mountain Power) |
| `kWh daily` tiers stop the run (REopt #540) | `parse_urdb_energy_costs` L301 | all 5 archive rates with daily tiers fail; fixed on `daily-energy-tiers` |

Across all 5,350 residential rates in the OpenStudio-HPXML URDB archive, REopt's tier reading alone moves the year-one bill by more than 1% for 411 rates at 10,800 kWh/yr and 598 at 18,000 kWh/yr, and by more than 5% for 139 and 169.

`FINDINGS.md` has the argument, scope and caveats. Fixes for the first four, with tests, are on the `tariff-fixes` branch of a REopt.jl fork, and daily tiers on `daily-energy-tiers` (patches in `../reopt-patches`).

## Why it can be trusted

The calculator has two modes. `TARIFF` reads the tariff as URDB defines it. `reopt(pwf_e)` switches on, one field at a time, the conventions REopt uses (`Conventions` in `billcheck/bill.py`). In REopt mode the calculator reproduces REopt's year-one bill to within $0.44 on every one of the 43 cases REopt solved, and the remainder is REopt rounding the fixed charge to whole dollars. So each gap between the two modes is a named convention, and `attribute()` splits a gap into them step by step; the steps sum exactly to the total.

Where URDB is ambiguous (tiers across TOU periods with different ladders), the tariff mode applies each period's own ladder to the month's total and allocates proportionally, and the report flags those months rather than claiming one right answer.

## Use

```bash
pip install -e .[test,analysis]
pytest                     # hand-computed bill tests and claim-guard tests
```

```python
import numpy as np
from billcheck import load, year_one_bill, reopt, attribute

rate = load("rate.json")                 # bare URDB record or API response
kw = np.loadtxt("load_8760.csv")         # kW per step; 8760 x steps per hour
year_one_bill(rate, kw, 2023)            # the tariff's reading
year_one_bill(rate, kw, 2023, conventions=reopt(16.94))   # REopt's reading
attribute(rate, kw, 2023, pwf_e=16.94)  # the gap, convention by convention
```

Reproduce the cross-check (needs Julia with REopt.jl, HiGHS, JuMP and JSON):

```bash
python -I scripts/build_cases.py <REopt.jl> <REopt_API> <openei_rates dir> cases
julia --project=<env> reopt_driver/run_cases.jl cases/manifest.json cases/reopt_results_master.json
python -I scripts/crosscheck.py cases results reopt_results_master.json master
python -I scripts/build_daily_cases.py <openei_rates dir> cases cases_daily     # REopt #540 cases
python -I tools/check_claims.py            # every figure quoted here, recomputed from results/
python -I scripts/archive_impact.py <openei_rates dir> <REopt.jl> results/archive
python -I scripts/summarize_archive.py results/archive
```

`cases/` and `results/` hold the inputs and outputs of the run reported here.

## Layout

```
billcheck/        calculator: urdb.py (load), calendar.py (REopt's 8760 layout), bill.py (bill, conventions, attribution), exclude.py (employer-rate exclusion)
tests/            hand-computed checks
reopt_driver/     Julia script that runs REopt on every case
scripts/          case builder, cross-check, archive-wide impact, summary
cases/            44 cases: rates, loads, manifest with sources, REopt results (master and patched)
cases_daily/      10 daily-tier cases and REopt results on the daily-energy-tiers branch
results/          crosscheck_master.*, crosscheck_patched.*, daily/, archive/
third_party/      licenses for redistributed fixtures and rates
```

## Data

Rates: REopt.jl test fixtures (Apache-2.0), REopt_API test fixtures (BSD-3-Clause), and OpenStudio-HPXML's `openei_rates.zip` (BSD-3-Clause, built from URDB, which OpenEI publishes under CC0). Loads: REopt.jl's DOE reference building profiles for Baltimore, scaled. OpenEI itself was not reachable from the build machine, which is why the archive is the residential sample; rates with demand charges come from the REopt fixtures. One rate from the author's employer is excluded from every run (`billcheck/exclude.py`, matched by hash so the name is not written here); this work is separate and nothing from the employer is connected or used.

## License

Apache-2.0. See `NOTICE` for redistributed material.
