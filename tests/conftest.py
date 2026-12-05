from __future__ import annotations

import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from catalog_sync.config import load_config  # noqa: E402
from catalog_sync.excel_io import read_table  # noqa: E402
from catalog_sync.matcher import Matcher  # noqa: E402
from catalog_sync.records import FarmerItem, build_catalogue  # noqa: E402
from catalog_sync.text import Normalizer, Size, category_family, parse_unit  # noqa: E402

PRODUCTS = ROOT / "input" / "Product Details XL.xls"
FARMER = ROOT / "input" / "Farmer Extract XL.xls"

needs_inputs = pytest.mark.skipif(not (PRODUCTS.exists() and FARMER.exists()), reason="sample input files missing")


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def normalizer(cfg):
    return Normalizer(cfg)


@pytest.fixture(scope="session")
def catalogue_rows(cfg):
    if not PRODUCTS.exists():
        pytest.skip("sample product file missing")
    table = read_table(PRODUCTS, cfg["columns"]["catalogue"], cfg["required_columns"]["catalogue"], "product")
    return build_catalogue(table, [])


@pytest.fixture(scope="session")
def matcher(cfg, catalogue_rows):
    return Matcher(catalogue_rows, Normalizer(cfg), cfg)


def make_item(cfg, name, unit="kg", pack_size=1.0, category="Vegetables", delivered=1.0, sale=10.0, mrp=10.0):
    info = parse_unit(unit)
    return FarmerItem(
        excel_row=2, name=name, category=category, family=category_family(category, cfg["category_families"]),
        ordered=delivered, delivered=delivered, unit=unit, unit_info=info, pack_size=pack_size,
        pack=Size(info[0], pack_size * info[1]) if info and pack_size else None,
        cost_price=None, sale_price=sale, mrp=mrp,
    )


def write_xlsx(path: Path, rows: list[list], title_rows: int = 0) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Deliveries"
    for i in range(title_rows):
        ws.append([f"Supplier report line {i + 1}"])
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path
