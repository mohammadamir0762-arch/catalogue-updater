"""Turn raw table rows into typed records and collect data-quality issues."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .excel_io import Table
from .text import Size, category_family, fmt_num, is_blank, parse_number, parse_unit, size_from_text, size_of


@dataclass
class Issue:
    severity: str  # Error | Warning | Info
    source: str  # Product file | Farmer file
    row: int | None
    column: str
    value: Any
    message: str


@dataclass
class CatalogueRow:
    excel_row: int
    name: str
    variant: str
    product_id: str
    item_code: str
    sale_price: float | None
    mrp: float | None
    stock: float | None
    quantity: Any
    unit: str
    category: str
    subcategory: str
    size: Size | None
    approx_size: Size | None

    @property
    def variant_label(self) -> str:
        v = self.variant.strip()
        return "" if v in ("", "-") else v

    @property
    def size_label(self) -> str:
        if self.size:
            return str(self.size)
        if self.approx_size:
            return str(self.approx_size)
        return f"{fmt_num(parse_number(self.quantity)[0])} {self.unit}".strip()


@dataclass
class FarmerItem:
    excel_row: int
    name: str
    category: str
    family: str | None
    ordered: float | None
    delivered: float | None
    unit: str
    unit_info: tuple[str, float] | None
    pack_size: float | None
    pack: Size | None
    cost_price: float | None
    sale_price: float | None
    mrp: float | None
    problems: list[str] = field(default_factory=list)  # block an automatic update
    notes: list[str] = field(default_factory=list)  # informational


def _text(value: Any) -> str:
    if is_blank(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # an ID stored as 22000.0 should read as "22000"
    return str(value).strip()


class _RowReader:
    """Reads the values of one table row and records problems with them."""

    def __init__(self, table: Table, excel_row: int, values: dict[int, Any], source: str, issues: list[Issue]):
        self.table, self.excel_row, self.values = table, excel_row, values
        self.source, self.issues = source, issues
        self.problems: list[str] = []  # block an automatic update
        self.notes: list[str] = []

    def get(self, fld: str) -> Any:
        return self.table.get(self.values, fld)

    def text(self, fld: str) -> str:
        return _text(self.get(fld))

    def issue(self, severity: str, fld: str | None, value: Any, message: str) -> None:
        column = self.table.header_of(fld) if fld else ""
        self.issues.append(Issue(severity, self.source, self.excel_row, column, value, message))

    def number(self, fld: str, label: str, blocking: bool) -> float | None:
        """Parse a numeric cell. Bad values are errors when `blocking`, else warnings."""
        raw = self.get(fld)
        value, msg = parse_number(raw)
        if value is None and msg:
            self.issue("Error" if blocking else "Warning", fld, raw, msg)
            if blocking:
                self.problems.append(f"{label}: {msg}")
        elif msg:
            self.issue("Info", fld, raw, msg)
            self.notes.append(f"{label}: {msg}")
        if value is not None and value < 0:
            self.issue("Error" if blocking else "Warning", fld, value, "negative value")
            if blocking:
                self.problems.append(f"{label} is negative ({fmt_num(value)})")
        return value


def _is_blank_row(values: dict[int, Any]) -> bool:
    return all(is_blank(v) for v in values.values())


# --------------------------------------------------------------------------
# Catalogue
# --------------------------------------------------------------------------
def _catalogue_row(r: _RowReader) -> CatalogueRow:
    numbers = {}
    for fld in ("sale_price", "mrp", "stock"):
        numbers[fld] = r.number(fld, fld, blocking=False)
        if numbers[fld] is None and is_blank(r.get(fld)):
            r.issue("Warning", fld, None, "missing value")
    unit = r.text("unit")
    row = CatalogueRow(
        excel_row=r.excel_row,
        name=r.text("name"),
        variant=r.text("variant"),
        product_id=r.text("product_id"),
        item_code=r.text("item_code"),
        sale_price=numbers["sale_price"],
        mrp=numbers["mrp"],
        stock=numbers["stock"],
        quantity=r.get("quantity"),
        unit=unit,
        category=r.text("category"),
        subcategory=r.text("subcategory"),
        size=size_of(r.get("quantity") if "quantity" in r.table.columns else 1, unit),
        approx_size=size_from_text(r.get("variant")),
    )
    if not row.name:
        r.issue("Error", "name", None, "product has no name - it can never be matched")
    if row.sale_price is not None and row.mrp is not None and row.sale_price > row.mrp:
        r.issue("Warning", "sale_price", row.sale_price,
                f"sale price {fmt_num(row.sale_price)} is higher than MRP {fmt_num(row.mrp)}")
    if unit and (parse_unit(unit) is None or re.search(r"\d", unit)):
        r.issue("Warning", "unit", unit, "unusual unit" + (f" - read as pack size {row.size}" if row.size else ""))
    # price/mrp/stock blanks are reported above; simple products legitimately have no variant name
    checked = {r.table.columns.get(f) for f in ("sale_price", "mrp", "stock", "variant")}
    for col, header in r.table.headers.items():
        if col not in checked and is_blank(r.values.get(col)):
            r.issues.append(Issue("Warning", r.source, r.excel_row, header, None, "missing value"))
    return row


def build_catalogue(table: Table, issues: list[Issue]) -> list[CatalogueRow]:
    src = "Product file"
    rows: list[CatalogueRow] = []
    blank_rows = 0
    by_id: dict[str, list[int]] = defaultdict(list)
    by_code: dict[str, list[int]] = defaultdict(list)
    for excel_row, values in table.rows:
        if _is_blank_row(values):
            blank_rows += 1
            continue
        row = _catalogue_row(_RowReader(table, excel_row, values, src, issues))
        rows.append(row)
        if row.product_id:
            by_id[row.product_id].append(excel_row)
        if row.item_code:
            by_code[row.item_code].append(excel_row)

    for label, groups in (("product_id", by_id), ("item_code", by_code)):
        for key, excel_rows in groups.items():
            if len(excel_rows) > 1:
                others = ", ".join(map(str, excel_rows[1:]))
                issues.append(Issue("Warning", src, excel_rows[0], label, key,
                                    f"duplicate {label} - also used in row(s) {others}"))
    if blank_rows:
        issues.append(Issue("Info", src, None, "", None, f"{blank_rows} empty row(s) ignored"))
    return rows


# --------------------------------------------------------------------------
# Farmer extract
# --------------------------------------------------------------------------
def _farmer_item(r: _RowReader, families: dict) -> FarmerItem:
    unit = r.text("unit")
    unit_info = parse_unit(unit)
    if unit and unit_info is None:
        r.issue("Warning", "unit", unit, "unknown unit")
    pack_size = r.number("pack_size", "Pack Size", blocking=True)
    if pack_size is not None and pack_size <= 0:
        r.problems.append("Pack Size must be greater than 0")
        pack_size = None
    in_name = size_from_text(r.text("name")) if pack_size is None and is_blank(r.get("pack_size")) else None
    if in_name and unit_info and in_name.family == unit_info[0]:  # 'Yellow Capsicum 250g', unit kg
        pack_size = in_name.value / unit_info[1]
        r.notes.append(f"Pack Size missing - {in_name} read from the product name")
    item = FarmerItem(
        excel_row=r.excel_row,
        name=r.text("name"),
        category=r.text("category"),
        family=category_family(r.get("category"), families),
        ordered=r.number("ordered", "Ordered Quantity", blocking=True),
        delivered=r.number("delivered", "Delivered Quantity", blocking=True),
        unit=unit,
        unit_info=unit_info,
        pack_size=pack_size,
        pack=Size(unit_info[0], pack_size * unit_info[1]) if unit_info and pack_size else None,
        cost_price=r.number("cost_price", "Cost Price", blocking=True),
        sale_price=r.number("sale_price", "Sale Price", blocking=True),
        mrp=r.number("mrp", "MRP", blocking=True),
        problems=r.problems,
        notes=r.notes,
    )
    if not item.name:
        r.issue("Error", "name", None, "row has data but no product name - skipped")
    for fld, label in (("sale_price", "Sale Price"), ("mrp", "MRP"), ("delivered", "Delivered Quantity")):
        if is_blank(r.get(fld)):
            r.issue("Warning", fld, None, f"{label} missing")
    if item.ordered is not None and item.delivered is not None and item.delivered > item.ordered:
        item.notes.append(f"delivered {fmt_num(item.delivered)} is more than ordered {fmt_num(item.ordered)}")
        r.issue("Warning", "delivered", item.delivered, f"more delivered than ordered ({fmt_num(item.ordered)})")
    if item.sale_price is not None and item.mrp is not None and item.sale_price > item.mrp:
        r.issue("Warning", "sale_price", item.sale_price, f"sale price is higher than MRP {fmt_num(item.mrp)}")
    if item.cost_price is not None and item.sale_price is not None:
        # Cost Price is per Unit (e.g. per kg); Sale Price is per pack (e.g. 0.25 kg).
        cost_per_pack = item.cost_price * (item.pack_size or 1)
        if item.sale_price < cost_per_pack:
            r.issue("Warning", "sale_price", item.sale_price,
                    f"sale price is below the cost of one pack ({fmt_num(cost_per_pack)}) - selling at a loss")
    return item


def build_farmer_items(table: Table, families: dict, issues: list[Issue]) -> list[FarmerItem]:
    src = "Farmer file"
    items: list[FarmerItem] = []
    count_mismatch = False
    for excel_row, values in table.rows:
        if _is_blank_row(values):
            continue
        reader = _RowReader(table, excel_row, values, src, issues)
        item = _farmer_item(reader, families)
        items.append(item)
        # "Count of Pack" in the extract is a formula (=Delivered/Pack Size): we recalculate it.
        if "count_of_pack" in table.columns and item.delivered is not None and item.pack_size:
            given, _ = parse_number(reader.get("count_of_pack"))
            expected = item.delivered / item.pack_size
            if given is not None and abs(given - expected) > 1e-6:
                count_mismatch = True
                reader.issue("Warning", "count_of_pack", given,
                             f"does not equal Delivered / Pack Size = {fmt_num(expected)}")
    if "count_of_pack" in table.columns and not count_mismatch:
        issues.append(Issue("Info", src, None, table.header_of("count_of_pack"), None,
                            "column is a formula (Delivered / Pack Size); the tool recalculates it and it agrees"))
    return items
