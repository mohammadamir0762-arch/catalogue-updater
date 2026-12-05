"""String similarity used by the matcher and the column finder.

RapidFuzz (fast C++) is used when it is installed. The web app runs this
package inside the browser (Pyodide), where RapidFuzz is not available, so
there is also a pure-Python version of the same formulas. Both give the same
numbers; tests/test_fuzzy.py checks this on thousands of word pairs.

Set CATALOG_SYNC_PURE_PYTHON=1 to force the pure-Python version.
"""

from __future__ import annotations

import os

try:
    if os.environ.get("CATALOG_SYNC_PURE_PYTHON"):
        raise ImportError
    from rapidfuzz import fuzz as _fuzz
    from rapidfuzz import process as _process
    from rapidfuzz.distance import OSA as _OSA

    BACKEND = "rapidfuzz"
except ImportError:
    BACKEND = "python"


# --------------------------------------------------------------------------
# Pure-Python versions (same definitions as RapidFuzz)
# --------------------------------------------------------------------------
def _lcs_length(a: str, b: str) -> int:
    """Length of the longest common subsequence (bit-parallel, Hyyro 2004)."""
    if not a or not b:
        return 0
    masks: dict[str, int] = {}
    for i, ch in enumerate(a):
        masks[ch] = masks.get(ch, 0) | (1 << i)
    full = (1 << len(a)) - 1
    v = full
    for ch in b:
        u = v & masks.get(ch, 0)
        v = ((v + u) | (v - u)) & full
    return len(a) - v.bit_count()


def py_ratio(a: str, b: str) -> float:
    """Indel similarity 0-100: 100 * (1 - (insertions + deletions) / (len(a) + len(b)))."""
    total = len(a) + len(b)
    if total == 0:
        return 100.0
    distance = total - 2 * _lcs_length(a, b)
    return (1.0 - distance / total) * 100


def py_token_sort_ratio(a: str, b: str) -> float:
    return py_ratio(" ".join(sorted(a.split())), " ".join(sorted(b.split())))


def py_osa_distance(a: str, b: str) -> int:
    """Optimal string alignment: insert, delete, substitute, swap two neighbours."""
    if not a:
        return len(b)
    if not b:
        return len(a)
    before = None
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, start=1):
            best = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if before is not None and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                best = min(best, before[j - 2] + 1)
            cur[j] = best
        before, prev = prev, cur
    return prev[-1]


def py_indices_at_least(query: str, choices: list[str], cutoff: float) -> list[int]:
    out = []
    for i, choice in enumerate(choices):
        total = len(query) + len(choice)
        # ratio can never be higher than 200 * shorter / total: skip hopeless pairs cheaply
        if total and 200 * min(len(query), len(choice)) / total < cutoff:
            continue
        if py_ratio(query, choice) >= cutoff:
            out.append(i)
    return out


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
if BACKEND == "rapidfuzz":

    def ratio(a: str, b: str) -> float:
        return _fuzz.ratio(a, b)

    def token_sort_ratio(a: str, b: str) -> float:
        return _fuzz.token_sort_ratio(a, b)

    def osa_distance(a: str, b: str) -> int:
        return _OSA.distance(a, b)

    def indices_at_least(query: str, choices: list[str], cutoff: float) -> list[int]:
        """Positions of the choices whose ratio() with query is >= cutoff."""
        return [pos for _, _, pos in _process.extract(query, choices, scorer=_fuzz.ratio,
                                                      score_cutoff=cutoff, limit=None)]

else:
    ratio, token_sort_ratio, osa_distance = py_ratio, py_token_sort_ratio, py_osa_distance
    indices_at_least = py_indices_at_least
