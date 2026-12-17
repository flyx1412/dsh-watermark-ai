#!/usr/bin/env python3
"""Generate the original Watermark AI extension icons (no third-party art).

Produces extension/icons/icon{16,32,48,128}.png from a supersampled drawing.
Run: .venv\\Scripts\\python.exe scripts\\make_icons.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "extension" / "icons"
BASE = 1024


def gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(top[0] * (1 - t) + bottom[0] * t)
        g = int(top[1] * (1 - t) + bottom[1] * t)
        b = int(top[2] * (1 - t) + bottom[2] * t)
        for x in range(size):
            px[x, y] = (r, g, b)
    return img


def rounded_mask(size: int, box: tuple[int, int, int, int], radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    return mask


def star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill):
    points = []
    for i in range(8):
        angle = -math.pi / 2 + i * math.pi / 4
        rr = r if i % 2 == 0 else r * 0.33
        points.append((cx + rr * math.cos(angle), cy + rr * math.sin(angle)))
    draw.polygon(points, fill=fill)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    canvas = gradient(BASE, (12, 90, 112), (30, 161, 150)).convert("RGBA")
    # rounded app tile with a subtle highlight at the top
    tile_mask = rounded_mask(BASE, (0, 0, BASE, BASE), 220)
    canvas.putalpha(tile_mask)
    highlight = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.ellipse((-310, -540, 700, 360), fill=(255, 255, 255, 30))
    hd.ellipse((520, -460, 1350, 280), fill=(255, 255, 255, 22))
    canvas = Image.alpha_composite(canvas, highlight)

    draw = ImageDraw.Draw(canvas)
    # soft dark ground shadow
    shadow = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((185, 252, 835, 750), radius=64, fill=(0, 38, 48, 95))
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    canvas = Image.alpha_composite(canvas, shadow)
    draw = ImageDraw.Draw(canvas)

    # photo card (thick white border and inner sky/landscape)
    px0, py0, px1, py1 = 162, 206, 802, 712
    draw.rounded_rectangle((px0, py0, px1, py1), radius=58, fill=(250, 253, 252, 255))
    inner = (px0 + 34, py0 + 34, px1 - 34, py1 - 34)
    iw, ih = inner[2] - inner[0], inner[3] - inner[1]
    sky = gradient(1, (119, 209, 232), (185, 226, 240)).resize((iw, ih), Image.Resampling.BICUBIC).convert("RGBA")
    sky_layer = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    sky_layer.paste(sky, (inner[0], inner[1]))
    card_mask = Image.new("L", (BASE, BASE), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle(inner, radius=34, fill=255)
    canvas = Image.composite(Image.alpha_composite(canvas, sky_layer), canvas, card_mask)
    draw = ImageDraw.Draw(canvas)
    # sun
    draw.ellipse((inner[0] + 148, inner[1] + 58, inner[0] + 254, inner[1] + 164), fill=(255, 218, 111, 255))
    # hills clipped roughly inside the inner photo
    hill_mask_layer = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(hill_mask_layer)
    hdraw.polygon([(inner[0] - 20, inner[3] - 20), (inner[0] + 140, inner[1] + 270), (inner[0] + 315, inner[3] - 30),
                   (inner[0] + 470, inner[1] + 215), (inner[2] + 20, inner[3] - 30), (inner[2] + 20, inner[3] + 20),
                   (inner[0] - 20, inner[3] + 20)], fill=(43, 147, 134, 255))
    hdraw.polygon([(inner[0] - 20, inner[3] - 10), (inner[0] + 240, inner[3] - 125), (inner[0] + 420, inner[3] - 8),
                   (inner[0] + 610, inner[3] - 135), (inner[2] + 20, inner[3] - 35), (inner[2] + 20, inner[3] + 20),
                   (inner[0] - 20, inner[3] + 20)], fill=(23, 106, 112, 255))
    canvas = Image.composite(Image.alpha_composite(canvas, hill_mask_layer), canvas, card_mask)
    draw = ImageDraw.Draw(canvas)

    # sparkle where the watermark is being erased
    star(draw, 686, 162, 66, (255, 248, 218, 245))
    star(draw, 764, 245, 31, (255, 248, 218, 230))
    star(draw, 603, 106, 23, (255, 248, 218, 225))

    # large coral eraser sweeping diagonally across the lower-right corner
    er = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    ed = ImageDraw.Draw(er)
    # local coordinates then rotate around the eraser centre
    ew, eh = 478, 206
    ex, ey = 420, 535
    ed.rounded_rectangle((ex, ey, ex + ew, ey + eh), radius=64, fill=(255, 116, 104, 255))
    ed.rounded_rectangle((ex + 120, ey, ex + 268, ey + eh), fill=(255, 244, 227, 255))
    ed.rounded_rectangle((ex, ey, ex + ew, ey + eh), radius=64, outline=(128, 46, 51, 255), width=18)
    # little eraser crumbs / shine
    ed.ellipse((ex + 60, ey + 36, ex + 148, ey + 80), fill=(255, 157, 143, 255))
    er = er.rotate(32, resample=Image.Resampling.BICUBIC, center=(ex + ew / 2, ey + eh / 2))
    # shadow under eraser
    alpha = er.getchannel("A").filter(ImageFilter.GaussianBlur(16))
    shadow2 = Image.new("RGBA", (BASE, BASE), (0, 30, 40, 0))
    shadow2.putalpha(alpha.point(lambda v: int(v * 0.30)))
    shadow2 = Image.composite(shadow2, Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0)), rounded_mask(BASE, (0, 0, BASE, BASE), 220))
    shadow2 = Image.alpha_composite(shadow2, Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0)))
    canvas = Image.alpha_composite(canvas, Image.composite(shadow2, Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0)), rounded_mask(BASE, (0, 0, BASE, BASE), 220)))
    canvas = Image.alpha_composite(canvas, er)

    # enforce the rounded tile alpha at the end
    canvas.putalpha(rounded_mask(BASE, (0, 0, BASE, BASE), 220))
    master = canvas.resize((512, 512), Image.Resampling.LANCZOS)
    master.save(OUT / "icon-source-512.png")
    for size in (16, 32, 48, 128):
        icon = canvas.resize((size, size), Image.Resampling.LANCZOS)
        icon.save(OUT / f"icon{size}.png")
        print("wrote", OUT / f"icon{size}.png", icon.size)


if __name__ == "__main__":
    main()
