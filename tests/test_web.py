"""The web app: its JSON interface, the pure-Python engine it uses, and the built page."""

import json
import os
import subprocess
import sys

from catalog_sync import web
from conftest import FARMER, PRODUCTS, ROOT, needs_inputs, write_xlsx

pytestmark = needs_inputs

EXPECTED = {
    "Cauliflower, 1 pc": "Unmatched / new", "Palak": "Updated", "Yellow Capsicum": "Updated",
    "Lettuce Green": "Unmatched / new", "Mint Leaves": "Unmatched / new", "Raw Banana": "Updated",
    "Papaya": "Updated", "Beetroot Ooty": "Unmatched / new", "Rose Apple": "Manual review",
}


def _run(tmp_path, **kwargs):
    return json.loads(web.run_json(str(PRODUCTS), str(FARMER), str(tmp_path), **kwargs))


def test_run_json_gives_the_same_result_as_the_command_line(tmp_path):
    out = _run(tmp_path)
    assert out["ok"]
    assert {o["name"].strip(): o["status"] for o in out["outcomes"]} == EXPECTED
    s = out["summary"]
    assert (s["updated"], s["review"], s["unmatched"], s["cells_changed"], s["issues"]) == (4, 1, 4, 7, 19)
    capsicum = next(o for o in out["outcomes"] if o["name"] == "Yellow Capsicum")
    assert capsicum["target"]["row"] == 517 and capsicum["new_sale"] == 55 and capsicum["new_stock"] == 8
    rose = next(o for o in out["outcomes"] if o["name"] == "Rose Apple")
    assert [v["fits"] for v in rose["group"]["variants"]] == [False, False]  # 250 g fits neither variant
    for path in out["files"].values():
        assert os.path.exists(path)


def test_decisions_and_settings_are_applied(tmp_path):
    out = _run(tmp_path, mappings_csv="farmer_product_name,action,item_code\nRose Apple,map,22000\n",
               stock_mode="raw", max_price_change_pct=30)
    rose = next(o for o in out["outcomes"] if o["name"] == "Rose Apple")
    assert rose["status"] == "Updated" and rose["method"] == "manual"
    assert out["settings"]["stock_mode"] == "raw" and out["settings"]["max_price_change_pct"] == 30


def test_errors_come_back_as_messages(tmp_path):
    out = json.loads(web.run_json(str(tmp_path / "missing.xlsx"), str(FARMER), str(tmp_path)))
    assert out["ok"] is False and "not found" in out["error"]


def test_unknown_headers_can_be_picked_in_the_page(tmp_path):
    farmer = write_xlsx(tmp_path / "odd.xlsx", rows=[["Foo", "Bar", "Baz", "Qux"], ["Palak", 5, 28, 30]])
    out = json.loads(web.run_json(str(PRODUCTS), str(farmer), str(tmp_path / "a")))
    assert out["ok"] is False and "config.toml" not in out["error"]  # the page offers pickers instead
    assert out["missing_columns"]["found"] == ["Foo", "Bar", "Baz", "Qux"]
    picked = json.dumps({"farmer": {"name": "Foo", "delivered": "Bar", "sale_price": "Baz", "mrp": "Qux"}})
    out = json.loads(web.run_json(str(PRODUCTS), str(farmer), str(tmp_path / "b"), columns_json=picked))
    assert out["ok"] and out["outcomes"][0]["status"] == "Updated"
    assert out["columns"]["farmer"]["delivered"] == "Bar"


def test_a_farmer_file_without_mrp_can_keep_the_current_mrp(tmp_path):
    farmer = write_xlsx(tmp_path / "no mrp.xlsx", rows=[["Product name", "Delivered Qnty", "Sale Price"],
                                                         ["Palak", 5, 28]])
    out = json.loads(web.run_json(str(PRODUCTS), str(farmer), str(tmp_path / "a")))
    assert out["ok"] is False and out["missing_columns"]["missing"] == ["mrp"]
    keep = json.dumps({"farmer": {"mrp": web.KEEP_CURRENT}})
    out = json.loads(web.run_json(str(PRODUCTS), str(farmer), str(tmp_path / "b"), columns_json=keep))
    palak = out["outcomes"][0]
    assert out["ok"] and palak["status"] == "Updated" and palak["new_mrp"] == palak["old_mrp"] == 30


def test_swapped_files_offer_a_swap(tmp_path):
    out = json.loads(web.run_json(str(FARMER), str(PRODUCTS), str(tmp_path)))
    assert out["ok"] is False and out["swapped"] is True


def test_try_a_name():
    assert json.loads(web.load_catalogue_json(str(PRODUCTS)))["ok"]
    r = json.loads(web.try_name_json("kacha kela", "piece", 1, "Vegetables"))
    assert r["status"] == "matched" and r["target"]["row"] == 527
    r = json.loads(web.try_name_json("Capsicam Yelow", "kg", 0.25))
    assert r["status"] == "matched" and r["target"]["row"] == 517
    assert json.loads(web.try_name_json("Beetroot", category="Vegetables"))["status"] == "unmatched"


def test_pure_python_engine_gives_identical_results(tmp_path):
    """The browser has no RapidFuzz: the pure-Python fallback must give the same JSON."""
    code = ("import json, sys; from catalog_sync import web, fuzzy; out = json.loads(web.run_json(*sys.argv[1:4])); "
            "out.pop('files'); out.pop('engine'); print(json.dumps({'backend': fuzzy.BACKEND, 'out': out}))")
    results = {}
    for flag in ("", "1"):
        env = {**os.environ, "CATALOG_SYNC_PURE_PYTHON": flag}
        proc = subprocess.run([sys.executable, "-c", code, str(PRODUCTS), str(FARMER), str(tmp_path / f"r{flag}")],
                              cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        data = json.loads(proc.stdout)
        results[data["backend"]] = data["out"]
    assert set(results) == {"rapidfuzz", "python"} or set(results) == {"python"}
    assert len({json.dumps(r, sort_keys=True) for r in results.values()}) == 1


def test_web_page_is_up_to_date():
    sys.path.insert(0, str(ROOT / "web"))
    import build

    page = ROOT / "docs" / "index.html"
    assert page.exists(), "run: python web/build.py"
    assert page.read_text(encoding="utf-8") == build.build(), "docs/index.html is out of date: run python web/build.py"
