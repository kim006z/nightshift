#!/usr/bin/env python3
"""1350x900 (3:2) Devpost thumbnail for Nightshift, drawn from the live screenshot."""
from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parents[1]
SHOTS = ROOT / "screenshots"
OUT = ROOT / "docs" / "thumbnail.png"
W, H = 1350, 900

BG = (9, 12, 17)
CARD = (15, 21, 29)
TEXT = (238, 242, 246)
MUTED = (142, 158, 175)
TEAL = (45, 212, 191)
TEAL_DARK = (17, 94, 89)
AMBER = (245, 158, 11)

BOLD = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
SANS = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
MONO = "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def main() -> None:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # brand
    d.rounded_rectangle([64, 52, 110, 98], radius=12, fill=TEAL_DARK, outline=TEAL, width=3)
    d.ellipse([78, 66, 96, 84], fill=TEAL)
    d.text((126, 56), "Nightshift", font=font(BOLD, 46), fill=TEXT)
    d.text((128, 108), "an on-call agent that knows when not to page you", font=font(SANS, 21), fill=MUTED)

    # headline
    d.text((64, 176), "8 incidents,", font=font(BOLD, 64), fill=TEXT)
    d.text((64, 250), "8/8 right calls,", font=font(BOLD, 64), fill=TEXT)
    d.text((64, 324), "0 actions alone.", font=font(BOLD, 64), fill=TEAL)

    # stat rows
    stats = [
        ("4", "human approvals · no destructive action ran unapproved"),
        ("7,777 tok", "and 23.8 s per case on a free-tier model"),
        ("160", "trace events a reviewer can audit"),
        ("32", "tests without a key · CI green"),
    ]
    y = 442
    for big, label in stats:
        d.rounded_rectangle([64, y + 4, 71, y + 58], radius=3, fill=TEAL)
        d.text((88, y), big, font=font(BOLD, 34), fill=TEAL)
        d.text((88, y + 40), label, font=font(SANS, 20), fill=MUTED)
        y += 96

    d.text((64, H - 48), "multi-agent on-call responder · approval gate · traceable · Python + Gemini",
           font=font(SANS, 19), fill=MUTED)

    # screenshot card on the right
    shot = Image.open(SHOTS / "01-case-room.png").convert("RGB")
    crop = shot.crop((340, 90, 1560, 800))           # headline, stats and alert cards
    cw = 610
    ch = int(crop.height * cw / crop.width)
    crop = crop.resize((cw, ch), Image.LANCZOS)
    sx, sy = 690, 250
    d.rounded_rectangle([sx - 12, sy - 12, sx + cw + 12, sy + ch + 12], radius=18, fill=CARD, outline=(50, 65, 82), width=2)
    img.paste(crop, (sx, sy))

    d.rectangle([0, H - 16, W, H], fill=TEAL)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    print("wrote", OUT, img.size)


if __name__ == "__main__":
    main()
