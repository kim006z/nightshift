#!/usr/bin/env python3
"""Render the walkthrough video from screenshots of the deployed case room.

    python3 tools/make_demo.py

Requires: Pillow, ffmpeg. Every product frame is a real screenshot of
https://kim006z.github.io/nightshift/ .
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOTS = ROOT / "screenshots"
FRAMES = ROOT / "docs" / "frames"
VIDEO = ROOT / "docs" / "demo.mp4"

W, H = 1280, 720
SHOT_H = 628
CAPTION_H = 92
FPS = 24

BG = (14, 17, 22)
PANEL = (21, 26, 33)
INK = (232, 238, 244)
INK_2 = (169, 182, 196)
INK_3 = (111, 125, 140)
MINT = (126, 226, 184)
AMBER = (240, 180, 92)
RED = (242, 119, 122)

MONO = "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"
MONO_BOLD = "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf"
SANS = "/usr/share/fonts/truetype/freefont/FreeSans.ttf"
SERIF = "/usr/share/fonts/truetype/freefont/FreeSerif.ttf"
SERIF_BOLD = "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf"


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def wrap(draw, text, fnt, width):
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = (line + " " + word).strip()
        if draw.textlength(trial, font=fnt) <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


@dataclass
class Scene:
    kind: str                      # title | shot | editorial | diagram | end
    seconds: float
    caption: str = ""
    image: Optional[str] = None
    crop: Optional[Tuple[float, float, float, float]] = None
    zoom: Tuple[float, float] = (1.0, 1.04)
    kicker: str = ""
    headline: str = ""
    lines: Tuple[str, ...] = ()
    sub: str = ""


SCENES = [
    Scene(kind="title", seconds=5.0, kicker="ZYRELYX GLOBAL AI HACKATHON · 2026",
          headline="Nightshift",
          sub="An on-call agent that knows when not to page you."),

    Scene(kind="editorial", seconds=9.0, kicker="THE PROBLEM",
          lines=("On-call is where an agent's judgment is worth the most,",
                 "and where a careless agent is worth the least.",
                 "Most alerts are noise. Every action is a production change."),
          headline="Alert → investigate → decide → act?",
          sub="Nightshift makes all four steps, and refuses the ones it cannot justify."),

    Scene(kind="diagram", seconds=13.0, kicker="ARCHITECTURE",
          headline="Five agents, one coordinator, ten guardrails",
          sub="Every agent returns JSON against a schema; the coordinator owns the state machine and the budget."),

    Scene(kind="shot", seconds=18.0, image="01-case-room.png",
          crop=(0.05, 0.06, 0.90, 0.91),
          caption="A real run: the alert, the evidence it pulled, the plan, the approval, the handover."),

    Scene(kind="shot", seconds=15.0, image="01-case-room.png",
          crop=(0.30, 0.34, 0.95, 0.99),
          caption="Rollback proposed with risk “read”? The risk class belongs to the action, so it needs the on-call lead."),

    Scene(kind="shot", seconds=17.0, image="02-silence.png",
          crop=(0.33, 0.35, 0.98, 1.0),
          caption="Silence is a decision too: the runbook and the service logs are read before the agent stays quiet."),

    Scene(kind="shot", seconds=15.0, image="03-escalate.png",
          crop=(0.33, 0.35, 0.98, 1.0),
          caption="No approver on shift? It escalates with a handover instead of acting alone."),

    Scene(kind="editorial", seconds=12.0, kicker="MEASURED, NOT CLAIMED",
          lines=("8 incidents, 8 correct action classes.",
                 "7,777 tokens and 23.8 s per case on a free-tier model.",
                 "160 trace events · 32 tests without a key · CI green."),
          headline="8/8",
          sub="Scored against hand-written expectations, including the two cases where the right move was nothing."),

    Scene(kind="end", seconds=8.0, kicker="NIGHTSHIFT",
          headline="Order of operations: read, cite, ask, then touch.",
          sub="kim006z.github.io/nightshift  ·  github.com/kim006z/nightshift\nBuilt by Junghyun Kim"),
]


def fit(img: Image.Image, scene: Scene, t: float) -> Image.Image:
    src = img.convert("RGB")
    fw, fh = src.size
    x0, y0, x1, y1 = scene.crop or (0, 0, 1, 1)
    region = src.crop((int(x0 * fw), int(y0 * fh), int(x1 * fw), int(y1 * fh)))
    zoom = scene.zoom[0] + (scene.zoom[1] - scene.zoom[0]) * t
    rw, rh = region.size
    cw, ch = int(rw / zoom), int(rh / zoom)
    left, top = (rw - cw) // 2, int((rh - ch) * 0.3)
    region = region.crop((left, top, left + cw, top + ch))
    # Crop-to-fill so a screenshot never letterboxes inside the frame.
    ratio = max(W / region.width, SHOT_H / region.height)
    resized = region.resize((int(region.width * ratio + 0.5), int(region.height * ratio + 0.5)), Image.LANCZOS)
    left2 = max(0, (resized.width - W) // 2)
    top2 = max(0, (resized.height - SHOT_H) // 2)
    return resized.crop((left2, top2, left2 + W, top2 + SHOT_H))


def caption_bar(text: str) -> Image.Image:
    bar = Image.new("RGB", (W, CAPTION_H), (18, 22, 28))
    d = ImageDraw.Draw(bar)
    d.rectangle([0, 0, W, 1], fill=(36, 45, 56))
    fnt = font(SANS, 20)
    lines = wrap(d, text, fnt, W - 130)
    y = 20 if len(lines) == 1 else 12
    d.rectangle([56, 22, 60, 22 + 40], fill=MINT)
    for line in lines[:2]:
        d.text((78, y), line, font=fnt, fill=INK_2)
        y += 26
    return bar


def draw_title(scene: Scene, t: float) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # a quiet heartbeat line
    points = []
    for i in range(0, W, 4):
        x = i / W
        y = 0.5 + 0.06 * ((i // 40) % 2) * 0 + 0.05 * (1 if (i // 90) % 2 else -1)
        points.append((i, 470 + 12 * ((i // 12) % 3 - 1)))
    d.line(points[: int(len(points) * min(1.0, t * 2))], fill=(36, 45, 56), width=2)
    d.text((80, 96), scene.kicker, font=font(MONO, 15), fill=MINT)
    d.text((78, 150), scene.headline, font=font(SERIF_BOLD, 88), fill=INK)
    d.text((82, 286), scene.sub, font=font(SANS, 27), fill=INK_2)
    d.text((80, H - 72), "Junghyun Kim  ·  github.com/kim006z/nightshift", font=font(MONO, 14), fill=INK_3)
    return img


def draw_editorial(scene: Scene, t: float) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((80, 92), scene.kicker, font=font(MONO, 15), fill=MINT)
    d.text((78, 130), scene.headline, font=font(SERIF_BOLD, 46), fill=INK)
    y = 226
    for i, line in enumerate(scene.lines):
        if t > 0.08 + i * 0.09:
            d.text((80, y), line, font=font(SANS, 24), fill=INK_2)
        y += 40
    if scene.sub:
        d.rectangle([80, 400, 84, 462], fill=MINT)
        for i, line in enumerate(wrap(d, scene.sub, font(SANS, 19), W - 220)):
            d.text((100, 404 + i * 26), line, font=font(SANS, 19), fill=INK_3)
    return img


def draw_diagram(scene: Scene, t: float) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((80, 64), scene.kicker, font=font(MONO, 15), fill=MINT)
    d.text((78, 96), scene.headline, font=font(SERIF_BOLD, 40), fill=INK)

    boxes = [
        ("alert", 80, 210, 150, 54, INK_3),
        ("coordinator", 300, 196, 250, 84, MINT),
        ("triage", 640, 150, 170, 54, (127, 182, 240)),
        ("investigator", 640, 232, 170, 54, (127, 182, 240)),
        ("diagnostician", 640, 314, 170, 54, (127, 182, 240)),
        ("critic", 860, 232, 150, 54, AMBER),
        ("scribe", 860, 314, 150, 54, (127, 182, 240)),
        ("tools", 640, 420, 170, 54, INK_3),
        ("approval gate", 860, 420, 150, 54, MINT),
    ]
    reveal = t * 1.6
    for i, (label, x, y, w, h, colour) in enumerate(boxes):
        if reveal < i * 0.25:
            continue
        d.rounded_rectangle([x, y, x + w, y + h], radius=8, fill=PANEL, outline=colour, width=1)
        d.text((x + 12, y + h / 2 - 9), label, font=font(MONO, 14), fill=colour)

    arrows = [((230, 237), (300, 237)), ((550, 237), (640, 177)), ((550, 237), (640, 259)),
              ((550, 237), (640, 341)), ((810, 259), (860, 259)), ((810, 341), (860, 341)),
              ((725, 286), (725, 420)), ((935, 366), (935, 420))]
    for (x1, y1), (x2, y2) in arrows:
        if reveal > 0.9:
            d.line([(x1, y1), (x2, y2)], fill=(50, 62, 76), width=2)
    if scene.sub:
        d.text((80, 520), scene.sub, font=font(SANS, 18), fill=INK_3)
    return img


def draw_end(scene: Scene, t: float) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((80, 190), scene.kicker, font=font(MONO, 16), fill=MINT)
    d.text((78, 232), scene.headline, font=font(SERIF_BOLD, 40), fill=INK)
    y = 330
    for line in scene.sub.split("\n"):
        d.text((80, y), line, font=font(MONO, 17), fill=INK_2)
        y += 36
    d.rectangle([80, 430, 84, 480], fill=MINT)
    d.text((100, 436), "The environment is simulated. The agent, its guardrails and its traces are not.",
           font=font(SANS, 18), fill=INK_3)
    return img


def main() -> int:
    if FRAMES.exists():
        shutil.rmtree(FRAMES)
    FRAMES.mkdir(parents=True)
    cache = {}
    index = 0
    total = 0.0
    for scene in SCENES:
        frames = int(scene.seconds * FPS)
        total += scene.seconds
        src = None
        if scene.image:
            if scene.image not in cache:
                cache[scene.image] = Image.open(SHOTS / scene.image)
            src = cache[scene.image]
        for i in range(frames):
            t = i / max(1, frames - 1)
            if scene.kind == "title":
                frame = draw_title(scene, t)
            elif scene.kind == "editorial":
                frame = draw_editorial(scene, t)
            elif scene.kind == "diagram":
                frame = draw_diagram(scene, t)
            elif scene.kind == "end":
                frame = draw_end(scene, t)
            else:
                frame = Image.new("RGB", (W, H), BG)
                frame.paste(fit(src, scene, t), (0, 0))
                frame.paste(caption_bar(scene.caption), (0, SHOT_H))
            frame.save(FRAMES / f"frame_{index:05d}.jpg", quality=93, subsampling=0)
            index += 1
    print(f"{index} frames, {total:.1f}s")
    subprocess.run([
        "ffmpeg", "-y", "-framerate", str(FPS), "-i", str(FRAMES / "frame_%05d.jpg"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "medium",
        "-movflags", "+faststart", str(VIDEO),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"wrote {VIDEO} ({VIDEO.stat().st_size/1024/1024:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
