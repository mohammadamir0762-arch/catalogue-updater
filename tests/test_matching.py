"""Matching against the real catalogue: spelling, word order, synonyms, variants, traps."""

import pytest

from conftest import make_item


@pytest.mark.parametrize("name,unit,pack,expected_row", [
    ("Palak", "Bundle", 1, 89),
    ("PALAK  ", "Bundle", 1, 89),                   # case / spaces
    ("Spinach Palak", "Bundle", 1, 89),             # both names
    ("Yellow Capsicum", "kg", 0.25, 517),           # 250 g variant chosen by pack size
    ("Yellow Capsicum", "kg", 0.5, 518),            # 500 g variant
    ("Capsicum Yellow", "kg", 0.25, 517),           # word order
    ("Yelow Capsicam", "kg", 0.25, 517),            # spelling mistakes
    ("Shimla Mirch Yellow", "g", 250, 517),         # synonym + grams
    ("Red Capsicum", "kg", 0.25, 515),              # must not pick yellow
    ("Raw Bananas", "Piece", 1, 527),               # plural
    ("Kacha Kela", "Piece", 1, 527),                # Hindi name
    ("Papaya", "kg", 1, 522),                       # Piece in catalogue, weight read from "950 - 1050 gm"
    ("Papita", "kg", 1, 522),
    ("Rose Apple", "kg", 0.5, 68),
    ("Rose Apple", "kg", 1, 69),
    ("Rose Aple", "kg", 0.5, 68),                   # spelt as it sounds: short words too
    ("Yelow Capsikam", "kg", 0.25, 517),            # k for c, a for u
    ("Capsicum Yelo", "kg", 0.25, 517),
])
def test_matches(cfg, matcher, name, unit, pack, expected_row):
    result = matcher.match(make_item(cfg, name, unit, pack))
    assert result.status == "matched", result.reason
    assert result.row.excel_row == expected_row


@pytest.mark.parametrize("name,category", [
    ("Beetroot Ooty", "Vegetables"),   # only a beetroot *drink* exists
    ("Mint Leaves", "Leafy Vegetables"),
    ("Lettuce Green", "Salads"),       # must not match "Green Grapes"
    ("Cauliflower, 1 pc", "Vegetables"),
    ("Dragon Fruit", "Fruits"),
])
def test_new_products_are_not_forced_onto_wrong_items(cfg, matcher, name, category):
    result = matcher.match(make_item(cfg, name, category=category))
    assert result.status == "unmatched", (result.group.name if result.group else None, result.score)


def test_pack_size_not_in_catalogue_goes_to_review(cfg, matcher):
    result = matcher.match(make_item(cfg, "Rose Apple", "kg", 0.25, category="Fruits"))
    assert result.status == "review"
    assert result.group.name.startswith("Rose Apple")
    assert "250 g" in result.reason


def test_generic_name_with_many_candidates_goes_to_review(cfg, matcher):
    result = matcher.match(make_item(cfg, "Banana", "kg", 0.5, category="Fruits"))
    assert result.status == "review"


def test_close_alternatives_are_ranked_below(cfg, matcher):
    ranked = matcher.rank(make_item(cfg, "Palak", "Bundle", 1, category="Leafy Vegetables"))
    assert ranked[0].group.name.startswith("Palak")
    assert ranked[0].score - ranked[1].score >= cfg["matching"]["min_margin"]


def test_category_and_form_penalties(cfg, matcher):
    ranked = matcher.rank(make_item(cfg, "Beetroot", category="Vegetables"))
    kanji = next(c for c in ranked if "Kanji" in c.group.name)
    assert any("category" in p for p in kanji.penalties)
    assert any("form" in p for p in kanji.penalties)


@pytest.mark.parametrize("a,b,same", [
    ("aple", "apple", True), ("capsikam", "capsicum", True), ("dhaniya", "dhania", True), ("moong", "mung", True),
    ("yelo", "yellow", True), ("red", "rod", False), ("lime", "line", False), ("corn", "cord", False),
    ("onion", "union", False), ("peas", "pies", False), ("kela", "kale", False),
])
def test_sound_alike_words(a, b, same):
    from catalog_sync.matcher import sounds_alike

    assert sounds_alike(a, b) is same


def test_one_short_alias_does_not_win_against_the_whole_name(cfg, matcher):
    # 'rava' alone is another product ('Rava/Suji (Khapli/Emmer Wheat)'); the whole name is 'Native Corn Rava/Suji'
    result = matcher.match(make_item(cfg, "rava/sujji corn naative", "kg", 0.5, "Grocery"))
    assert result.status != "matched" or "Corn" in result.group.name


@pytest.mark.parametrize("name,expected_row", [
    ("पालक", 89),                  # Hindi script: read as 'palak'
    ("कच्चा केला", 527),           # 'kachcha kela'
    ("केला कच्चा", 527),           # Hindi words in another order
    ("Kela Kacha", 527),
])
def test_hindi_script_and_word_order(cfg, matcher, name, expected_row):
    unit, pack = ("Bundle", 1) if expected_row == 89 else ("Piece", 1)
    result = matcher.match(make_item(cfg, name, unit, pack))
    assert result.status == "matched", result.reason
    assert result.row.excel_row == expected_row


def test_weight_packs_for_a_per_piece_product_go_to_review(cfg, matcher):
    # Raw Banana is sold per piece: 0.5 kg packs cannot be written without a person
    result = matcher.match(make_item(cfg, "Raw Banana", "kg", 0.5))
    assert result.status == "review" and "pack size differs" in result.reason


def test_hindi_text_in_catalogue_names_is_used(cfg, matcher):
    # 'दूध' (milk): the real milk product is suggested first, not 'Milk Test'
    result = matcher.match(make_item(cfg, "दूध", "litre", 1, category="Dairy"))
    assert result.candidates[0].group.name.startswith("Desi Cow Fresh A2 Milk")
