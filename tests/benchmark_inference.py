#!/usr/bin/env python3
"""Benchmark LaMa inference for the image_text fixture on CPU or GPU.

Usage (from project root):
    .venv\\Scripts\\python.exe tests\\benchmark_inference.py --device auto --runs 3
    .venv\\Scripts\\python.exe tests\\benchmark_inference.py --device cpu --runs 3

The script prints the actual ONNX Runtime providers chosen by the engine and
writes a JSON record.  It is a warm-run latency benchmark, not a sustained
throughput benchmark.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=["auto", "cpu", "cuda", "gpu", "dml"], default="auto")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path, default=ROOT / "tests" / "results" / "benchmark-inference.json")
    args = parser.parse_args()
    os.environ["WATERMARK_DEVICE"] = args.device
    from app.config import load_settings
    from app.inpaint import LaMaEngine

    fixtures = ROOT / "tests" / "fixtures"
    rgb = np.asarray(Image.open(fixtures / "image_text.png").convert("RGB"))
    mask = np.asarray(Image.open(fixtures / "image_text_mask.png").convert("L")) > 127
    settings = load_settings()
    engine = LaMaEngine(settings)
    load_started = time.perf_counter()
    engine.load()
    load_seconds = time.perf_counter() - load_started
    status = engine.status()
    # Warm-up (CUDA graph capture / memory arena growth / disk cache) is excluded.
    engine.inpaint(rgb, mask, dilate=2)
    times = []
    for _ in range(max(1, args.runs)):
        started = time.perf_counter()
        _out, _info = engine.inpaint(rgb, mask, dilate=2)
        times.append(round(time.perf_counter() - started, 4))
    record = {
        "fixture": "image_text (960x540, ROI inference at 512x512)",
        "requestedDevice": args.device,
        "providers": status.get("providers"),
        "availableProviders": status.get("availableProviders"),
        "accelerator": status.get("accelerator"),
        "onnxruntime": status.get("onnxruntime"),
        "modelLoadWarmupSeconds": round(load_seconds, 3),
        "runs": args.runs,
        "inferenceSeconds": times,
        "meanSeconds": round(statistics.mean(times), 4),
        "minSeconds": min(times),
        "maxSeconds": max(times),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
