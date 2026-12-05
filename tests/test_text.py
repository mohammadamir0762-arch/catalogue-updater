import pytest

from catalog_sync.text import (Size, clean_text, parse_number, singular, size_from_text, size_of,
                               split_name)


def test_clean_text_removes_hindi_and_pack_sizes():
    assert clean_text("Desi Cow Fresh A2 Milk (देसी गाय दूध)") == "desi cow fresh a2 milk ( )"
    assert clean_text("Cauliflower, 1 pc") == "cauliflower,"
    assert clean_text("Sapota 450-550 gm") == "sapota"


def test_split_name_core_and_descriptors():
    core, desc = split_name("Raw Banana (For Curry) - Natural")
    assert core == "raw banana"
    assert desc == ["natural", "for curry"]
    assert split_name("Kanji Traditional Drink (Beetroot) - Natural")[0] == "kanji traditional drink"
    assert split_name("Bay Leaf / Tej Patta – Premium | Natural")[0] == "bay leaf / tej patta"


@pytest.mark.parametrize("word,expected", [
    ("leaves", "leaf"), ("tomatoes", "tomato"), ("cherries", "cherry"), ("grapes", "grape"),
    ("bananas", "banana"), ("peas", "pea"), ("kismis", "kismis"), ("glass", "glass"),
])
def test_singular(word, expected):
    assert singular(word) == expected


@pytest.mark.parametrize("name,expected", [
    ("Palak", ["spinach"]),
    ("Spinach Palak", ["spinach"]),
    ("Shimla Mirch Yellow", ["capsicum", "yellow"]),
    ("Beet Root", ["beetroot"]),
    ("Kacha Kela", ["raw", "banana"]),
    ("Fresh Organic Tomatoes", ["tomato"]),
    ("Patta Gobi", ["cabbage"]),
    ("Phool Gobi", ["cauliflower"]),
])
def test_tokens_apply_synonyms_and_stopwords(normalizer, name, expected):
    assert normalizer.tokens(name) == expected


def test_aliases_split_on_slash(normalizer):
    labels = [a.label for a in normalizer.aliases("Rose Apple/Panneer - Natural")]
    assert labels == ["rose apple panneer", "rose apple", "panneer"]
    assert [a.label for a in normalizer.aliases("Palak / Spinach - Natural")] == ["spinach"]


@pytest.mark.parametrize("value,number,has_msg", [
    (55, 55.0, False), ("55", 55.0, False), ("₹55", 55.0, False), ("Rs. 1,250/-", 1250.0, False),
    ("45 kg", 45.0, True), ("abc", None, True), (None, None, False), ("  ", None, False), ("N/A", None, False),
    ("=D2/G2", None, True),
])
def test_parse_number(value, number, has_msg):
    got, msg = parse_number(value)
    assert got == number
    assert bool(msg) == has_msg


def test_sizes():
    assert size_of(250, "gm") == Size("mass", 250)
    assert size_of(1, "kg") == Size("mass", 1000)
    assert size_of(250, "250gm") == Size("mass", 250)  # unit that carries its own number
    assert size_of(1, "Bundle") == Size("bundle", 1)
    assert size_of(None, "kg") is None
    assert size_from_text("950 - 1050 gm") == Size("mass", 1000)
    assert size_from_text("700gm to 900gm") == Size("mass", 800)
    assert size_from_text("आधा किलो") is None
    assert str(Size("mass", 250)) == "250 g" and str(Size("mass", 1500)) == "1.5 kg"
