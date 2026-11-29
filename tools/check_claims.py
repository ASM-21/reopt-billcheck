"""Every number README.md and FINDINGS.md quote is recomputed here from results/.

Exits non-zero if a quoted figure no longer matches the results (prose edited
without rerunning, or a rerun that moved a number the prose still quotes), or if
the personal-capacity disclaimer is missing. Text is compared after collapsing
whitespace, so figures that wrap across lines still match.

Usage: python -I tools/check_claims.py [repo root]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("> ", " "))


def money(x: float, sign: bool = False) -> str:
    s = f"${abs(x):,.2f}"
    if sign:
        return ("+" if x >= 0 else "-") + s
    return s


def pct(x: float) -> str:
    return f"{'+' if x >= 0 else '-'}{abs(x):.1f}%"


def load_results():
    master = {r["id"]: r for r in json.loads((ROOT / "results/crosscheck_master.json").read_text())}
    patched_path = ROOT / "results/crosscheck_patched.json"
    patched = {r["id"]: r for r in json.loads(patched_path.read_text())} if patched_path.exists() else {}
    summary = json.loads((ROOT / "results/archive/archive_summary.json").read_text())
    return master, patched, summary


def claims(master, patched, summary):
    """(file, expected text) pairs. Each expected text is built from results."""
    g = lambda cid: master[cid]["gap_reopt_minus_tariff"]          # noqa: E731
    gp = lambda cid: master[cid]["gap_pct"]                         # noqa: E731
    solved = [r for r in master.values() if r.get("reopt_status") == "optimal"]
    resid = max(abs(r["emulation_residual"]) for r in solved)
    out = [
        ("README.md", f"to within {money(resid)} on every one of the {len(solved)} cases REopt solved"),
        ("FINDINGS.md", f"matches REopt on all {len(solved)} cases REopt solved, within {money(resid)}"),
        ("FINDINGS.md", f"AVEC Alakanuk {money(g('avec_alakanuk'), True)} ({pct(gp('avec_alakanuk'))})"),
        ("FINDINGS.md", f"Glendale CA {money(g('three_plus_tiers_3'), True)} ({pct(gp('three_plus_tiers_3'))})"),
        ("FINDINGS.md", f"synthetic three-tier demand {money(g('synthetic_3tier_flat_demand'), True)} ({pct(gp('synthetic_3tier_flat_demand'))})"),
        ("README.md", f"{pct(gp('avec_alakanuk'))} (AVEC Alakanuk), {pct(gp('three_plus_tiers_3'))} (Glendale CA)"),
        ("FINDINGS.md", f"billed ${master['synthetic_min_every_month']['reopt_total']:,.0f} instead of ${master['synthetic_min_every_month']['tariff_total']:,.0f}"),
        ("FINDINGS.md", f"billed {money(master['synthetic_monthly_min']['reopt_total'])} instead of {money(master['synthetic_monthly_min']['tariff_total'])}"),
        ("FINDINGS.md", f"Progress Energy Florida RS-1 {money(master['monthly_min_charge_1']['reopt_total'])} instead of {money(master['monthly_min_charge_1']['tariff_total'])}"),
        ("FINDINGS.md", f"billed twice (${master['synthetic_leap_nov30_everyday_2024']['reopt_total']:,.0f} vs ${master['synthetic_leap_nov30_everyday_2024']['tariff_total']:,.0f})"),
        ("FINDINGS.md", f"is missed (${master['synthetic_leap_dec6_weekday_2024']['reopt_total']:,.0f} vs ${master['synthetic_leap_dec6_weekday_2024']['tariff_total']:,.0f})"),
        ("FINDINGS.md", f"${master['synthetic_declining_3tier_hourly']['reopt_total']:,.0f} hourly (finding 2), ${master['synthetic_declining_3tier_15min']['reopt_total']:,.0f} at 15 minutes, ${master['synthetic_declining_3tier_15min']['tariff_total']:,.0f} under the tariff"),
        ("FINDINGS.md", f"Sterling MA {pct(gp('ladder_differs_by_period_0'))}, Green Mountain Power {pct(gp('ladder_differs_by_period_1'))}"),
        ("FINDINGS.md", f"+{money(g('pge_e19'))}/yr on PG&E E-19"),
        ("FINDINGS.md", f"{summary['structure']['ladder_differs_within_month']} of {summary['structure']['rates']:,} residential rates have ladders that differ"),
    ]
    t = summary["by_load"]["typical_10800"]["conventions"]["tier_limits"]
    out.append(("FINDINGS.md", f"{t['rates_moved_over_1_dollar']} of {summary['structure']['rates']:,} rates"))
    daily_path = ROOT / "results/daily/crosscheck_daily_branch.json"
    if daily_path.exists():
        daily = json.loads(daily_path.read_text())
        dmax = max(abs(r["gap_reopt_minus_tariff"]) for r in daily)
        solved = sum(1 for r in daily if r.get("reopt_status") == "optimal")
        out.append(("FINDINGS.md", f"all {solved} daily-tier cases (the archive's five `kWh daily` rates in 2023 and 2024) solve and match the tariff reading within {money(dmax)}"))
    if patched:
        ok = [r for r in patched.values() if r.get("reopt_status") == "optimal"]
        pres = max(abs(r["emulation_residual"]) for r in ok)
        out.append(("FINDINGS.md", f"all {len(ok)} solved cases match the patched conventions within {money(pres)}"))
    return out


def main() -> int:
    master, patched, summary = load_results()
    texts = {f: norm((ROOT / f).read_text()) for f in ("README.md", "FINDINGS.md")}
    failures = []
    for f, expected in claims(master, patched, summary):
        if norm(expected) not in texts[f]:
            failures.append(f"{f}: expected to find {expected!r}")
    disclaimer = ("Not affiliated with, reviewed by, or endorsed by any employer",
                  "no non-public, proprietary, customer, or utility-internal data")
    for phrase in disclaimer:
        if phrase not in texts["README.md"]:
            failures.append(f"README.md: disclaimer phrase missing: {phrase!r}")
    for f, t in texts.items():
        for placeholder in re.findall(r"\b[A-Z][A-Z0-9_]{6,}\b", t):
            if placeholder.endswith(("PARAGRAPH", "HEADLINE", "SENTENCE", "TABLE")):
                failures.append(f"{f}: unfilled placeholder {placeholder}")
    n = len(claims(master, patched, summary))
    if failures:
        print("\n".join(failures))
        print(f"FAIL: {len(failures)} of {n} claims or checks")
        return 1
    print(f"OK: {n} quoted figures match results/, disclaimer present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
