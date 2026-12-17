#!/usr/bin/env python3
"""Create deterministic synthetic test media with visible watermarks.

No external images, videos, fonts or weights are downloaded or used here.
Only installed open fonts (Arial/Segoe UI/DejaVu) and programmatically drawn
geometry are used, so the fixtures are safe to include in the project/tests.

Also writes clean ground-truth reference frames, mask PNGs and a metadata-rich
MKV (two audio tracks, subtitle, chapters) used by the end-to-end acceptance
tests.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tests" / "fixtures"

FONT_CANDIDATES = [
    "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]


def _find_font(bold: bool = False) -> str | None:
    order = ([p for p in FONT_CANDIDATES if "bd" in p.lower() or "bold" in p.lower()] +
             [p for p in FONT_CANDIDATES if "bd" not in p.lower() and "bold" not in p.lower()])
    for path in order:
        try:
            ImageFont.truetype(path, 20)
            return path
        except Exception:
            continue
    return None


_FONT = _find_font(False)
_FONT_BOLD = _find_font(True)


def font(size: int, bold: bool = False):
    path = _FONT_BOLD if bold else _FONT
    try:
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise SystemExit("imageio-ffmpeg is required to create test video fixtures: " + str(exc))


def _gradient(width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    ys = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xs = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    top_a = np.array(top, dtype=np.float32)
    bottom_a = np.array(bottom, dtype=np.float32)
    arr = top_a[None, None, :] * (1 - ys[:, :, None]) + bottom_a[None, None, :] * ys[:, :, None]
    # gentle diagonal light bands + deterministic fine grain for realistic texture
    bands = 7.0 * np.sin((xs * width + ys * height * 0.55) / 31.0)
    rng = np.random.default_rng(12345 + width + height)
    grain = rng.normal(0.0, 1.2, size=(height, width, 1)).astype(np.float32)
    arr = arr + bands[:, :, None] + grain
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _alpha_bbox(overlay: Image.Image) -> tuple[int, int, int, int]:
    alpha = np.asarray(overlay.getchannel("A"))
    ys, xs = np.nonzero(alpha > 0)
    if len(xs) == 0:
        raise RuntimeError("overlay is empty")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _rect_from_overlay(overlay: Image.Image, pad: int = 0) -> dict[str, int]:
    x0, y0, x1, y1 = _alpha_bbox(overlay)
    x0 = max(0, x0 - pad); y0 = max(0, y0 - pad)
    return {"x": int(x0), "y": int(y0), "w": int(x1 - x0 + pad), "h": int(y1 - y0 + pad)}


def _composite(base: Image.Image, overlay: Image.Image) -> Image.Image:
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def _mask_from_rects(width: int, height: int, rects: list[dict[str, int]]) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    d = ImageDraw.Draw(mask)
    for r in rects:
        d.rectangle([r["x"], r["y"], r["x"] + r["w"] - 1, r["y"] + r["h"] - 1], fill=255)
    return mask


# ---------------------------------------------------------------------------
# 1. Image text watermark
def make_text_image(out: Path) -> dict:
    w, h = 960, 540
    base = _gradient(w, h, (26, 106, 165), (236, 183, 160))
    d = ImageDraw.Draw(base, "RGBA")
    # sun, layered mountains, a small lake reflection
    d.ellipse((90, 52, 196, 158), fill=(255, 225, 156, 235))
    d.polygon([(0, 405), (180, 285), (360, 400), (540, 255), (760, 390), (960, 300), (960, 540), (0, 540)], fill=(31, 120, 112, 255))
    d.polygon([(0, 470), (250, 395), (470, 482), (700, 407), (960, 480), (960, 540), (0, 540)], fill=(19, 77, 88, 255))
    d.ellipse((700, 110, 760, 170), fill=(255, 240, 220, 190))

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    text = "DEMO WATERMARK"
    f = font(38, True)
    bbox = od.textbbox((0, 0), text, font=f, stroke_width=1)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = w - tw - 34
    y = h - th - 28
    od.text((x + 2, y + 3), text, font=f, fill=(0, 0, 0, 150), stroke_width=1, stroke_fill=(0, 0, 0, 150))
    od.text((x, y), text, font=f, fill=(255, 255, 255, 235), stroke_width=1, stroke_fill=(24, 30, 36, 180))
    rect = _rect_from_overlay(overlay, pad=2)
    watermarked = _composite(base, overlay)
    base.save(out / "image_text_clean.png")
    watermarked.save(out / "image_text.png")
    _mask_from_rects(w, h, [rect]).save(out / "image_text_mask.png")
    return {"scenario": "图片文字水印", "input": str(out / "image_text.png"), "clean": str(out / "image_text_clean.png"),
            "mask": str(out / "image_text_mask.png"), "width": w, "height": h, "mask_rects": [rect]}


# ---------------------------------------------------------------------------
# 2. Image logo watermark
def make_logo_image(out: Path) -> dict:
    w, h = 960, 540
    base = _gradient(w, h, (246, 226, 198), (32, 97, 111))
    d = ImageDraw.Draw(base, "RGBA")
    # abstract product scene: tabletop, plate, bottle / box silhouettes
    d.rectangle((0, 372, w, h), fill=(31, 74, 79, 255))
    d.ellipse((520, 300, 900, 520), fill=(238, 215, 185, 220), outline=(90, 110, 105, 210), width=3)
    d.rounded_rectangle((230, 150, 390, 480), radius=28, fill=(18, 44, 73, 255))
    d.rectangle((285, 110, 335, 175), fill=(27, 74, 100, 255))
    d.rounded_rectangle((700, 205, 850, 440), radius=14, fill=(205, 83, 70, 255))
    d.line((0, 350, w, 350), fill=(231, 198, 159, 190), width=3)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    # geometric logo: teal rounded-square badge with coral ring + wordmark
    bx, by, bw, bh = 42, 36, 66, 66
    od.rounded_rectangle((bx, by, bx + bw, by + bh), radius=14, fill=(15, 55, 66, 225))
    od.ellipse((bx + 12, by + 12, bx + bw - 12, by + bh - 12), outline=(255, 142, 100, 245), width=7)
    od.ellipse((bx + 27, by + 27, bx + 39, by + 39), fill=(255, 244, 228, 245))
    f_logo = font(40, True)
    od.text((bx + bw + 14, by + 8), "NOVA", font=f_logo, fill=(255, 248, 236, 242))
    f_small = font(15, False)
    od.text((bx + bw + 18, by + 55), "WATERMARK STUDIO", font=f_small, fill=(255, 248, 236, 210))
    rect = _rect_from_overlay(overlay, pad=2)
    watermarked = _composite(base, overlay)
    base.save(out / "image_logo_clean.png")
    watermarked.save(out / "image_logo.png")
    _mask_from_rects(w, h, [rect]).save(out / "image_logo_mask.png")
    return {"scenario": "图片 Logo 水印", "input": str(out / "image_logo.png"), "clean": str(out / "image_logo_clean.png"),
            "mask": str(out / "image_logo_mask.png"), "width": w, "height": h, "mask_rects": [rect]}


# ---------------------------------------------------------------------------
# 3. Image translucent repeated watermark
def _rotated_text_stamp(text: str, size: int, angle: float, alpha: int) -> Image.Image:
    f = font(size, True)
    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    bbox = d.textbbox((0, 0), text, font=f, stroke_width=1)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = 8
    stamp = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.text((pad + 1, pad + 2), text, font=f, fill=(10, 20, 30, int(alpha * 0.55)), stroke_width=1, stroke_fill=(10, 20, 30, int(alpha * 0.3)))
    sd.text((pad, pad), text, font=f, fill=(245, 248, 255, alpha), stroke_width=1, stroke_fill=(255, 255, 255, int(alpha * 0.55)))
    return stamp.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)


def make_translucent_image(out: Path) -> dict:
    w, h = 960, 540
    base = _gradient(w, h, (20, 48, 78), (48, 104, 128))
    d = ImageDraw.Draw(base, "RGBA")
    # soft geometric office-wall scene with window-like grids
    for i in range(5):
        x = 110 + i * 156
        d.rounded_rectangle((x, 70, x + 110, 278), radius=6, fill=(120, 168, 190, 65), outline=(225, 238, 242, 140), width=2)
        d.line((x + 55, 72, x + 55, 276), fill=(225, 238, 242, 110), width=2)
        d.line((x, 175, x + 110, 175), fill=(225, 238, 242, 110), width=2)
    d.polygon([(0, 420), (280, 360), (520, 420), (780, 365), (960, 412), (960, 540), (0, 540)], fill=(23, 51, 69, 255))
    d.ellipse((400, 70, 520, 190), fill=(242, 208, 140, 70))

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    placements = [(80, 300, 66, "SAMPLE 2026"), (360, 250, 66, "SAMPLE 2026"), (600, 335, 66, "SAMPLE 2026")]
    rects: list[dict[str, int]] = []
    for px, py, alpha, text in placements:
        stamp = _rotated_text_stamp(text, 54, 23.0, alpha)
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        layer.alpha_composite(stamp, (px, py))
        overlay = Image.alpha_composite(overlay, layer)
        rects.append(_rect_from_overlay(layer, pad=4))
    watermarked = _composite(base, overlay)
    base.save(out / "image_translucent_clean.png")
    watermarked.save(out / "image_translucent.png")
    # Coarse mask: the rotated OCR-style bounding boxes a detector suggests.
    # It is useful as an editable starting point but covers lots of background.
    _mask_from_rects(w, h, rects).save(out / "image_translucent_mask_coarse.png")
    # Refined mask: only the translucent watermark strokes (what a user gets by
    # brushing / erasing the coarse boxes). This is the mask used for acceptance
    # so the test verifies both the auto suggestion and the manual-correction path.
    alpha = np.asarray(overlay.getchannel("A"))
    precise = np.where(alpha > 0, 255, 0).astype(np.uint8)
    Image.fromarray(precise, "L").save(out / "image_translucent_mask_precise.png")
    return {"scenario": "图片半透明水印", "input": str(out / "image_translucent.png"), "clean": str(out / "image_translucent_clean.png"),
            "mask": str(out / "image_translucent_mask_precise.png"), "mask_coarse": str(out / "image_translucent_mask_coarse.png"),
            "width": w, "height": h, "mask_rects": rects}


# ---------------------------------------------------------------------------
# 4. Video with a moving / scaling watermark badge
VIDEO_W, VIDEO_H, VIDEO_FPS, VIDEO_SECONDS = 480, 270, 12, 1.5


def _video_base(t: float) -> Image.Image:
    w, h = VIDEO_W, VIDEO_H
    base = _gradient(w, h, (25, 120, 165), (244, 176, 148))
    d = ImageDraw.Draw(base, "RGBA")
    d.ellipse((38, 32, 102, 96), fill=(255, 225, 152, 230))
    d.polygon([(0, 205), (110, 150), (210, 202), (330, 138), (480, 196), (480, 270), (0, 270)], fill=(28, 110, 103, 255))
    d.polygon([(0, 235), (150, 202), (290, 248), (430, 204), (480, 222), (480, 270), (0, 270)], fill=(17, 67, 83, 255))
    # moving ball as an independent background motion (kept away from watermark path)
    bx = int(38 + 90 * ((t * 0.6) % 1.0))
    by = int(120 + 10 * math.sin(t * 9))
    d.ellipse((bx - 10, by - 10, bx + 10, by + 10), fill=(255, 146, 80, 255))
    return base


def _video_badge(scale: float) -> tuple[Image.Image, int, int]:
    base_w, base_h = 140, 40
    overlay = Image.new("RGBA", (base_w, base_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rounded_rectangle((1, 1, base_w - 2, base_h - 2), radius=10, fill=(245, 248, 250, 205), outline=(255, 255, 255, 235), width=1)
    d.ellipse((12, 11, 30, 29), fill=(214, 62, 70, 235))
    f = font(23, True)
    d.text((39, 7), "LIVE DEMO", font=f, fill=(28, 48, 60, 242))
    if abs(scale - 1.0) > 1e-6:
        overlay = overlay.resize((max(1, round(base_w * scale)), max(1, round(base_h * scale))), Image.Resampling.LANCZOS)
    return overlay, overlay.width, overlay.height


def video_frame_count() -> int:
    return int(round(VIDEO_FPS * VIDEO_SECONDS))


def video_frame_paths(i: int) -> tuple[float, float, int, int]:
    """Return (scale, cx, cy, top-left x, top-left y) for frame i."""
    n = video_frame_count()
    t = i / VIDEO_FPS
    scale = 0.92 + 0.16 * (i / max(1, n - 1))
    cx = 215 + (310 - 215) * (i / max(1, n - 1))
    cy = 186 + 13 * math.sin(2 * math.pi * t / VIDEO_SECONDS)
    _, bw, bh = _video_badge(scale)
    return scale, cx, cy, int(round(cx - bw / 2)), int(round(cy - bh / 2))


def make_clean_video_frame(i: int) -> Image.Image:
    t = i / VIDEO_FPS
    return _video_base(t)


def make_watermarked_video_frame(i: int) -> tuple[Image.Image, dict[str, int]]:
    t = i / VIDEO_FPS
    frame = _video_base(t).convert("RGBA")
    scale, cx, cy, x, y = video_frame_paths(i)
    badge, bw, bh = _video_badge(scale)
    frame.alpha_composite(badge, (x, y))
    return frame.convert("RGB"), {"x": int(x), "y": int(y), "w": int(bw), "h": int(bh)}


def make_video(out: Path) -> dict:
    n = video_frame_count()
    gt_dir = out / "ground_truth" / "video_dynamic"
    gt_dir.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    rects: list[dict[str, int]] = []
    for i in range(n):
        clean = make_clean_video_frame(i)
        clean.save(gt_dir / f"frame_{i:03d}.png")
        frame, rect = make_watermarked_video_frame(i)
        frames.append(frame)
        rects.append(rect)
    ffmpeg = _ffmpeg()
    video_path = out / "video_dynamic.mp4"
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{VIDEO_W}x{VIDEO_H}", "-r", str(VIDEO_FPS), "-i", "-",
           "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={VIDEO_SECONDS}",
           "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-shortest", str(video_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    for frame in frames:
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    code = proc.wait()
    if code != 0:
        raise RuntimeError("ffmpeg fixture generation failed: " + stderr)
    # Clean reference video is handy for visual comparison; metrics use PNG frames.
    clean_path = out / "video_dynamic_clean.mp4"
    cmd_clean = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                 "-s", f"{VIDEO_W}x{VIDEO_H}", "-r", str(VIDEO_FPS), "-i", "-",
                 "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={VIDEO_SECONDS}",
                 "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "128k", "-shortest", str(clean_path)]
    proc2 = subprocess.Popen(cmd_clean, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc2.stdin is not None
    for i in range(n):
        proc2.stdin.write(make_clean_video_frame(i).convert("RGB").tobytes())
    proc2.stdin.close()
    stderr2 = proc2.stderr.read().decode("utf-8", "replace") if proc2.stderr else ""
    if proc2.wait() != 0:
        raise RuntimeError("ffmpeg clean fixture generation failed: " + stderr2)
    _mask_from_rects(VIDEO_W, VIDEO_H, [rects[0]]).save(out / "video_dynamic_mask0.png")
    return {
        "scenario": "视频动态水印（移动+缩放）", "input": str(video_path), "clean": str(clean_path),
        "clean_frames_dir": str(gt_dir), "mask": str(out / "video_dynamic_mask0.png"), "initial_mask_rect": rects[0],
        "frame_rects": rects, "width": VIDEO_W, "height": VIDEO_H, "fps": VIDEO_FPS,
        "duration": VIDEO_SECONDS, "frames": n, "has_audio": True,
    }


def make_video_enhanced(out: Path, initial_mask_rect: dict[str, int], frame_rects: list[dict[str, int]]) -> dict:
    """A metadata-rich MKV using the same 18 watermarked frames.

    Tracks: H.264 video, AAC audio (MP4-copyable) + PCM audio (must become AAC
    in MP4), a SubRip subtitle (becomes mov_text) and two chapters/global tags.
    This exercises the video-output enhancements: all audio tracks, text
    subtitle conversion, chapter + metadata carry-over.
    """
    source = out / "video_dynamic.mp4"
    if not source.exists():
        raise RuntimeError("video_dynamic.mp4 must be generated before the enhanced fixture")
    target = out / "video_dynamic_enhanced.mkv"
    with tempfile.TemporaryDirectory(prefix="wm-fixture-") as tmp:
        tmp_path = Path(tmp)
        srt = tmp_path / "subtitles.srt"
        srt.write_text(
            "1\n00:00:00,100 --> 00:00:00,650\n第一句字幕：保留我\n\n"
            "2\n00:00:00,800 --> 00:00:01,400\nSecond subtitle\n",
            encoding="utf-8",
        )
        meta = tmp_path / "metadata.ffmetadata"
        meta.write_text(
            ";FFMETADATA1\n"
            "title=Watermark AI Metadata Test\n"
            "artist=Watermark AI fixtures\n"
            "comment=Two audio tracks, subtitles and chapters\n"
            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=750\ntitle=Intro\n"
            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=750\nEND=1500\ntitle=End\n",
            encoding="utf-8",
        )
        cmd = [
            _ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-f", "lavfi", "-t", str(VIDEO_SECONDS), "-i", "sine=frequency=660:sample_rate=48000",
            "-i", str(srt), "-i", str(meta),
            "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0", "-map", "2:s:0",
            "-map_metadata", "3", "-map_chapters", "3",
            "-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "pcm_s16le", "-c:s:0", "srt",
            "-t", str(VIDEO_SECONDS),
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=Original AAC",
            "-metadata:s:a:1", "language=zho", "-metadata:s:a:1", "title=Second PCM",
            "-metadata:s:s:0", "language=zho", "-metadata:s:s:0", "title=Chinese subtitles",
            "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:s:0", "0",
            str(target),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError("enhanced fixture generation failed: " + proc.stderr.decode("utf-8", "replace")[-1000:])
    return {
        "scenario": "视频输出增强（双音轨 / 字幕 / 章节）",
        "input": str(target), "clean": str(out / "video_dynamic_clean.mp4"),
        "clean_frames_dir": str(out / "ground_truth" / "video_dynamic"),
        "mask": str(out / "video_dynamic_mask0.png"),
        "initial_mask_rect": initial_mask_rect, "frame_rects": frame_rects,
        "width": VIDEO_W, "height": VIDEO_H, "fps": VIDEO_FPS,
        "duration": VIDEO_SECONDS, "frames": video_frame_count(),
        "has_audio": True, "audio_tracks": 2, "subtitle_tracks": 1, "chapters": 2,
        "format": "mkv",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    video_dynamic = make_video(out)
    fixtures = {
        "image_text": make_text_image(out),
        "image_logo": make_logo_image(out),
        "image_translucent": make_translucent_image(out),
        "video_dynamic": video_dynamic,
        "video_dynamic_enhanced": make_video_enhanced(out, video_dynamic["initial_mask_rect"], video_dynamic["frame_rects"]),
    }
    fixtures["image_translucent_auto"] = {
        **fixtures["image_translucent"],
        "scenario": "图片半透明/旋转水印（仅自动笔画级蒙版）",
    }
    (out / "fixtures.json").write_text(json.dumps(fixtures, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk in ("scenario", "width", "height", "frames", "fps", "duration", "mask_rects", "frame_rects")} for k, v in fixtures.items()}, ensure_ascii=False, indent=2))
    print("Fixtures written to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
