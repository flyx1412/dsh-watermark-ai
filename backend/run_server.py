#!/usr/bin/env python3
"""Start the local Watermark AI backend using .env / environment settings."""
from __future__ import annotations

import sys

from app.config import load_settings


def main() -> int:
    try:
        import uvicorn
    except ImportError:
        print("缺少 uvicorn。请先在项目根目录运行 scripts/setup.ps1（Windows）或 scripts/setup.sh。", file=sys.stderr)
        return 2
    settings = load_settings()
    print(f"Watermark AI backend: http://{settings.host}:{settings.port}")
    print(f"  data dir : {settings.data_dir}")
    print(f"  model    : {settings.final_model_path}")
    if not settings.final_model_path.is_file():
        print("  [提示] 还没有找到 LaMa 权重。请运行 scripts/fetch-model.ps1 / scripts/fetch-model.sh；后端仍会启动，/api/health 会返回可操作的缺失提示。")
    from app.main import app as fastapi_app

    uvicorn.run(fastapi_app, host=settings.host, port=settings.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
