"""Renders the responder's replay: an animated GIF of stick figures only."""

from __future__ import annotations

import io
import time

from PIL import Image, ImageDraw, ImageFont

from . import skeleton as sk

BG = (14, 17, 28)
GRID = (32, 38, 58)
try:
    FONT = ImageFont.load_default(size=13)
except TypeError:  # older Pillow
    FONT = ImageFont.load_default()

COLORS = [(155, 123, 255), (90, 200, 255), (255, 196, 70), (140, 240, 150), (190, 140, 255)]


def render_frame(people, aspect, w=480, label="", level_color=(155, 123, 255)):
    h = int(w / aspect)
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    for gx in range(0, w, 40):
        d.line([(gx, 0), (gx, h)], fill=GRID)
    for gy in range(0, h, 40):
        d.line([(0, gy), (w, gy)], fill=GRID)
    for p in people:
        c = COLORS[(p["id"] - 1) % len(COLORS)]
        pts = [(x * w, y * h) for x, y in p["kp"]]
        for a, b in sk.EDGES:
            d.line([pts[a], pts[b]], fill=c, width=4)
        hx, hy = pts[sk.NOSE]
        r = max(6, sk.dist(pts[sk.LSH], pts[sk.RSH]) * 0.45)
        d.ellipse([hx - r, hy - r, hx + r, hy + r], outline=c, width=3)
    d.rectangle([0, 0, w, 22], fill=(0, 0, 0))
    d.text((8, 4), "UMBRA  |  stick-figure replay  |  no faces stored", fill=(200, 205, 220), font=FONT)
    if label:
        d.rectangle([0, h - 22, w, h], fill=(0, 0, 0))
        d.text((8, h - 18), label, fill=level_color, font=FONT)
    return img


def render_gif(pose_entries, aspect, fps=5, width=480) -> bytes | None:
    """pose_entries: list of (t, people). Returns GIF bytes."""
    if not pose_entries:
        return None
    t_start, t_end = pose_entries[0][0], pose_entries[-1][0]
    frames, i, step = [], 0, 1.0 / fps
    t = t_start
    while t <= t_end + 1e-6:
        while i + 1 < len(pose_entries) and pose_entries[i + 1][0] <= t:
            i += 1
        stamp = time.strftime("%H:%M:%S", time.localtime(t))
        frames.append(render_frame(pose_entries[i][1], aspect, width, f"{stamp}   " + ("alert moment" if t_end - t < 0.5 else f"{t - t_end:.0f} s")))
        t += step
    if not frames:
        return None
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:],
                   duration=int(1000 / fps), loop=0, optimize=False)
    return buf.getvalue()
