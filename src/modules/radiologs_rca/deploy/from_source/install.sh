#!/bin/sh
# Linux and macOS, without the executable: creates .venv with Python 3.15 (the version of DT-Analyzer) and the packages.
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PY=${PYTHON:-python3.15}
command -v "$PY" >/dev/null 2>&1 || { echo "Python 3.15 not found (set PYTHON=/path/to/python3.15)."; exit 1; }
[ -x "$ROOT/.venv/bin/python" ] || "$PY" -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/python" -m pip install -r "$ROOT/radiologs_rca/requirements.txt" -r "$ROOT/radiologs_rca_runner/requirements.txt"
"$ROOT/.venv/bin/python" "$ROOT/radiologs_rca_runner/radiologs_rca_run.py" --check || true
echo "Installed. Window: .venv/bin/python radiologs_rca_runner/radiologs_rca_app.py   Command line: .venv/bin/python radiologs_rca_runner/radiologs_rca_run.py --once"
