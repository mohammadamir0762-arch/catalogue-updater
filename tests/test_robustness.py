"""Robustness check: every catalogue name, with typos and shuffled words, must never
match a *different* product.  Uncertain cases may go to review - that is allowed."""

import random

from catalog_sync.records import FarmerItem
from catalog_sync.text import parse_unit, split_name

UNIT_FOR = {"mass": "g", "volume": "ml", "count": "piece", "bundle": "bundle"}


def _typo(word: str, rnd: random.Random) -> str:
    if len(word) < 6:
        return word
    i = rnd.randrange(1, len(word) - 1)
    return rnd.choice([word[:i] + word[i + 1:],                              # missing letter
                       word[:i] + word[i] + word[i:],                         # doubled letter
                       word[:i - 1] + word[i] + word[i - 1] + word[i + 1:]])  # swapped letters


def test_no_wrong_matches_with_typos_and_shuffled_words(matcher):
    rnd = random.Random(7)
    wrong, right, total = [], 0, 0
    for group in matcher.groups:
        row = group.rows[0]
        words = split_name(group.name)[0].split()
        if not words:
            continue
        pack = row.size or row.approx_size
        info = parse_unit(UNIT_FOR.get(pack.family, "pack")) if pack else None
        for corrupt in (False, True):
            name_words = [_typo(w, rnd) for w in words] if corrupt else list(words)
            if corrupt:
                rnd.shuffle(name_words)
            item = FarmerItem(2, " ".join(name_words), "", None, 1, 1, "", info,
                              pack.value if pack else None, pack, None, 10, 10)
            result = matcher.match(item)
            total += 1
            if result.status == "matched":
                if result.group is group:
                    right += 1
                else:
                    wrong.append((item.name, result.group.name, group.name))
    assert not wrong, wrong[:5]
    assert right / total > 0.5  # most names still match automatically
