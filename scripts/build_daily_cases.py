"""Cases for daily energy tiers (REopt #540): every 'kWh daily' rate in the archive,
in a non-leap and a leap year, on the residential load used by build_cases.py.

Usage: python -I scripts/build_daily_cases.py <openei_rates dir> <cases dir with loads/res.json> <out dir>
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from billcheck.exclude import is_excluded_utility  # noqa: E402
from billcheck.urdb import api_shape  # noqa: E402

ARCHIVE, BASE, OUT = (Path(a) for a in sys.argv[1:4])
(OUT / "rates").mkdir(parents=True, exist_ok=True)
(OUT / "loads").mkdir(exist_ok=True)
shutil.copy(BASE / "loads" / "res.json", OUT / "loads" / "res.json")
cases = []
for f in sorted(ARCHIVE.glob("*.json")):
    it = json.loads(f.read_text())["items"][0]
    units = {t.get("unit", "kWh") for p in it["energyratestructure"] for t in p}
    if "kWh daily" not in units or is_excluded_utility(it.get("utility", "")):
        continue
    rid = f"daily_{len(cases) // 2}"
    (OUT / "rates" / f"{rid}.json").write_text(json.dumps(api_shape(it)))
    for year in (2023, 2024):
        cases.append({"id": f"{rid}_{year}", "rate": f"rates/{rid}.json", "load": "loads/res.json",
                      "year": year, "time_steps_per_hour": 1, "why": "kWh daily tiers",
                      "source": f"openei_rates.zip: {f.name}", "label": it.get("label", ""),
                      "utility": it.get("utility", ""), "name": str(it.get("name", ""))})
(OUT / "manifest.json").write_text(json.dumps(cases, indent=1))
print(len(cases), "cases")
