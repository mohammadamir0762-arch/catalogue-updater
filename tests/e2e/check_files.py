"""Check the Excel and CSV files downloaded from the web app during the end-user checks.

    python tests/e2e/check_files.py <folder with downloads.json>

The web run approved Rose Apple for its 500 g variant; everything else must equal
the command-line result, and only Sale Price, MRP and Stock cells may differ from
the input.  Writes correctness.json next to downloads.json.
"""

import csv
import json
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

from openpyxl import load_workbook

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from catalog_sync.pipeline import run  # noqa: E402

OUT = Path(sys.argv[1])
files = json.loads((OUT / "downloads.json").read_text(encoding="utf-8"))
results = []


def check(name, weight, ok, detail=""):
    results.append({"area": "Correctness", "name": name, "weight": weight, "ok": bool(ok), "detail": detail})
    print("PASS" if ok else "FAIL", "[Correctness]", name, "--", detail)


def cells(path):
    ws = load_workbook(path).worksheets[0]
    return ws, {(c.row, c.column): c.value for row in ws.iter_rows() for c in row}


tmp = Path(tempfile.mkdtemp())
source = tmp / "products.xlsx"  # the sample '.xls' is really .xlsx: give openpyxl the right name
shutil.copy(ROOT / "input" / "Product Details XL.xls", source)
cli = run(ROOT / "input" / "Product Details XL.xls", ROOT / "input" / "Farmer Extract XL.xls", tmp / "cli")

web_ws, web = cells(files["updated"])
orig_ws, orig = cells(source)
_, cli_cells = cells(cli.updated_path)

headers = {c: orig[(1, c)] for (r, c) in orig if r == 1}
col = {h: c for c, h in headers.items()}
allowed = {col["price"], col["mrp_price"], col["stock"]}
changed = sorted(k for k in set(orig) | set(web) if orig.get(k) != web.get(k))
outside = [k for k in changed if k[1] not in allowed]
check("only Sale Price, MRP and Stock cells differ from the input", 3, changed and not outside,
      f"{len(changed)} changed cells; outside those columns: {outside[:5]}")

diff_cli = sorted(k for k in set(cli_cells) | set(web) if cli_cells.get(k) != web.get(k))
check("web Excel = command-line Excel, except the approved Rose Apple row", 3,
      {r for r, _ in diff_cli} <= {68} and all(c in allowed for _, c in diff_cli), f"differences: {diff_cli[:6]}")


def values(row):
    return tuple(web[(row, col[h])] for h in ("price", "mrp_price", "stock"))


check("Yellow Capsicum row 517 = 55 / 55 / 0 + 8", 2, values(517) == (55, 55, 8), str(values(517)))
check("Raw Banana row 527 = 21 / 25 / 1 + 4", 2, values(527) == (21, 25, 5), str(values(527)))
check("approved Rose Apple 500 g gets 500 g prices (90 / 100) and 4 packs", 3, values(68) == (90, 100, 4),
      str(values(68)))

fills = [k for k in changed if (web_ws.cell(*k).fill.fgColor.rgb or "").endswith("FFF2CC")]
check("every changed cell is highlighted", 1, len(fills) == len(changed), f"{len(fills)}/{len(changed)}")
check("number formats kept", 1, all(orig_ws.cell(*k).number_format == web_ws.cell(*k).number_format for k in changed))
check("sheet name and size kept", 1, (web_ws.title, web_ws.max_row, web_ws.max_column)
      == (orig_ws.title, orig_ws.max_row, orig_ws.max_column))

report = load_workbook(files["report"])
check("report has summary, changes, review, new products and issues", 1, len(report.sheetnames) >= 5,
      ", ".join(report.sheetnames))
with open(files["review"], encoding="utf-8-sig") as f:
    rows = list(csv.reader(f))
check("review CSV can be read back", 1, rows and rows[0][0] == "farmer_product_name", f"{len(rows) - 1} rows")

(OUT / "correctness.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
