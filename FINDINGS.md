# Findings

REopt.jl master 274cf686 (Nov 25, 2026), HiGHS, no technologies, default Financial inputs (pwf_e 16.94). "Tariff" means the bill as URDB defines the rate; "REopt" means REopt's `year_one_*_before_tax` outputs summed. Gaps are REopt minus tariff.

## Scope

- 44 cases: 30 real URDB rates (5 commercial or demand-metered from REopt and REopt_API fixtures, 25 residential from the OpenStudio-HPXML archive), 4 REopt test-fixture rates, and 10 synthetic rates built to isolate one mechanism each.
- Business-as-usual only: grid purchases equal the load. Export and net metering are not checked yet; REopt #609 is about exactly that.
- Loads are scaled DOE reference building shapes, not metered customers. The size of each gap depends on usage relative to tier breaks; the archive-wide numbers use three usage levels to show that.
- Holidays are ignored by both tools, since URDB schedules do not encode them.

## 1. The calculator reproduces REopt when given REopt's conventions

With `reopt(pwf_e)`, the calculator matches REopt on all 43 cases REopt solved, within $0.44. The remainder is REopt rounding `year_one_fixed_cost_before_tax` to whole dollars. Without this, the gaps below could be calculator error. With it, each gap is a named convention, switched on in `attribute()` one step at a time, and the steps sum exactly to the gap.

## 2. Tier limits are read as tier sizes

URDB writes `max` as a cumulative upper bound (1,025 of 1,027 multi-tier residential records have strictly increasing values; the AVEC tariff text "1-500, 501-700, over 700 kWh" is stored as 500 and 700). REopt's tier big-M uses each `max` as that tier's size. Measured: AVEC Alakanuk +$231.31 (+5.9%), Glendale CA -$186.60 (-5.0%), synthetic three-tier demand -$400.20 (-5.0%), synthetic inclining -$600, synthetic declining +$600. Inclining rates are under-billed and declining rates over-billed.

Across the 5,350 residential archive rates at 10,800 kWh/yr, the tier reading alone moves 731 of 5,350 rates by more than $1, 411 by more than 1% and 139 by more than 5%; 539 are over-billed and 192 under-billed. At 18,000 kWh/yr the counts are 905, 598 and 169. The largest gaps come from entries that encode a step charge as a 1 kWh tier, such as City of Springville UT (`max` 400, then 401 at $1.00), which only make sense as cumulative bounds.

The URDB API documentation types `max` as a decimal without saying which reading is meant; the data and SAM's implementation are the evidence. Falsified if URDB documents `max` as a block size, or if REopt converts the limits somewhere upstream of the big-M functions; the code read for this run does not.

## 3. The minimum charge almost never applies

The one-year minimum is compared with lifecycle (pwf_e-scaled) charges. A customer under a $25 monthly minimum every month is billed $192 instead of $300. Separately, the minimum is applied to the annual total rather than each month: a low-summer customer on a $25 minimum is billed $600.00 instead of $620.33, and on Progress Energy Florida RS-1 $731.17 instead of $748.55.

Across the archive at a 4,000 kWh/yr low-summer load, 47 of the 185 rates with a monthly minimum bill more than $1 below the tariff (median -7.6%), and for 7 of them the lifecycle comparison removes the minimum entirely.

This matters most for rooftop PV with net metering, where summer purchases fall below the minimum. A BAU-only check can only stand in for that with a low-summer load.

## 4. Leap-year December TOU demand windows are shifted a day

In leap years December's TOU demand windows run Nov 30 to Dec 30 and use the next day's weekday flag. A Saturday Nov 30 peak on an every-day on-peak rate is billed twice ($2,100 vs $1,110); a Friday Dec 6 peak on a weekday-only rate is missed ($120 vs $1,110). The same loads in 2023 match. Only rates with TOU demand charges and load years 2024, 2028 and so on are affected, and only December.

## 5. Sub-hourly declining blocks are under-billed

At 4 steps per hour the tier fill-order check treats a tier as full at a quarter of its size. Same load and rate: $20,200 hourly (finding 2), $18,175 at 15 minutes, $19,600 under the tariff.

## 6. Smaller things

- `$/day` charges use 30.4375 days per month: +$4.92/yr on PG&E E-19 ($19.71/day). Documented, deliberate, small.
- One tier ladder per month (REopt #538): Sterling MA -33.1%, Green Mountain Power -8.7%. 23 of 5,350 residential rates have ladders that differ within a month.
- When periods tier differently, REopt's optimizer assigns tiers to whichever period's kWh minimizes cost; the tariff reading allocates proportionally. Green Mountain Power: -$56.30 of its gap.
- `kWh daily` tiers stop the run (REopt #540): SCE residential raised an exception of type `Nothing`. The `daily-energy-tiers` branch reads each such limit as daily, times the days the month has in the profile. On it, all 10 daily-tier cases (the archive's five `kWh daily` rates in 2023 and 2024) solve and match the tariff reading within $0.61, the remainder being the 30.4375-day `$/day` convention.

## 7. After the fixes

REopt was rerun on the `tariff-fixes` branch (fixes for findings 2, 4, 5 and the lifecycle half of 3), and all 43 solved cases match the patched conventions within $0.44, so the fixes do what they claim and nothing else moved. Every case behind those findings now bills what the tariff says: AVEC $3,933.24, Glendale $3,742.23 (vs $3,741.98, the $/day rounding), the under-minimum customer $300, both leap-year cases $1,110, the declining block $19,600 hourly and at 15 minutes. What still differs is what the branch leaves alone on purpose: 30.4375-day months, one ladder per month (#538), the optimizer's tier allocation across periods (Grove City heating -$24.79), and the annual minimum (Progress Energy Florida -$17.38).

## What would change these conclusions

- A real URDB rate where REopt's tier reading is right and the cumulative reading is wrong.
- Metered loads where usage sits far from tier breaks, which would shrink finding 2's effect for those customers.
- A tariff that really does apply its minimum annually; the monthly reading in finding 3 assumes "minimum monthly charge" means each month.
