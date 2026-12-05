#!/usr/bin/env bash
# One-command run (macOS / Linux). Creates a local virtual environment on first use.
#   ./run.sh                      -> uses input/*product* and input/*farmer*
#   ./run.sh --dry-run            -> show results, write nothing
#   ./run.sh --farmer path.xlsx   -> any option of: python -m catalog_sync --help
#   ./run.sh web                  -> open the web app (docs/index.html) in the browser
set -euo pipefail
cd "$(dirname "$0")"
if [ "${1:-}" = "web" ]; then
  port="${2:-8765}"
  echo "Web app: http://localhost:$port   (press Ctrl+C to stop)"
  (sleep 1; open "http://localhost:$port/" 2>/dev/null || xdg-open "http://localhost:$port/" 2>/dev/null || true) &
  exec python3 -m http.server "$port" --bind 127.0.0.1 --directory docs
fi
if [ ! -x .venv/bin/python ]; then
  echo "First run: creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet -r requirements.txt
fi
exec .venv/bin/python -m catalog_sync "$@"
