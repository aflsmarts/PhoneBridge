"""Draw PhoneBridge's app icon (our own design) as a multi-size Windows .ico and a PNG.

Two phone outlines on a blue rounded square, joined by a curved arrow: "from this phone
to that one". Drawn at 1024 px and scaled down, so every size is crisp.

    python tools/make_icon.py   # packaging/phonebridge.ico, and the window icon PNG
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ACCENT = (37, 87, 214)       # theme accent #2557D6
ACCENT_DARK = (24, 61, 160)
WHITE = (255, 255, 255)
SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
S = 1024


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Background: rounded square with a subtle vertical gradient.
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), radius=220, fill=255)
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        color = tuple(int(a + (b - a) * t) for a, b in zip(ACCENT, ACCENT_DARK, strict=True))
        gd.line([(0, y), (S, y)], fill=(*color, 255))
    img.paste(grad, (0, 0), mask)

    # Two phones: outline (left, "from") and filled (right, "to").
    def phone(x: int, y: int, filled: bool) -> None:
        box = (x, y, x + 250, y + 450)
        if filled:
            d.rounded_rectangle(box, radius=48, fill=WHITE)
            d.rounded_rectangle((x + 30, y + 60, x + 220, y + 390), radius=16, fill=ACCENT)
        else:
            d.rounded_rectangle(box, radius=48, outline=WHITE, width=34)
        d.rounded_rectangle((x + 95, y + 24, x + 155, y + 40), radius=8,
                            fill=ACCENT if filled else WHITE)

    phone(190, 380, filled=False)
    phone(584, 380, filled=True)

    # Arrow arching over the phones, from left to right.
    d.arc((300, 170, 724, 560), start=200, end=340, fill=WHITE, width=40)
    tip_x, tip_y = 703, 293
    d.polygon([(tip_x + 46, tip_y + 6), (tip_x - 40, tip_y - 30), (tip_x - 12, tip_y + 64)],
              fill=WHITE)
    return img


def main(out_dir: str = "packaging") -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    big = draw()
    png = big.resize((512, 512), Image.Resampling.LANCZOS)
    png.save(out / "phonebridge.png")
    big.save(out / "phonebridge.ico", sizes=[(s, s) for s in SIZES])
    assets = Path(__file__).resolve().parents[1] / "src" / "phonebridge" / "ui" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    png.resize((256, 256), Image.Resampling.LANCZOS).save(assets / "phonebridge.png")
    print(f"Wrote {out / 'phonebridge.ico'}, {out / 'phonebridge.png'} and {assets / 'phonebridge.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
