"""The Update Report workbook: what changed, what needs a person, and why."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Iterable
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .excel_io import save_workbook
from .matcher import describe
from .pipeline import REVIEW, SKIPPED, UNMATCHED, UPDATED, Outcome, RunResult
from .text import as_cell_number, fmt_num

HEADER_FILL = PatternFill("solid", fgColor="1F4E3D")
HEADER_FONT = Font(bold=True, color="FFFFFF")
STATUS_FILL = {
    UPDATED: PatternFill("solid", fgColor="C6EFCE"),
    REVIEW: PatternFill("solid", fgColor="FFEB9C"),
    UNMATCHED: PatternFill("solid", fgColor="FFC7CE"),
    SKIPPED: PatternFill("solid", fgColor="D9D9D9"),
}
SEVERITY_FILL = {"Error": STATUS_FILL[UNMATCHED], "Warning": STATUS_FILL[REVIEW], "Info": None}
CHANGED_FILL = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="D0D0D0")
WRAP = Alignment(wrap_text=True, vertical="top")


def _n(value: float | None) -> Any:
    return "" if value is None else as_cell_number(value)


def _table(ws, headers: list[str], rows: Iterable[list[Any]], widths: list[int], status_col: int | None = None) -> None:
    ws.append(headers)
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    count = 0
    for row in rows:
        ws.append(row)
        count += 1
        r = ws.max_row
        for cell in ws[r]:
            cell.alignment = WRAP
            cell.border = Border(bottom=THIN)
        if status_col is not None:
            fill = STATUS_FILL.get(ws.cell(r, status_col).value) or SEVERITY_FILL.get(ws.cell(r, status_col).value)
            if fill:
                ws.cell(r, status_col).fill = fill
    if count == 0:
        ws.append(["(none)"])
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 2)}"


def _summary(ws, res: RunResult) -> None:
    cfg = res.settings
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 90
    ws.append(["Product catalogue update - run report"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    lines: list[tuple[str, Any]] = [
        ("Run at", res.started.strftime("%Y-%m-%d %H:%M:%S")),
        ("Product file", f"{res.catalogue.path.name}  (sheet '{res.catalogue.sheet_name}', "
                         f"{res.catalogue_rows} products, sha256 {res.file_hashes[res.catalogue.path.name]})"),
        ("Farmer file", f"{res.farmer.path.name}  (sheet '{res.farmer.sheet_name}', "
                        f"{len(res.outcomes)} rows, sha256 {res.file_hashes[res.farmer.path.name]})"),
        ("Updated product file", res.updated_path.name if res.updated_path else "(dry run - not written)"),
        ("", ""),
        ("Updated automatically", res.count(UPDATED)),
        ("Needs manual review", res.count(REVIEW)),
        ("Unmatched / new products", res.count(UNMATCHED)),
        ("Skipped", res.count(SKIPPED)),
        ("Cells changed in product file", res.cells_changed),
        ("Data issues found", f"{len(res.issues)} (see 'Data Issues' - reported only, never changed)"),
        ("", ""),
        ("Rules applied", ""),
        ("Sale Price", "overwritten with the farmer Sale Price (kept if the farmer value is blank)"),
        ("MRP", "overwritten with the farmer MRP (kept if the farmer value is blank)"),
        ("Stock", "existing Stock + Delivered Qty / Pack Size (number of sellable packs)"
         if cfg["update"]["stock_mode"] == "packs" else "existing Stock + Delivered Qty"),
        ("Other columns", "never modified; changed cells are highlighted in the updated product file"),
        ("Auto-match threshold", f"score >= {cfg['matching']['auto_accept_score']} and at least "
                                 f"{cfg['matching']['min_margin']} points ahead of the next product"),
        ("Manual review band", f"score {cfg['matching']['review_score']} - {cfg['matching']['auto_accept_score']}"),
        ("Price safety check", f"price changes over {cfg['update']['max_price_change_pct']}% and Sale Price > MRP"
                               " go to manual review"),
        ("", ""),
        ("How to resolve review items", "1. Open 'Manual Review' and check the suggested product.\n"
         "2. In review_decisions.csv set action = map (use item_code), new or skip.\n"
         "3. Save it as manual_mappings.csv in the project folder and run the tool again."),
    ]
    count_fill = {"Updated automatically": UPDATED, "Needs manual review": REVIEW,
                  "Unmatched / new products": UNMATCHED, "Skipped": SKIPPED}
    for key, value in lines:
        ws.append([key, value])
        ws.cell(ws.max_row, 1).font = Font(bold=bool(key))
        ws.cell(ws.max_row, 2).alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")
        if key in count_fill:
            ws.cell(ws.max_row, 2).fill = STATUS_FILL[count_fill[key]]


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return fmt_num(value)
    return str(value)


def _action(o: Outcome) -> str:
    name = o.item.name
    if o.row is not None:
        return (f"If the match is right, fix the farmer value or approve it: add '{name},map,{o.row.item_code}' "
                "to manual_mappings.csv and run again.")
    if o.group is not None:
        return (f"Pick the right variant above and add '{name},map,<item_code>' to manual_mappings.csv, "
                f"or '{name},new' if it is a different product. Then run again.")
    return f"Add '{name},map,<item_code>' or '{name},new' to manual_mappings.csv and run again."


def _sizes(o: Outcome) -> tuple[str, str]:
    item = o.item
    pack = f"{fmt_num(item.pack_size)} {item.unit}".strip() if item.pack_size else item.unit
    return f"{fmt_num(item.delivered)} {item.unit}".strip(), pack


def write_report(res: RunResult, target: Path) -> None:
    wb = Workbook()
    _summary(wb.active, res)
    wb.active.title = "Summary"
    top_n = res.settings["matching"]["top_candidates"]

    # ---- Updated products -------------------------------------------------
    ws = wb.create_sheet("Updated Products")
    rows = []
    for o in res.outcomes:
        if o.status != UPDATED:
            continue
        delivered, pack = _sizes(o)
        rows.append([
            o.item.excel_row, o.item.name, o.row.excel_row, o.row.product_id, o.row.item_code, o.row.name,
            o.row.variant_label, o.row.size_label, o.method, _n(o.score),
            _n(o.old_sale), _n(o.new_sale), _n(o.old_mrp), _n(o.new_mrp),
            _n(o.old_stock), delivered, pack, _n(o.stock_added), _n(o.new_stock), "; ".join(o.notes),
        ])
    _table(ws, ["Farmer row", "Farmer product", "Product row", "product_id", "item_code", "Catalogue product",
                "Variant", "Catalogue pack", "Match", "Score", "Old sale price", "New sale price", "Old MRP",
                "New MRP", "Old stock", "Delivered", "Farmer pack size", "Stock added (packs)", "New stock",
                "Notes"],
           rows, [8, 18, 9, 11, 20, 30, 14, 10, 8, 7, 9, 9, 9, 9, 9, 10, 9, 10, 9, 40])
    for r in range(2, ws.max_row + 1):  # highlight the values that changed
        for old_col, new_col in ((11, 12), (13, 14), (15, 19)):
            if ws.cell(r, old_col).value != ws.cell(r, new_col).value:
                ws.cell(r, new_col).fill = CHANGED_FILL
                ws.cell(r, new_col).font = Font(bold=True)

    # ---- Manual review ------------------------------------------------------
    ws = wb.create_sheet("Manual Review")
    rows = []
    for o in res.outcomes:
        if o.status != REVIEW:
            continue
        delivered, pack = _sizes(o)
        g, r = o.group, o.row
        if r is None and g is not None:
            options = "\n".join(f"{v.item_code}  {v.size_label}  (row {v.excel_row}, price {fmt_num(v.sale_price)}"
                                f"/{fmt_num(v.mrp)}, stock {fmt_num(v.stock)})" for v in g.rows)
        else:
            options = ""
        others = [describe(c) for c in (o.match.candidates if o.match else []) if not g or c.group is not g]
        rows.append([
            o.item.excel_row, o.item.name, o.item.category, delivered, pack, _n(o.item.sale_price), _n(o.item.mrp),
            o.reason,
            g.name if g else "",
            r.excel_row if r else "", r.item_code if r else options, r.product_id if r else "",
            r.variant_label if r else "",
            _n(r.sale_price) if r else "", _n(r.mrp) if r else "", _n(r.stock) if r else "",
            _n(o.score), "\n".join(others[:top_n]), _action(o),
        ])
    _table(ws, ["Farmer row", "Farmer product", "Category", "Delivered", "Pack size", "Farmer sale price",
                "Farmer MRP", "Why it needs review", "Suggested product", "Product row", "item_code (variants)",
                "product_id", "Variant", "Current price", "Current MRP", "Current stock", "Score",
                "Other candidates (score)", "What to do"],
           rows, [8, 18, 14, 10, 9, 9, 9, 45, 28, 8, 46, 10, 12, 9, 9, 9, 7, 40, 50])

    # ---- Unmatched / new products -----------------------------------------
    ws = wb.create_sheet("Unmatched Products")
    rows = []
    for o in res.outcomes:
        if o.status not in (UNMATCHED, SKIPPED):
            continue
        it = o.item
        cands = o.match.candidates if o.match else []
        rows.append([
            it.excel_row, it.name, o.status, it.category, _n(it.ordered), _n(it.delivered), it.unit,
            _n(it.pack_size), _n(it.cost_price), _n(it.sale_price), _n(it.mrp), o.reason,
            "\n".join(describe(c) for c in cands[:top_n]) or "-",
        ])
    _table(ws, ["Farmer row", "Farmer product", "Status", "Category", "Ordered", "Delivered", "Unit",
                "Pack size", "Cost price", "Sale price", "MRP", "Reason",
                "Closest catalogue products (score) - all rejected"],
           rows, [8, 22, 15, 15, 8, 9, 8, 8, 8, 8, 8, 40, 60], status_col=3)

    # ---- Match details: every farmer row, every top candidate --------------
    ws = wb.create_sheet("Match Details")
    rows = []
    for o in res.outcomes:
        cands = o.match.candidates[:top_n] if o.match else []
        cells: list[Any] = []
        for i in range(top_n):
            if i < len(cands):
                cells += [cands[i].group.name, _n(cands[i].score), "; ".join(cands[i].penalties)]
            else:
                cells += ["", "", ""]
        chosen = f"row {o.row.excel_row}: {o.row.name} {o.row.variant_label}".strip() if o.row else ""
        rows.append([o.item.excel_row, o.item.name, o.match.normalized if o.match else "", o.status, o.method,
                     chosen, *cells])
    headers = ["Farmer row", "Farmer product", "Normalised as", "Status", "Method", "Chosen catalogue row"]
    widths = [8, 22, 20, 15, 8, 40]
    for i in range(1, top_n + 1):
        headers += [f"Candidate {i}", f"Score {i}", f"Penalties {i}"]
        widths += [32, 7, 26]
    _table(ws, headers, rows, widths, status_col=4)

    # ---- Data issues ----------------------------------------------------------
    ws = wb.create_sheet("Data Issues")
    order = {"Error": 0, "Warning": 1, "Info": 2}
    issues = sorted(res.issues, key=lambda i: (order.get(i.severity, 3), i.source, i.row or 0))
    _table(ws, ["Severity", "File", "Row", "Column", "Value", "Issue"],
           ([i.severity, i.source, i.row or "", i.column, _value(i.value), i.message]
            for i in issues),
           [10, 13, 7, 22, 30, 70], status_col=1)

    save_workbook(wb, target)
