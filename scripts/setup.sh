#!/usr/bin/env bash
# Create .venv, install backend dependencies and download/verify the LaMa model.
# Usage: bash scripts/setup.sh   (SKIP_MODEL=1 bash scripts/setup.sh 跳过模型下载)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "ERROR: Python 3.10+ not found. Install Python 3.12 or run with PYTHON=/path/to/python3." >&2
  exit 2
fi
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "Creating .venv ..."
  "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi
VPY="$ROOT/.venv/bin/python"
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONNOUSERSITE=1

INDEXES=("${WATERMARK_PIP_INDEX:-}" "https://mirrors.aliyun.com/pypi/simple" "https://mirrors.cloud.tencent.com/pypi/simple" "https://repo.huaweicloud.com/repository/pypi/simple" "https://pypi.org/simple")
installed=0
for idx in "${INDEXES[@]}"; do
  [ -z "$idx" ] && continue
  echo "Installing backend requirements via $idx ..."
  if "$VPY" -m pip install --disable-pip-version-check --no-input --no-warn-script-location -i "$idx" -r "$ROOT/backend/requirements-cpu.txt"; then
    installed=1
    break
  fi
  echo "That index failed; trying the next one." >&2
done
if [ "$installed" -ne 1 ]; then
  echo "ERROR: dependency installation failed. Check network or set WATERMARK_PIP_INDEX." >&2
  exit 4
fi

if [ "${SKIP_MODEL:-0}" != "1" ]; then
  echo "Downloading and verifying LaMa weights (~208 MB, first run) ..."
  "$VPY" "$ROOT/scripts/fetch_model.py" || echo "WARNING: model download incomplete. Re-run scripts/fetch-model.sh later." >&2
fi

echo
echo "Setup complete. Next:"
echo "  bash scripts/start.sh"
echo "Then open chrome://extensions or edge://extensions, enable Developer mode,"
echo "choose 'Load unpacked' and select: $ROOT/extension"
