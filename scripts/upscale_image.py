#!/usr/bin/env python3
"""Optional 4x anime/illustration upscaler using Real-ESRGAN (ONNX Runtime).

This is an offline helper, separate from the browser extension's inpainting
job.  It is intended for finishing a watermark-removed anime image.  The model
is a fully-convolutional RRDBNet anime 6-block port; process large images in
overlapping tiles and blend the overlap so no tile seams remain.

Example (from the project root, on the current machine with CUDA):
    .venv\\Scripts\\python.exe scripts\\upscale_image.py ^
        --input outputs\\watermark_removed_1024x1536.png ^
        --output outputs\\watermark_removed_4x_4096x6144.png ^
        --jpeg outputs\\watermark_removed_4x_4096x6144.jpg

Model (downloaded separately; not in git):
    backend/models/RealESRGAN_x4plus_anime_6B.onnx
    Source: https://hf-mirror.com/deepghs/imgutils-models/resolve/main/real_esrgan/RealESRGAN_x4plus_anime_6B.onnx
    Original Real-ESRGAN (BSD-3-Clause): https://github.com/xinntao/Real-ESRGAN
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT / "backend" / "models" / "RealESRGAN_x4plus_anime_6B.onnx"
SCALE = 4


def _axis_starts(dim: int, tile: int, overlap: int) -> list[int]:
    if dim < tile:
        raise ValueError(f"image dimension {dim} is smaller than tile {tile}; use a smaller --tile")
    stride = tile - overlap
    if stride <= 0:
        raise ValueError("--overlap must be smaller than --tile")
    starts = list(range(0, dim - tile + 1, stride))
    if starts[-1] != dim - tile:
        starts.append(dim - tile)
    return starts


def _axis_weights(starts: list[int], tile: int, scale: int) -> list[np.ndarray]:
    """Linear complementary ramps over every overlap; weights sum to 1 in 1D."""
    tile_out = tile * scale
    weights: list[np.ndarray] = []
    for index, start in enumerate(starts):
        weight = np.ones(tile_out, dtype=np.float32)
        if index > 0:
            overlap = (starts[index - 1] + tile - start) * scale
            if overlap > 0:
                weight[:overlap] = (np.arange(overlap, dtype=np.float32) + 0.5) / overlap
        if index < len(starts) - 1:
            overlap = (start + tile - starts[index + 1]) * scale
            if overlap > 0:
                weight[-overlap:] = (overlap - np.arange(overlap, dtype=np.float32) - 0.5) / overlap
        weights.append(weight)
    return weights


def upscale(
    input_path: Path,
    output_path: Path,
    *,
    model_path: Path = DEFAULT_MODEL,
    device: str = "auto",
    tile: int = 256,
    overlap: int = 64,
    pad: int = 48,
    jpeg_path: Path | None = None,
    jpeg_quality: int = 95,
) -> dict:
    """Upscale ``input_path`` 4x with Real-ESRGAN and write PNG (+ optional JPEG)."""
    if tile <= 0 or tile % 2 or overlap < 0 or overlap >= tile or pad < 0:
        raise ValueError("tile must be a positive even number; 0 <= overlap < tile; pad >= 0")
    if overlap % 2:
        raise ValueError("overlap must be even so its 4x boundary is well-defined")
    if not model_path.is_file():
        raise FileNotFoundError(
            f"Real-ESRGAN model not found: {model_path}. See scripts/upscale_image.py docstring for its source URL."
        )

    # Make pip-installed CUDA 13 DLLs visible before importing onnxruntime.
    sys.path.insert(0, str(ROOT / "backend"))
    from app.inpaint import _prepare_gpu_dll_paths  # noqa: PLC0415

    _prepare_gpu_dll_paths()
    import onnxruntime as ort  # type: ignore  # noqa: PLC0415

    image = np.asarray(Image.open(input_path).convert("RGB"))
    height, width = image.shape[:2]
    starts_x = _axis_starts(width, tile, overlap)
    starts_y = _axis_starts(height, tile, overlap)
    weights_x = _axis_weights(starts_x, tile, SCALE)
    weights_y = _axis_weights(starts_y, tile, SCALE)

    available = list(ort.get_available_providers())
    if device == "cpu":
        providers = ["CPUExecutionProvider"]
    else:
        providers = [name for name in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider") if name in available]
        if device in ("cuda", "dml") and f"{'CUDA' if device == 'cuda' else 'Dml'}ExecutionProvider" not in providers:
            raise RuntimeError(f"requested provider {device} is not available: {available}")
    if not providers:
        providers = ["CPUExecutionProvider"]

    session_options = ort.SessionOptions()
    session_options.log_severity_level = 3
    session = ort.InferenceSession(str(model_path), sess_options=session_options, providers=providers)
    actual_providers = list(session.get_providers())
    input_name = session.get_inputs()[0].name

    # Real image context at tile boundaries, with reflection at the outer image edges.
    if pad:
        padded = np.pad(image, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")
    else:
        padded = image
    out_w, out_h = width * SCALE, height * SCALE
    accumulator = np.zeros((out_h, out_w, 3), dtype=np.float32)
    weight_sum = np.zeros((out_h, out_w), dtype=np.float32)
    total = len(starts_x) * len(starts_y)
    started = time.perf_counter()
    done = 0
    for iy, y0 in enumerate(starts_y):
        for ix, x0 in enumerate(starts_x):
            patch = padded[y0:y0 + tile + 2 * pad, x0:x0 + tile + 2 * pad]
            inp = np.ascontiguousarray(patch.transpose(2, 0, 1)).astype(np.float32)[None] / 255.0
            pred = session.run(None, {input_name: inp})[0][0].transpose(1, 2, 0)
            pred = pred[pad * SCALE:(pad + tile) * SCALE, pad * SCALE:(pad + tile) * SCALE]
            pred = np.clip(np.nan_to_num(pred, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0) * 255.0
            weight = weights_y[iy][:, None] * weights_x[ix][None, :]
            region = accumulator[y0 * SCALE:(y0 + tile) * SCALE, x0 * SCALE:(x0 + tile) * SCALE]
            region += pred * weight[..., None]
            weight_sum[y0 * SCALE:(y0 + tile) * SCALE, x0 * SCALE:(x0 + tile) * SCALE] += weight
            done += 1
            if done % 4 == 0 or done == total:
                print(f"  tile {done}/{total} ({time.perf_counter() - started:.1f}s)", flush=True)

    accumulator /= np.maximum(weight_sum[..., None], 1e-6)
    result = np.clip(accumulator + 0.5, 0, 255).astype(np.uint8)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(result).save(output_path)
    if jpeg_path is not None:
        jpeg_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(result).save(jpeg_path, quality=jpeg_quality, subsampling=0, optimize=True)

    record = {
        "input": str(input_path),
        "output": str(output_path),
        "jpeg": str(jpeg_path) if jpeg_path else None,
        "inputSize": [width, height],
        "outputSize": [out_w, out_h],
        "scale": SCALE,
        "model": model_path.name,
        "deviceRequested": device,
        "providers": actual_providers,
        "tile": tile,
        "overlap": overlap,
        "contextPad": pad,
        "tiles": total,
        "seconds": round(time.perf_counter() - started, 2),
    }
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="Optional Real-ESRGAN 4x anime upscaler (ONNX Runtime).")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jpeg", type=Path, default=None)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda", "dml"], default="auto")
    parser.add_argument("--tile", type=int, default=256)
    parser.add_argument("--overlap", type=int, default=64)
    parser.add_argument("--pad", type=int, default=48)
    parser.add_argument("--jpeg-quality", type=int, default=95)
    args = parser.parse_args()
    try:
        upscale(
            args.input, args.output, model_path=args.model, device=args.device,
            tile=args.tile, overlap=args.overlap, pad=args.pad,
            jpeg_path=args.jpeg, jpeg_quality=args.jpeg_quality,
        )
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
