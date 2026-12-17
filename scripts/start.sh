#!/usr/bin/env bash
# Start the Watermark AI local backend in the foreground (Ctrl+C to stop).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "ERROR: .venv not found. Run scripts/setup.sh first." >&2
  exit 2
fi
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONNOUSERSITE=1
cd "$ROOT/backend"
exec "$PY" "$ROOT/backend/run_server.py"
