"""Text cleaning, tokenising, synonyms and pack-size parsing.

Product names are messy: Hindi text, pack sizes ("1 pc", "450-550 gm"),
marketing words ("Natural", "Organic"), brackets, plural forms and local
names ("Palak" = "Spinach").  This module turns a name into a small list
of meaningful, comparable words.
"""

from __future__ import annotations

import math
import itertools
import re
import unicodedata
from dataclasses import dataclass
from collections.abc import Iterable
from typing import Any

# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------
# family, factor to the base unit (grams, millilitres, pieces ...)
UNITS: dict[str, tuple[str, float]] = {}
for _names, _family, _factor in [
    (("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"), "mass", 1000.0),
    (("g", "gm", "gms", "gr", "gram", "grams"), "mass", 1.0),
    (("l", "ltr", "ltrs", "litre", "litres", "liter", "liters"), "volume", 1000.0),
    (("ml", "millilitre", "millilitres", "milliliter", "milliliters"), "volume", 1.0),
    (("piece", "pieces", "pc", "pcs", "no", "nos", "unit", "units", "each", "ea"), "count", 1.0),
    (("dozen", "dozens", "dz"), "count", 12.0),
    (("bundle", "bundles", "bunch", "bunches", "bdl"), "bundle", 1.0),
    (("punnet", "punnets"), "punnet", 1.0),
    (("pack", "packs", "packet", "packets", "box", "boxes"), "pack", 1.0),
]:
    for _n in _names:
        UNITS[_n] = (_family, _factor)

_UNIT_WORDS = (
    r"(?:kgs?|kilos?|kilograms?|grams?|gms?|gm|g|gr|ml|ltrs?|lit(?:re|er)s?|l|"
    r"pcs?|pieces?|nos?|units?|bundles?|bunch(?:es)?|dozens?|punnets?)"
)
_NUM = r"\d+(?:\.\d+)?"
# "1 pc", "500gm", "450-550 gm", "700 to 900 g"
_PACK_SIZE = re.compile(
    rf"(?<![a-z0-9.]){_NUM}\s*(?:(?:-|to)\s*{_NUM}\s*)?{_UNIT_WORDS}(?![a-z])"
)
_SIZE_PARTS = re.compile(rf"({_NUM})\s*(?:(?:-|to)\s*({_NUM})\s*)?({_UNIT_WORDS})(?![a-z])")


@dataclass(frozen=True)
class Size:
    """A pack size in base units (grams, millilitres, pieces, bundles ...)."""

    family: str
    value: float

    def __str__(self) -> str:
        if self.family == "mass":
            return f"{fmt_num(self.value / 1000)} kg" if self.value >= 1000 else f"{fmt_num(self.value)} g"
        if self.family == "volume":
            return f"{fmt_num(self.value / 1000)} L" if self.value >= 1000 else f"{fmt_num(self.value)} ml"
        names = {"count": "piece", "bundle": "bundle", "punnet": "punnet", "pack": "pack"}
        name = names.get(self.family, self.family)
        return f"{fmt_num(self.value)} {name}{'' if self.value == 1 else 's'}"


def parse_unit(text: Any) -> tuple[str, float] | None:
    """'kg' -> ('mass', 1000).  Unknown or blank -> None."""
    if text is None:
        return None
    key = re.sub(r"[^a-z]", "", str(text).lower())
    return UNITS.get(key)


def size_of(quantity: Any, unit: Any) -> Size | None:
    """Pack size from a quantity + unit pair, e.g. (250, 'gm') -> 250 g.

    A unit that carries its own number (e.g. '250gm') is read on its own.
    """
    if unit is None:
        return None
    embedded = re.fullmatch(rf"\s*({_NUM})\s*([A-Za-z]+)\s*", str(unit))
    if embedded:
        parsed = parse_unit(embedded.group(2))
        return Size(parsed[0], float(embedded.group(1)) * parsed[1]) if parsed else None
    parsed = parse_unit(unit)
    number, _ = parse_number(quantity)
    if parsed is None or number is None or number <= 0:
        return None
    return Size(parsed[0], number * parsed[1])


def size_from_text(text: Any) -> Size | None:
    """Approximate size written inside a name: '950 - 1050 gm' -> 1 kg."""
    if not text:
        return None
    found: list[Size] = []
    for low, high, unit in _SIZE_PARTS.findall(str(text).lower()):
        parsed = parse_unit(unit)
        if parsed is None:
            continue
        value = (float(low) + float(high)) / 2 if high else float(low)
        found.append(Size(parsed[0], value * parsed[1]))
    if not found:
        return None
    same = [s.value for s in found if s.family == found[0].family]
    return Size(found[0].family, sum(same) / len(same))


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------
_BLANKS = {"", "na", "n/a", "nan", "none", "null", "-", "--", "nil"}


def is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and value.strip().lower() in _BLANKS


def parse_number(value: Any) -> tuple[float | None, str | None]:
    """Read a number from a cell.

    Returns (number, message).  Blank -> (None, None).  Not a number ->
    (None, error).  Text that still holds a number ('Rs 55', '45 kg') ->
    (number, note).
    """
    if is_blank(value):
        return None, None
    if isinstance(value, bool):
        return None, f"'{value}' is not a number"
    if isinstance(value, (int, float)):
        if math.isinf(value):
            return None, f"'{value}' is not a valid number"
        return float(value), None
    text = str(value).strip()
    if text.startswith("="):
        return None, f"formula '{text}' has no calculated value"
    cleaned = re.sub(r"(?i)rs\.?|inr|₹|/-", "", text).replace(",", "").strip()
    if re.fullmatch(rf"-?{_NUM}", cleaned):
        return float(cleaned), None
    loose = re.fullmatch(rf"(-?{_NUM})\s*[a-zA-Z. ]*", cleaned)
    if loose:
        return float(loose.group(1)), f"text '{text}' read as {loose.group(1)}"
    return None, f"'{text}' is not a number"


def fmt_num(value: float | None) -> str:
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.3f}".rstrip("0").rstrip(".")


def as_cell_number(value: float) -> int | float:
    """Write whole numbers as int so Excel shows 1035, not 1035.0."""
    return int(value) if float(value).is_integer() else round(value, 4)


# --------------------------------------------------------------------------
# Words
# --------------------------------------------------------------------------
_DEVANAGARI = re.compile(r"[ऀ-ॿ]+")
_TOKEN = re.compile(r"[a-z0-9]+")

# Hindi script -> English letters, spelled the way Hindi names are usually typed
# ('पालक' -> 'palak', 'कच्चा केला' -> 'kachcha kela'), so the synonyms in config.toml apply.
_HI_VOWELS = dict(zip("अआइईउऊऋएऐओऔऍऑ",
                      ["a", "a", "i", "i", "u", "u", "ri", "e", "ai", "o", "au", "e", "o"], strict=True))
_HI_SIGNS = dict(zip("ािीुूृेैोौॅॉ", ["a", "i", "i", "u", "u", "ri", "e", "ai", "o", "au", "e", "o"], strict=True))
_HI_CONSONANTS = dict(zip(
    "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ",
    ["k", "kh", "g", "gh", "n", "ch", "chh", "j", "jh", "n", "t", "th", "d", "dh", "n", "t", "th", "d", "dh", "n",
     "p", "ph", "b", "bh", "m", "y", "r", "l", "v", "sh", "sh", "s", "h", "l"], strict=True))
_HI_NUKTA = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f"}


def _hindi_word(word: str) -> str:
    """One Hindi word in English letters. The 'a' every consonant carries is dropped at the end
    of the word and between a vowel and a consonant + vowel (कमल 'kamal', अमरूद 'amrud')."""
    sounds: list[list[str]] = []  # [consonant, vowel] pairs; vowel None = 'a' not yet decided
    for ch in word:
        if ch in _HI_CONSONANTS:
            sounds.append([_HI_CONSONANTS[ch], None, ch])
        elif ch == "\u093c" and sounds:  # nukta: ज़ -> z
            sounds[-1][0] = _HI_NUKTA.get(sounds[-1][2], sounds[-1][0])
        elif ch in _HI_SIGNS and sounds and sounds[-1][1] is None:
            sounds[-1][1] = _HI_SIGNS[ch]
        elif ch == "\u094d" and sounds:  # virama: no vowel
            sounds[-1][1] = ""
        elif ch in _HI_VOWELS:
            sounds.append(["", _HI_VOWELS[ch], ch])
        elif ch in "\u0902\u0901" and sounds:  # anusvara / candrabindu
            if sounds[-1][1] is None:
                sounds[-1][1] = "a"
            sounds[-1][1] += "N"
    inherent = [s[1] is None for s in sounds]
    vowel = [s[1] if s[1] is not None else "a" for s in sounds]
    if len(sounds) > 1 and inherent[-1]:
        vowel[-1] = ""
    for i in range(len(sounds) - 2, 0, -1):
        if inherent[i] and vowel[i - 1] and vowel[i + 1] and sounds[i + 1][0]:
            vowel[i] = ""
    if sounds and sounds[0][2] == "आ":  # 'aam', 'aalu': a long first 'a' is usually typed twice
        vowel[0] = "aa" + vowel[0][1:]
    out = "".join(c + v for (c, _, _), v in zip(sounds, vowel, strict=True))
    return re.sub("N(?=[pbm])", "m", out).replace("N", "n")  # नींबू -> nimbu


def transliterate_hindi(text: str) -> str:
    return _DEVANAGARI.sub(lambda m: _hindi_word(m.group(0)), text)
_SEPARATORS = re.compile(r"\s+-\s*|\s*-\s+|\s*[,;:]\s*")
_IRREGULAR = {"leaves": "leaf", "loaves": "loaf", "knives": "knife", "potatoes": "potato",
              "tomatoes": "tomato", "mangoes": "mango"}


def singular(word: str) -> str:
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("oes"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def clean_text(text: Any) -> str:
    """Lower-case, read or drop Hindi script, drop pack sizes, unify dashes."""
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    # a name written only in Hindi script is read in English letters; in a mixed name
    # ('Palak / Spinach (पालक)') the Hindi part repeats the English one and is dropped
    s = _DEVANAGARI.sub(" ", s) if re.search(r"[a-z]", s) else transliterate_hindi(s)
    for old, new in (("&", " and "), ("–", " - "), ("—", " - "), ("|", " - "), ("_", " ")):
        s = s.replace(old, new)
    s = _PACK_SIZE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def split_name(text: Any) -> tuple[str, list[str]]:
    """Split a name into its core part and descriptor parts.

    'Raw Banana (For Curry) - Natural' -> ('raw banana', ['for curry', 'natural'])
    """
    s = clean_text(text)
    descriptors = re.findall(r"\(([^()]*)\)", s)
    s = re.sub(r"\([^()]*\)", " ", s)
    if "(" in s:  # unclosed bracket: the rest is a descriptor
        s, rest = s.split("(", 1)
        descriptors.append(rest)
    s = s.replace(")", " ")
    parts = [p.strip() for p in _SEPARATORS.split(f" {s} ")]
    parts = [p for p in parts if p]
    if not parts:
        return "", descriptors
    return parts[0], parts[1:] + descriptors


@dataclass(frozen=True)
class Token:
    text: str
    position: float = 1.0  # 1.0 = core name, lower = descriptor


@dataclass(frozen=True)
class Alias:
    """One way of naming a product: core words + descriptor words."""

    tokens: tuple[Token, ...]
    core: tuple[str, ...]

    @property
    def compact(self) -> str:
        return "".join(self.core)

    @property
    def label(self) -> str:
        return " ".join(self.core)


class Normalizer:
    """Turns product names into comparable tokens using the config vocabulary."""

    def __init__(self, cfg: dict):
        vocab = cfg["vocabulary"]
        self.descriptor_weight = float(cfg["matching"]["descriptor_weight"])
        self.stopwords = {singular(w.lower()) for w in vocab["stopwords"]} | {
            w.lower() for w in vocab["stopwords"]
        }
        self._phrases: dict[str, str] = {}
        for canonical, others in cfg.get("synonyms", {}).items():
            canon = self._basic(canonical)
            for other in others:
                key = self._basic(other)
                if key and key != canon:
                    self._phrases[key] = canon
        # word order does not matter in a name: 'kela kacha' = 'kacha kela'
        for key, canon in list(self._phrases.items()):
            words = key.split()
            if 1 < len(words) <= 3:
                for order in itertools.permutations(words):
                    self._phrases.setdefault(" ".join(order), canon)
        self._synonym_re = None
        if self._phrases:
            ordered = sorted(self._phrases, key=lambda p: (-len(p.split()), -len(p)))
            self._synonym_re = re.compile(
                r"(?<![a-z0-9])(?:" + "|".join(re.escape(p) for p in ordered) + r")(?![a-z0-9])"
            )
        self.vocabulary: set[str] = set()  # filled by the matcher (catalogue words)

    @staticmethod
    def _basic(text: str) -> str:
        return " ".join(singular(w) for w in _TOKEN.findall(clean_text(text)))

    def canonical_phrase(self, phrase: str) -> str:
        return self._phrases.get(self._basic(phrase), self._basic(phrase))

    def tokens(self, text: Any) -> list[str]:
        """Meaningful words of a text, in order, without duplicates."""
        words = [singular(w) for w in _TOKEN.findall(clean_text(text)) if not w[0].isdigit()]
        joined = " ".join(words)
        if self._synonym_re is not None:
            joined = self._synonym_re.sub(lambda m: self._phrases[m.group(0)], joined)
        words = [w for w in joined.split() if len(w) > 1 and w not in self.stopwords]
        words = self._merge_compounds(words)
        return list(dict.fromkeys(words))

    def _merge_compounds(self, words: list[str]) -> list[str]:
        """'cauli flower' -> 'cauliflower' when the catalogue uses the joined word."""
        if not self.vocabulary or len(words) < 2:
            return words
        out: list[str] = []
        i = 0
        while i < len(words):
            if i + 1 < len(words) and words[i] + words[i + 1] in self.vocabulary:
                out.append(words[i] + words[i + 1])
                i += 2
            else:
                out.append(words[i])
                i += 1
        return out

    def aliases(self, name: Any) -> list[Alias]:
        """All the names a product goes by.

        'Palak / Spinach - Natural' -> core 'spinach' (palak is a synonym).
        'Rose Apple/Panneer'        -> 'rose apple panneer', 'rose apple', 'panneer'.
        """
        core_text, descriptor_texts = split_name(name)
        segments = [self.tokens(seg) for seg in core_text.split("/")]
        segments = [seg for seg in segments if seg]
        descriptor_words: list[str] = []
        for text in descriptor_texts:
            descriptor_words.extend(self.tokens(text))
        descriptor_words = list(dict.fromkeys(descriptor_words))
        full_core = list(dict.fromkeys(w for seg in segments for w in seg))
        if not full_core:  # name was only brackets / descriptors
            full_core, descriptor_words = descriptor_words, []
        if not full_core:
            return []
        cores = [full_core] + (segments if len(segments) > 1 else [])
        # the Hindi part of a mixed name is one more name for the product:
        # 'Desi Cow Fresh A2 Milk (देसी गाय दूध)' is also found as 'दूध' / 'dudh'
        hindi = " ".join(_DEVANAGARI.findall(str(name or "")))
        if hindi and hindi != str(name).strip():
            hindi_core = [w for w in self.tokens(transliterate_hindi(hindi)) if not w.isdigit()]
            if hindi_core:
                cores.append(hindi_core)
        aliases: list[Alias] = []
        seen: set[tuple[str, ...]] = set()
        for core in cores:
            key = tuple(core)
            if key in seen:
                continue
            seen.add(key)
            tokens = [Token(w, 1.0) for w in core]
            tokens += [Token(w, self.descriptor_weight) for w in descriptor_words if w not in core]
            aliases.append(Alias(tuple(tokens), key))
        return aliases


def category_family(text: Any, families: dict[str, Iterable[str]]) -> str | None:
    """'Veggies & Fruits / Leafy Vegetables' -> 'produce'.  Unknown -> None."""
    s = clean_text(text)
    if not s:
        return None
    for family, keywords in families.items():
        for kw in keywords:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw.lower())}", s):
                return family
    return None
