"""Build the web app: docs/index.html, one self-contained page.

    python web/build.py

The page contains the HTML, CSS and JavaScript, the catalog_sync Python
package, config.toml, the openpyxl wheels and the sample input files. Only
Pyodide (Python for the browser) is loaded from a CDN. Run this script after
changing catalog_sync/, config.toml or web/; tests/test_web.py fails when
docs/index.html is out of date.
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
TARGET = ROOT / "docs" / "index.html"
PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/"
SAMPLES = {
    "products": ROOT / "input" / "Product Details XL.xls",
    "farmer": ROOT / "input" / "Farmer Extract XL.xls",
}


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def build() -> str:
    sys.path.insert(0, str(ROOT))
    from catalog_sync import __version__

    bundle = {
        "python": {f"catalog_sync/{p.name}": p.read_text(encoding="utf-8")
                   for p in sorted((ROOT / "catalog_sync").glob("*.py"))},
        "config": (ROOT / "config.toml").read_text(encoding="utf-8"),
        "wheels": {p.name: _b64(p) for p in sorted((WEB / "vendor").glob("*.whl"))},
        "samples": {kind: {"name": path.name, "data": _b64(path)} for kind, path in SAMPLES.items()},
    }
    values = {
        "CSS": (WEB / "style.css").read_text(encoding="utf-8"),
        "APP_JS": (WEB / "app.js").read_text(encoding="utf-8"),
        "WORKER_JS": (WEB / "worker.js").read_text(encoding="utf-8"),
        # "</" must not appear inside a <script> block
        "BUNDLE": json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"),
        "VERSION": __version__,
        "PYODIDE_URL": PYODIDE_URL,
    }
    for key in ("CSS", "APP_JS", "WORKER_JS"):
        if re.search(r"</(script|style)", values[key], re.IGNORECASE):
            raise SystemExit(f"web/{key}: must not contain a closing </script> or </style> tag")
    template = (WEB / "index.html").read_text(encoding="utf-8")
    missing = [k for k in values if "{{" + k + "}}" not in template]
    if missing:
        raise SystemExit(f"web/index.html is missing placeholders: {missing}")
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: values[m.group(1)], template)


def main() -> None:
    html = build()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(html, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(html.encode('utf-8')) // 1024} KB)")


if __name__ == "__main__":
    main()
