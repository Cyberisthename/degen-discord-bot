"""Pillow visuals for the Mega Update: crew banners, the weekly Crew War scoreboard and the Degen Server Awards card.
Small canvases (<= 1000x~700) so they stay light on a 256 MB host. All text is cleaned to printable letters/numbers/punctuation."""
from __future__ import annotations

import random
import unicodedata

from PIL import Image, ImageDraw

from . import imagegen as ig

W = 1000


def txt(s, limit=40):
    s = ig.clean(s, limit * 2)
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] in ("L", "N", "P", "Z") or ch in "+-=$%&#")
    return " ".join(s.split())[:limit] or "?"


def rgb(color):
    c = int(color or 0) & 0xFFFFFF
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _bg(size, color, seed):
    base = rgb(color)
    top = _mix(base, (10, 10, 18), 0.25)
    bottom = _mix(base, (5, 5, 10), 0.85)
    img = ig.gradient(size, top, bottom).convert("RGB")
    d = ImageDraw.Draw(img, "RGBA")
    rng = random.Random(seed)
    w, h = size
    for _ in range(9):       # diagonal hype stripes
        x = rng.randint(-h, w)
        d.polygon([(x, 0), (x + 40, 0), (x + 40 - h, h), (x - h, h)], fill=(255, 255, 255, rng.randint(8, 22)))
    for _ in range(40):      # sparks
        x, y, r = rng.randint(0, w), rng.randint(0, h), rng.randint(1, 3)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, rng.randint(40, 120)))
    return img


def crew_banner(name, color, members, points, rank, motto="", total=0):
    """Crew banner PNG bytes."""
    img = _bg((W, 420), color, ig.seed_of("crew", name))
    d = ImageDraw.Draw(img, "RGBA")
    accent = _mix(rgb(color), (255, 255, 255), 0.35)
    d.rectangle((0, 0, W, 14), fill=accent)
    d.rectangle((0, 406, W, 420), fill=accent)
    ig.block(d, W // 2, 34, "CREW", "bebas", 40, 900, 46, (255, 255, 255, 200))
    ig.block(d, W // 2, 78, txt(name, 28).upper(), "anton", 120, 920, 140, (255, 255, 255), smin=40, stroke=4,
             stroke_fill=(0, 0, 0), max_lines=1, shadow=(6, 6, (0, 0, 0, 150)))
    if motto:
        ig.block(d, W // 2, 222, '"' + txt(motto, 60) + '"', "typewriter", 28, 860, 40, (235, 235, 235), smin=16, max_lines=1)
    stats = [("MEMBERS", str(members)), ("WAR PTS", f"{int(points):,}"), ("RANK", f"#{rank}" if rank else "-"), ("ALL-TIME", f"{int(total):,}")]
    cw = W // len(stats)
    for i, (k, v) in enumerate(stats):
        cx = cw * i + cw // 2
        d.rounded_rectangle((cx - cw // 2 + 18, 272, cx + cw // 2 - 18, 392), 18, fill=(0, 0, 0, 120), outline=accent, width=3)
        ig.block(d, cx, 284, v, "anton", 56, cw - 50, 64, (255, 255, 255), smin=20, max_lines=1)
        ig.block(d, cx, 352, k, "bebas", 30, cw - 50, 32, accent, max_lines=1)
    return ig.to_png(img)


def war_board(rows, week, title="WEEKLY CREW WAR"):
    """rows: [(name, color, points)] best first. Scoreboard PNG bytes."""
    rows = list(rows)[:8] or [("No crews yet", 0x555555, 0)]
    h = 170 + 78 * len(rows) + 30
    img = _bg((W, h), 0x8E44AD, ig.seed_of("war", week))
    d = ImageDraw.Draw(img, "RGBA")
    ig.block(d, W // 2, 22, title, "anton", 76, 940, 90, (255, 255, 255), stroke=3, stroke_fill=(0, 0, 0), max_lines=1)
    ig.block(d, W // 2, 112, f"WEEK {week}", "bebas", 36, 900, 40, (255, 215, 80), max_lines=1)
    top = max(1, max(p for _n, _c, p in rows))
    medals = [(255, 215, 0), (200, 200, 210), (205, 127, 50)]
    for i, (name, color, pts) in enumerate(rows):
        y = 170 + i * 78
        c = rgb(color) if color else (120, 120, 120)
        d.rounded_rectangle((30, y, W - 30, y + 64), 14, fill=(0, 0, 0, 140))
        bar = int((W - 520) * (pts / top)) if pts else 0
        if bar:
            d.rounded_rectangle((330, y + 12, 330 + bar, y + 52), 10, fill=c + (230,))
        badge = medals[i] if i < 3 else (90, 90, 110)
        d.ellipse((44, y + 8, 92, y + 56), fill=badge)
        ig.block(d, 68, y + 14, str(i + 1), "anton", 32, 44, 36, (20, 20, 20), max_lines=1)
        ig.block(d, 106, y + 14, txt(name, 16), "bebas", 38, 215, 40, (255, 255, 255), align="left", max_lines=1, smin=18,
                 stroke=2, stroke_fill=(0, 0, 0))
        ig.block(d, W - 60, y + 12, f"{int(pts):,}", "anton", 40, 140, 44, (255, 255, 255), max_lines=1)
    return ig.to_png(img)


def awards_card(server, awards):
    """awards: [(title, winner, value_text, caption)]. 'Degen Server Awards' card PNG bytes."""
    awards = list(awards)[:6] or [("NO WINNERS", "Nobody", "-", "Play some games first.")]
    cols = 2
    rows = (len(awards) + cols - 1) // cols
    h = 190 + rows * 230 + 30
    img = _bg((W, h), 0xB8860B, ig.seed_of("awards", server))
    d = ImageDraw.Draw(img, "RGBA")
    ig.block(d, W // 2, 22, "DEGEN SERVER AWARDS", "anton", 78, 950, 92, (255, 230, 120), stroke=4, stroke_fill=(40, 20, 0),
             max_lines=1, shadow=(5, 5, (0, 0, 0, 160)))
    ig.block(d, W // 2, 118, txt(server, 40).upper() + " WRAPPED", "bebas", 40, 900, 46, (255, 255, 255), max_lines=1)
    pw = (W - 90) // cols
    for i, (title, winner, value, cap) in enumerate(awards):
        r, c = divmod(i, cols)
        x0, y0 = 30 + c * (pw + 30), 190 + r * 230
        d.rounded_rectangle((x0, y0, x0 + pw, y0 + 210), 20, fill=(0, 0, 0, 150), outline=(255, 215, 80), width=3)
        cx = x0 + pw // 2
        ig.block(d, cx, y0 + 12, txt(title, 30).upper(), "bebas", 38, pw - 30, 42, (255, 215, 80), max_lines=1)
        ig.block(d, cx, y0 + 56, txt(winner, 22), "anton", 50, pw - 30, 58, (255, 255, 255), smin=20, max_lines=1, stroke=2,
                 stroke_fill=(0, 0, 0))
        ig.block(d, cx, y0 + 118, txt(value, 36), "bebas", 28, pw - 30, 30, (200, 230, 255), max_lines=1)
        ig.block(d, cx, y0 + 152, txt(cap, 90), "sans", 20, pw - 36, 50, (235, 235, 235), smin=12, max_lines=2)
    return ig.to_png(img)
