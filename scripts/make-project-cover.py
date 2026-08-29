"""Pin Desk project cover — 1200x630 PNG, real gamma data.

Unlike the Gasbin team assets, this one is deliberately project-specific: the
chart is the actual SPY dealer-gamma map from 2026-08-27, the same numbers the
desk traded off, not a decorative graphic. Same rendering quality bar as the
team covers — supersampled, grained, vignetted — applied to a chart instead of
a wordmark.
"""

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1200, 630
S = 2

BG_TOP, BG_BOTTOM = (13, 16, 24), (8, 10, 15)
SURFACE = (17, 21, 31)
TEXT = (232, 236, 243)
MUTED = (125, 135, 154)
GREEN = (63, 185, 80)
RED = (248, 81, 73)
BLUE = (88, 166, 255)
AMBER = (210, 153, 34)

F = "C:/Windows/Fonts/"
OUT = Path("assets")
OUT.mkdir(exist_ok=True)

data = json.loads(Path("data/_cover_gex.json").read_text(encoding="utf-8"))
bars = sorted(data["bars"], key=lambda b: b["k"])
spot, flip, pin = data["spot"], data["flip"], data["pin"]


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(F + name, size * S)


def rgba(c, a):
    return (c[0], c[1], c[2], a)


def vwash(w, h, top, bottom):
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for i in range(h):
        t = i / h
        d.line([(0, i), (w, i)], fill=tuple(int(top[c] + (bottom[c] - top[c]) * t) for c in range(3)))
    return img


def grain(img, amount=6):
    rnd = random.Random(11)
    w, h = img.size[0] // S, img.size[1] // S
    noise = Image.new("L", (w, h))
    noise.putdata([128 + rnd.randint(-amount, amount) for _ in range(w * h)])
    noise = noise.resize(img.size, Image.NEAREST)
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.05)


img = vwash(W * S, H * S, BG_TOP, BG_BOTTOM)

# Soft bloom, upper right, echoing the team palette without copying it —
# green-tinted since this project's thesis lives in the gamma-positive story.
glow = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
gd = ImageDraw.Draw(glow)
gd.ellipse([(980 - 260) * S, (90 - 260) * S, (980 + 260) * S, (90 + 260) * S], fill=rgba(GREEN, 55))
gd.ellipse([(1120 - 190) * S, (300 - 190) * S, (1120 + 190) * S, (300 + 190) * S], fill=rgba(BLUE, 40))
glow = glow.filter(ImageFilter.GaussianBlur(radius=110 * S))
img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
d = ImageDraw.Draw(img)

# --- header ---------------------------------------------------------------
d.text((70 * S, 56 * S), "ALPACA AI TRADING AGENTS HACKATHON",
       font=font("consola.ttf", 14), fill=MUTED)

d.text((68 * S, 92 * S), "Pin Desk", font=font("arialbd.ttf", 70), fill=TEXT)

tagline = "It doesn't predict direction. It finds where dealers pin the market."
d.text((72 * S, 170 * S), tagline, font=font("arial.ttf", 23), fill=(215, 220, 232))

subline = "Dealer-gamma options desk  \u00b7  12 deterministic risk gates  \u00b7  the model can only shrink a trade, never grow one"
d.text((72 * S, 205 * S), subline, font=font("arial.ttf", 15), fill=MUTED)

# --- chart panel ------------------------------------------------------------
CX, CY, CW, CH = 70, 268, W - 140, 268
d.rounded_rectangle([CX * S, CY * S, (CX + CW) * S, (CY + CH) * S], radius=10 * S,
                     fill=SURFACE, outline=(38, 43, 54), width=1 * S)

pad = 26
ks = [b["k"] for b in bars]
gs = [b["g"] for b in bars]
kmin, kmax = min(ks), max(ks)
gmax = max(abs(min(gs)), abs(max(gs))) or 1.0
zero_y = CY + CH / 2
plot_left, plot_right = CX + pad, CX + CW - pad
plot_top, plot_bottom = CY + pad, CY + CH - pad


def x_of(k):
    return plot_left + (k - kmin) / (kmax - kmin) * (plot_right - plot_left)


def y_of(g):
    half = (plot_bottom - plot_top) / 2
    return zero_y - (g / gmax) * (half - 4)


d.line([(plot_left * S, zero_y * S), (plot_right * S, zero_y * S)], fill=(45, 51, 64), width=1 * S)

bar_w = max(2.5, (plot_right - plot_left) / len(bars) * 0.6)
for b in bars:
    x = x_of(b["k"])
    y1 = y_of(b["g"]) if b["g"] >= 0 else zero_y
    y2 = zero_y if b["g"] >= 0 else y_of(b["g"])
    color = GREEN if b["g"] >= 0 else RED
    d.rectangle([(x - bar_w / 2) * S, y1 * S, (x + bar_w / 2) * S, y2 * S], fill=rgba(color, 235))

for value, color, label in ((flip, BLUE, "FLIP"), (pin, AMBER, "PIN")):
    if not (kmin <= value <= kmax):
        continue
    x = x_of(value)
    for yy in range(int(plot_top), int(plot_bottom), 9):
        d.line([(x * S, yy * S), (x * S, (yy + 5) * S)], fill=rgba(color, 220), width=2 * S)
    lf = font("consola.ttf", 12)
    bb = d.textbbox((0, 0), label, font=lf)
    d.text((x * S - (bb[2] - bb[0]) / 2, (plot_top - 18) * S), label, font=lf, fill=color)

x = x_of(spot)
d.line([(x * S, plot_top * S), (x * S, plot_bottom * S)], fill=rgba(TEXT, 255), width=2 * S)
lf = font("consola.ttf", 12)
bb = d.textbbox((0, 0), "SPOT", font=lf)
d.text((x * S - (bb[2] - bb[0]) / 2, (plot_top - 18) * S), "SPOT", font=lf, fill=TEXT)

d.text((CX * S + 4 * S, (CY + CH - 20) * S),
       "SPY dealer gamma exposure by strike  \u00b7  real recorded chain, 2026-08-27",
       font=font("consola.ttf", 13), fill=MUTED)
right_label = "Alpaca Trading API \u00b7 CLI \u00b7 options mleg"
rb = d.textbbox((0, 0), right_label, font=font("consola.ttf", 13))
d.text(((CX + CW) * S - (rb[2] - rb[0]) - 4 * S, (CY + CH - 20) * S),
       right_label, font=font("consola.ttf", 13), fill=MUTED)

img = grain(img)
img = img.resize((W, H), Image.LANCZOS)
img.save(OUT / "project-cover.png", "PNG")
print("assets/project-cover.png  1200x630")
