"""The employer-rate exclusion works by hash, and the plain name appears nowhere."""
from __future__ import annotations

import gzip
import hashlib
import subprocess
from pathlib import Path

from billcheck.exclude import EXCLUDED_UTILITY_SHA256, _windows, is_excluded_utility

ROOT = Path(__file__).resolve().parents[1]


def test_hash_match_on_any_two_word_window():
    acme = frozenset({hashlib.sha256(b"acme power").hexdigest()})
    assert is_excluded_utility("Acme Power Co (Wyoming)", acme)
    assert is_excluded_utility("North ACME  power-company", acme)
    assert not is_excluded_utility("Acme Electric", acme)
    assert not is_excluded_utility("", acme)


def test_rates_in_the_committed_cases_are_not_excluded():
    # Every committed case was built after the exclusion ran, so none may match.
    import json
    for f in sorted((ROOT / "cases" / "rates").glob("*.json")):
        assert not is_excluded_utility(json.loads(f.read_text()).get("utility", "")), f.name


def _tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / p for p in out.splitlines()]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


def test_no_file_names_the_excluded_utility():
    hits = []
    for f in _tracked_files():
        if not f.is_file():
            continue
        raw = f.read_bytes()
        if f.suffix == ".gz":
            raw = gzip.decompress(raw)
        text = raw.decode("utf-8", errors="ignore")
        if any(hashlib.sha256(w.encode()).hexdigest() in EXCLUDED_UTILITY_SHA256 for w in _windows(text)):
            hits.append(str(f.relative_to(ROOT)))
    assert hits == []
