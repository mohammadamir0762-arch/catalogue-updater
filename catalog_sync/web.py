"""JSON interface for the web app (docs/index.html).

The website runs this same package inside the browser with Pyodide, so the
website and the command line always give identical results. The command line
does not use this module.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_config
from .errors import InputError
from .excel_io import read_table
from .fuzzy import BACKEND
from .matcher import Candidate, Matcher, MatchResult, ProductGroup, pack_compatible
from .pipeline import REVIEW, SKIPPED, UNMATCHED, UPDATED, Outcome, RunResult, _plan_one, run
from .records import CatalogueRow, FarmerItem, build_catalogue
from .text import Normalizer, Size, category_family, parse_unit, size_from_text

_catalogue: dict[str, Any] = {}  # matcher of the last loaded catalogue, for try_name_json()


def _num(value: Any) -> int | float | None:
    if value is None:
        return None
    value = float(value)
    return int(value) if value.is_integer() else round(value, 4)


Preview = Callable[[CatalogueRow], "dict[str, Any] | None"]


def _variant(r: CatalogueRow, pack: Size | None = None, tolerance: float = 0.1,
             preview: Preview | None = None) -> dict[str, Any]:
    return {
        "row": r.excel_row, "item_code": r.item_code, "product_id": r.product_id, "name": r.name,
        "variant": r.variant_label, "size": r.size_label, "sale": _num(r.sale_price), "mrp": _num(r.mrp),
        "stock": _num(r.stock), "category": " / ".join(x for x in (r.category, r.subcategory) if x),
        "fits": pack_compatible(pack, r, tolerance),  # True / False / None (cannot compare)
        "preview": preview(r) if preview else None,
    }


def _group(g: ProductGroup | None, pack: Size | None = None, tolerance: float = 0.1,
           preview: Preview | None = None) -> dict[str, Any] | None:
    if g is None:
        return None
    return {"name": g.name, "category": g.category,
            "variants": [_variant(r, pack, tolerance, preview) for r in g.rows]}


def _candidate(c: Candidate, pack: Size | None = None, tolerance: float = 0.1,
               preview: Preview | None = None) -> dict[str, Any]:
    return {"score": _num(c.score), "alias": c.alias, "penalties": c.penalties,
            **_group(c.group, pack, tolerance, preview)}


def _previewer(o: Outcome, cfg: dict) -> Preview | None:
    """What choosing a catalogue row would write, for the options of a review / new-product card.
    Uses the same planning code as a real run, so the preview and the result always agree."""
    if o.status not in (REVIEW, UNMATCHED):
        return None

    def preview(row: CatalogueRow) -> dict[str, Any]:
        p = _plan_one(o.item, MatchResult("matched", "manual", 100.0, None, row, []), cfg)
        return {"sale": _num(p.new_sale), "mrp": _num(p.new_mrp), "stock_added": _num(p.stock_added),
                "new_stock": _num(p.new_stock), "problem": p.reason if p.status == REVIEW else "",
                "notes": p.notes}

    return preview


def _outcome(o: Outcome, top_n: int, tol: float, cfg: dict | None = None) -> dict[str, Any]:
    it, m = o.item, o.match
    preview = _previewer(o, cfg) if cfg else None
    return {
        "farmer_row": it.excel_row, "name": it.name, "category": it.category,
        "delivered": _num(it.delivered), "unit": it.unit, "pack_size": _num(it.pack_size),
        "pack": str(it.pack) if it.pack else "", "cost": _num(it.cost_price),
        "sale": _num(it.sale_price), "mrp": _num(it.mrp),
        "status": o.status, "method": o.method, "score": _num(o.score), "reason": o.reason, "notes": o.notes,
        "normalized": m.normalized if m else "",
        "target": _variant(o.row, it.pack, tol, preview) if o.row else None,
        "group": _group(o.group, it.pack, tol, preview),
        "candidates": [_candidate(c, it.pack, tol, preview) for c in (m.candidates[:top_n] if m else [])],
        "old_sale": _num(o.old_sale), "new_sale": _num(o.new_sale),
        "old_mrp": _num(o.old_mrp), "new_mrp": _num(o.new_mrp),
        "old_stock": _num(o.old_stock), "stock_added": _num(o.stock_added), "new_stock": _num(o.new_stock),
    }


def result_to_dict(res: RunResult) -> dict[str, Any]:
    cfg = res.settings
    top_n = cfg["matching"]["top_candidates"]

    def columns(table) -> dict[str, str]:
        return {fld: str(table.headers.get(col, "")) for fld, col in table.columns.items()}

    return {
        "version": __version__,
        "engine": BACKEND,
        "summary": {
            "updated": res.count(UPDATED), "review": res.count(REVIEW), "unmatched": res.count(UNMATCHED),
            "skipped": res.count(SKIPPED), "cells_changed": res.cells_changed, "issues": len(res.issues),
            "catalogue_rows": res.catalogue_rows, "farmer_rows": len(res.outcomes),
            "product_file": res.catalogue.path.name, "product_sheet": res.catalogue.sheet_name,
            "product_header_row": res.catalogue.header_row,
            "farmer_file": res.farmer.path.name, "farmer_sheet": res.farmer.sheet_name,
            "farmer_header_row": res.farmer.header_row,
        },
        "settings": {
            "stock_mode": cfg["update"]["stock_mode"],
            "max_price_change_pct": _num(cfg["update"]["max_price_change_pct"]),
            "auto_accept_score": _num(cfg["matching"]["auto_accept_score"]),
            "review_score": _num(cfg["matching"]["review_score"]),
            "min_margin": _num(cfg["matching"]["min_margin"]),
        },
        "columns": {"product": columns(res.catalogue), "farmer": columns(res.farmer)},
        "outcomes": [_outcome(o, top_n, cfg["matching"]["pack_size_tolerance"], cfg) for o in res.outcomes],
        "issues": [
            {"severity": i.severity, "file": i.source, "row": i.row, "column": i.column,
             "value": "" if i.value is None else str(_num(i.value) if isinstance(i.value, (int, float))
                                                     and not isinstance(i.value, bool) else i.value),
             "message": i.message}
            for i in res.issues
        ],
        "files": {
            "updated": str(res.updated_path) if res.updated_path else None,
            "report": str(res.report_path) if res.report_path else None,
            "review_csv": str(res.review_csv_path) if res.review_csv_path else None,
        },
    }


def _error(exc: Exception) -> str:
    if isinstance(exc, InputError):  # the page shows its own fix instead of the command-line hint
        return json.dumps({"ok": False, "error": exc.message, **exc.data})
    return json.dumps({"ok": False, "error": f"Unexpected error: {exc}", "detail": traceback.format_exc()})


KEEP_CURRENT = "__keep__"  # column picker choice: the farmer file has no such column


def _settings_toml(max_price_change_pct: Any, columns: dict[str, dict[str, str]]) -> str:
    """Settings chosen in the page, as a config file merged over config.toml."""
    lines = []
    if max_price_change_pct is not None:
        lines += ["[update]", f"max_price_change_pct = {_num(max_price_change_pct)}"]
    base = load_config()
    defaults, keep = base["columns"], []
    for side, chosen in (columns or {}).items():
        if side not in defaults or not chosen:
            continue
        lines.append(f"[columns.{side}]")
        for fld, header in chosen.items():
            if side == "farmer" and fld in ("sale_price", "mrp") and header == KEEP_CURRENT:
                keep.append(fld)  # the farmer file has no such column: keep the catalogue values
            elif fld in defaults[side] and str(header).strip():  # the chosen header first, then the usual names
                lines.append(f"{fld} = {json.dumps([str(header).strip(), *defaults[side][fld]], ensure_ascii=False)}")
    if keep:
        required = [f for f in base["required_columns"]["farmer"] if f not in keep]
        lines += ["[required_columns]", f"farmer = {json.dumps(required)}"]
    return "\n".join(lines) + "\n"


def run_json(products: str, farmer: str, work_dir: str, mappings_csv: str = "", stock_mode: str = "packs",
             max_price_change_pct: float | None = None, columns_json: str = "") -> str:
    """Run the full update; outputs go to <work_dir>/output. Returns JSON.

    columns_json: columns picked in the page, e.g. {"farmer": {"delivered": "Qty In"}}.
    """
    try:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
        config_path = mappings_path = None
        columns = json.loads(columns_json) if columns_json else {}
        if max_price_change_pct is not None or columns:
            config_path = work / "settings.toml"
            config_path.write_text(_settings_toml(max_price_change_pct, columns), encoding="utf-8")
        if mappings_csv and mappings_csv.strip():
            mappings_path = work / "manual_mappings.csv"
            mappings_path.write_text(mappings_csv, encoding="utf-8")
        res = run(Path(products), Path(farmer), work / "output", config_path, mappings_path, stock_mode)
        _catalogue.update(matcher=res.matcher, cfg=res.settings,
                          outcomes={o.item.excel_row: o for o in res.outcomes})
        return json.dumps({"ok": True, **result_to_dict(res)})
    except Exception as exc:  # shown to the user in the page
        return _error(exc)


def load_catalogue_json(products: str, columns_json: str = "") -> str:
    """Load only the product file, so names can be tried before a full run."""
    try:
        cfg = load_config()
        for fld, header in (json.loads(columns_json) if columns_json else {}).get("catalogue", {}).items():
            if fld in cfg["columns"]["catalogue"] and str(header).strip():
                cfg["columns"]["catalogue"][fld] = [str(header).strip(), *cfg["columns"]["catalogue"][fld]]
        table = read_table(Path(products), cfg["columns"]["catalogue"], cfg["required_columns"]["catalogue"],
                           "product")
        rows = build_catalogue(table, [])
        if not rows:
            raise InputError(f"No products found in {Path(products).name}.")
        matcher = Matcher(rows, Normalizer(cfg), cfg)
        _catalogue.update(matcher=matcher, cfg=cfg, outcomes={})
        return json.dumps({"ok": True, "rows": len(rows), "products": len(matcher.groups)})
    except Exception as exc:
        return _error(exc)


def try_name_json(name: str, unit: str = "", pack_size: float | None = None, category: str = "") -> str:
    """Match one product name against the loaded catalogue and explain the result."""
    matcher: Matcher | None = _catalogue.get("matcher")
    if matcher is None:
        return json.dumps({"ok": False, "error": "Load a product file first."})
    try:
        cfg = _catalogue["cfg"]
        info = parse_unit(unit) if unit else None
        pack = Size(info[0], float(pack_size) * info[1]) if info and pack_size else None
        if pack is None and size_from_text(name):  # 'Capsicum Yellow 500g'
            pack = size_from_text(name)
            info = (pack.family, {"mass": 1000.0, "volume": 1000.0}.get(pack.family, 1.0))
            unit, pack_size = {"mass": "kg", "volume": "L"}.get(pack.family, pack.family), pack.value / info[1]
        item = FarmerItem(0, name, category, category_family(category, cfg["category_families"]), None, None,
                          unit, info, _num(pack_size), pack, None, None, None)
        m = matcher.match(item)
        tol = cfg["matching"]["pack_size_tolerance"]
        return json.dumps({
            "ok": True, "status": m.status, "method": m.method, "score": _num(m.score), "reason": m.reason,
            "notes": m.notes, "normalized": m.normalized, "pack": str(pack) if pack else "",
            "target": _variant(m.row, pack, tol) if m.row else None, "group": _group(m.group, pack, tol),
            "candidates": [_candidate(c, pack, tol) for c in m.candidates[:5]],
        })
    except Exception as exc:
        return _error(exc)


def search_json(query: str, farmer_row: int = 0) -> str:
    """Search the catalogue of the last run for a review / new-product row, with a preview of each choice."""
    matcher: Matcher | None = _catalogue.get("matcher")
    if matcher is None:
        return json.dumps({"ok": False, "error": "Run an update first."})
    try:
        cfg = _catalogue["cfg"]
        tol = cfg["matching"]["pack_size_tolerance"]
        outcome = _catalogue.get("outcomes", {}).get(int(farmer_row or 0))
        probe = FarmerItem(0, query, "", None, None, None, "", None, None, None, None, None, None)
        found = matcher.match(probe).candidates[:6]
        pack = outcome.item.pack if outcome else None
        preview = _previewer(outcome, cfg) if outcome else None
        return json.dumps({"ok": True, "results": [_candidate(c, pack, tol, preview) for c in found]})
    except Exception as exc:
        return _error(exc)
