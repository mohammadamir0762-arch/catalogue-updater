"""The pure-Python similarity functions (used by the web app) must give exactly the
same numbers as RapidFuzz (used by the command line)."""

import random

import pytest

from catalog_sync import fuzzy

rapidfuzz = pytest.importorskip("rapidfuzz")
from rapidfuzz import fuzz  # noqa: E402
from rapidfuzz.distance import OSA  # noqa: E402

EDGE_CASES = [("", ""), ("", "a"), ("a", ""), ("abc", "abc"), ("ab", "ba"), ("abcd", "badc"), ("aaaa", "aa"),
              ("paneer", "apneer"), ("capsicum", "capsicam"), ("yellow", "yelow"), ("cauli flower", "cauliflower"),
              ("a" * 70, "a" * 69 + "b"), ("x" * 130, "y" + "x" * 129)]


def _pairs(words, n, seed):
    rnd = random.Random(seed)
    for _ in range(n):
        a = rnd.choice(words)
        b = rnd.choice(words) if rnd.random() < 0.5 else _mutate(a, rnd)
        yield a, b


def _mutate(word, rnd):
    chars = list(word)
    for _ in range(rnd.randint(1, 3)):
        i = rnd.randrange(len(chars) + 1)
        op = rnd.choice("idsx")
        if op == "i" or not chars:
            chars.insert(i, rnd.choice("aeiourstln "))
        elif op == "d" and i < len(chars):
            del chars[i]
        elif op == "s" and i < len(chars):
            chars[i] = rnd.choice("aeiourstln")
        elif op == "x" and i + 1 < len(chars):
            chars[i], chars[i + 1] = chars[i + 1], chars[i]
    return "".join(chars)


@pytest.fixture(scope="module")
def words(matcher):
    vocab = sorted({w for g in matcher.groups for w in g.words})
    compacts = [a.compact for g in matcher.groups for a in g.aliases if a.compact]
    return vocab + compacts


def test_same_numbers_as_rapidfuzz(words):
    for a, b in [*EDGE_CASES, *_pairs(words, 5000, seed=1)]:
        assert fuzzy.py_ratio(a, b) == fuzz.ratio(a, b), (a, b)
        assert fuzzy.py_token_sort_ratio(a, b) == fuzz.token_sort_ratio(a, b), (a, b)
        assert fuzzy.py_osa_distance(a, b) == OSA.distance(a, b), (a, b)


def test_same_candidates_as_rapidfuzz(words):
    rnd = random.Random(2)
    choices = words[:400]
    for query in rnd.sample(words, 60):
        for cutoff in (60, 85, 95):
            expected = sorted(pos for _, _, pos in rapidfuzz.process.extract(
                query, choices, scorer=fuzz.ratio, score_cutoff=cutoff, limit=None))
            assert sorted(fuzzy.py_indices_at_least(query, choices, cutoff)) == expected
