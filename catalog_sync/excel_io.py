"""Reading tables from Excel/CSV files and saving workbooks safely.

* The real format is detected from the file content, not the extension
  (the supplied ".xls" files are really ".xlsx").
* The header row and the sheet are found automatically, and columns are
  found by name (with aliases), so extra/moved columns do not break the tool.
"""

from __future__ import annotations

import csv
import io
import os
import re
import tempfile
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.workbook import Workbook

from . import fuzzy
from .errors import InputError

_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEADER_SCAN_ROWS = 15
_HEADER_FUZZY_MIN = 88


def detect_format(path: Path) -> str:
    """'xlsx' (zip based), 'xls' (old binary) or 'csv'."""
    if not path.exists():
        raise InputError(f"File not found: {path}")
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(_ZIP_MAGIC):
        return "xlsx"
    if head.startswith(_OLE_MAGIC):
        return "xls"
    if path.suffix.lower() in (".csv", ".txt"):
        return "csv"
    raise InputError(f"{path.name} is not an Excel or CSV file")


def load_workbook_any(path: Path, data_only: bool) -> tuple[Workbook, str]:
    """Open .xlsx/.xlsm (any extension), legacy .xls or .csv as an openpyxl Workbook."""
    fmt = detect_format(path)
    if fmt == "xlsx":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # openpyxl warns about unknown Excel extensions
            try:
                wb = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), data_only=data_only)
            except Exception as exc:  # corrupt / password protected
                raise InputError(f"Could not open {path.name}: {exc}") from exc
        return wb, fmt
    if fmt == "xls":
        return _xls_to_workbook(path), fmt
    return _csv_to_workbook(path), fmt


def _xls_to_workbook(path: Path) -> Workbook:
    try:
        import xlrd  # optional, only for real legacy .xls files
    except ImportError as exc:
        raise InputError(
            f"{path.name} is an old-style .xls file. Run 'pip install xlrd' or save it as .xlsx."
        ) from exc
    book = xlrd.open_workbook(str(path))
    wb = Workbook()
    wb.remove(wb.active)
    for sheet in book.sheets():
        ws = wb.create_sheet(sheet.name[:31])
        for r in range(sheet.nrows):
            ws.append(sheet.row_values(r))
    return wb


def _csv_to_workbook(path: Path) -> Workbook:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096])
    except csv.Error:
        dialect = csv.excel
    wb = Workbook()
    ws = wb.active
    ws.title = path.stem[:31]
    for row in csv.reader(io.StringIO(text), dialect):
        ws.append([_csv_value(v) for v in row])
    return wb


def _csv_value(value: str) -> Any:
    v = value.strip()
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d*\.\d+", v):
        return float(v)
    return value


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------
def norm_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower()) if value is not None else ""


# Header words that mean the same thing, and words that carry no meaning.
_HEADER_WORDS = {"quantity": "qty", "qnty": "qty", "qnt": "qty", "quan": "qty", "recd": "received",
                 "rcvd": "received", "dlvd": "delivered", "no": "count", "number": "count", "nos": "count"}
_HEADER_STOP = {"of", "the", "in", "per", "rs", "inr"}


def header_words(value: Any) -> str:
    """'Qty Delivered', 'Delivered Qnty' and 'delivered quantity' all give 'delivered qty'."""
    if value is None:
        return ""
    words = re.findall(r"[a-z0-9]+", str(value).lower().replace(".", ""))
    return " ".join(sorted(_HEADER_WORDS.get(w, w) for w in words if w not in _HEADER_STOP))


def map_columns(headers: dict[int, str], aliases: dict[str, list[str]]) -> dict[str, int]:
    """Find each field's column: the exact name, then the same words in any order, then a close spelling."""
    compact = {col: norm_header(h) for col, h in headers.items() if norm_header(h)}
    words = {col: header_words(headers[col]) for col in compact}
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for key, form in ((norm_header, compact), (header_words, words)):
        for fld, names in aliases.items():
            if fld in mapping:
                continue
            for name in names:
                target = key(name)
                hit = next((c for c, h in form.items() if h == target and c not in used), None)
                if hit is not None:
                    mapping[fld] = hit
                    used.add(hit)
                    break
    for fld, names in aliases.items():
        if fld in mapping:
            continue
        best_score, best_col = 0.0, None
        for col, h in compact.items():
            if col in used:
                continue
            score = max(max(fuzzy.ratio(h, norm_header(n)), fuzzy.ratio(words[col], header_words(n)))
                        for n in names)
            if score > best_score:
                best_score, best_col = score, col
        if best_col is not None and best_score >= _HEADER_FUZZY_MIN:
            mapping[fld] = best_col
            used.add(best_col)
    return mapping


FIELD_NAMES = {
    "name": "product name", "variant": "variant", "product_id": "product id", "item_code": "item code",
    "sale_price": "sale price", "mrp": "MRP", "stock": "stock", "quantity": "pack quantity", "unit": "unit",
    "category": "category", "subcategory": "sub-category", "ordered": "ordered quantity",
    "delivered": "delivered quantity", "cost_price": "cost price", "pack_size": "pack size",
    "count_of_pack": "count of packs",
}


@dataclass
class Table:
    path: Path
    fmt: str
    sheet_name: str
    header_row: int
    headers: dict[int, str]
    columns: dict[str, int]
    rows: list[tuple[int, dict[int, Any]]] = field(default_factory=list)

    def get(self, values: dict[int, Any], fld: str) -> Any:
        col = self.columns.get(fld)
        return values.get(col) if col is not None else None

    def header_of(self, fld: str) -> str:
        col = self.columns.get(fld)
        return self.headers.get(col, fld) if col is not None else fld


def read_table(path: Path, aliases: dict[str, list[str]], required: list[str], label: str) -> Table:
    """Find the sheet + header row that hold the required columns and read all rows."""
    wb, fmt = load_workbook_any(path, data_only=True)
    best = None
    for ws in wb.worksheets:
        for r in range(1, min(ws.max_row, _HEADER_SCAN_ROWS) + 1):
            headers = {c.column: str(c.value).strip() for c in ws[r] if c.value not in (None, "")}
            if not headers:
                continue
            mapping = map_columns(headers, aliases)
            missing = [f for f in required if f not in mapping]
            rank = (len(mapping) - 10 * len(missing), -r)
            if best is None or rank > best[0]:
                best = (rank, ws, r, headers, mapping, missing)
    if best is None:
        raise InputError(f"The {label} file '{path.name}' is empty.")
    _, ws, header_row, headers, mapping, missing = best
    if missing:
        section = "catalogue" if label == "product" else "farmer"
        raise InputError(
            f"The {label} file '{path.name}' has no column for: {', '.join(FIELD_NAMES.get(f, f) for f in missing)}. "
            f"Columns found: {', '.join(headers.values())}.",
            hint=f"Add the column name to [columns.{section}] in config.toml.",
            data={"missing_columns": {"file": section, "file_name": path.name, "missing": missing,
                                      "found": list(headers.values()),
                                      "mapped": {f: headers[c] for f, c in mapping.items()}}},
        )
    table = Table(path, fmt, ws.title, header_row, headers, mapping)
    for row in ws.iter_rows(min_row=header_row + 1):
        if not row:
            continue
        table.rows.append((row[0].row, {c.column: c.value for c in row}))
    return table


def save_workbook(wb: Workbook, target: Path) -> None:
    """Save via a temp file so a crash never leaves a half-written file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".xlsx", dir=target.parent)
    os.close(fd)
    try:
        wb.save(tmp)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)  # mkstemp creates owner-only files; use normal permissions
        os.replace(tmp, target)
    except PermissionError as exc:
        raise InputError(f"Cannot write {target.name} - is it open in Excel? Close it and run again.") from exc
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
