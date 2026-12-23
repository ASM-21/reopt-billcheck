"""Rates excluded from every run.

Rates from the author's employer are left out on purpose. This work is
separate from that employer, and nothing from the employer is connected to it
or used in it. The guard compares SHA-256 hashes of lowercase two-word windows
of a rate's utility name, so the name itself is not written in this repository.
"""
from __future__ import annotations

import hashlib
import re

EXCLUDED_UTILITY_SHA256 = frozenset({
    "354bcbed80213e0d3a372d482a9ff6ebd98a2b6c9b0cabb7d60b66b954bf7335",
})


def _windows(text: str, size: int = 2):
    toks = re.findall(r"[a-z0-9&]+", text.lower())
    for i in range(len(toks) - size + 1):
        yield " ".join(toks[i:i + size])


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def is_excluded_utility(name: str, hashes: frozenset[str] = EXCLUDED_UTILITY_SHA256) -> bool:
    """True if any two consecutive words of `name`, lowercased, hash into `hashes`."""
    return any(_sha(w) in hashes for w in _windows(name or ""))
