"""Command line: python -m catalog_sync [options]"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT
from .errors import InputError
from .pipeline import REVIEW, SKIPPED, UNMATCHED, UPDATED, RunResult, run
from .text import fmt_num

EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls", ".csv"}


def _find_input(folder: Path, keyword: str, exclude: Path | None = None) -> Path:
    """Pick the one file in input/ whose name contains the keyword."""
    if not folder.is_dir():
        raise InputError(f"Input folder not found: {folder}. Pass --products and --farmer.")
    hits = [p for p in sorted(folder.iterdir())
            if p.suffix.lower() in EXCEL_SUFFIXES and keyword in p.name.lower() and not p.name.startswith("~$")
            and p != exclude]
    if len(hits) != 1:
        found = ", ".join(p.name for p in hits) or "none"
        raise InputError(f"Expected exactly one file with '{keyword}' in its name in {folder} (found: {found}). "
                         f"Pass the file explicitly with --{'farmer' if keyword == 'farmer' else 'products'}.")
    return hits[0]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="catalog_sync",
        description="Update the product catalogue (Sale Price, MRP, Stock) from a farmer delivery extract.",
    )
    p.add_argument("--products", type=Path, help="product catalogue file (default: input/*product*)")
    p.add_argument("--farmer", type=Path, help="farmer extract file (default: input/*farmer*)")
    p.add_argument("--input-dir", type=Path, default=PROJECT_ROOT / "input", help="where to look for the files")
    p.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "output", help="where to write results")
    p.add_argument("--config", type=Path, help="extra config.toml with your own settings")
    p.add_argument("--mappings", type=Path, default=PROJECT_ROOT / "manual_mappings.csv",
                   help="manual decisions for review items (default: manual_mappings.csv)")
    p.add_argument("--stock-mode", choices=["packs", "raw"], help="override update.stock_mode from config")
    p.add_argument("--dry-run", action="store_true", help="match and report on screen only, write nothing")
    p.add_argument("-v", "--verbose", action="store_true", help="show more detail")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def _print_result(res: RunResult) -> None:
    w = 22
    print()
    print(f"{'Farmer product':<{w}} {'Result':<16} {'Catalogue product (row)':<46} Change")
    print("-" * 120)
    for o in res.outcomes:
        name = (o.item.name or "(blank)")[:w]
        if o.status == UPDATED:
            target = f"{o.row.name[:30]} {o.row.variant_label[:8]} (r{o.row.excel_row})"
            change = (f"price {fmt_num(o.old_sale)}->{fmt_num(o.new_sale)}, mrp {fmt_num(o.old_mrp)}->"
                      f"{fmt_num(o.new_mrp)}, stock {fmt_num(o.old_stock)}+{fmt_num(o.stock_added)}="
                      f"{fmt_num(o.new_stock)}")
        else:
            target = o.group.name[:44] if o.group else "-"
            change = o.reason
        print(f"{name:<{w}} {o.status:<16} {target:<46} {change}")
    print("-" * 120)
    print(f"Updated: {res.count(UPDATED)}   Manual review: {res.count(REVIEW)}   "
          f"Unmatched/new: {res.count(UNMATCHED)}   Skipped: {res.count(SKIPPED)}   "
          f"Cells changed: {res.cells_changed}   Data issues: {len(res.issues)}")
    if res.updated_path:
        print("\nOutput files:")
        for path in (res.updated_path, res.report_path, res.review_csv_path):
            print(f"  {path}")
    else:
        print("\nDry run - no files written.")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    try:
        products = args.products or _find_input(args.input_dir, "product")
        farmer = args.farmer or _find_input(args.input_dir, "farmer", exclude=products)
        res = run(products, farmer, args.output_dir, args.config, args.mappings, args.stock_mode, args.dry_run)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    _print_result(res)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
