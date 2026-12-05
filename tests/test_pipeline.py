"""End-to-end runs: the real files, a messy farmer file, mappings, options."""

import io
import warnings

import openpyxl
import pytest

from catalog_sync.errors import InputError
from catalog_sync.pipeline import REVIEW, SKIPPED, UNMATCHED, UPDATED, run
from conftest import FARMER, PRODUCTS, needs_inputs, write_xlsx

pytestmark = needs_inputs


def _sheet(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return openpyxl.load_workbook(io.BytesIO(path.read_bytes())).active


def _by_name(result):
    return {o.item.name.strip(): o for o in result.outcomes}


def test_sample_files_end_to_end(tmp_path):
    res = run(PRODUCTS, FARMER, tmp_path)
    o = _by_name(res)
    assert {k: v.status for k, v in o.items()} == {
        "Cauliflower, 1 pc": UNMATCHED, "Palak": UPDATED, "Yellow Capsicum": UPDATED,
        "Lettuce Green": UNMATCHED, "Mint Leaves": UNMATCHED, "Raw Banana": UPDATED,
        "Papaya": UPDATED, "Beetroot Ooty": UNMATCHED, "Rose Apple": REVIEW,
    }
    assert (o["Palak"].row.excel_row, o["Palak"].new_stock) == (89, 1035)
    assert (o["Yellow Capsicum"].row.excel_row, o["Yellow Capsicum"].new_sale,
            o["Yellow Capsicum"].new_mrp, o["Yellow Capsicum"].new_stock) == (517, 55, 55, 8)
    assert (o["Raw Banana"].new_sale, o["Raw Banana"].new_mrp, o["Raw Banana"].new_stock) == (21, 25, 5)
    assert o["Papaya"].new_stock == 8

    # every cell except the 7 updated ones is identical to the original
    before, after = _sheet(PRODUCTS), _sheet(res.updated_path)
    changed = {
        cell.coordinate
        for row in before.iter_rows()
        for cell in row
        if cell.value != after[cell.coordinate].value or type(cell.value) is not type(after[cell.coordinate].value)
    }
    assert changed == {"G89", "E517", "F517", "G517", "G522", "E527", "G527"}
    assert after.max_row == before.max_row and after.max_column == before.max_column

    report = openpyxl.load_workbook(res.report_path)
    assert report.sheetnames == ["Summary", "Updated Products", "Manual Review", "Unmatched Products",
                                 "Match Details", "Data Issues"]
    assert report["Updated Products"].max_row == 5  # header + 4
    assert res.review_csv_path.read_text(encoding="utf-8-sig").count("\n") == 6  # header + 5


def test_messy_farmer_file(tmp_path):
    farmer = write_xlsx(tmp_path / "farmer messy.xlsx", title_rows=2, rows=[
        ["Item Name", "Category", "Delivered Qty", "UOM", "Pack Size", "Selling Price", "MRP", "Remarks"],
        ["  palak ", "Leafy Vegetables", "45", "Bundle", 1, "₹29", 30, "text numbers"],
        ["Capsicum Yellow", "Vegetables", 2, "kg", 0.25, 55, 50, "sale price above MRP"],
        ["Raw Banana", "Vegetables", None, "Piece", 1, 21, 25, "delivered missing"],
        ["Papaya", "Fruits", 5, "kg", 1, None, 60, "sale price missing"],
        [None, None, None, None, None, None, None, None],
        [None, "Fruits", 3, "kg", 1, 40, 45, "no product name"],
        ["Raw Banana", "Vegetables", 2, "Piece", 1, 21, 25, "second delivery of the same product"],
        ["Malbar Spinach", "Leafy Vegetables", 10, "Bundle", 1, "abc", 29, "price is text"],
        ["Red Capsicum", "Vegetables", 1, "kg", 0.5, 20, 20, "price drop of 84%"],
        ["Dragon Fruit", "Fruits", 4, "kg", 1, 120, 130, "not in catalogue"],
        ["Rose Apple", "Fruits", 1.1, "kg", 0.5, 140, 150, "not a whole number of packs"],
    ])
    res = run(PRODUCTS, farmer, tmp_path / "out")
    rows = {(o.item.excel_row): o for o in res.outcomes}
    assert rows[4].status == UPDATED and rows[4].new_sale == 29 and rows[4].new_stock == 990 + 45
    assert rows[5].status == REVIEW and "higher than MRP" in rows[5].reason
    assert rows[6].status == UPDATED and rows[6].stock_added == 0          # delivered missing
    assert rows[7].status == UPDATED and rows[7].new_sale == 55 and rows[7].new_mrp == 60  # price kept
    assert rows[9].status == SKIPPED                                         # no name
    assert rows[10].status == UPDATED and rows[10].new_stock == 1 + 0 + 2  # both deliveries added
    assert rows[11].status == REVIEW and "not a number" in rows[11].reason
    assert rows[12].status == REVIEW and "changes by" in rows[12].reason
    assert rows[13].status == UNMATCHED
    assert rows[14].status == REVIEW and "whole number of packs" in rows[14].reason
    assert len(res.outcomes) == 10  # 11 rows, the blank one is ignored


def test_manual_mappings_resolve_review_items(tmp_path):
    mappings = tmp_path / "manual_mappings.csv"
    mappings.write_text("farmer_product_name,action,item_code,product_id,note\n"
                        "rose apple,map,22000,,approved 500 g variant\n"
                        "Mint Leaves,skip,,,\n", encoding="utf-8")
    res = run(PRODUCTS, FARMER, tmp_path / "out", mappings_path=mappings)
    o = _by_name(res)
    assert o["Rose Apple"].status == UPDATED and o["Rose Apple"].method == "manual"
    assert o["Rose Apple"].row.excel_row == 68
    assert o["Rose Apple"].stock_added == 4  # 2 kg delivered = 4 packs of 500 g
    # the farmer prices are for 250 g: written for 500 g at the same price per kg
    assert (o["Rose Apple"].new_sale, o["Rose Apple"].new_mrp) == (90, 100)
    assert o["Mint Leaves"].status == SKIPPED


def test_pack_size_read_from_the_name_when_the_cell_is_blank(tmp_path):
    farmer = tmp_path / "farmer.csv"
    farmer.write_text("Product name,Delivered Qnty,Unit,Pack Size,Sale Price,MRP\n"
                      "Yellow Capsicum 250g,2,kg,,55,55\n", encoding="utf-8")
    o = _by_name(run(PRODUCTS, farmer, tmp_path / "out"))["Yellow Capsicum 250g"]
    assert o.status == UPDATED and o.row.excel_row == 517 and o.stock_added == 8


def test_bad_mapping_target_goes_to_review(tmp_path):
    mappings = tmp_path / "m.csv"
    mappings.write_text("farmer_product_name,action,item_code\nPapaya,map,DOES-NOT-EXIST\n", encoding="utf-8")
    res = run(PRODUCTS, FARMER, tmp_path / "out", mappings_path=mappings)
    assert _by_name(res)["Papaya"].status == REVIEW


def test_raw_stock_mode(tmp_path):
    res = run(PRODUCTS, FARMER, tmp_path, stock_mode="raw")
    assert _by_name(res)["Yellow Capsicum"].new_stock == 2


def test_dry_run_writes_nothing(tmp_path):
    res = run(PRODUCTS, FARMER, tmp_path / "out", dry_run=True)
    assert res.updated_path is None and not (tmp_path / "out").exists()


def test_missing_required_column_is_a_clear_error(tmp_path):
    farmer = write_xlsx(tmp_path / "farmer.xlsx", rows=[["Product name", "Delivered Qnty", "Sale Price"],
                                                        ["Palak", 1, 29]])
    with pytest.raises(InputError, match="no column for: MRP") as err:
        run(PRODUCTS, farmer, tmp_path / "out")
    assert "config.toml" in str(err.value)  # the command line says where to add the name
    assert err.value.data["missing_columns"]["missing"] == ["mrp"]


def test_headers_in_another_word_order_and_style(tmp_path):
    farmer = write_xlsx(tmp_path / "farmer.xlsx", rows=[
        ["Item", "Qty Delivered", "UOM", "Pack", "Selling Price", "M.R.P. (Rs)"],
        ["Palak", 5, "Bundle", 1, 28, 30]], title_rows=2)
    res = run(PRODUCTS, farmer, tmp_path / "out")
    assert _by_name(res)["Palak"].status == UPDATED


def test_swapped_files_are_recognised(tmp_path):
    with pytest.raises(InputError, match="look swapped") as err:
        run(FARMER, PRODUCTS, tmp_path / "out")
    assert err.value.data == {"swapped": True}


def test_csv_farmer_file(tmp_path):
    farmer = tmp_path / "farmer.csv"
    farmer.write_text("Product name,Delivered Qnty,Unit,Pack Size,Sale Price,MRP\nPalak,5,Bundle,1,28,30\n",
                      encoding="utf-8")
    res = run(PRODUCTS, farmer, tmp_path / "out")
    assert _by_name(res)["Palak"].status == UPDATED


def test_a_decision_for_one_farmer_row(tmp_path):
    # two rows for one product with different prices: keep one row, skip the other
    farmer = write_xlsx(tmp_path / "farmer.xlsx", rows=[
        ["Product name", "Delivered Qnty", "Unit", "Pack Size", "Sale Price", "MRP"],
        ["Malbar Spinach", 2, "Bundle", 1, 29, 30],
        ["Malbar Spinach", 3, "Bundle", 1, 27, 30],
    ])
    first = run(PRODUCTS, farmer, tmp_path / "a")
    assert [o.status for o in first.outcomes] == [REVIEW, REVIEW]
    assert "keep one row and skip the others" in first.outcomes[0].reason
    mappings = tmp_path / "decisions.csv"
    mappings.write_text("farmer_product_name,action,item_code,product_id,note,farmer_row\n"
                        "Malbar Spinach,skip,,,,3\n", encoding="utf-8")
    second = run(PRODUCTS, farmer, tmp_path / "b", mappings_path=mappings)
    assert [o.status for o in second.outcomes] == [UPDATED, SKIPPED]
    assert second.outcomes[0].new_sale == 29


def test_a_person_can_map_weight_packs_to_a_per_piece_product(tmp_path):
    farmer = tmp_path / "farmer.csv"
    farmer.write_text("Product name,Delivered Qnty,Unit,Pack Size,Sale Price,MRP\n"
                      "Raw Banana,2,kg,0.5,30,35\n", encoding="utf-8")
    assert _by_name(run(PRODUCTS, farmer, tmp_path / "a"))["Raw Banana"].status == REVIEW
    mappings = tmp_path / "decisions.csv"
    mappings.write_text("farmer_product_name,action,item_code,product_id\nRaw Banana,map,22020,\n", encoding="utf-8")
    o = _by_name(run(PRODUCTS, farmer, tmp_path / "b", mappings_path=mappings))["Raw Banana"]
    assert o.status == UPDATED and o.stock_added == 4
    assert any("counted one for one" in n for n in o.notes)
