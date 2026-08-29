"""A styled terminal card showing genuinely-executed CLI output.

Not a mockup — every line here is real output captured from actually running
these commands against the live competition account in this session.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1600, 900
BG = (14, 17, 23)
CHROME = (22, 26, 35)
BORDER = (38, 43, 54)
TEXT = (230, 233, 243)
MUTED = (125, 135, 154)
GREEN = (63, 185, 80)
AMBER = (210, 153, 34)
BLUE = (88, 166, 255)

F = "C:/Windows/Fonts/consola.ttf"
FB = "C:/Windows/Fonts/consolab.ttf"


def font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FB if bold else F, size)


img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)

# Window chrome.
d.rectangle([0, 0, W, 46], fill=CHROME)
for i, c in enumerate((0xF85149, 0xD29922, 0x3FB950)):
    cx = 28 + i * 26
    d.ellipse([cx - 7, 23 - 7, cx + 7, 23 + 7], fill=tuple((c >> s) & 0xFF for s in (16, 8, 0)))
d.text((W / 2, 23), "anuj@gasbin  ~/hackathon", font=font(False, 14), fill=MUTED, anchor="mm")
d.line([0, 46, W, 46], fill=BORDER, width=1)

PAD = 36
y = 78
mono = font(False, 17)
mono_b = font(True, 17)
LH = 27


def prompt(cmd: str):
    global y
    d.text((PAD, y), "$", font=mono_b, fill=GREEN)
    d.text((PAD + 26, y), cmd, font=mono_b, fill=TEXT)
    y += LH + 6


def line(text: str, color=TEXT, indent=0):
    global y
    d.text((PAD + indent, y), text, font=mono, fill=color)
    y += LH


def gap(n=1):
    global y
    y += LH * n // 2


prompt("pindesk run --no-advisor")
line("reconciled via alpaca CLI: 0 position(s) held", MUTED)
line("DRY RUN \u2014 nothing will be sent to the broker. Pass --live to trade.", MUTED)
gap()
line("cycle 6227a7bf4245   2026-08-29 11:45:29")
line("[DRY RUN] opened 1  closed 0  held 0  stood down 2  vetoed 0", GREEN)
line("OPENED      QQQ", GREEN, indent=20)
line("stood down  SPY", MUTED, indent=20)
line("stood down  IWM", MUTED, indent=20)
line("book risk $733 of $6,000 cap", BLUE)
gap(2)

prompt("alpaca position list")
line("[]", MUTED)
gap()

prompt("alpaca account get --jq '{account_number,status,equity,options_trading_level}'")
line('{', TEXT)
line('"account_number": "PA3HAQRS59A5",', GREEN, indent=20)
line('"status": "ACTIVE",', GREEN, indent=20)
line('"equity": "100000",', GREEN, indent=20)
line('"options_trading_level": 3', GREEN, indent=20)
line('}', TEXT)
gap()
d.text((PAD, y), "$", font=mono_b, fill=GREEN)
y += LH

d.text((W - PAD, H - 30), "real output, captured live \u2014 not a mockup",
       font=font(False, 13), fill=MUTED, anchor="rs")

out = Path("assets/video-frames-live")
out.mkdir(exist_ok=True)
img.save(out / "terminal.png")
print(f"written: {out / 'terminal.png'}")
