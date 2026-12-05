"""Load and validate config.toml."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

from .errors import InputError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - Python 3.10
    import tomli as tomllib

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.toml"


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read(path: Path) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"Config file {path} is not valid TOML: {exc}") from exc


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Read the default config.toml, then merge a user config on top (if given)."""
    if not DEFAULT_CONFIG.exists():
        raise InputError(f"Default configuration not found: {DEFAULT_CONFIG}")
    cfg = _read(DEFAULT_CONFIG)
    if path:
        user = Path(path)
        if not user.exists():
            raise InputError(f"Config file not found: {user}")
        if user.resolve() != DEFAULT_CONFIG.resolve():
            cfg = _deep_merge(cfg, _read(user))
    _validate(cfg)
    return cfg


def _validate(cfg: dict) -> None:
    m, u = cfg["matching"], cfg["update"]
    if not 0 <= m["review_score"] <= m["auto_accept_score"] <= 100:
        raise InputError("config: need 0 <= review_score <= auto_accept_score <= 100")
    if u["stock_mode"] not in ("packs", "raw"):
        raise InputError("config: update.stock_mode must be 'packs' or 'raw'")
    if m["pack_size_tolerance"] < 0 or u["max_price_change_pct"] < 0:
        raise InputError("config: tolerances must not be negative")
    for side in ("catalogue", "farmer"):
        missing = [f for f in cfg["required_columns"][side] if f not in cfg["columns"][side]]
        if missing:
            raise InputError(f"config: required {side} column(s) {missing} have no aliases")
