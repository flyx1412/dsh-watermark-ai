#!/usr/bin/env python3
"""Download and verify the LaMa ONNX inpainting weights.

The model is a port of big-lama by Samsung Research, published at
https://huggingface.co/Carve/LaMa-ONNX under Apache-2.0.  Hugging Face is not
reachable from every network, so the hf-mirror.com CDN mirror is tried first.

Usage:
    python scripts/fetch_model.py
    python scripts/fetch_model.py --workers 12
    python scripts/fetch_model.py --url https://my-mirror/lama_fp32.onnx

The download uses parallel HTTP Range requests when the server supports them
and verifies the final SHA-256 before atomically replacing the destination.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "backend" / "models" / "lama_fp32.onnx"
REPO = "Carve/LaMa-ONNX"
FILENAME = "lama_fp32.onnx"
MIRRORS = [
    f"https://hf-mirror.com/{REPO}/resolve/main/{FILENAME}",
    f"https://huggingface.co/{REPO}/resolve/main/{FILENAME}",
]
EXPECTED_SIZE = 208044816
EXPECTED_SHA256 = "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_url(url: str) -> tuple[str, int] | None:
    try:
        response = requests.head(url, allow_redirects=True, timeout=30)
        if response.status_code not in (200, 206):
            print(f"  HEAD {url} -> HTTP {response.status_code}")
            return None
        size = int(response.headers.get("content-length", "0") or 0)
        accepts_ranges = response.headers.get("accept-ranges", "").lower() == "bytes"
        print(f"  HEAD ok: {response.url.split('?')[0]} size={size} ranges={accepts_ranges}")
        return response.url, size
    except Exception as exc:  # network failures are expected for one of the mirrors
        print(f"  HEAD failed for {url}: {type(exc).__name__}: {exc}")
        return None


def download_range(url: str, start: int, end: int) -> bytes:
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            response = requests.get(
                url,
                headers={"Range": f"bytes={start}-{end}", "User-Agent": "watermark-ai-fetch-model/0.1"},
                timeout=(30, 120),
            )
            if response.status_code != 206:
                raise RuntimeError(f"server returned HTTP {response.status_code} for bytes {start}-{end}")
            data = response.content
            expected = end - start + 1
            if len(data) != expected:
                raise RuntimeError(f"short range response: got {len(data)} of {expected} bytes")
            return data
        except Exception as exc:  # retry individual chunks
            last_error = exc
            time.sleep(2 * attempt)
    raise RuntimeError(f"range {start}-{end} failed after retries: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--url", action="append", default=[], help="override mirror URL(s); may be repeated")
    parser.add_argument("--workers", type=int, default=12, help="parallel HTTP range workers (default 12)")
    parser.add_argument("--chunk-mb", type=int, default=4, help="range chunk size in MiB (default 4)")
    parser.add_argument("--force", action="store_true", help="download again even if the file is already valid")
    parser.add_argument("--resume-prefix", action="store_true", help="reuse an existing contiguous prefix")
    args = parser.parse_args()

    dest: Path = args.output.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists() and not args.force:
        if dest.stat().st_size == EXPECTED_SIZE and sha256_file(dest) == EXPECTED_SHA256:
            print(f"Model already present and verified: {dest}")
            return 0
        print(f"Existing file at {dest} is incomplete or has the wrong hash.")

    mirrors = args.url if args.url else MIRRORS
    chosen: tuple[str, str, int] | None = None
    for url in mirrors:
        print(f"Probing {url}")
        result = probe_url(url)
        if result is not None:
            chosen = (url, result[0], result[1])
            break
    if chosen is None:
        print("ERROR: no mirror is reachable. Check network/proxy, or pass --url to a reachable copy of lama_fp32.onnx.")
        print("Expected SHA-256:", EXPECTED_SHA256)
        return 2

    mirror_url, final_url, remote_size = chosen
    total = EXPECTED_SIZE
    if remote_size and remote_size != total:
        print(f"ERROR: remote size {remote_size} does not match the pinned size {total}. Refusing to download an unexpected artifact.")
        return 2

    tmp = dest.with_name(dest.name + ".download")
    start_offset = 0
    if args.resume_prefix and dest.exists() and 0 < dest.stat().st_size < total:
        start_offset = dest.stat().st_size
        print(f"Reusing contiguous prefix of {start_offset} bytes.")
        if tmp.exists():
            tmp.unlink()
        os.replace(dest, tmp)
    else:
        if tmp.exists():
            tmp.unlink()
        tmp.touch()

    chunk_bytes = max(1, args.chunk_mb) * 1024 * 1024
    ranges = [(start, min(total - 1, start + chunk_bytes - 1)) for start in range(start_offset, total, chunk_bytes)]
    print(f"Downloading {total - start_offset} bytes in {len(ranges)} ranges with {args.workers} workers...")

    # Each worker uses the stable mirror URL (it follows the short-lived signed
    # redirect itself), so a long download never depends on an expired token.
    results: dict[int, bytes] = {}
    lock = threading.Lock()
    finished = 0
    finished_bytes = 0
    started = time.time()

    def work(index: int, bounds: tuple[int, int]) -> None:
        nonlocal finished, finished_bytes
        start, end = bounds
        data = download_range(mirror_url, start, end)
        with lock:
            results[index] = data
            finished += 1
            finished_bytes += len(data)
            if finished == 1 or finished % 4 == 0 or finished == len(ranges):
                elapsed = max(0.1, time.time() - started)
                print(f"  {finished}/{len(ranges)} chunks, {finished_bytes / (1024*1024):.1f} MiB, {finished_bytes / elapsed / (1024*1024):.2f} MiB/s", flush=True)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {pool.submit(work, i, bounds): i for i, bounds in enumerate(ranges)}
            for future in concurrent.futures.as_completed(futures):
                future.result()
        with tmp.open("r+b") as out:
            out.seek(start_offset)
            for i in range(len(ranges)):
                out.write(results[i])
            out.truncate(total)
    except Exception as exc:
        print(f"Download failed: {exc}")
        print("You can retry; completed ranges are written only when the whole download succeeds.")
        return 3

    actual = sha256_file(tmp)
    if actual != EXPECTED_SHA256:
        print(f"ERROR: SHA-256 mismatch after download.\n  expected {EXPECTED_SHA256}\n  actual   {actual}")
        print(f"Left downloaded file at {tmp} for inspection.")
        return 4
    os.replace(tmp, dest)
    print(f"OK: verified {dest} ({dest.stat().st_size} bytes, sha256={actual})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
