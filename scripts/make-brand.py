"""Gasbin brand assets — the centred gradient direction, finalised.

Emits three files from one colour system, so the identity holds wherever it
lands:

  cover.png         1200x630  team/project cover, social card
  avatar.png         800x800  square monogram for profile pictures
  avatar-wordmark.png 800x800 square with the full name, where it still fits

Reusable across events by design: no project, domain, or hackathon reference
anywhere in it.
"""

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

S = 2  # supersample, then downsample with LANCZOS for clean edges
NAME = sys.argv[1] if len(sys.argv) > 1 else "Gasbin"

F = "C:/Windows/Fonts/"
BOLD = "arialbd.ttf"
OUT = Path("assets")
OUT.mkdir(exist_ok=True)

TOP, BOTTOM = (26, 22, 52), (8, 10, 18)
INK = "#f7f9fd"
RULE = "#7d88ad"


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(F + BOLD, size * S)


def field(w: int, h: int, blobs) -> Image.Image:
    """Vertical wash + blurred colour blooms + vignette. The whole background."""
    img = Image.new("RGB", (w * S, h * S))
    d = ImageDraw.Draw(img)
    for i in range(h * S):
        t = i / (h * S)
        d.line([(0, i), (w * S, i)],
               fill=tuple(int(TOP[c] + (BOTTOM[c] - TOP[c]) * t) for c in range(3)))

    layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for cx, cy, r, rgba in blobs:
        ld.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], fill=rgba)
    layer = layer.filter(ImageFilter.GaussianBlur(radius=70 * S))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")

    mask = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(mask).ellipse(
        [-int(w * 0.30) * S, -int(h * 0.45) * S, int(w * 1.30) * S, int(h * 1.45) * S],
        fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=180 * S))
    dark = Image.new("RGB", (w * S, h * S), (0, 0, 0))
    return Image.composite(img, Image.blend(img, dark, 130 / 255), mask)


def grain(img: Image.Image, w: int, h: int) -> Image.Image:
    """Faint noise. Almost invisible, and most of why this reads as designed."""
    rnd = random.Random(7)
    noise = Image.new("L", (w, h))
    noise.putdata([128 + rnd.randint(-7, 7) for _ in range(w * h)])
    noise = noise.resize((w * S, h * S), Image.NEAREST)
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.055)


def centred_text(img, text: str, size: int, w: int, h: int, rules: bool):
    """Placed by measured ink, not bounding box — a box centres slightly low."""
    d = ImageDraw.Draw(img)
    f = font(size)
    bb = d.textbbox((0, 0), text, font=f)
    tw = bb[2] - bb[0]
    x = (w * S - tw) // 2 - bb[0]
    y = (h * S) // 2 - (bb[3] - bb[1]) // 2 - bb[1] - 6 * S
    d.text((x, y), text, font=f, fill=INK)
    if rules:
        mid = (h * S) // 2 - 4 * S
        d.line([(x - 90 * S, mid), (x - 34 * S, mid)], fill=RULE, width=2 * S)
        d.line([(x + tw + 34 * S, mid), (x + tw + 90 * S, mid)], fill=RULE, width=2 * S)


def save(img, w, h, name):
    grain(img, w, h).resize((w, h), Image.LANCZOS).save(OUT / name, "PNG")
    print(f"  assets/{name}  {w}x{h}")


# 1200x630 cover
W, H = 1200, 630
img = field(W, H, [
    (600, 180, 300, (99, 102, 241, 110)),
    (860, 520, 230, (217, 70, 239, 80)),
    (300, 470, 220, (56, 189, 248, 70)),
])
centred_text(img, NAME, 104, W, H, rules=True)
save(img, W, H, "cover.png")

# 800x800 monogram avatar — a single letter survives being shown at 32px
A = 800
img = field(A, A, [
    (400, 240, 260, (99, 102, 241, 115)),
    (560, 620, 210, (217, 70, 239, 85)),
    (200, 560, 200, (56, 189, 248, 75)),
])
centred_text(img, NAME[0].upper(), 380, A, A, rules=False)
save(img, A, A, "avatar.png")

# 800x800 wordmark avatar — for places that render the square large
img = field(A, A, [
    (400, 240, 260, (99, 102, 241, 115)),
    (560, 620, 210, (217, 70, 239, 85)),
    (200, 560, 200, (56, 189, 248, 75)),
])
centred_text(img, NAME, 96, A, A, rules=False)
save(img, A, A, "avatar-wordmark.png")

print(f'\nGasbin brand assets rendered for "{NAME}"')
