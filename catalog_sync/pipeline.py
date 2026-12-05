"""End-to-end run: read files -> match -> validate -> write updated catalogue + report."""

from __future__ import annotations

import csv
import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl.styles import PatternFill

from .config import load_config
from .errors import InputError
from .excel_io import Table, load_workbook_any, read_table, save_workbook
from .matcher import Candidate, Matcher, MatchResult, ProductGroup, pack_compatible
from .records import CatalogueRow, FarmerItem, Issue, build_catalogue, build_farmer_items
from .text import Normalizer, Size, as_cell_number, fmt_num

log = logging.getLogger("catalog_sync")

UPDATED, REVIEW, UNMATCHED, SKIPPED = "Updated", "Manual review", "Unmatched / new", "Skipped"


@dataclass
class Outcome:
    """What happened to one farmer row."""

    item: FarmerItem
    status: str
    match: MatchResult | None = None
    row: CatalogueRow | None = None
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    old_sale: float | None = None
    new_sale: float | None = None
    old_mrp: float | None = None
    new_mrp: float | None = None
    old_stock: float | None = None
    stock_added: float | None = None
    new_stock: float | None = None

    @property
    def method(self) -> str:
        return self.match.method if self.match else ""

    @property
    def score(self) -> float | None:
        return self.match.score if self.match else None

    @property
    def group(self) -> ProductGroup | None:
        return self.match.group if self.match else None


@dataclass
class RunResult:
    outcomes: list[Outcome]
    issues: list[Issue]
    catalogue: Table
    farmer: Table
    catalogue_rows: int
    cells_changed: int
    settings: dict
    updated_path: Path | None
    report_path: Path | None
    review_csv_path: Path | None
    started: datetime
    file_hashes: dict[str, str]
    matcher: Matcher | None = None  # kept so the web app can answer "try a name" questions

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)


# --------------------------------------------------------------------------
# Manual mappings (decisions made by a person after reviewing the report)
# --------------------------------------------------------------------------
# farmer_row is optional: a rule with a row number applies only to that farmer row
MAPPING_FIELDS = ["farmer_product_name", "action", "item_code", "product_id", "note", "farmer_row"]


def mapping_key(name: str) -> str:
    return " ".join(str(name).lower().split())


def load_mappings(path: Path | None) -> dict[str, dict[str, str]]:
    if not path or not path.exists():
        return {}
    out: dict[str, dict[str, str]] = {}
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for i, row in enumerate(csv.DictReader(fh), start=2):
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            name, action = row.get("farmer_product_name", ""), row.get("action", "").lower()
            if not name or not action:
                continue
            if action not in ("map", "new", "skip"):
                raise InputError(f"{path.name} line {i}: action must be map, new or skip (got '{action}')")
            if action == "map" and not (row.get("item_code") or row.get("product_id")):
                raise InputError(f"{path.name} line {i}: 'map' needs an item_code or product_id")
            farmer_row = row.get("farmer_row", "")
            if farmer_row and not farmer_row.isdigit():
                raise InputError(f"{path.name} line {i}: farmer_row must be a row number (got '{farmer_row}')")
            out[mapping_key(name) + (f"#{int(farmer_row)}" if farmer_row else "")] = row
    return out


def find_rule(mappings: dict[str, dict[str, str]], item: FarmerItem) -> dict[str, str] | None:
    """The rule for this farmer row: a rule for its row number wins over a rule for its name."""
    if not item.name:
        return None
    key = mapping_key(item.name)
    return mappings.get(f"{key}#{item.excel_row}") or mappings.get(key)


def _manual_match(item: FarmerItem, rule: dict[str, str], rows: list[CatalogueRow], matcher: Matcher) -> MatchResult:
    code, pid = rule.get("item_code", ""), rule.get("product_id", "")
    hits = [r for r in rows if code and r.item_code == code] or [r for r in rows if pid and r.product_id == pid]
    if len(hits) != 1:
        what = f"item_code '{code}'" if code else f"product_id '{pid}'"
        problem = "was not found in the catalogue" if not hits else f"matches {len(hits)} catalogue rows"
        return MatchResult("review", "manual", 0.0, None, None, [], f"manual mapping: {what} {problem}")
    row = hits[0]
    group = next((g for g in matcher.groups if row in g.rows), None)
    notes = ["matched by manual_mappings.csv"]  # a different pack size is converted in _plan_one
    return MatchResult("matched", "manual", 100.0, group, row,
                       [Candidate(group, 100.0, row.name)] if group else [], "", notes)


# --------------------------------------------------------------------------
# Planning the changes
# --------------------------------------------------------------------------
def _stock_to_add(item: FarmerItem, row: CatalogueRow, mode: str, tolerance: float) -> tuple[float | None, str]:
    """How many stock units the delivery adds. Returns (amount, problem/note).

    Stock is counted in sellable packs of the catalogue variant, so 2 kg
    delivered for a 250 g variant adds 8.
    """
    delivered = item.delivered
    if delivered is None:
        return 0.0, "Delivered Quantity missing - stock not changed"
    if mode == "raw":
        return delivered, ""
    same_family = bool(item.unit_info and row.size and item.unit_info[0] == row.size.family)
    fits = pack_compatible(item.pack, row, tolerance)
    if item.pack_size and (fits is not False or not same_family):
        packs = delivered / item.pack_size
        per = f"{fmt_num(item.pack_size)} {item.unit}"
        # a person chose a product sold in another unit (kg packs -> 'per piece'): one pack each
        how = "" if fits is not False else (f"farmer packs of {item.pack} counted one for one as catalogue packs "
                                            f"of {row.size_label} (different units)")
    elif same_family:
        packs = delivered * item.unit_info[1] / row.size.value
        per = str(row.size)
        how = (f"Pack Size missing - used catalogue pack {row.size}" if not item.pack_size
               else f"converted to the catalogue pack size {row.size}")
    elif item.unit_info is None or item.unit_info[0] in ("count", "bundle", "pack", "punnet"):
        packs = delivered
        per = f"1 {item.unit}".strip()
        how = "Pack Size missing - assumed 1"
    else:
        return None, "Pack Size missing and the catalogue pack size is unknown - cannot convert to packs"
    if abs(packs - round(packs)) > 1e-6:
        return None, (f"delivered {fmt_num(delivered)} {item.unit} is not a whole number of packs "
                      f"of {per} ({fmt_num(packs)} packs)")
    return float(round(packs)), how


def _price_factor(item: FarmerItem, row: CatalogueRow, tolerance: float) -> tuple[float, Size | None]:
    """Farmer prices are per farmer pack. When a person maps the product to a variant
    with another pack size of the same kind (250 g -> 500 g), prices are converted
    so the price per kg stays the same. Returns (factor, catalogue size)."""
    if item.pack is None or pack_compatible(item.pack, row, tolerance) is not False:
        return 1.0, None
    size = next((s for s in (row.size, row.approx_size) if s is not None and s.family == item.pack.family), None)
    if size is None or not item.pack.value:
        return 1.0, None
    return size.value / item.pack.value, size


def _plan_one(item: FarmerItem, m: MatchResult, cfg: dict) -> Outcome:
    up = cfg["update"]
    row = m.row
    out = Outcome(item, UPDATED, m, row, notes=list(m.notes) + item.notes)
    manual = m.method == "manual"
    out.old_sale, out.old_mrp, out.old_stock = row.sale_price, row.mrp, row.stock
    problems = list(item.problems)

    factor, size = _price_factor(item, row, cfg["matching"]["pack_size_tolerance"])
    sale = round(item.sale_price * factor, 2) if item.sale_price is not None else None
    mrp = round(item.mrp * factor, 2) if item.mrp is not None else None
    if size is not None and (sale is not None or mrp is not None):
        out.notes.append(f"farmer prices are for {item.pack}: converted to the {size} pack "
                         f"(Sale Price {fmt_num(item.sale_price)} -> {fmt_num(sale)}, "
                         f"MRP {fmt_num(item.mrp)} -> {fmt_num(mrp)}, same price per {_per_unit(size)})")
    out.new_sale = sale if sale is not None else row.sale_price
    out.new_mrp = mrp if mrp is not None else row.mrp
    if item.sale_price is None and not any(p.startswith("Sale Price") for p in problems):
        out.notes.append("Sale Price missing in farmer file - existing price kept")
    if item.mrp is None and not any(p.startswith("MRP") for p in problems):
        out.notes.append("MRP missing in farmer file - existing MRP kept")
    if out.new_sale is None or out.new_mrp is None:
        problems.append("no valid Sale Price / MRP in either file")
    else:
        if out.new_sale <= 0 or out.new_mrp <= 0:
            problems.append("Sale Price and MRP must be greater than 0")
        if out.new_sale > out.new_mrp and not up["allow_sale_price_above_mrp"]:
            problems.append(f"Sale Price {fmt_num(out.new_sale)} is higher than MRP {fmt_num(out.new_mrp)}")
        limit = up["max_price_change_pct"]
        for label, old, new in (("Sale Price", out.old_sale, out.new_sale), ("MRP", out.old_mrp, out.new_mrp)):
            if limit and old and old > 0 and abs(new - old) / old * 100 > limit:
                change = f"{label} changes by {abs(new - old) / old * 100:.0f}% ({fmt_num(old)} -> {fmt_num(new)})"
                if manual:  # a person already confirmed this product
                    out.notes.append(f"{change} - accepted via manual mapping")
                else:
                    problems.append(f"{change}; please confirm")

    added, note = _stock_to_add(item, row, up["stock_mode"], cfg["matching"]["pack_size_tolerance"])
    if added is None:
        problems.append(note)
    else:
        if note:
            out.notes.append(note)
        if out.old_stock is None:
            out.notes.append("existing stock was blank - treated as 0")
        out.stock_added = added
        out.new_stock = (out.old_stock or 0) + added

    if problems:
        out.status, out.reason = REVIEW, "; ".join(problems)
    return out


def _per_unit(size: Size) -> str:
    return {"mass": "kg", "volume": "litre", "count": "piece", "bundle": "bundle"}.get(size.family, "pack")


def plan(items: list[FarmerItem], matches: list[MatchResult | None], cfg: dict) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for item, m in zip(items, matches, strict=True):
        if not item.name:
            outcomes.append(Outcome(item, SKIPPED, reason="no product name"))
        elif m is None:
            outcomes.append(Outcome(item, SKIPPED, reason="skipped by manual_mappings.csv"))
        elif m.status == "unmatched":
            outcomes.append(Outcome(item, UNMATCHED, m, reason=m.reason, notes=list(item.notes)))
        elif m.status == "review":
            outcomes.append(Outcome(item, REVIEW, m, m.row, reason=m.reason, notes=list(item.notes)))
        else:
            outcomes.append(_plan_one(item, m, cfg))

    # Several farmer rows for the same catalogue row: add their stock together,
    # but only if they agree on the price.
    by_row: dict[int, list[Outcome]] = defaultdict(list)
    for o in outcomes:
        if o.status == UPDATED:
            by_row[o.row.excel_row].append(o)
    for group in by_row.values():
        if len(group) < 2:
            continue
        farmer_rows = ", ".join(str(o.item.excel_row) for o in group)
        if len({(o.new_sale, o.new_mrp) for o in group}) > 1:
            prices = " vs ".join(f"{fmt_num(o.new_sale)} / {fmt_num(o.new_mrp)}" for o in group)
            for o in group:
                o.status = REVIEW
                o.reason = (f"farmer rows {farmer_rows} give different prices for the same catalogue product "
                            f"(Sale Price / MRP {prices}) - keep one row and skip the others, or correct the file")
            continue
        running = group[0].old_stock or 0
        for o in group:
            o.old_stock, o.new_stock = running, running + (o.stock_added or 0)
            running = o.new_stock
            o.notes.append(f"same catalogue product as farmer rows {farmer_rows} - quantities added together")
    return outcomes


# --------------------------------------------------------------------------
# Writing the updated catalogue
# --------------------------------------------------------------------------
def write_updated_catalogue(table: Table, outcomes: list[Outcome], target: Path, cfg: dict) -> int:
    wb, _ = load_workbook_any(table.path, data_only=False)  # keep formulas/styles of the original
    ws = wb[table.sheet_name]
    fill = PatternFill("solid", fgColor=cfg["update"]["highlight_color"])
    changed = 0
    for o in outcomes:
        if o.status != UPDATED:
            continue
        for fld, new in (("sale_price", o.new_sale), ("mrp", o.new_mrp), ("stock", o.new_stock)):
            if new is None:
                continue
            cell = ws.cell(row=o.row.excel_row, column=table.columns[fld])
            if cell.value != as_cell_number(new):
                changed += 1
                if cfg["update"]["highlight_changes"]:
                    cell.fill = fill
            cell.value = as_cell_number(new)
    save_workbook(wb, target)
    return changed


def write_review_csv(outcomes: list[Outcome], target: Path) -> None:
    """A ready-to-fill decisions file for the rows that need a person."""
    with open(target, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=MAPPING_FIELDS)
        writer.writeheader()
        for o in outcomes:
            if o.status not in (REVIEW, UNMATCHED):
                continue
            suggestion = o.row or (o.group.rows[0] if o.group and len(o.group.rows) == 1 else None)
            writer.writerow({
                "farmer_product_name": o.item.name,
                "action": "",
                "item_code": suggestion.item_code if suggestion else "",
                "product_id": suggestion.product_id if suggestion else "",
                "note": f"{o.status}: {o.reason}",
            })


def _looks_swapped(products: Path, farmer: Path, cfg: dict) -> bool:
    """True when the 'product' file reads as a farmer extract and the 'farmer' file as a catalogue."""
    try:
        read_table(products, cfg["columns"]["farmer"], cfg["required_columns"]["farmer"], "farmer")
        read_table(farmer, cfg["columns"]["catalogue"], cfg["required_columns"]["catalogue"], "product")
    except InputError:
        return False
    return True


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------
def run(products: Path, farmer: Path, output_dir: Path, config_path: Path | None = None,
        mappings_path: Path | None = None, stock_mode: str | None = None, dry_run: bool = False) -> RunResult:
    started = datetime.now()
    cfg = load_config(config_path)
    if stock_mode:
        cfg["update"]["stock_mode"] = stock_mode
    products, farmer, output_dir = Path(products), Path(farmer), Path(output_dir)
    if products.resolve() == farmer.resolve():
        raise InputError("The product file and the farmer file are the same file.")

    issues: list[Issue] = []
    try:
        cat_table = read_table(products, cfg["columns"]["catalogue"], cfg["required_columns"]["catalogue"], "product")
    except InputError:
        if _looks_swapped(products, farmer, cfg):
            raise InputError(
                f"The two files look swapped: '{products.name}' is a farmer extract and '{farmer.name}' is the "
                "product catalogue.",
                hint=f"Run again with --products \"{farmer}\" --farmer \"{products}\".",
                data={"swapped": True},
            ) from None
        raise
    farm_table = read_table(farmer, cfg["columns"]["farmer"], cfg["required_columns"]["farmer"], "farmer")
    for table, label in ((cat_table, "Product file"), (farm_table, "Farmer file")):
        if table.fmt == "xlsx" and table.path.suffix.lower() == ".xls":
            issues.append(Issue("Info", label, None, "", table.path.name,
                                "file is named .xls but is really an .xlsx workbook - read correctly"))
    log.info("Product file: %s (sheet '%s', header row %d)", products.name, cat_table.sheet_name, cat_table.header_row)
    log.info("Farmer file : %s (sheet '%s', header row %d)", farmer.name, farm_table.sheet_name, farm_table.header_row)

    rows = build_catalogue(cat_table, issues)
    items = build_farmer_items(farm_table, cfg["category_families"], issues)
    if not rows:
        raise InputError(f"No products found in {products.name}.")
    if not items:
        raise InputError(f"No product rows found in {farmer.name}.")

    matcher = Matcher(rows, Normalizer(cfg), cfg)
    mappings = load_mappings(mappings_path)
    used_rules = 0
    matches: list[MatchResult | None] = []
    for item in items:
        rule = find_rule(mappings, item)
        if rule is None:
            matches.append(matcher.match(item) if item.name else None)
            continue
        used_rules += 1
        if rule["action"] == "skip":
            matches.append(None)
        elif rule["action"] == "new":
            auto = matcher.match(item)
            matches.append(MatchResult("unmatched", "manual", 0.0, None, None, auto.candidates,
                                       "marked as a new product in manual_mappings.csv", normalized=auto.normalized))
        else:
            m = _manual_match(item, rule, rows, matcher)
            m.normalized = matcher.match(item).normalized
            matches.append(m)
    if mappings:
        log.info("Manual mappings: %d rule(s) loaded, %d used", len(mappings), used_rules)

    outcomes = plan(items, matches, cfg)

    updated_path = report_path = review_path = None
    cells_changed = sum(
        (o.old_sale != o.new_sale) + (o.old_mrp != o.new_mrp) + (o.old_stock != o.new_stock)
        for o in outcomes if o.status == UPDATED
    )
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        updated_path = output_dir / f"{products.stem}{cfg['output']['updated_suffix']}.xlsx"
        if updated_path.resolve() in (products.resolve(), farmer.resolve()):
            raise InputError("The output file would overwrite an input file - choose another --output-dir.")
        cells_changed = write_updated_catalogue(cat_table, outcomes, updated_path, cfg)
        review_path = output_dir / cfg["output"]["review_csv_name"]
        write_review_csv(outcomes, review_path)

    result = RunResult(
        outcomes=outcomes, issues=issues, catalogue=cat_table, farmer=farm_table, catalogue_rows=len(rows),
        cells_changed=cells_changed, settings=cfg, updated_path=updated_path, report_path=None,
        review_csv_path=review_path, started=started,
        file_hashes={products.name: _sha256(products), farmer.name: _sha256(farmer)}, matcher=matcher,
    )
    if not dry_run:
        from .report import write_report  # imported here: report.py imports this module

        report_path = output_dir / cfg["output"]["report_name"]
        write_report(result, report_path)
        result.report_path = report_path
    return result
