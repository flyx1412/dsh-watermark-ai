#!/usr/bin/env python3
"""End-to-end acceptance tests for Watermark AI (local backend + real LaMa model).

Usage (from project root, with .venv active or using .venv python):
    .venv\\Scripts\\python.exe tests\\run_acceptance.py
    .venv\\Scripts\\python.exe tests\\run_acceptance.py --scenarios image_text,image_logo,image_translucent,video_dynamic,image_translucent_auto,video_dynamic_enhanced
    .venv\\Scripts\\python.exe tests\\run_acceptance.py --base-url http://127.0.0.1:8765   # reuse a running backend

The script starts its own backend on a free localhost port unless --base-url is given.
It uses only synthetic fixtures made by tests/make_fixtures.py.
All numbers in tests/results/acceptance-report.json are measured from actual outputs.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import platform
import socket
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = ROOT / "tests" / "fixtures"
RESULTS_DIR = ROOT / "tests" / "results"
sys.path.insert(0, str(ROOT / "backend"))

from app.media import RawVideoReader, ffmpeg_exe, ffmpeg_info, ffmpeg_version  # noqa: E402


# ---------------------------------------------------------------------------
# helpers


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def b64_mask(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def iou_boxes(a: dict, b: dict) -> float:
    ax0, ay0, ax1, ay1 = a["x"], a["y"], a["x"] + a["w"], a["y"] + a["h"]
    bx0, by0, bx1, by1 = b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]
    ix0, iy0, ix1, iy1 = max(ax0, bx0), max(ay0, by0), min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    return inter / float((ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter)


def mask_coverage(candidate: dict, mask_image: Image.Image) -> float:
    """Fraction of a candidate box that lies inside the ground-truth watermark mask."""
    x0 = max(0, int(candidate["x"])); y0 = max(0, int(candidate["y"]))
    x1 = min(mask_image.width, int(candidate["x"] + candidate["w"]))
    y1 = min(mask_image.height, int(candidate["y"] + candidate["h"]))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    arr = np.asarray(mask_image.convert("L"))[y0:y1, x0:x1] > 127
    return float(arr.mean())


def psnr(a: np.ndarray, b: np.ndarray) -> float | None:
    diff = a.astype(np.float64) - b.astype(np.float64)
    mse = float(np.mean(diff * diff))
    if mse == 0.0:
        return None  # identical (infinite PSNR)
    return round(20.0 * math.log10(255.0 / math.sqrt(mse)), 3)


def mae(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32))))


def dilate_mask(mask_bool: np.ndarray, iterations: int = 2) -> np.ndarray:
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    return cv2.dilate(mask_bool.astype(np.uint8), kernel, iterations=iterations) > 0


class Api:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"X-Watermark-Client": "watermark-ai-extension"})

    def request(self, method: str, path: str, **kwargs):
        kwargs.setdefault("timeout", 60)
        response = self.session.request(method, self.base + path, **kwargs)
        try:
            data = response.json()
        except Exception:
            data = response.text
        return response.status_code, data

    def expect_ok(self, method: str, path: str, **kwargs):
        status, data = self.request(method, path, **kwargs)
        if status >= 400:
            raise RuntimeError(f"{method} {path} -> HTTP {status}: {data}")
        return data

    def upload(self, path: Path) -> dict:
        import mimetypes

        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() == ".webp":
            mime = "image/webp"
        with path.open("rb") as handle:
            data = self.expect_ok("POST", "/api/assets", files={"file": (path.name, handle, mime)})
        return data["asset"]

    def poll_job(self, job_id: str, timeout: float = 300.0, tick: float = 0.4) -> tuple[dict, list[dict]]:
        deadline = time.time() + timeout
        history: list[dict] = []
        last_key = None
        while time.time() < deadline:
            status, job = self.request("GET", f"/api/jobs/{job_id}")
            if status != 200:
                raise RuntimeError(f"GET job -> HTTP {status}: {job}")
            key = (job["status"], round(job["progress"], 2), job["message"])
            if key != last_key:
                history.append({"t": round(time.time(), 3), "status": job["status"], "progress": job["progress"], "message": job["message"]})
                last_key = key
            if job["status"] in ("done", "error", "cancelled"):
                return job, history
            time.sleep(tick)
        raise TimeoutError(f"job {job_id} did not finish within {timeout}s; last={history[-1] if history else None}")

    def download_bytes(self, url_or_path: str) -> bytes:
        url = url_or_path if url_or_path.startswith("http") else self.base + url_or_path
        response = self.session.get(url, timeout=120)
        response.raise_for_status()
        return response.content


# ---------------------------------------------------------------------------
# image scenario evaluator


def run_image_scenario(api: Api, name: str, fx: dict, results: dict, report: dict) -> dict:
    print(f"\n=== {name}: {fx['scenario']} ===", flush=True)
    asset = api.upload(Path(fx["input"]))
    report["upload"] = asset
    assert asset["kind"] == "image" and asset["width"] == fx["width"] and asset["height"] == fx["height"]

    detection_status, detection = api.request("POST", f"/api/assets/{asset['id']}/detect", json={})
    assert detection_status == 200, detection
    mask_image = Image.open(fx["mask"])
    text_candidates = [c for c in detection.get("candidates", []) if c["label"] == "text"]
    coverage = [mask_coverage(c["box"], mask_image) for c in detection.get("candidates", [])]
    report["detection"] = {
        "count": detection.get("count", 0),
        "textCandidates": [{"text": c.get("text"), "confidence": c.get("confidence"), "box": c.get("box")} for c in text_candidates],
        "bestGroundTruthMaskCoverage": round(max(coverage) if coverage else 0.0, 3),
        "labels": sorted({c["label"] for c in detection.get("candidates", [])}),
    }
    print("  detection:", report["detection"]["count"], "candidates;", "texts:", [(c.get("text"), c.get("confidence")) for c in text_candidates], "bestMaskCoverage=", report["detection"]["bestGroundTruthMaskCoverage"], flush=True)

    payload = {
        "kind": "image", "assetId": asset["id"], "attestation": True,
        "maskDataUrl": b64_mask(Path(fx["mask"])), "dilate": 2,
    }
    payload_path = results / f"{name}_request.json"
    # Do not persist huge mask base64 in the report request copy.
    payload_path.write_text(json.dumps({k: v for k, v in payload.items() if k != "maskDataUrl"}, ensure_ascii=False, indent=2), encoding="utf-8")
    job = api.expect_ok("POST", "/api/jobs", json=payload)
    print("  job", job["id"], "submitted", flush=True)
    final, history = api.poll_job(job["id"], timeout=300, tick=0.3)
    report["jobHistory"] = history
    report["job"] = final
    print("  final:", final["status"], "processingSeconds=", (final.get("result") or {}).get("processingSeconds"), final.get("error"), flush=True)
    if final["status"] != "done":
        raise RuntimeError(f"job failed: {final.get('error') or final['status']}")

    out_bytes = api.download_bytes(final["result"]["outputUrl"])
    out_path = results / f"{name}_after.png"
    out_path.write_bytes(out_bytes)
    report["output"] = str(out_path)

    # Verify with Pillow and compute real metrics against the clean synthetic base.
    with Image.open(fx["input"]) as im:
        source = np.asarray(im.convert("RGB"))
    with Image.open(fx["clean"]) as im:
        clean = np.asarray(im.convert("RGB"))
    with Image.open(out_path) as im:
        out_img = im.convert("RGB")
        assert im.format == "PNG", im.format
        assert im.size == (fx["width"], fx["height"]), im.size
        after = np.asarray(out_img)
    mask_bool = np.asarray(Image.open(fx["mask"]).convert("L")) > 127
    allowed = dilate_mask(mask_bool, 2)
    changed = np.any(source != after, axis=2)
    metrics = {
        "size": [int(after.shape[1]), int(after.shape[0])],
        "changedPixelsOutsideDilatedMask": int((changed & ~allowed).sum()),
        "changedPixelsTotal": int(changed.sum()),
        "maeInsideMaskBefore": round(mae(source[mask_bool], clean[mask_bool]), 3),
        "maeInsideMaskAfter": round(mae(after[mask_bool], clean[mask_bool]), 3),
        "psnrInsideMaskBefore": psnr(source[mask_bool], clean[mask_bool]),
        "psnrInsideMaskAfter": psnr(after[mask_bool], clean[mask_bool]),
        "maeWholeImageAfterVsClean": round(mae(after, clean), 3),
        "psnrWholeImageAfterVsClean": psnr(after, clean),
        "maskCoveragePercent": round(100.0 * mask_bool.mean(), 3),
    }
    # Also save a side-by-side before / after / clean contact sheet for human review.
    contact = Image.new("RGB", (after.shape[1] * 3, after.shape[0]))
    contact.paste(Image.fromarray(source), (0, 0))
    contact.paste(Image.fromarray(after), (after.shape[1], 0))
    contact.paste(Image.fromarray(clean), (after.shape[1] * 2, 0))
    contact_path = results / f"{name}_before_after_clean.png"
    contact.save(contact_path)
    metrics["contactSheet"] = str(contact_path)
    report["metrics"] = metrics
    print("  metrics:", json.dumps(metrics, ensure_ascii=False), flush=True)

    # Acceptance assertions.  The after error must drop materially inside the
    # watermark mask, and pixels outside the dilated mask must be untouched.
    assert metrics["changedPixelsOutsideDilatedMask"] == 0, metrics
    assert metrics["maeInsideMaskAfter"] < metrics["maeInsideMaskBefore"] * 0.55, metrics
    assert metrics["maeInsideMaskAfter"] < 22.0, metrics
    return report


def run_auto_refine_scenario(api: Api, name: str, fx: dict, results: dict, report: dict) -> dict:
    """Auto-only path for a semi-transparent, rotated watermark.

    No manual mask is sent: the client submits the ``autoMaskDataUrl`` returned
    by /detect, which should be a pixel-level stroke mask, not a coarse OCR box.
    """
    print(f"\n=== {name}: automatic stroke-refined mask ===", flush=True)
    asset = api.upload(Path(fx["input"]))
    report["upload"] = asset
    assert asset["kind"] == "image" and asset["width"] == fx["width"] and asset["height"] == fx["height"]
    detection_status, detection = api.request("POST", f"/api/assets/{asset['id']}/detect", json={})
    assert detection_status == 200, detection
    auto_url = detection.get("autoMaskDataUrl")
    meta = detection.get("autoMaskMeta") or {}
    assert isinstance(auto_url, str) and auto_url.startswith("data:image/png;base64,"), "detect response has no pixel-level auto mask"
    assert meta.get("strokeRefined", 0) >= 3, meta
    assert meta.get("areaPixels", 0) > 0, meta
    header, payload_b64 = auto_url.split(",", 1)
    decoded = Image.open(io.BytesIO(base64.b64decode(payload_b64)))
    assert decoded.size == (fx["width"], fx["height"]), decoded.size
    rgba = np.asarray(decoded.convert("RGBA"))
    auto_mask = rgba[:, :, 3] > 127
    mask_path = results / f"{name}_mask.png"
    Image.fromarray((auto_mask * 255).astype(np.uint8)).save(mask_path)
    gt_mask = np.asarray(Image.open(fx["mask"]).convert("L")) > 127
    inter = int((auto_mask & gt_mask).sum())
    union = int((auto_mask | gt_mask).sum())
    iou = inter / union if union else 0.0
    recall = inter / max(1, int(gt_mask.sum()))
    precision = inter / max(1, int(auto_mask.sum()))
    text_candidates = [c for c in detection.get("candidates", []) if c.get("label") == "text"]
    report["detection"] = {
        "count": detection.get("count", 0),
        "autoMaskMeta": meta,
        "textCandidates": [
            {"text": c.get("text"), "confidence": c.get("confidence"), "angle": c.get("angle"),
             "refined": c.get("refined"), "refineMode": c.get("refineMode")} for c in text_candidates
        ],
        "maskAreaPixels": int(auto_mask.sum()),
        "iouVsGroundTruthStrokeMask": round(float(iou), 4),
        "recallVsGroundTruthStrokeMask": round(float(recall), 4),
        "precisionVsGroundTruthStrokeMask": round(float(precision), 4),
    }
    print("  auto mask:", json.dumps(report["detection"], ensure_ascii=False), flush=True)
    assert iou >= 0.65, f"auto refined mask IoU too low: {iou:.3f}"
    assert all(c.get("refined") is True for c in text_candidates if c.get("confidence", 0) >= 0.45), text_candidates

    job_payload = {
        "kind": "image", "assetId": asset["id"], "attestation": True,
        "maskDataUrl": auto_url, "dilate": 2,
    }
    job = api.expect_ok("POST", "/api/jobs", json=job_payload)
    report["jobId"] = job["id"]
    print("  job", job["id"], "submitted (auto mask, no manual edit)", flush=True)
    final, history = api.poll_job(job["id"], timeout=300, tick=0.3)
    report["jobHistory"] = history
    report["job"] = final
    print("  final:", final["status"], "processingSeconds=", (final.get("result") or {}).get("processingSeconds"), final.get("error"), flush=True)
    if final["status"] != "done":
        raise RuntimeError(f"auto-refine job failed: {final.get('error') or final['status']}")
    out_bytes = api.download_bytes(final["result"]["outputUrl"])
    out_path = results / f"{name}_after.png"
    out_path.write_bytes(out_bytes)
    report["output"] = str(out_path)
    with Image.open(fx["input"]) as im:
        source = np.asarray(im.convert("RGB"))
    with Image.open(fx["clean"]) as im:
        clean = np.asarray(im.convert("RGB"))
    with Image.open(out_path) as im:
        assert im.format == "PNG" and im.size == (fx["width"], fx["height"]), im.size
        after = np.asarray(im.convert("RGB"))
    allowed = dilate_mask(auto_mask, 2)
    changed = np.any(source != after, axis=2)
    metrics = {
        "maskCoveragePercent": round(100.0 * float(auto_mask.mean()), 3),
        "changedPixelsOutsideDilatedMask": int((changed & ~allowed).sum()),
        "changedPixelsTotal": int(changed.sum()),
        "maeInsideAutoMaskBefore": round(mae(source[auto_mask], clean[auto_mask]), 3),
        "maeInsideAutoMaskAfter": round(mae(after[auto_mask], clean[auto_mask]), 3),
        "psnrInsideAutoMaskBefore": psnr(source[auto_mask], clean[auto_mask]),
        "psnrInsideAutoMaskAfter": psnr(after[auto_mask], clean[auto_mask]),
        "maeWholeImageAfterVsClean": round(mae(after, clean), 3),
        "psnrWholeImageAfterVsClean": psnr(after, clean),
        "contactSheet": "",
    }
    contact = Image.new("RGB", (after.shape[1] * 3, after.shape[0]))
    contact.paste(Image.fromarray(source), (0, 0))
    contact.paste(Image.fromarray(after), (after.shape[1], 0))
    contact.paste(Image.fromarray(clean), (after.shape[1] * 2, 0))
    contact_path = results / f"{name}_before_after_clean.png"
    contact.save(contact_path)
    metrics["contactSheet"] = str(contact_path)
    report["metrics"] = metrics
    print("  metrics:", json.dumps(metrics, ensure_ascii=False), flush=True)
    assert metrics["changedPixelsOutsideDilatedMask"] == 0, metrics
    assert metrics["maeInsideAutoMaskAfter"] < metrics["maeInsideAutoMaskBefore"] * 0.55, metrics
    assert metrics["maeInsideAutoMaskAfter"] < 5.0, metrics
    assert (metrics["psnrWholeImageAfterVsClean"] or 0) > 30.0, metrics
    return report


# ---------------------------------------------------------------------------
# video scenario evaluator


def decode_video_frames(path: Path, width: int, height: int) -> list[np.ndarray]:
    reader = RawVideoReader(path, width, height)
    reader.start()
    frames = []
    try:
        for buf in reader.frames():
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape((height, width, 3)).copy())
        reader.finish()
    finally:
        try:
            reader.close()
        except Exception:
            pass
    return frames


def run_video_scenario(api: Api, fx: dict, results: dict, report: dict, do_cancel_test: bool = True) -> dict:
    print("\n=== video_dynamic:", fx["scenario"], "===", flush=True)
    asset = api.upload(Path(fx["input"]))
    report["upload"] = asset
    assert asset["kind"] == "video"
    assert asset["width"] == fx["width"] and asset["height"] == fx["height"]
    assert abs(asset["fps"] - fx["fps"]) < 0.05
    assert abs(asset["durationSeconds"] - fx["duration"]) < 0.06
    assert asset["hasAudio"] is True

    detection_status, detection = api.request("POST", f"/api/assets/{asset['id']}/detect", json={"time": 0})
    assert detection_status == 200, detection
    mask0 = Image.open(fx["mask"])
    report["detection"] = {
        "count": detection.get("count", 0),
        "textCandidates": [{"text": c.get("text"), "confidence": c.get("confidence"), "box": c.get("box")} for c in detection.get("candidates", []) if c["label"] == "text"],
        "bestGroundTruthCoverage": round(max([mask_coverage(c["box"], mask0) for c in detection.get("candidates", [])] or [0.0]), 3),
    }
    print("  auto detect on frame 0:", report["detection"]["count"], "candidates;", report["detection"]["textCandidates"], flush=True)

    payload = {
        "kind": "video", "assetId": asset["id"], "attestation": True, "dilate": 2,
        "keyframes": [{"time": 0.0, "maskDataUrl": b64_mask(Path(fx["mask"]))}],
    }
    (results / "video_dynamic_request.json").write_text(
        json.dumps({"kind": "video", "assetId": asset["id"], "attestation": True, "dilate": 2,
                    "keyframes": [{"time": 0.0, "maskDataUrl": "(base64 PNG omitted)"}]}, ensure_ascii=False, indent=2), encoding="utf-8")

    # First submit, then cancel while running to exercise real cancellation.
    first = api.expect_ok("POST", "/api/jobs", json=payload)
    cancel_info = None
    if do_cancel_test:
        job_id = first["id"]
        started = time.time()
        while time.time() - started < 30:
            status, state = api.request("GET", f"/api/jobs/{job_id}")
            if status == 200 and state["status"] == "running" and state["progress"] >= 0.03:
                break
            if status == 200 and state["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.1)
        cancel_start = time.time()
        api.expect_ok("POST", f"/api/jobs/{job_id}/cancel")
        cancelled, history_c = api.poll_job(job_id, timeout=60, tick=0.2)
        latency = time.time() - cancel_start
        cancel_info = {"jobId": job_id, "statusAfterCancel": cancelled["status"], "cancelLatencySeconds": round(latency, 2),
                       "stateWhenCancelled": state["status"], "progressWhenCancelled": state["progress"]}
        report["cancel"] = cancel_info
        print("  cancellation:", json.dumps(cancel_info, ensure_ascii=False), flush=True)
        if cancelled["status"] != "cancelled":
            raise RuntimeError(f"cancel did not result in cancelled: {cancelled}")
        if latency > 20:
            raise RuntimeError(f"cancel took too long: {latency:.1f}s")
        # Retry = submit the same payload again (same as the UI Retry button).
        retry_started = time.time()
        job = api.expect_ok("POST", "/api/jobs", json=payload)
        report["retry"] = {"jobId": job["id"], "note": "UI Retry resubmits the same request payload"}
        print("  retry submitted as", job["id"], flush=True)
    else:
        job = first
    final, history = api.poll_job(job["id"], timeout=420, tick=0.6)
    report["jobHistory"] = history[-40:]
    report["job"] = final
    print("  final:", final["status"], "elapsed(s)=", (final.get("result") or {}).get("processingSeconds"), final.get("error"), flush=True)
    if final["status"] != "done":
        raise RuntimeError(f"video job failed: {final.get('error')}")

    out_bytes = api.download_bytes(final["result"]["outputUrl"])
    out_path = results / "video_dynamic_after.mp4"
    out_path.write_bytes(out_bytes)
    report["output"] = str(out_path)
    out_info = ffmpeg_info(out_path)
    report["outputInfo"] = {k: out_info.get(k) for k in ("width", "height", "durationSeconds", "fps", "videoCodec", "hasAudio")}
    print("  output info:", report["outputInfo"], flush=True)
    assert out_info.get("width") == fx["width"] and out_info.get("height") == fx["height"], out_info
    assert abs(float(out_info.get("fps") or 0) - fx["fps"]) < 0.1, out_info
    assert abs(float(out_info.get("durationSeconds") or 0) - fx["duration"]) < 0.08, out_info
    assert out_info.get("hasAudio") is True, out_info

    # Decode output and compare to the synthetic clean ground-truth frames.
    out_frames = decode_video_frames(out_path, fx["width"], fx["height"])
    in_frames = decode_video_frames(Path(fx["input"]), fx["width"], fx["height"])
    clean_paths = sorted(Path(fx["clean_frames_dir"]).glob("frame_*.png"))
    clean_frames = [np.asarray(Image.open(p).convert("RGB")) for p in clean_paths]
    assert len(out_frames) == fx["frames"] == len(in_frames) == len(clean_frames), (len(out_frames), len(in_frames), len(clean_frames), fx["frames"])

    before_mae = []
    after_mae = []
    after_psnr = []
    outside_psnr = []
    tracking_ious = []
    flicker_errors = []
    previous = None
    previous_clean = None
    for i in range(len(out_frames)):
        rect = fx["frame_rects"][i]
        x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
        clean = clean_frames[i]
        before = in_frames[i]
        after = out_frames[i]
        before_mae.append(mae(before[y:y + h, x:x + w], clean[y:y + h, x:x + w]))
        after_mae.append(mae(after[y:y + h, x:x + w], clean[y:y + h, x:x + w]))
        after_psnr.append(psnr(after[y:y + h, x:x + w], clean[y:y + h, x:x + w]))
        # "Background" = everything outside a 4px dilation of the ground-truth watermark rectangle.
        outside = np.ones((fx["height"], fx["width"]), dtype=bool)
        outside[max(0, y - 4):min(fx["height"], y + h + 4), max(0, x - 4):min(fx["width"], x + w + 4)] = False
        outside_psnr.append(psnr(after[outside], clean[outside]))
        if previous is not None:
            # Difference between consecutive-frame motions: output vs clean ground truth.
            region = np.zeros((fx["height"], fx["width"]), dtype=bool)
            pr = fx["frame_rects"][i - 1]; cr = fx["frame_rects"][i]
            region[max(0, min(pr["y"], cr["y"]) - 4):min(fx["height"], max(pr["y"] + pr["h"], cr["y"] + cr["h"]) + 4),
                   max(0, min(pr["x"], cr["x"]) - 4):min(fx["width"], max(pr["x"] + pr["w"], cr["x"] + cr["w"]) + 4)] = True
            delta_out = after.astype(np.float32) - previous.astype(np.float32)
            delta_clean = clean.astype(np.float32) - previous_clean.astype(np.float32)
            flicker_errors.append(float(np.mean(np.abs(delta_out[region] - delta_clean[region]))))
        previous, previous_clean = after, clean

    tracking = (final.get("result") or {}).get("tracking") or {}
    metrics = {
        "framesInput": len(in_frames), "framesOutput": len(out_frames),
        "maeInsideWatermarkBefore_mean": round(float(np.mean(before_mae)), 3),
        "maeInsideWatermarkAfter_mean": round(float(np.mean(after_mae)), 3),
        "maeInsideWatermarkAfter_max": round(float(np.max(after_mae)), 3),
        "afterPsnrInsideRectMin": float(np.nanmin([v for v in after_psnr if v is not None])) if any(v is not None for v in after_psnr) else None,
        "afterPsnrInsideRectMean": round(float(np.mean([v for v in after_psnr if v is not None])), 3) if any(v is not None for v in after_psnr) else None,
        "outsideMaskPsnrVsClean_mean": round(float(np.mean([v for v in outside_psnr if v is not None])), 3),
        "outsideMaskPsnrVsClean_min": round(float(np.min([v for v in outside_psnr if v is not None])), 3),
        "temporalMotionErrorMean": round(float(np.mean(flicker_errors)), 3),
        "trackingFromJob": tracking,
    }
    # Optional OCR check on a few processed frames: the LIVE DEMO text should be gone.
    try:
        from app.detection import detect_candidates
        residual = []
        for idx in [0, len(out_frames) // 2, len(out_frames) - 1]:
            found = detect_candidates(np.ascontiguousarray(out_frames[idx]))
            hits = [c.get("text", "") for c in found if c.get("label") == "text" and ("LIVE" in (c.get("text") or "").upper() or "DEMO" in (c.get("text") or "").upper())]
            residual.append({"frame": idx, "watermarkTextHits": hits})
        metrics["ocrResidualCheck"] = residual
    except Exception as exc:
        metrics["ocrResidualCheck"] = {"error": f"{type(exc).__name__}: {exc}"}

    # Save a contact sheet: before / after / clean at frames 0, mid, last.
    picks = sorted(set([0, len(out_frames) // 2, len(out_frames) - 1]))
    tw, th = fx["width"], fx["height"]
    sheet = Image.new("RGB", (tw * 3, th * len(picks)))
    for row, idx in enumerate(picks):
        sheet.paste(Image.fromarray(in_frames[idx]), (0, row * th))
        sheet.paste(Image.fromarray(out_frames[idx]), (tw, row * th))
        sheet.paste(Image.fromarray(clean_frames[idx]), (tw * 2, row * th))
    sheet_path = results / "video_dynamic_before_after_clean.png"
    sheet.save(sheet_path)
    metrics["contactSheet"] = str(sheet_path)
    report["metrics"] = metrics
    print("  metrics:", json.dumps(metrics, ensure_ascii=False), flush=True)

    # Quality assertions (conservative; report exact measurements above).
    assert metrics["maeInsideWatermarkAfter_mean"] < metrics["maeInsideWatermarkBefore_mean"] * 0.30, metrics
    assert metrics["maeInsideWatermarkAfter_mean"] < 22.0, metrics
    assert metrics["outsideMaskPsnrVsClean_mean"] > 28.0, metrics
    assert metrics["temporalMotionErrorMean"] < 8.0, metrics
    assert tracking.get("meanConfidence", 0) >= 0.55, tracking
    assert tracking.get("lowConfidenceFrames") == [], tracking
    return report


def run_video_enhanced_scenario(api: Api, name: str, fx: dict, results: dict, report: dict) -> dict:
    """Process a metadata-rich MKV (two audio tracks, subtitles, chapters).

    Checks that the output keeps all audio tracks (AAC copied, PCM transcoded),
    converts a text subtitle to mov_text, carries chapters/global metadata and
    honors the selected high-quality H.264 preset.
    """
    print(f"\n=== {name}: {fx['scenario']} ===", flush=True)
    asset = api.upload(Path(fx["input"]))
    report["upload"] = asset
    assert asset["kind"] == "video" and asset["width"] == fx["width"] and asset["height"] == fx["height"]
    assert abs(asset["fps"] - fx["fps"]) < 0.05 and asset["hasAudio"] is True
    payload = {
        "kind": "video", "assetId": asset["id"], "attestation": True, "dilate": 2, "quality": "high",
        "keyframes": [{"time": 0.0, "maskDataUrl": b64_mask(Path(fx["mask"]))}],
    }
    job = api.expect_ok("POST", "/api/jobs", json=payload)
    report["jobId"] = job["id"]
    print("  job", job["id"], "submitted with quality=high", flush=True)
    final, history = api.poll_job(job["id"], timeout=420, tick=0.5)
    report["jobHistory"] = history[-40:]
    report["job"] = final
    print("  final:", final["status"], "processingSeconds=", (final.get("result") or {}).get("processingSeconds"), final.get("error"), flush=True)
    if final["status"] != "done":
        raise RuntimeError(f"enhanced video job failed: {final.get('error') or final['status']}")
    result = final["result"]
    out_path = results / "video_dynamic_enhanced_after.mp4"
    out_path.write_bytes(api.download_bytes(result["outputUrl"]))
    report["output"] = str(out_path)
    out_info = ffmpeg_info(out_path)
    report["outputInfo"] = {
        k: out_info.get(k) for k in (
            "width", "height", "durationSeconds", "fps", "videoCodec", "hasAudio", "audioCount",
            "subtitleCount", "chapterCount", "audioStreams", "subtitleStreams",
        )
    }
    report["muxReport"] = {
        k: result.get(k) for k in (
            "quality", "videoEncoder", "audioTrackCount", "audioCopiedTracks", "audioTranscodedTracks",
            "subtitleTrackCount", "subtitlesSkipped", "chapterCount", "sourceChapterCount", "metadataCopied",
            "audioTracks", "subtitleTracks",
        )
    }
    print("  output info:", json.dumps(report["outputInfo"], ensure_ascii=False), flush=True)
    print("  mux report:", json.dumps(report["muxReport"], ensure_ascii=False), flush=True)
    assert result.get("quality") == "high", result.get("quality")
    assert result.get("videoEncoder", {}).get("preset") == "slow" and result["videoEncoder"].get("crf") == 14, result.get("videoEncoder")
    assert result.get("audioTrackCount") == 2, result.get("audioTrackCount")
    assert result.get("audioCopiedTracks", 0) >= 1 and result.get("audioTranscodedTracks", 0) >= 1, result
    assert result.get("subtitleTrackCount") == 1 and result.get("subtitlesSkipped") == [], result
    assert result.get("chapterCount") == 2 and result.get("sourceChapterCount") == 2, result
    assert result.get("metadataCopied") is True, result
    assert out_info.get("audioCount") == 2 and out_info.get("subtitleCount") == 1 and out_info.get("chapterCount") == 2, out_info
    out_audio = out_info.get("audioStreams") or []
    assert len(out_audio) == 2 and all(a.get("codec") == "aac" for a in out_audio), out_audio
    assert [a.get("language") for a in out_audio] == ["eng", "zho"], out_audio
    out_subs = out_info.get("subtitleStreams") or []
    assert len(out_subs) == 1 and out_subs[0].get("codec") == "mov_text" and out_subs[0].get("language") == "zho", out_subs
    assert abs(float(out_info.get("durationSeconds") or 0) - fx["duration"]) < 0.1, out_info
    # Check global metadata text through ffmpeg's input summary.
    probe = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(out_path)], capture_output=True, timeout=30)
    probe_text = probe.stderr.decode("utf-8", "replace")
    assert "Watermark AI Metadata Test" in probe_text, probe_text[-2500:]
    report["metadataTitleInOutput"] = True

    # Confirm the output video actually went through the inpainting job and has
    # the same 18 dynamic frames; compare inside watermark rect to ground truth.
    out_frames = decode_video_frames(out_path, fx["width"], fx["height"])
    in_frames = decode_video_frames(Path(fx["input"]), fx["width"], fx["height"])
    clean_paths = sorted(Path(fx["clean_frames_dir"]).glob("frame_*.png"))
    clean_frames = [np.asarray(Image.open(p).convert("RGB")) for p in clean_paths]
    assert len(out_frames) == len(in_frames) == len(clean_frames) == fx["frames"], (len(out_frames), len(in_frames), len(clean_frames), fx["frames"])
    before_mae, after_mae = [], []
    for i in range(len(out_frames)):
        rect = fx["frame_rects"][i]
        x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
        before_mae.append(mae(in_frames[i][y:y + h, x:x + w], clean_frames[i][y:y + h, x:x + w]))
        after_mae.append(mae(out_frames[i][y:y + h, x:x + w], clean_frames[i][y:y + h, x:x + w]))
    report["metrics"] = {
        "framesOutput": len(out_frames),
        "maeInsideWatermarkBefore_mean": round(float(np.mean(before_mae)), 3),
        "maeInsideWatermarkAfter_mean": round(float(np.mean(after_mae)), 3),
        "maeInsideWatermarkAfter_max": round(float(np.max(after_mae)), 3),
    }
    print("  visual metrics:", json.dumps(report["metrics"], ensure_ascii=False), flush=True)
    assert report["metrics"]["maeInsideWatermarkAfter_mean"] < report["metrics"]["maeInsideWatermarkBefore_mean"] * 0.30, report["metrics"]
    assert report["metrics"]["maeInsideWatermarkAfter_mean"] < 22.0, report["metrics"]
    return report


# ---------------------------------------------------------------------------
# robustness / negative checks


def robustness_checks(api: Api, results: dict, report: dict, fx: dict) -> None:
    print("\n=== robustness / validation checks ===", flush=True)
    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str):
        checks.append({"name": name, "passed": ok, "detail": detail})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    # 1. missing rights attestation -> 403
    try:
        asset = api.upload(Path(fx["image_text"]["input"]))
        bad_mask = b64_mask(Path(fx["image_text"]["mask"]))
        status, data = api.request("POST", "/api/jobs", json={"kind": "image", "assetId": asset["id"], "attestation": False, "maskDataUrl": bad_mask})
        record("缺少授权确认被拒绝", status == 403 and "素材为本人所有" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:100]}")
    except Exception as exc:
        record("缺少授权确认被拒绝", False, repr(exc))

    # 2. unsupported extension -> 415
    junk = results / "_robustness_not_media.txt"
    junk.write_text("not media", encoding="utf-8")
    try:
        with junk.open("rb") as handle:
            status, data = api.request("POST", "/api/assets", files={"file": ("not_media.txt", handle, "text/plain")})
        record("不支持的文件类型被拒绝", status == 415, f"HTTP {status}: {str(data.get('detail'))[:100]}")
    finally:
        junk.unlink(missing_ok=True)

    # 3. corrupt PNG -> 400, backend remains alive
    corrupt = results / "_robustness_corrupt.png"
    corrupt.write_bytes(b"\x89PNG\r\n\x1a\nthis is not a real png")
    try:
        with corrupt.open("rb") as handle:
            status, data = api.request("POST", "/api/assets", files={"file": ("corrupt.png", handle, "image/png")})
        record("损坏 PNG 返回可读错误", status == 400 and ("无法读取" in str(data.get("detail", "")) or "无法" in str(data.get("detail", ""))), f"HTTP {status}: {str(data.get('detail'))[:120]}")
    finally:
        corrupt.unlink(missing_ok=True)

    # 4. oversized image side > 4096 -> 400 explicit message, no silent resize
    bigger = results / "_robustness_too_wide.png"
    Image.new("RGB", (4097, 16), (40, 80, 120)).save(bigger)
    try:
        with bigger.open("rb") as handle:
            status, data = api.request("POST", "/api/assets", files={"file": ("too_wide.png", handle, "image/png")})
        record("超限图片被明确拒绝且未静默缩放", status == 400 and "4096" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:140]}")
    finally:
        bigger.unlink(missing_ok=True)

    # 5. empty mask -> 400 at job creation
    try:
        site = api.session.post(api.base + "/api/assets", files={"file": ("image_text.png", Path(fx["image_text"]["input"]).read_bytes(), "image/png")}, timeout=60).json()["asset"]
        empty = Image.new("L", (site["width"], site["height"]), 0)
        buf = io.BytesIO(); empty.save(buf, "PNG")
        empty_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        status, data = api.request("POST", "/api/jobs", json={"kind": "image", "assetId": site["id"], "attestation": True, "maskDataUrl": empty_url})
        record("空蒙版被拒绝", status == 400 and "空" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:120]}")
    except Exception as exc:
        record("空蒙版被拒绝", False, repr(exc))

    # 6. video without initial keyframe -> 400
    try:
        # Reuse the video asset from the acceptance scenario if present by uploading again is costly;
        # use the input directly (small request only).
        vasset = api.upload(Path(fx["video_dynamic"]["input"]))
        status, data = api.request("POST", "/api/jobs", json={"kind": "video", "assetId": vasset["id"], "attestation": True, "keyframes": [{"time": 0.9, "maskDataUrl": b64_mask(Path(fx["video_dynamic"]["mask"]))}]})
        record("视频缺少 0 秒初始蒙版被拒绝", status == 400 and "初始蒙版" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:140]}")
        status, data = api.request("POST", "/api/jobs", json={
            "kind": "video", "assetId": vasset["id"], "attestation": True, "quality": "ultra",
            "keyframes": [{"time": 0.0, "maskDataUrl": b64_mask(Path(fx["video_dynamic"]["mask"]))}],
        })
        record("未知视频输出质量参数被拒绝", status == 400 and "质量参数" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:120]}")
    except Exception as exc:
        record("视频缺少 0 秒初始蒙版被拒绝", False, repr(exc))

    # 7. oversize duration >60s and oversize resolution -> explicit 400 (if ffmpeg lavfi is available)
    try:
        from app.media import ffmpeg_exe
        ff = ffmpeg_exe()
        too_long = results / "_robustness_too_long.mp4"
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=1:d=61", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(too_long)], check=True, timeout=60)
        try:
            with too_long.open("rb") as handle:
                status, data = api.request("POST", "/api/assets", files={"file": ("too_long.mp4", handle, "video/mp4")}, timeout=60)
            record("超时长视频(61s@1fps)被明确拒绝", status == 400 and "60" in str(data.get("detail", "")), f"HTTP {status}: {str(data.get('detail'))[:160]}")
        finally:
            too_long.unlink(missing_ok=True)
        too_big = results / "_robustness_too_wide.mp4"
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1922x108:r=2:d=1", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(too_big)], check=True, timeout=60)
        try:
            with too_big.open("rb") as handle:
                status, data = api.request("POST", "/api/assets", files={"file": ("too_wide.mp4", handle, "video/mp4")}, timeout=60)
            record("超过 1080p 的视频被明确拒绝", status == 400 and ("1080p" in str(data.get("detail", "")) or "1920" in str(data.get("detail", ""))), f"HTTP {status}: {str(data.get('detail'))[:160]}")
        finally:
            too_big.unlink(missing_ok=True)
    except Exception as exc:
        record("超限视频检查环境", False, f"{type(exc).__name__}: {exc}")

    # 8. unknown job -> 404 readable
    status, data = api.request("GET", "/api/jobs/does-not-exist")
    record("未知任务返回 404", status == 404, f"HTTP {status}: {str(data.get('detail'))[:100]}")

    # 9. health stays OK after malformed requests
    status, h = api.request("GET", "/api/health")
    record("异常输入后后端仍健康", status == 200 and h.get("status") == "ok" and h.get("model", {}).get("ready") is True, f"HTTP {status} status={h.get('status')} modelReady={h.get('model',{}).get('ready')}")

    report["robustness"] = checks
    failed = [c for c in checks if not c["passed"]]
    if failed:
        raise AssertionError("Robustness checks failed: " + "; ".join(c["name"] for c in failed))


# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", default="image_text,image_logo,image_translucent,video_dynamic,image_translucent_auto,video_dynamic_enhanced")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--regenerate", action="store_true")
    parser.add_argument("--skip-cancel", action="store_true")
    parser.add_argument("--skip-robustness", action="store_true")
    args = parser.parse_args()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    if args.regenerate or not (FIXTURES_DIR / "fixtures.json").exists():
        print("Generating synthetic fixtures...", flush=True)
        subprocess.run([sys.executable, str(ROOT / "tests" / "make_fixtures.py")], check=True, cwd=str(ROOT))
    fixtures = json.loads((FIXTURES_DIR / "fixtures.json").read_text(encoding="utf-8"))

    server_proc = None
    server_log = None
    base_url = args.base_url.rstrip("/")
    if not base_url:
        port = args.port or free_port()
        base_url = f"http://127.0.0.1:{port}"
        server_log = open(RESULTS_DIR / "server.log", "wb")
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        print("Starting backend at", base_url, flush=True)
        server_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
            cwd=str(ROOT / "backend"), env=env, stdout=server_log, stderr=subprocess.STDOUT,
        )
    api = Api(base_url)
    try:
        health = None
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                status, data = api.request("GET", "/api/health")
                if status == 200:
                    health = data
                    break
            except Exception:
                pass
            if server_proc is not None and server_proc.poll() is not None:
                break
            time.sleep(0.5)
        if health is None:
            raise RuntimeError("Backend did not become healthy. See tests/results/server.log")
        report = {
            "startedAt": datetime.now(timezone.utc).isoformat(),
            "command": " ".join([sys.argv[0]] + sys.argv[1:]),
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "baseUrl": base_url,
            "health": health,
            "scenarios": {},
            "failures": [],
        }
        (RESULTS_DIR / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Backend health:", health.get("status"), "model:", health.get("model", {}).get("ready"), "providers:", health.get("model", {}).get("providers"), flush=True)

        selected = [s.strip() for s in args.scenarios.split(",") if s.strip()]
        for name in selected:
            if name not in fixtures:
                raise SystemExit(f"Unknown scenario {name}")
            report["scenarios"][name] = {"scenario": fixtures[name]["scenario"]}
            try:
                if name == "video_dynamic":
                    run_video_scenario(api, fixtures[name], RESULTS_DIR, report["scenarios"][name], do_cancel_test=not args.skip_cancel)
                elif name == "video_dynamic_enhanced":
                    run_video_enhanced_scenario(api, name, fixtures[name], RESULTS_DIR, report["scenarios"][name])
                elif name == "image_translucent_auto":
                    run_auto_refine_scenario(api, name, fixtures[name], RESULTS_DIR, report["scenarios"][name])
                else:
                    run_image_scenario(api, name, fixtures[name], RESULTS_DIR, report["scenarios"][name])
                report["scenarios"][name]["passed"] = True
            except Exception as exc:
                report["scenarios"][name]["passed"] = False
                report["scenarios"][name]["error"] = f"{type(exc).__name__}: {exc}"
                report["scenarios"][name]["traceback"] = traceback.format_exc()[-4000:]
                report["failures"].append({"scenario": name, "error": f"{type(exc).__name__}: {exc}"})
                print(f"  !! FAILED {name}: {type(exc).__name__}: {exc}", flush=True)
            (RESULTS_DIR / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        if not args.skip_robustness:
            report["robustness"] = []
            try:
                robustness_checks(api, RESULTS_DIR, report, fixtures)
            except Exception as exc:
                report["failures"].append({"component": "robustness", "error": f"{type(exc).__name__}: {exc}"})
                print("  !! robustness failure:", type(exc).__name__, exc, flush=True)

        report["finishedAt"] = datetime.now(timezone.utc).isoformat()
        report["passed"] = len(report["failures"]) == 0 and all(v.get("passed") for v in report["scenarios"].values())
        (RESULTS_DIR / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n==================== ACCEPTANCE SUMMARY ====================")
        for name, data in report["scenarios"].items():
            m = data.get("metrics", {})
            print(f"{'PASS' if data.get('passed') else 'FAIL'}  {name}: {data.get('scenario')}")
            if data.get("passed"):
                if name == "image_translucent_auto":
                    print(f"      AUTO mask IoU vs GT stroke mask={data.get('detection',{}).get('iouVsGroundTruthStrokeMask')}; MAE in auto mask {m.get('maeInsideAutoMaskBefore')} -> {m.get('maeInsideAutoMaskAfter')}; whole PSNR={m.get('psnrWholeImageAfterVsClean')} dB; outside-mask changed={m.get('changedPixelsOutsideDilatedMask')}")
                elif name == "video_dynamic_enhanced":
                    print(f"      quality={data.get('muxReport',{}).get('quality')}; audio tracks={data.get('muxReport',{}).get('audioTrackCount')} copied={data.get('muxReport',{}).get('audioCopiedTracks')} transcoded={data.get('muxReport',{}).get('audioTranscodedTracks')}; subtitles={data.get('muxReport',{}).get('subtitleTrackCount')}; chapters={data.get('muxReport',{}).get('chapterCount')}; MAE {m.get('maeInsideWatermarkBefore_mean')} -> {m.get('maeInsideWatermarkAfter_mean')}")
                elif name.startswith("image"):
                    print(f"      outside-mask changed pixels={m.get('changedPixelsOutsideDilatedMask')}; MAE in mask {m.get('maeInsideMaskBefore')} -> {m.get('maeInsideMaskAfter')}; PSNR in mask {m.get('psnrInsideMaskBefore')} -> {m.get('psnrInsideMaskAfter')} dB")
                else:
                    print(f"      frames={m.get('framesOutput')}; MAE in watermark {m.get('maeInsideWatermarkBefore_mean')} -> {m.get('maeInsideWatermarkAfter_mean')}; outside-mask PSNR vs clean={m.get('outsideMaskPsnrVsClean_mean')} dB; tracking conf={m.get('trackingFromJob',{}).get('meanConfidence')}; temporal motion error={m.get('temporalMotionErrorMean')}")
            else:
                print("      error:", data.get("error"))
        for c in report.get("robustness", []):
            print(f"{'PASS' if c['passed'] else 'FAIL'}  [robustness] {c['name']}: {c['detail']}")
        if report.get("failures"):
            print("FAILURES:", json.dumps(report["failures"], ensure_ascii=False, indent=2))
        print("Report:", RESULTS_DIR / "acceptance-report.json")
        return 0 if report.get("passed") else 1
    finally:
        if server_proc is not None:
            try:
                api.request("DELETE", "/api/cache", timeout=15)
            except Exception:
                pass
            try:
                server_proc.terminate()
                server_proc.wait(timeout=8)
            except Exception:
                try:
                    server_proc.kill()
                except Exception:
                    pass
        if server_log is not None:
            server_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
