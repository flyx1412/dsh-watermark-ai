#!/usr/bin/env bash
# Download and verify the pinned LaMa ONNX weights.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "ERROR: .venv not found. Run scripts/setup.sh first (or run scripts/fetch_model.py with a Python that has requests)." >&2
  exit 2
fi
PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$PY" "$ROOT/scripts/fetch_model.py" "$@"
