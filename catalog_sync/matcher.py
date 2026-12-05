"""Product matching: farmer product name -> catalogue product (and variant).

How a farmer row is matched
---------------------------
1. Both names are normalised (see text.py): Hindi script, pack sizes and
   marketing words removed, plurals made singular, synonyms applied
   ("Palak" -> "spinach"), names with "/" split into aliases.
2. Candidates are found through a word index (typo tolerant), so only
   products sharing a similar word are scored.
3. Each candidate gets a 0-100 score:
      * exact   - same set of core words (any order)                -> 100
      * fuzzy   - 55% farmer words found + 30% catalogue words found
                  + 15% whole-name similarity.  Words are weighted by
                  rarity (IDF): "mint" matters more than "leaves".
   minus penalties for a different category family or product form
   ("Beetroot" vs "Beetroot Kanji Drink").
4. Decision: score >= auto_accept and clearly ahead of the next product
   -> matched; review_score..auto_accept or too close -> manual review;
   below review_score -> unmatched (new product).
5. Variant: among the product's variants, the one whose pack size equals
   the farmer's Pack Size x Unit (e.g. 0.25 kg -> the 250 g variant).
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

from . import fuzzy
from .records import CatalogueRow, FarmerItem
from .text import Alias, Normalizer, Size, category_family, fmt_num


@dataclass
class ProductGroup:
    """All catalogue rows (variants) that share one product name."""

    index: int
    name: str
    aliases: list[Alias]
    rows: list[CatalogueRow]
    family: str | None
    category: str
    words: frozenset[str]


@dataclass
class Candidate:
    group: ProductGroup
    score: float
    alias: str
    penalties: list[str] = field(default_factory=list)
    core: frozenset[str] = frozenset()


@dataclass
class MatchResult:
    status: str  # matched | review | unmatched
    method: str  # exact | fuzzy | manual | none
    score: float
    group: ProductGroup | None
    row: CatalogueRow | None
    candidates: list[Candidate]
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    normalized: str = ""


def group_key(name: str) -> str:
    """Names that differ only in case/punctuation/trailing dots are the same product."""
    return re.sub(r"[\W_]+", " ", name.lower()).strip()


class Matcher:
    def __init__(self, rows: list[CatalogueRow], normalizer: Normalizer, cfg: dict):
        self.cfg = cfg["matching"]
        self.norm = normalizer
        self.families = cfg["category_families"]
        vocab_cfg = cfg["vocabulary"]
        self.low_weight = {w.lower() for w in vocab_cfg["low_weight_words"]}
        self.form_words = {w.lower() for w in vocab_cfg["form_words"]}
        self.groups = self._build_groups(rows)

        self._index: dict[str, set[int]] = defaultdict(set)
        for g in self.groups:
            for word in g.words:
                self._index[word].add(g.index)
        self._vocab = sorted(self._index)
        self.norm.vocabulary = set(self._vocab)
        n = len(self.groups)
        self._idf = {w: math.log((n + 1) / (len(ix) + 1)) + 1 for w, ix in self._index.items()}
        self._idf_unseen = math.log(n + 1) + 1
        compacts = [(a.compact, g.index) for g in self.groups for a in g.aliases if a.compact]
        self._compact_text = [c for c, _ in compacts]
        self._compact_owner = [i for _, i in compacts]
        self._tok_sim = lru_cache(maxsize=200_000)(self._tok_sim_uncached)
        self._similar_words = lru_cache(maxsize=20_000)(self._similar_words_uncached)

    # ------------------------------------------------------------------ setup
    def _build_groups(self, rows: list[CatalogueRow]) -> list[ProductGroup]:
        by_key: dict[str, list[CatalogueRow]] = {}
        for row in rows:
            key = group_key(row.name)
            if key:
                by_key.setdefault(key, []).append(row)
        groups: list[ProductGroup] = []
        for members in by_key.values():
            aliases = self.norm.aliases(members[0].name)
            if not aliases:
                continue
            fams = Counter(
                f for f in (category_family(f"{r.category} {r.subcategory}", self.families) for r in members) if f
            )
            words = frozenset(t.text for a in aliases for t in a.tokens)
            groups.append(ProductGroup(
                index=len(groups),
                name=members[0].name,
                aliases=aliases,
                rows=members,
                family=fams.most_common(1)[0][0] if fams else None,
                category=" / ".join(x for x in (members[0].category, members[0].subcategory) if x),
                words=words,
            ))
        return groups

    # ------------------------------------------------------------ similarity
    def _tok_sim_uncached(self, a: str, b: str) -> float:
        """0-100 similarity of two words; 0 if they are not the same word.

        Typos allowed: words of 4 letters or less must match exactly ("red" != "rod"),
        5-8 letters may have 1 typo, 9+ letters 2 typos.  A swap of two letters
        counts as one typo ("paneer" / "apneer").  Words that are spelt the way they
        sound ("capsikam", "aple", "yelo") count too, at the lowest accepted similarity.
        """
        if a == b:
            return 100.0
        shortest = min(len(a), len(b))
        if shortest > 4:
            allowed = 1 if shortest <= 8 else 2
            if abs(len(a) - len(b)) <= allowed or 200 * shortest / (len(a) + len(b)) >= self.cfg["token_similarity"]:
                ratio = fuzzy.ratio(a, b)  # (lengths alone can rule this out: keeps pure Python fast)
                if ratio >= self.cfg["token_similarity"]:
                    return ratio
                edits = fuzzy.osa_distance(a, b)
                if edits <= allowed:
                    return max(ratio, 100.0 * (1 - edits / max(len(a), len(b))))
        return float(self.cfg["token_similarity"]) if sounds_alike(a, b) else 0.0

    def _similar_words_uncached(self, word: str) -> tuple[str, ...]:
        return tuple(v for v in self._vocab if self._tok_sim(word, v) > 0)

    def _idf_of(self, word: str) -> float:
        if word in self._idf:
            return self._idf[word]
        similar = self._similar_words(word)  # a typo gets the weight of the word it resembles
        return max((self._idf[s] for s in similar), default=self._idf_unseen)

    def _weight(self, word: str, position: float) -> float:
        mult = self.cfg["low_weight_multiplier"] if word in self.low_weight else 1.0
        return self._idf_of(word) * position * mult

    def score_alias(self, fa: Alias, ca: Alias) -> float:
        """0-100 similarity of a farmer alias and a catalogue alias (before penalties)."""
        if fa.core and set(fa.core) == set(ca.core):
            return 100.0
        ft, ct = fa.tokens, ca.tokens
        wf = [self._weight(t.text, t.position) for t in ft]
        wc = [self._weight(t.text, t.position) for t in ct]
        if not sum(wf) or not sum(wc):
            return 0.0
        found_f = sum(
            w * max((self._tok_sim(t.text, c.text) / 100 * c.position for c in ct), default=0.0)
            for t, w in zip(ft, wf, strict=True)
        )
        found_c = sum(
            w * max((self._tok_sim(c.text, t.text) / 100 for t in ft), default=0.0)
            for c, w in zip(ct, wc, strict=True)
        )
        seq = fuzzy.token_sort_ratio(" ".join(fa.core), " ".join(ca.core)) / 100
        score = 100 * (0.55 * found_f / sum(wf) + 0.30 * found_c / sum(wc) + 0.15 * seq)
        compact = fuzzy.ratio(fa.compact, ca.compact)  # "cauli flower" == "cauliflower"
        if compact >= self.cfg["compact_similarity"]:
            score = max(score, compact)
        return score

    def _penalties(self, item: FarmerItem, farmer_words: set[str], g: ProductGroup) -> list[tuple[float, str]]:
        out: list[tuple[float, str]] = []
        if item.family and g.family and item.family != g.family:
            out.append((self.cfg["category_conflict_penalty"],
                        f"category differs ('{item.category}' vs '{g.category}')"))
        forms = sorted((set(g.aliases[0].core) & self.form_words) - farmer_words)  # full core name
        if forms:
            out.append((min(self.cfg["max_form_penalty"], self.cfg["form_word_penalty"] * len(forms)),
                        f"different product form ({', '.join(forms)})"))
        return out

    # --------------------------------------------------------------- ranking
    def rank(self, item: FarmerItem, aliases: list[Alias] | None = None) -> list[Candidate]:
        aliases = aliases if aliases is not None else self.norm.aliases(item.name)
        if not aliases:
            return []
        farmer_words = {t.text for a in aliases for t in a.tokens}
        keys: set[int] = set()
        for a in aliases:
            for t in a.tokens:
                for word in self._similar_words(t.text):
                    keys |= self._index[word]
            if a.compact:
                for pos in fuzzy.indices_at_least(a.compact, self._compact_text, self.cfg["compact_similarity"]):
                    keys.add(self._compact_owner[pos])
        candidates: list[Candidate] = []
        for key in keys:
            g = self.groups[key]
            base, ca = max(((self.score_alias(fa, ca), ca) for fa in aliases for ca in g.aliases),
                           key=lambda pair: pair[0])
            pens = self._penalties(item, farmer_words, g)
            score = round(max(0.0, base - sum(p for p, _ in pens)), 1)
            candidates.append(Candidate(g, score, ca.label, [msg for _, msg in pens], frozenset(ca.core)))
        candidates.sort(key=lambda c: (-c.score, c.group.name))
        return candidates

    # -------------------------------------------------------------- decision
    def match(self, item: FarmerItem) -> MatchResult:
        aliases = self.norm.aliases(item.name)
        normalized = " | ".join(a.label for a in aliases)
        if not aliases:
            return MatchResult("unmatched", "none", 0.0, None, None, [],
                               "product name has no meaningful words", normalized=normalized)
        candidates = self.rank(item, aliases)
        top_n = candidates[: max(self.cfg["top_candidates"], 2)]
        if not candidates or candidates[0].score < self.cfg["review_score"]:
            best = candidates[0] if candidates else None
            reason = "no similar product in the catalogue"
            if best:
                reason = f"no close match (closest: '{best.group.name}', score {best.score:.0f})"
            return MatchResult("unmatched", "none", best.score if best else 0.0, None, None, top_n, reason,
                               normalized=normalized)

        top = candidates[0]
        second = candidates[1] if len(candidates) > 1 else None
        method = "exact" if top.score >= 100 else "fuzzy"
        if top.score < self.cfg["auto_accept_score"]:
            return MatchResult("review", method, top.score, top.group, None, top_n,
                               f"low confidence match (score {top.score:.0f} < {self.cfg['auto_accept_score']:.0f})"
                               + (f"; {'; '.join(top.penalties)}" if top.penalties else ""),
                               normalized=normalized)
        twin = next((c for c in candidates[1:] if c.core == top.core and c.score >= self.cfg["review_score"]), None)
        if twin:
            return MatchResult("review", method, top.score, top.group, None, top_n,
                               f"the catalogue lists the same product twice: '{top.group.name}' and "
                               f"'{twin.group.name}'", normalized=normalized)
        if second and top.score - second.score < self.cfg["min_margin"]:
            return MatchResult("review", method, top.score, top.group, None, top_n,
                               f"two products are equally likely: '{top.group.name}' ({top.score:.0f}) and "
                               f"'{second.group.name}' ({second.score:.0f})", normalized=normalized)

        if len(aliases) > 1:  # 'rava/sujji corn native': one short alias can fit another product
            better = self._covers_more(aliases, top, candidates[1:4])
            if better:
                return MatchResult("review", method, top.score, top.group, None, top_n,
                                   f"'{top.group.name}' matches only part of the name; '{better.group.name}' "
                                   "contains more of its words", normalized=normalized)

        row, note, ok = self.resolve_variant(top.group, item)
        if not ok:
            return MatchResult("review", method, top.score, top.group, row, top_n, note, normalized=normalized)
        return MatchResult("matched", method, top.score, top.group, row, top_n, "",
                           [note] if note else [], normalized=normalized)

    def _covers_more(self, aliases: list[Alias], top: Candidate, others: list[Candidate]) -> Candidate | None:
        """Another likely product that contains more of the farmer's words than the best one."""
        words = {w for a in aliases for w in a.core}

        def covered(c: Candidate) -> int:
            return sum(1 for w in words if any(self._tok_sim(w, v) > 0 for v in c.group.words))

        mine = covered(top)
        if mine == len(words):
            return None
        return next((c for c in others if c.score >= self.cfg["review_score"] and covered(c) > mine), None)

    # --------------------------------------------------------------- variant
    def _compatible(self, pack: Size | None, row: CatalogueRow) -> bool | None:
        return pack_compatible(pack, row, self.cfg["pack_size_tolerance"])

    def resolve_variant(self, g: ProductGroup, item: FarmerItem) -> tuple[CatalogueRow | None, str, bool]:
        """Pick the variant whose pack size equals the farmer pack size."""
        pack = item.pack
        if len(g.rows) == 1:
            row = g.rows[0]
            ok = self._compatible(pack, row)
            if ok is False:
                return row, (f"pack size differs: farmer sells {pack}, catalogue product is "
                             f"{row.size_label}"), False
            if ok:
                return row, "", True
            why = "farmer pack size unknown" if pack is None else f"farmer pack {pack} vs catalogue {row.size_label}"
            return row, f"pack size not checked ({why})", True
        checks = [(row, self._compatible(pack, row)) for row in g.rows]
        hits = [row for row, ok in checks if ok]
        sizes = ", ".join(f"{r.size_label} (row {r.excel_row})" for r in g.rows)
        if len(hits) == 1:
            return hits[0], f"variant chosen by pack size {pack}", True
        if len(hits) > 1:
            return None, f"{len(hits)} catalogue variants have pack size {pack} (possible duplicates): {sizes}", False
        if pack is None:
            return None, f"farmer pack size unknown, cannot choose between variants: {sizes}", False
        return None, f"no variant with the farmer's pack size {pack}; catalogue has: {sizes}", False


_SOUNDS = (("ph", "f"), ("ck", "k"), ("kh", "k"), ("gh", "g"), ("bh", "b"), ("dh", "d"), ("th", "t"),
           ("q", "k"), ("x", "ks"), ("z", "s"), ("w", "v"), ("ee", "i"), ("oo", "u"), ("aa", "a"))


@lru_cache(maxsize=50_000)
def sound_key(word: str) -> str:
    """Spelling-neutral form of a word: 'capsicum' and 'kapsikam' -> 'kapsikum' / 'kapsikam',
    'apple' and 'aple' -> 'aple', 'dhaniya' and 'daniya' -> 'daniya'."""
    w = word.lower()
    for old, new in _SOUNDS:
        w = w.replace(old, new)
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k")
    w = re.sub(r"y$", "i", w)
    return re.sub(r"(.)\1+", r"\1", w)


def sounds_alike(a: str, b: str) -> bool:
    """Same sound key, or (for keys of 5+ letters) one letter apart: 'yelo' ~ 'yellow'."""
    ka, kb = sound_key(a), sound_key(b)
    short, long_ = sorted((len(ka), len(kb)))
    if short < 3 or not ka[0] == kb[0]:
        return False
    if ka == kb:
        return True
    if long_ < 5 or long_ - short > 1:
        return False
    return fuzzy.osa_distance(ka, kb) <= (1 if short <= 8 else 2)


def pack_compatible(pack: Size | None, row: CatalogueRow, tolerance: float) -> bool | None:
    """True/False if the farmer pack and the catalogue variant can be compared, None if not."""
    if pack is None:
        return None
    known = [s for s in (row.size, row.approx_size) if s is not None]
    comparable = [s for s in known if s.family == pack.family]
    if not comparable:
        # kg packs for a 'per piece' product: a different unit, not an unknown one
        return False if known else None
    return any(abs(s.value - pack.value) <= tolerance * pack.value + 1e-9 for s in comparable)


def describe(c: Candidate) -> str:
    extra = f" [{'; '.join(c.penalties)}]" if c.penalties else ""
    return f"{c.group.name} ({fmt_num(c.score)}){extra}"
