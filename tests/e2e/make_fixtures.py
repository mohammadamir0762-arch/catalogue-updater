"""Test files for the end-user checks: messy, swapped, corrupt, empty, CSV and a 150-row delivery.

    python tests/e2e/make_fixtures.py <folder>
"""

import csv
import os
import random
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

from openpyxl import Workbook, load_workbook

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


def as_xlsx(path: Path) -> Path:
    """The sample '.xls' files are really .xlsx: copy them with the right name for openpyxl."""
    target = Path(tempfile.mkdtemp()) / (path.stem + ".xlsx")
    shutil.copy(path, target)
    return target


def save(rows, name, title_rows=()):
    wb = Workbook()
    ws = wb.active
    ws.title = "Delivery"
    for r in [*title_rows, *rows]:
        ws.append(r)
    wb.save(OUT / name)


# a messy farmer file: other column names in another order, a title above the header, bad values
save([
    ["Item", "Category", "Qty Ordered", "Qty Delivered", "UOM", "Cost", "Pack", "Selling Price", "M.R.P."],
    ["  capsicam yelow ", "Vegetables", 2, 2, "KG", 150, 0.25, 55, 55],     # typos + spaces
    ["kacha kela", "Vegetables", 5, 4, "pcs", 16, 1, 21, 25],               # Hindi name
    ["Spinach (Palak)", "Leafy Vegetables", 50, "forty", "Bundle", 25, 1, 29, 30],  # text quantity
    ["Papaya", "Fruits", 5, 5, "kg", 45, 1, 80, 55],                       # sale price above MRP
    ["Mint Leaves", "Leafy Vegetables", 2, -2, "Bundle", 23, 1, 35, 35],     # negative delivery
    ["Dragon Fruit Exotic", "Fruits", 3, 3, "kg", 200, 1, 250, 260],         # not in the catalogue
    [None] * 9,                                                              # blank row
    ["Rose Apple", "Fruits", 2, 2, "kg", 150, 0.25, None, 50],               # sale price missing
], "farmer_messy.xlsx", title_rows=[["Delivery note"], []])

# the sample files as CSV
farmer = load_workbook(as_xlsx(ROOT / "input" / "Farmer Extract XL.xls")).active
with open(OUT / "farmer.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    for i, row in enumerate(farmer.iter_rows(values_only=True)):
        row = list(row)
        if i:  # "Count of Pack" is a formula in the sample: write its value
            row[7] = row[3] / row[6] if row[6] else ""
        w.writerow(row)
products = load_workbook(as_xlsx(ROOT / "input" / "Product Details XL.xls"), read_only=True).active
with open(OUT / "products.csv", "w", newline="", encoding="utf-8") as f:
    csv.writer(f).writerows(products.iter_rows(values_only=True))

# files that must be refused with a clear message
(OUT / "notes.txt").write_text("hello", encoding="utf-8")
(OUT / "corrupt.xlsx").write_bytes(os.urandom(4000))
save([], "empty.xlsx")
save([["Foo", "Bar", "Baz"], [1, 2, 3]], "no_columns.xlsx")

# a 150-row delivery: catalogue names with typos and shuffled words
names = []
for row in products.iter_rows(min_row=2, values_only=True):
    name = (row[1] or "").split("(")[0].replace("- Natural", "").strip()
    if name and name not in names:
        names.append(name)
rnd = random.Random(3)
big = [["Product name", "Product Category", "Ordered Quantity", "Delivered Qnty", "Unit", "Cost Price",
        "Pack Size", "Count of Pack", "Sale Price", "MRP"]]
for name in rnd.sample(names, min(150, len(names))):
    words = name.split()
    if len(words) > 1 and rnd.random() < 0.5:
        rnd.shuffle(words)
    text = " ".join(words)
    if len(text) > 7 and rnd.random() < 0.5:
        i = rnd.randrange(2, len(text) - 2)
        text = text[:i] + text[i + 1:]
    price = rnd.randrange(20, 400)
    big.append([text, "", 3, 3, "piece", price * 0.7, 1, 3, price, price + 5])
save(big, "farmer_big.xlsx")
