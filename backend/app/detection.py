"""Best-effort automatic watermark candidate detection.

The detector is intentionally a *candidate generator*, not an oracle:

1. RapidOCR (PP-OCR ONNX models bundled with rapidocr-onnxruntime) proposes
   text boxes — useful for text watermarks, captions and labels.
2. A morphological high-pass heuristic groups compact high-frequency regions
   (logos, badges, translucent overlays) and proposes them as overlay boxes.

Every box can be edited/removed with the mask tools.  Manual rectangles always
work when detection misses a watermark.
"""
from __future__ import annotations

import base64
import io
import logging
import math
import threading
from typing import Any

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger("watermark_ai.detection")

_OCR_ENGINE: Any = None
_OCR_LOCK = threading.Lock()
_OCR_FAILED = False


def _get_ocr() -> Any:
    global _OCR_ENGINE, _OCR_FAILED
    if _OCR_FAILED:
        return None
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _OCR_ENGINE = RapidOCR()
            return _OCR_ENGINE
        except Exception as exc:  # optional dependency / model load problem
            logger.warning("RapidOCR unavailable: %s", exc)
            _OCR_FAILED = True
            return None


def _clamp_box(x0: float, y0: float, x1: float, y1: float, width: int, height: int, pad: int) -> dict[str, int] | None:
    ix0 = max(0, int(math.floor(x0)) - pad)
    iy0 = max(0, int(math.floor(y0)) - pad)
    ix1 = min(width, int(math.ceil(x1)) + pad)
    iy1 = min(height, int(math.ceil(y1)) + pad)
    if ix1 - ix0 < 4 or iy1 - iy0 < 4:
        return None
    return {"x": ix0, "y": iy0, "w": ix1 - ix0, "h": iy1 - iy0}


def _iou(a: dict[str, int], b: dict[str, int]) -> float:
    ax0, ay0, ax1, ay1 = a["x"], a["y"], a["x"] + a["w"], a["y"] + a["h"]
    bx0, by0, bx1, by1 = b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = float((ix1 - ix0) * (iy1 - iy0))
    union = float(a["w"] * a["h"] + b["w"] * b["h"]) - inter
    return inter / union if union > 0 else 0.0


def _put_box(box: dict[str, int], width: int, height: int) -> dict[str, int] | None:
    x0 = max(0, box["x"]); y0 = max(0, box["y"])
    x1 = min(width, box["x"] + box["w"]); y1 = min(height, box["y"] + box["h"])
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return {"x": int(x0), "y": int(y0), "w": int(x1 - x0), "h": int(y1 - y0)}


def ocr_candidates(image_rgb: np.ndarray) -> list[dict[str, Any]]:
    height, width = image_rgb.shape[:2]
    engine = _get_ocr()
    if engine is None:
        return []
    pad = max(1, int(round(max(width, height) * 0.0025)))
    try:
        # RapidOCR expects BGR ndarray or a path; passing ndarray avoids temp files.
        bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
        result, _elapsed = engine(bgr)
    except Exception as exc:
        logger.warning("RapidOCR inference failed: %s", exc)
        return []
    candidates: list[dict[str, Any]] = []
    for item in result or []:
        try:
            box_points, text, score = item[0], str(item[1]), float(item[2])
            pts = np.asarray(box_points, dtype=np.float32)
            if pts.ndim != 2 or pts.shape[0] < 3:
                continue
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            box = _clamp_box(x0, y0, x1, y1, width, height, pad)
            if box is None:
                continue
            area_ratio = (box["w"] * box["h"]) / float(width * height)
            if area_ratio > 0.35:
                continue
            # Longest polygon edge angle (degrees, -90..90): 0 = horizontal;
            # a non-zero value means the OCR text is rotated on screen.
            angle = 0.0
            if pts.shape[0] >= 2:
                edges = np.roll(pts, -1, axis=0) - pts
                lengths = np.sqrt((edges * edges).sum(axis=1))
                longest = int(np.argmax(lengths))
                dx, dy = float(edges[longest, 0]), float(edges[longest, 1])
                raw = math.degrees(math.atan2(dy, dx))
                while raw > 90.0:
                    raw -= 180.0
                while raw < -90.0:
                    raw += 180.0
                angle = raw
            candidates.append({
                "label": "text", "box": box, "confidence": round(max(0.0, min(1.0, score)), 3),
                "text": text[:80], "angle": round(angle, 1),
                "polygon": [[round(float(px), 1), round(float(py), 1)] for px, py in pts[:4]],
            })
        except Exception:
            continue
    return candidates


def overlay_candidates(image_rgb: np.ndarray, exclude: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Heuristic boxes for logos / badges / translucent high-frequency overlays."""
    height, width = image_rgb.shape[:2]
    if min(width, height) < 16:
        return []
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    small = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1.15)
    large = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 5.5)
    dog = cv2.absdiff(small, large)
    positive = dog[dog > 0]
    if positive.size == 0:
        return []
    threshold = max(6.0, float(np.percentile(positive, 91.0)))
    binary = (dog >= threshold).astype(np.uint8)
    # Remove isolated pixel noise, then group nearby strokes into regions.
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, k)
    kx = max(3, int(round(width * 0.018)) | 1)
    ky = max(3, int(round(height * 0.012)) | 1)
    join_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky))
    grouped = cv2.dilate(binary, join_kernel, iterations=1)
    grouped = cv2.morphologyEx(grouped, cv2.MORPH_CLOSE, join_kernel)
    num, labels, stats, _centroids = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    candidates: list[dict[str, Any]] = []
    pad = max(2, int(round(max(width, height) * 0.004)))
    for label in range(1, num):
        x, y, w, h, _area = [int(v) for v in stats[label]]
        if w < max(8, width * 0.015) or h < max(8, height * 0.015):
            continue
        area_ratio = (w * h) / float(width * height)
        if area_ratio < 0.00035 or area_ratio > 0.28:
            continue
        aspect = w / float(max(1, h))
        if aspect < 0.12 or aspect > 18.0:
            continue
        # Discard giant components touching many sides (usually scene layout).
        touching = int(x <= 1) + int(y <= 1) + int(x + w >= width - 1) + int(y + h >= height - 1)
        if area_ratio > 0.12 and touching >= 2:
            continue
        region = dog[y:y + h, x:x + w]
        bin_region = binary[y:y + h, x:x + w]
        density = float(bin_region.mean())
        energy = float(region.mean()) if region.size else 0.0
        if density < 0.012:
            continue
        box = _clamp_box(x, y, x + w, y + h, width, height, pad)
        if box is None:
            continue
        # Prefer compact, energetic clusters near borders/corners (typical watermark
        # placements), while still allowing central candidates.
        cx = (x + w / 2.0) / width
        cy = (y + h / 2.0) / height
        border = min(cx, 1.0 - cx, cy, 1.0 - cy)
        placement = 1.0 + 0.30 * max(0.0, 0.25 - border) / 0.25
        confidence = max(0.05, min(0.85, (min(1.0, energy / 55.0) * 0.55 + min(1.0, density * 25.0) * 0.45) * placement))
        candidates.append({"label": "logo" if confidence < 0.55 else "overlay", "box": box, "confidence": round(confidence, 3), "text": ""})

    candidates.sort(key=lambda item: item["confidence"], reverse=True)
    # Remove boxes overlapping OCR results or a stronger heuristic box.
    accepted: list[dict[str, Any]] = []
    for candidate in candidates:
        box = candidate["box"]
        if any(_iou(box, other["box"]) > 0.25 for other in exclude):
            continue
        if any(_iou(box, other["box"]) > 0.25 for other in accepted):
            continue
        accepted.append(candidate)
        if len(accepted) >= 8:
            break
    return accepted


def detect_candidates(image_rgb: np.ndarray) -> list[dict[str, Any]]:
    """Return editable candidate boxes sorted by confidence (maximum 16)."""
    image_rgb = np.ascontiguousarray(image_rgb[:, :, :3])
    text_items = ocr_candidates(image_rgb)
    text_items.sort(key=lambda item: item["confidence"], reverse=True)
    keep_text: list[dict[str, Any]] = []
    for item in text_items:
        if any(_iou(item["box"], other["box"]) > 0.55 for other in keep_text):
            continue
        keep_text.append(item)
        if len(keep_text) >= 10:
            break
    overlay_items = overlay_candidates(image_rgb, keep_text)
    combined = keep_text + overlay_items
    combined.sort(key=lambda item: item["confidence"], reverse=True)
    return combined[:16]


def _rgba_mask_data_url(mask_u8: np.ndarray) -> str:
    """White opaque pixels on a transparent background, encoded as PNG data URL."""
    height, width = mask_u8.shape[:2]
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    active = mask_u8 > 0
    rgba[active, 0:3] = 255
    rgba[active, 3] = 255
    buffer = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def attach_auto_mask(image_rgb: np.ndarray, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a pixel-level editable mask for automatic text candidates.

    High-contrast opaque text keeps its tight box (a box that follows a single
    text line is small and the earlier tests show LaMa reconstructs it well).
    Lower-contrast / semi-transparent / rotated text is refined to its strokes
    with a multi-scale high-pass response (white top-hat or dark black-hat,
    choosing the stronger polarity per candidate).  Only pixels inside the OCR
    text boxes are considered; low-response or implausible masks fall back to
    the tight box instead of inventing pixels.

    Returns the extra fields added to the ``/detect`` response.  Mutates each
    processed candidate with ``refined`` / ``refineMode`` for display.
    """
    image_rgb = np.ascontiguousarray(image_rgb[:, :, :3])
    height, width = image_rgb.shape[:2]
    mask = np.zeros((height, width), dtype=np.uint8)
    meta = {"appliedText": 0, "strokeRefined": 0, "boxFallback": 0, "areaPixels": 0, "thresholdVersion": "highpass-stroke-v1"}
    eligible = [c for c in candidates if c.get("label") == "text" and float(c.get("confidence", 0.0)) >= 0.45]
    if not eligible or min(width, height) < 8:
        for candidate in candidates:
            if candidate.get("label") == "text":
                candidate["refined"] = False
                candidate["refineMode"] = "none"
        return {"autoMaskDataUrl": None, "autoMaskMeta": meta}

    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    ksize = int(round(max(height, width) / 46.0))
    ksize = max(15, min(41, ksize))
    if ksize % 2 == 0:
        ksize += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    tophat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)

    for candidate in candidates:
        if candidate.get("label") != "text":
            continue
        if float(candidate.get("confidence", 0.0)) < 0.45:
            candidate["refined"] = False
            candidate["refineMode"] = "below-confidence-threshold"
            continue
        box = candidate["box"]
        x, y, w, h = int(box["x"]), int(box["y"]), int(box["w"]), int(box["h"])
        if w < 4 or h < 4:
            candidate["refined"] = False
            candidate["refineMode"] = "too-small"
            continue
        crop_top = tophat[y:y + h, x:x + w]
        crop_black = blackhat[y:y + h, x:x + w]
        p_top = float(np.percentile(crop_top, 99.5))
        p_black = float(np.percentile(crop_black, 99.5))
        response = crop_top if p_top >= p_black else crop_black
        polarity = "tophat" if p_top >= p_black else "blackhat"
        p_answer = max(p_top, p_black)

        if p_answer >= 150.0:
            # Very opaque white/dark text: a pixel-level high-pass mask only
            # catches part of thick glyph interiors + outline; the tight OCR
            # box is the safer automatic mask and was already verified well.
            mask[y:y + h, x:x + w] = np.maximum(mask[y:y + h, x:x + w], 255)
            candidate["refined"] = False
            candidate["refineMode"] = "opaque-box"
            meta["boxFallback"] += 1
            meta["appliedText"] += 1
            continue

        if p_answer < 6.0:
            mask[y:y + h, x:x + w] = np.maximum(mask[y:y + h, x:x + w], 255)
            candidate["refined"] = False
            candidate["refineMode"] = "low-contrast-box"
            meta["boxFallback"] += 1
            meta["appliedText"] += 1
            continue

        threshold = max(4.0, min(30.0, p_answer * 0.2))
        local = response > threshold
        # Drop isolated single/two-pixel noise while keeping glyph strokes.
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(local.astype(np.uint8), connectivity=8)
        keep = np.zeros_like(local, dtype=bool)
        min_component = 6
        for comp in range(1, count):
            if int(stats[comp, cv2.CC_STAT_AREA]) >= min_component:
                keep |= labels == comp
        ratio = float(keep.mean()) if keep.size else 0.0
        if 0.012 <= ratio <= 0.72 and int(keep.sum()) >= 16:
            sub = mask[y:y + h, x:x + w]
            sub[keep] = 255
            candidate["refined"] = True
            candidate["refineMode"] = f"stroke-{polarity}"
            meta["strokeRefined"] += 1
            meta["appliedText"] += 1
        else:
            mask[y:y + h, x:x + w] = np.maximum(mask[y:y + h, x:x + w], 255)
            candidate["refined"] = False
            candidate["refineMode"] = "box-fallback"
            meta["boxFallback"] += 1
            meta["appliedText"] += 1

    meta["areaPixels"] = int(np.count_nonzero(mask))
    info = {"autoMaskDataUrl": _rgba_mask_data_url(mask) if meta["areaPixels"] else None, "autoMaskMeta": meta}
    return info
