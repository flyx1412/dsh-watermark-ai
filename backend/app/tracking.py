"""Frame-to-frame watermark mask tracking for dynamic video overlays.

The tracker is deliberately model-free (the learned LaMa model is used for
inpainting, not for tracking):

* multi-scale, masked normalized cross-correlation on grayscale + gradient
  magnitude features finds translation and modest scale changes;
* a pyramidal Lucas–Kanade affine estimate is used as a fallback for rotation
  or non-rigid shape change;
* a constant-velocity prediction centres the local search window.

If confidence is poor the frame result still returns the best mask and a low
score in `TrackStep`, so the UI can report it and the user can add a manual
correction keyframe at that time.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np


@dataclass
class TrackStep:
    mask: np.ndarray
    score: float
    strategy: str
    scale: float = 1.0
    shift: tuple[float, float] = (0.0, 0.0)


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _masked_ncc(search: np.ndarray, template: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Normalized cross-correlation over mask pixels only (brightness offset invariant).

    search/template/mask are float32 arrays; mask has positive values on the
    pixels to compare. Output shape is the standard cv2.matchTemplate result.
    """
    search32 = np.asarray(search, dtype=np.float32)
    templ32 = np.asarray(template, dtype=np.float32)
    m = (mask > 0).astype(np.float32)
    n = float(m.sum())
    if n < 4.0:
        return np.full((1, 1), -1.0, dtype=np.float32)
    mean_t = float((templ32 * m).sum() / n)
    t0 = (templ32 - mean_t) * m
    sum_t2 = float((t0 * t0).sum())
    if sum_t2 <= 1e-5:
        return np.full((1, 1), -1.0, dtype=np.float32)
    cross = cv2.matchTemplate(search32, t0, cv2.TM_CCORR)
    s1 = cv2.matchTemplate(search32, m, cv2.TM_CCORR)
    s2 = cv2.matchTemplate(search32 * search32, m, cv2.TM_CCORR)
    var = s2 - (s1 * s1) / n
    # Float32 cancellation can make an almost-constant patch's variance look
    # slightly negative or tiny. Such patches have undefined correlation;
    # mark them invalid (-1) instead of amplifying round-off noise.
    valid = var > max(1e-4, 1e-3 * n)
    out = np.full(var.shape, -1.0, dtype=np.float32)
    if np.any(valid):
        out[valid] = (cross[valid] / np.sqrt(sum_t2 * var[valid])).astype(np.float32)
    return np.clip(out, -1.0, 1.0)


def _features(gray: np.ndarray) -> dict[str, np.ndarray]:
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0.8)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)
    # Standardise each feature map per frame.  Apart from making thresholds
    # comparable across videos, it keeps float32 matchTemplate sums small so
    # variance is not swamped by cancellation.
    gray_norm = (smooth - float(smooth.mean())) / (float(smooth.std()) + 1e-6)
    grad_norm = (grad - float(grad.mean())) / (float(grad.std()) + 1e-6)
    # Raw standardised grayscale is useful for solid logos; gradient magnitude
    # is robust when a translucent watermark moves over a changing gradient.
    return {"gray": gray_norm.astype(np.float32), "grad": grad_norm.astype(np.float32)}


class MaskTracker:
    def __init__(self, gray: np.ndarray, mask: np.ndarray, scales: list[float] | None = None):
        self.height, self.width = gray.shape[:2]
        self.scales = scales or [0.88, 0.94, 1.0, 1.06, 1.12]
        self._velocity = np.array([0.0, 0.0], dtype=np.float32)
        self._last_score = 1.0
        self.reset(gray, mask)

    @staticmethod
    def _normalise_mask(mask: np.ndarray) -> np.ndarray:
        return (np.asarray(mask) > 0).astype(np.uint8)

    def reset(self, gray: np.ndarray, mask: np.ndarray) -> None:
        self.prev_gray = np.asarray(gray, dtype=np.uint8)
        self.prev_mask = self._normalise_mask(mask)
        self.prev_features = _features(self.prev_gray)
        self._velocity = np.array([0.0, 0.0], dtype=np.float32)
        box = _bbox(self.prev_mask)
        if box is None:
            raise ValueError("initial tracking mask is empty")
        x0, y0, x1, y1 = box
        self._last_center = np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0], dtype=np.float32)
        self._last_box = (x1 - x0, y1 - y0)
        self._last_score = 1.0

    def _try_lk(self, curr_gray: np.ndarray) -> tuple[np.ndarray, float] | None:
        mask_u8 = (self.prev_mask * 255).astype(np.uint8)
        pts = cv2.goodFeaturesToTrack(self.prev_gray, maxCorners=220, qualityLevel=0.008, minDistance=3, mask=mask_u8)
        if pts is None or len(pts) < 5:
            return None
        try:
            p1, st, err = cv2.calcOpticalFlowPyrLK(
                self.prev_gray, curr_gray, pts, None, winSize=(21, 21), maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
            )
        except cv2.error:
            return None
        if p1 is None or st is None:
            return None
        good = st.reshape(-1) == 1
        if int(good.sum()) < 4:
            return None
        a = pts.reshape(-1, 2)[good]
        b = p1.reshape(-1, 2)[good]
        if np.any(~np.isfinite(b)):
            return None
        try:
            matrix, inliers = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=2000, confidence=0.995)
        except cv2.error:
            return None
        if matrix is None or inliers is None:
            return None
        inlier_count = int(inliers.reshape(-1).sum())
        if inlier_count < 4:
            return None
        scale = math.sqrt(abs(float(matrix[0, 0] * matrix[1, 1] - matrix[0, 1] * matrix[1, 0])))
        if not (0.55 <= scale <= 1.8):
            return None
        warped = cv2.warpAffine(self.prev_mask.astype(np.uint8), matrix, (self.width, self.height), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        new_mask = warped > 0
        area = int(new_mask.sum())
        old_area = max(1, int(self.prev_mask.sum()))
        ratio = area / old_area
        if area < 12 or not (0.35 <= ratio <= 2.6):
            return None
        confidence = (inlier_count / max(1, len(a))) * min(1.0, inlier_count / 14.0)
        return new_mask, float(confidence)

    def _template_step(self, curr_features: dict[str, np.ndarray]) -> TrackStep | None:
        box = _bbox(self.prev_mask)
        if box is None:
            return None
        x0, y0, x1, y1 = box
        bw, bh = x1 - x0, y1 - y0
        pad = 2
        tx0, ty0 = max(0, x0 - pad), max(0, y0 - pad)
        tx1, ty1 = min(self.width, x1 + pad), min(self.height, y1 + pad)
        tw, th = tx1 - tx0, ty1 - ty0
        mask_patch = self.prev_mask[ty0:ty1, tx0:tx1].astype(np.float32)
        if mask_patch.sum() < 4:
            return None
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        pred_cx = cx + float(self._velocity[0])
        pred_cy = cy + float(self._velocity[1])
        margin = max(24.0, min(220.0, max(bw, bh) * 0.8 + abs(float(np.linalg.norm(self._velocity))) * 0.5))
        best: tuple[float, float, int, int, int, int, str] | None = None  # score, scale, mx,my,tw_s,th_s,feat

        for scale in self.scales:
            tw_s = max(4, int(round(tw * scale)))
            th_s = max(4, int(round(th * scale)))
            if tw_s >= self.width or th_s >= self.height:
                continue
            # Search window centred on the predicted centre; clamp to the frame.
            sx0 = max(0, int(round(pred_cx - tw_s / 2.0 - margin)))
            sy0 = max(0, int(round(pred_cy - th_s / 2.0 - margin)))
            sx1 = min(self.width, int(round(pred_cx + tw_s / 2.0 + margin)))
            sy1 = min(self.height, int(round(pred_cy + th_s / 2.0 + margin)))
            if sx1 - sx0 < tw_s or sy1 - sy0 < th_s:
                # Near a frame edge the clamped window can become too small;
                # shift it inward just enough to fit the template.
                sx0 = min(max(0, sx0), max(0, self.width - tw_s))
                sy0 = min(max(0, sy0), max(0, self.height - th_s))
                sx1 = min(self.width, sx0 + max(tw_s, min(self.width, tw_s + int(2 * margin))))
                sy1 = min(self.height, sy0 + max(th_s, min(self.height, th_s + int(2 * margin))))
                if sx1 - sx0 < tw_s or sy1 - sy0 < th_s:
                    continue
            mask_s = cv2.resize(mask_patch, (tw_s, th_s), interpolation=cv2.INTER_NEAREST)
            if mask_s.sum() < 4:
                continue
            for feat_name, curr_feat in curr_features.items():
                prev_patch = self.prev_features[feat_name][ty0:ty1, tx0:tx1]
                resized = cv2.resize(prev_patch, (tw_s, th_s), interpolation=cv2.INTER_LINEAR)
                search = curr_feat[sy0:sy1, sx0:sx1]
                if search.shape[0] < th_s or search.shape[1] < tw_s:
                    continue
                ncc = _masked_ncc(search, resized, mask_s)
                if ncc.size == 0:
                    continue
                _, max_val, _, max_loc = cv2.minMaxLoc(ncc)
                score = float(max_val) - 0.04 * abs(float(scale) - 1.0) / 0.06
                if best is None or score > best[0]:
                    mx = sx0 + int(max_loc[0])
                    my = sy0 + int(max_loc[1])
                    best = (score, float(scale), mx, my, tw_s, th_s, feat_name)

        if best is None:
            return None
        score, scale, mx, my, tw_s, th_s, feat_name = best
        sx = tw_s / float(tw)
        sy = th_s / float(th)
        # Where the old mask centre lands in the current frame.
        new_cx = mx + (cx - tx0) * sx
        new_cy = my + (cy - ty0) * sy
        matrix = np.array([[sx, 0.0, new_cx - sx * cx], [0.0, sy, new_cy - sy * cy]], dtype=np.float32)
        warped = cv2.warpAffine(self.prev_mask.astype(np.uint8), matrix, (self.width, self.height), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        new_mask = warped > 0
        if int(new_mask.sum()) < 12:
            return None
        return TrackStep(mask=new_mask, score=float(max(0.0, min(1.0, score))), strategy=f"template-{feat_name}", scale=float(scale), shift=(float(new_cx - cx), float(new_cy - cy)))

    def update(self, gray: np.ndarray) -> TrackStep:
        current = np.asarray(gray, dtype=np.uint8)
        curr_features = _features(current)
        best = self._template_step(curr_features)
        lk = self._try_lk(current)
        chosen: TrackStep | None = None
        # LK's affine estimate is excellent for logos/text with trackable
        # corners and also carries rotation + non-uniform scale directly.
        # The masked template search is the primary path when LK has too few
        # reliable points (translucent/flat overlays).
        if lk is not None and lk[1] >= 0.55:
            chosen = TrackStep(mask=lk[0], score=float(lk[1]), strategy="lk-affine")
        elif best is not None and best.score >= 0.56:
            chosen = best
        elif best is not None and lk is not None and lk[1] > best.score:
            chosen = TrackStep(mask=lk[0], score=float(lk[1]), strategy="lk-affine")
        elif best is not None:
            chosen = best
        elif lk is not None:
            chosen = TrackStep(mask=lk[0], score=float(lk[1]), strategy="lk-affine")
        if chosen is None:
            # No usable signal: keep the previous mask in place (lowest confidence).
            chosen = TrackStep(mask=self.prev_mask.copy(), score=0.0, strategy="held")

        old_box = _bbox(self.prev_mask)
        new_box = _bbox(chosen.mask)
        if old_box is not None and new_box is not None:
            old_center = np.array([(old_box[0] + old_box[2]) / 2.0, (old_box[1] + old_box[3]) / 2.0], dtype=np.float32)
            new_center = np.array([(new_box[0] + new_box[2]) / 2.0, (new_box[1] + new_box[3]) / 2.0], dtype=np.float32)
            self._velocity = new_center - old_center
            self._last_center = new_center
        self.prev_gray = current
        self.prev_mask = self._normalise_mask(chosen.mask)
        self.prev_features = curr_features
        self._last_score = chosen.score
        return chosen
