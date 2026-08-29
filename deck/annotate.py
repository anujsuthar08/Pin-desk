"""Add arrow/highlight pointer annotations to two video frames.

Deliberately restrained: the deck's own amber gate borders already act as a
pointer on slide 7, so duplicating that with a drawn arrow would be noise.
Only the two moments that need an explicit "look here" get one — the pin bar
on the gamma chart, and the clamp result on the AI-layer slide, which is the
single most important number in the whole video.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SRC = Path("assets/video-frames")
F = "C:/Windows/Fonts/arialbd.ttf"

AMBER = (210, 153, 34)
GREEN = (63, 185, 80)
WHITE = (247, 249, 253)


def arrow(draw: ImageDraw.ImageDraw, start, end, color, width=5, head=16):
    """A straight pointer arrow with a filled triangular head."""
    import math

    draw.line([start, end], fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    for side in (0.5, -0.5):
        a = angle + math.pi - side
        pt = (end[0] + head * math.cos(a), end[1] + head * math.sin(a))
        draw.line([end, pt], fill=color, width=width)


def ring(draw: ImageDraw.ImageDraw, cx, cy, r, color, width=4):
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=width)


# --- slide 4: point at the pin bar on the gamma chart ----------------------
img = Image.open(SRC / "slide-04.png").convert("RGB")
d = ImageDraw.Draw(img)

# Pin bar sits at roughly (783, 470) on the chart; the "PIN 780.00" stat
# card is to the right. Arrow runs from just left of the stat card in to the
# bar itself, with a ring marking the exact spot.
ring(d, 783, 460, 34, AMBER, width=4)
arrow(d, (1140, 718), (830, 480), AMBER, width=5, head=18)

img.save(SRC / "slide-04.png")

# --- slide 6: point at the clamp result -------------------------------------
img = Image.open(SRC / "slide-06.png").convert("RGB")
d = ImageDraw.Draw(img)

# Highlight box around "Final size / 1 contract" row.
box = (988, 494, 1480, 540)
d.rounded_rectangle(box, radius=8, outline=GREEN, width=4)

# Arrow from "Conviction 0.60" down to the highlighted row, showing the
# causal link between the model's number and the clamp's result.
arrow(d, (1452, 452), (1452, 490), GREEN, width=5, head=16)

img.save(SRC / "slide-06.png")

print("annotated: slide-04.png (pin bar), slide-06.png (clamp result)")
