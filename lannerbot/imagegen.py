"""Local image templates for Degen (Pillow only: no paid APIs, no network except the avatar download done by the cog).

Every template is a plain function  render_<name>(spec, avatar_bytes) -> PIL.Image  so it is easy to test.
Keep it light: 256 MB host. Avatars are decoded once at <=512px, everything else is drawn on one canvas.
"""
from __future__ import annotations

import io
import math
import os
import random
import re
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "fonts")
FONT_FILES = {
    "anton": "Anton-Regular.ttf",
    "bebas": "BebasNeue-Regular.ttf",
    "oswald": "Oswald-Variable.ttf",
    "playfair": "Playfair-Variable.ttf",
    "pacifico": "Pacifico-Regular.ttf",
    "typewriter": "SpecialElite-Regular.ttf",
    "sans": "DejaVuSans.ttf",
    "sansb": "DejaVuSans-Bold.ttf",
}
TEMPLATES = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "yard", "generic")
MAX_PIXELS = 4_000_000


_RENDER_SEM = None


def render_lock():
    """One shared lock so the image maker and the wheel never render at the same time (256 MB host)."""
    import asyncio
    global _RENDER_SEM
    if _RENDER_SEM is None:
        _RENDER_SEM = asyncio.Semaphore(1)
    return _RENDER_SEM


# ---------------------------------------------------------------- spec
@dataclass
class Spec:
    template: str = "generic"
    name: str = ""            # the target's display name
    title: str = ""
    caption: str = ""
    lines: list = field(default_factory=list)
    extras: dict = field(default_factory=dict)   # bounty:int, rarity:str, stats:dict, date:str ...


def clean(s, limit=80):
    """Printable BMP text only (fonts have no emoji), collapsed whitespace, clipped."""
    s = "" if s is None else str(s)
    s = "".join(ch for ch in s if ch.isprintable() and ord(ch) <= 0xFFFF and not (0xD800 <= ord(ch) <= 0xDFFF))
    s = re.sub(r"[\u200b-\u200f\u2060\ufe0f\u202a-\u202e]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].rstrip()


def seed_of(*parts):
    return zlib.crc32("|".join(str(p) for p in parts).encode("utf-8", "ignore")) & 0xFFFFFFFF


# ---------------------------------------------------------------- fonts & text
@lru_cache(maxsize=96)
def font(name, size, var=None):
    size = max(8, int(size))
    path = os.path.join(FONT_DIR, FONT_FILES.get(name, FONT_FILES["sans"]))
    try:
        f = ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)
        if var:
            try:
                f.set_variation_by_name(var)
            except Exception:
                pass
        return f
    except Exception:
        try:
            return ImageFont.load_default(size)
        except Exception:
            return ImageFont.load_default()


def text_w(draw, text, f, stroke=0):
    l, t, r, b = draw.textbbox((0, 0), text, font=f, stroke_width=stroke)
    return r - l


def line_h(f):
    a, d = f.getmetrics()
    return a + d


def wrap(draw, text, f, maxw, stroke=0):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        while text_w(draw, w, f, stroke) > maxw and len(w) > 1:   # break a monster word
            k = len(w)
            while k > 1 and text_w(draw, w[:k], f, stroke) > maxw:
                k -= 1
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:k])
            w = w[k:]
        trial = f"{cur} {w}".strip()
        if cur and text_w(draw, trial, f, stroke) > maxw:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def fit_lines(draw, text, fname, maxw, maxh, smax, smin=14, var=None, stroke=0, max_lines=6, spacing=1.0):
    """Biggest font size where the wrapped text fits in (maxw, maxh)."""
    size = smax
    while True:
        f = font(fname, size, var)
        lines = wrap(draw, text, f, maxw, stroke)
        h = len(lines) * line_h(f) * spacing
        if (len(lines) <= max_lines and h <= maxh) or size <= smin:
            return f, lines
        size -= 2


def block(draw, x, y, text, fname, smax, maxw, maxh, fill, smin=14, var=None, align="center",
          stroke=0, stroke_fill=None, max_lines=6, spacing=1.0, shadow=None, anchor_bottom=False):
    """Draw wrapped, auto-shrunk text. x is the centre (align=center) or left edge. Returns the y below the block."""
    text = (text or "").strip()
    if not text:
        return y
    f, lines = fit_lines(draw, text, fname, maxw, maxh, smax, smin, var, stroke, max_lines, spacing)
    lh = line_h(f) * spacing
    total = lh * len(lines)
    if anchor_bottom:
        y = y - total
    for ln in lines:
        pos = (x, y) if align == "center" else (x, y)
        anc = "ma" if align == "center" else "la"
        if shadow:
            draw.text((pos[0] + shadow[0], pos[1] + shadow[1]), ln, font=f, fill=shadow[2], anchor=anc,
                      stroke_width=stroke, stroke_fill=shadow[2])
        draw.text(pos, ln, font=f, fill=fill, anchor=anc, stroke_width=stroke, stroke_fill=stroke_fill)
        y += lh
    return y


def spaced(draw, cx, y, text, f, fill, gap=4):
    """Letter-spaced centred text."""
    widths = [draw.textlength(c, font=f) for c in text]
    total = sum(widths) + gap * (len(text) - 1)
    x = cx - total / 2
    for c, w in zip(text, widths):
        draw.text((x, y), c, font=f, fill=fill)
        x += w + gap


# ---------------------------------------------------------------- pictures
def gradient(size, top, bottom, horizontal=False):
    w, h = size
    g = Image.linear_gradient("L")
    if horizontal:
        g = g.rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT)
    g = g.resize((w, h))
    return ImageOps.colorize(g, top, bottom)


def vignette(img, strength=0.5):
    w, h = img.size
    m = Image.radial_gradient("L").resize((w, h)).point(lambda v: int(max(0, v - 90) * strength * 1.6))
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, m)


def paper(size, base=(226, 203, 158), grain=0.12, vig=0.45):
    w, h = size
    img = Image.new("RGB", size, base)
    n = ImageOps.autocontrast(Image.effect_noise(size, 60))
    dark = tuple(int(c * 0.78) for c in base)
    light = tuple(min(255, int(c * 1.06)) for c in base)
    tex = ImageOps.colorize(n, dark, light)
    img = Image.blend(img, tex, grain * 2.2)
    return vignette(img, vig) if vig else img


def placeholder_avatar(size=512, name="?"):
    r = random.Random(seed_of(name))
    c1 = (r.randint(40, 140), r.randint(40, 140), r.randint(90, 200))
    c2 = tuple(min(255, c + 70) for c in c1)
    im = gradient((size, size), c2, c1)
    d = ImageDraw.Draw(im)
    d.ellipse((size * .34, size * .2, size * .66, size * .52), fill=(30, 30, 45))
    d.ellipse((size * .15, size * .58, size * .85, size * 1.3), fill=(30, 30, 45))
    return im


def load_avatar(data, name="?", size=512):
    """Decode avatar bytes into a square RGB image (<= size px). Falls back to a silhouette."""
    if data:
        try:
            im = Image.open(io.BytesIO(data))
            if im.width * im.height > MAX_PIXELS:
                raise ValueError("too big")
            im.draft("RGB", (size, size))
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (54, 57, 63, 255))
            im = Image.alpha_composite(bg, im).convert("RGB")
            return ImageOps.fit(im, (size, size), Image.LANCZOS)
        except Exception:
            pass
    return placeholder_avatar(size, name)


def fit_to(img, size):
    return ImageOps.fit(img, size, Image.LANCZOS, centering=(0.5, 0.35))


def sepia(img):
    g = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
    return ImageOps.colorize(g, (38, 22, 10), (238, 218, 172), mid=(142, 104, 66))


def duotone(img, dark, light, mid=None):
    g = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
    return ImageOps.colorize(g, dark, light, mid=mid)


def shadow(canvas, box, radius=14, offset=(8, 10), alpha=150):
    x0, y0, x1, y1 = box
    pad = radius * 3
    m = Image.new("L", (x1 - x0 + pad * 2, y1 - y0 + pad * 2), 0)
    ImageDraw.Draw(m).rectangle((pad, pad, pad + x1 - x0, pad + y1 - y0), fill=alpha)
    m = m.filter(ImageFilter.GaussianBlur(radius))
    canvas.paste((0, 0, 0), (x0 - pad + offset[0], y0 - pad + offset[1]), m)


def rotated_layer(canvas, layer, center, angle):
    layer = layer.rotate(angle, expand=True, resample=Image.BICUBIC)
    canvas.alpha_composite(layer, (int(center[0] - layer.width / 2), int(center[1] - layer.height / 2)))


def circle_crop(img, size):
    im = ImageOps.fit(img, (size, size), Image.LANCZOS).convert("RGBA")
    m = Image.new("L", (size * 3, size * 3), 0)
    ImageDraw.Draw(m).ellipse((0, 0, size * 3 - 1, size * 3 - 1), fill=255)
    im.putalpha(m.resize((size, size), Image.LANCZOS))
    return im


def star_points(cx, cy, r_out, r_in, n):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        a = math.pi * i / n - math.pi / 2
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def now_str(fmt="%B %d, %Y"):
    return datetime.now().strftime(fmt).replace(" 0", " ")


def to_png(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------- 1. wanted poster
def render_wanted(spec, avatar):
    W, H = 800, 1230
    img = paper((W, H), (222, 193, 144), 0.12, 0.55)
    d = ImageDraw.Draw(img)
    ink = (64, 36, 18)
    for inset, wd in ((22, 8), (42, 3)):
        d.rectangle((inset, inset, W - inset, H - inset), outline=ink, width=wd)
    y = 62
    f, _ = fit_lines(d, "WANTED", "anton", 640, 260, 300, 60, max_lines=1)
    d.text((W / 2, y), "WANTED", font=f, fill=ink, anchor="ma")
    y += line_h(f) - 8
    d.line((90, y + 22, 250, y + 22), fill=ink, width=4)
    d.line((550, y + 22, 710, y + 22), fill=ink, width=4)
    d.text((W / 2, y), "DEAD OR ALIVE", font=font("oswald", 46, "Bold"), fill=ink, anchor="ma")
    y += 78
    ph = 440
    px = (W - ph) // 2
    shadow(img, (px, y, px + ph, y + ph), 12, (6, 8), 120)
    d.rectangle((px - 16, y - 16, px + ph + 16, y + ph + 16), fill=(238, 224, 190), outline=ink, width=6)
    img.paste(sepia(fit_to(avatar, (ph, ph))), (px, y))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    r = random.Random(seed_of(spec.name, "scratch"))
    for _ in range(14):   # little scratches / folds
        x0 = r.randint(px, px + ph)
        y0 = r.randint(y, y + ph)
        od.line((x0, y0, x0 + r.randint(-40, 40), y0 + r.randint(10, 70)), fill=(255, 240, 210, 70), width=1)
    img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(img)
    y += ph + 34
    nm = clean(spec.name, 28).upper() or "UNKNOWN"
    y = block(d, W / 2, y, nm, "oswald", 74, 680, 90, ink, 28, "Bold", max_lines=1)
    crime = clean(spec.caption, 90)
    if crime:
        y = block(d, W / 2, y + 2, "FOR " + crime.upper(), "typewriter", 30, 640, 76, (92, 52, 28), 18, max_lines=2)
    y = max(y + 14, 960)
    d.line((120, y, 680, y), fill=ink, width=3)
    d.text((W / 2, y + 8), "REWARD", font=font("anton", 54), fill=ink, anchor="ma")
    bounty = spec.extras.get("bounty")
    amt = f"{int(bounty):,} COINS" if isinstance(bounty, (int, float)) and bounty >= 0 else "A LOT OF COINS"
    block(d, W / 2, y + 66, amt, "anton", 82, 640, 96, (130, 24, 18), 30, max_lines=1)
    return img


# ---------------------------------------------------------------- 2. mugshot
def render_mugshot(spec, avatar):
    W, H = 800, 1000
    img = gradient((W, H), (178, 184, 186), (132, 140, 144))
    d = ImageDraw.Draw(img)
    for i, yy in enumerate(range(40, H, 60)):   # height chart backdrop
        d.line((0, yy, W, yy), fill=(30, 30, 30), width=3 if i % 2 == 0 else 1)
        if i % 2 == 0:
            d.text((14, yy - 26), f"{7 - i // 2 if 7 - i // 2 > 0 else 0}'", font=font("sansb", 20), fill=(30, 30, 30))
    ph = 560
    px, py = (W - ph) // 2, 44
    shadow(img, (px, py, px + ph, py + ph), 14, (0, 10), 140)
    pic = fit_to(avatar, (ph, ph))
    pic = ImageEnhance.Contrast(ImageEnhance.Color(pic).enhance(0.35)).enhance(1.25)
    pic = ImageEnhance.Brightness(pic).enhance(1.05)
    img.paste(pic, (px, py))
    # harsh flash-lit vignette
    d.rectangle((px - 4, py - 4, px + ph + 4, py + ph + 4), outline=(235, 235, 235), width=6)
    img = img.convert("RGBA")
    pw, ph2 = 470, 330
    card = Image.new("RGBA", (pw, ph2), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle((0, 0, pw - 1, ph2 - 1), 10, fill=(16, 16, 18, 255), outline=(235, 235, 235, 255), width=5)
    cd.text((pw / 2, 16), "DEGEN CITY POLICE DEPT.", font=font("oswald", 24, "SemiBold"), fill=(215, 215, 215), anchor="ma")
    nm = clean(spec.name, 26).upper() or "JOHN DOE"
    block(cd, pw / 2, 52, nm, "anton", 54, pw - 40, 64, (255, 255, 255), 24, max_lines=1)
    chg = clean(spec.caption, 80)
    ty = block(cd, pw / 2, 122, ("CHARGE: " + chg.upper()) if chg else "CHARGE: BEING SUSPICIOUS", "typewriter", 24,
               pw - 40, 90, (230, 230, 230), 14, max_lines=3)
    num = seed_of(spec.name) % 900000 + 100000
    cd.text((24, ph2 - 52), f"ID# {num}", font=font("sansb", 22), fill=(255, 220, 90))
    cd.text((pw - 24, ph2 - 52), now_str("%m/%d/%Y"), font=font("sansb", 22), fill=(255, 220, 90), anchor="ra")
    rotated_layer(img, card, (W / 2, 745), -3)
    return img.convert("RGB")


# ---------------------------------------------------------------- 3. magazine cover
def render_magazine(spec, avatar):
    W, H = 800, 1120
    r = random.Random(seed_of(spec.name, spec.title))
    base = fit_to(avatar, (W, H)).filter(ImageFilter.UnsharpMask(2, 80, 2))
    img = ImageEnhance.Color(ImageEnhance.Contrast(base).enhance(1.12)).enhance(1.25)
    hue = [(200, 20, 60), (20, 110, 200), (230, 140, 10), (120, 40, 190), (10, 150, 110)][r.randint(0, 4)]
    top = gradient((W, 330), (0, 0, 0), (0, 0, 0))
    mask_t = Image.linear_gradient("L").transpose(Image.FLIP_TOP_BOTTOM).resize((W, 330)).point(lambda v: int(v * 0.78))
    img.paste(top, (0, 0), mask_t)
    mask_b = Image.linear_gradient("L").resize((W, 560)).point(lambda v: int(v * 0.88))
    img.paste(Image.new("RGB", (W, 560), (0, 0, 0)), (0, H - 560), mask_b)
    d = ImageDraw.Draw(img)
    mast = clean(spec.title, 24).upper() or "DEGEN WEEKLY"
    f, _ = fit_lines(d, mast, "playfair", 720, 170, 170, 40, "Black", max_lines=1)
    d.text((W / 2 + 4, 30 + 4), mast, font=f, fill=(0, 0, 0), anchor="ma")
    d.text((W / 2, 30), mast, font=f, fill=(255, 255, 255), anchor="ma")
    yy = 30 + line_h(f) + 2
    d.text((W / 2, yy), f"{now_str('%B %Y').upper()}   -   ISSUE NO. {seed_of(spec.name) % 90 + 10}   -   $4.99",
           font=font("oswald", 21, "Medium"), fill=(235, 235, 235), anchor="ma")
    ly = 380
    for ln in (spec.lines or [])[:3]:
        ln = clean(ln, 48)
        if not ln:
            continue
        ly = block(d, 40, ly, ln.upper(), "oswald", 38, 330, 112, (255, 255, 255), 22, "Bold", align="left",
                   max_lines=2, shadow=(2, 2, (0, 0, 0))) + 18
    head = clean(spec.caption, 90) or "THE WORLD'S MOST WANTED"
    hf, hl = fit_lines(d, head.upper(), "anton", 720, 230, 80, 36, stroke=3, max_lines=3, spacing=0.98)
    htop = H - 64 - line_h(hf) * 0.98 * len(hl)
    nm = clean(spec.name, 26).upper()
    if nm:
        nf = font("oswald", 28, "Bold")
        tag = Image.new("RGB", (text_w(d, nm, nf) + 34, 46), hue)
        img.paste(tag, (40, int(htop) - 58))
        d.text((57, int(htop) - 53), nm, font=nf, fill=(255, 255, 255))
    block(d, 40, H - 64, head.upper(), "anton", 80, 720, 230, (255, 224, 40), 36, align="left", stroke=3,
          stroke_fill=(0, 0, 0), max_lines=3, spacing=0.98, anchor_bottom=True)
    # barcode + burst
    d.rectangle((W - 170, H - 62, W - 24, H - 10), fill=(255, 255, 255))
    x = W - 160
    br = random.Random(seed_of(spec.name))
    while x < W - 34:
        w = br.choice((2, 3, 4))
        d.rectangle((x, H - 56, x + w - 1, H - 20), fill=(0, 0, 0))
        x += w + br.choice((2, 3))
    img = img.convert("RGBA")
    burst = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    bd = ImageDraw.Draw(burst)
    bd.polygon(star_points(110, 110, 104, 78, 14), fill=(230, 30, 50, 255), outline=(255, 255, 255, 255))
    bd.text((110, 70), "EXCLUSIVE", font=font("anton", 30), fill=(255, 255, 255), anchor="ma")
    bd.text((110, 108), "INSIDE!", font=font("anton", 30), fill=(255, 224, 40), anchor="ma")
    rotated_layer(img, burst, (W - 120, 560), 12)
    return img.convert("RGB")


# ---------------------------------------------------------------- 4. trading card
RARITY_LOOK = {   # name: (frame colour, accent)
    "common": ((150, 154, 160), (210, 214, 220)),
    "uncommon": ((60, 190, 90), (170, 240, 190)),
    "rare": ((60, 130, 240), (170, 205, 255)),
    "epic": ((170, 70, 230), (225, 180, 255)),
    "legendary": ((250, 170, 20), (255, 225, 140)),
    "mythic": ((240, 50, 80), (255, 170, 190)),
}
RARITY_ORDER = tuple(RARITY_LOOK)
STAT_NAMES = ("ATTACK", "DEFENSE", "RIZZ", "LUCK", "DRIP")


def card_stats(spec):
    given = spec.extras.get("stats")
    r = random.Random(seed_of(spec.name, "stats"))
    out = []
    for i, nm in enumerate(STAT_NAMES):
        v = None
        if isinstance(given, dict):
            for k, val in given.items():
                if str(k).upper() == nm:
                    try:
                        v = max(1, min(99, int(val)))
                    except (TypeError, ValueError):
                        v = None
        out.append((nm, v if v is not None else r.randint(18, 99)))
    return out


def render_card(spec, avatar):
    W, H = 700, 1000
    rar = str(spec.extras.get("rarity", "")).lower()
    stats = card_stats(spec)
    if rar not in RARITY_LOOK:
        avg = sum(v for _, v in stats) / len(stats)
        rar = RARITY_ORDER[min(5, max(0, int((avg - 30) / 11)))]
    frame, accent = RARITY_LOOK[rar]
    base = gradient((W, H), accent, frame, horizontal=True)
    img = base.convert("RGBA")
    d = ImageDraw.Draw(img)
    # holo diagonal streaks
    hs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hs)
    for i in range(-H, W, 46):
        hd.polygon([(i, 0), (i + 22, 0), (i + 22 + H // 2, H), (i + H // 2, H)], fill=(255, 255, 255, 26))
    img.alpha_composite(hs)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), 34, outline=(20, 20, 24, 255), width=10)
    d.rounded_rectangle((26, 26, W - 27, H - 27), 22, fill=(250, 246, 232, 255), outline=(20, 20, 24, 255), width=3)
    nm = clean(spec.name, 22) or "Mystery Guest"
    block(d, 48, 44, nm, "anton", 50, 440, 62, (20, 20, 24), 24, align="left", max_lines=1)
    hp = 60 + seed_of(spec.name, "hp") % 140
    d.text((W - 48, 48), f"HP {hp}", font=font("oswald", 38, "Bold"), fill=(200, 30, 30), anchor="ra")
    ax, ay, aw, ah = 48, 116, W - 96, 400
    d.rectangle((ax - 8, ay - 8, ax + aw + 8, ay + ah + 8), fill=frame, outline=(20, 20, 24), width=3)
    art = fit_to(avatar, (aw, ah)).convert("RGBA")
    shine = Image.new("RGBA", (aw, ah), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    sd.polygon([(aw * .1, 0), (aw * .35, 0), (aw * .05, ah), (0, ah), (0, ah * .5)], fill=(255, 255, 255, 46))
    art.alpha_composite(shine)
    img.alpha_composite(art, (ax, ay))
    d = ImageDraw.Draw(img)
    ty = ay + ah + 24
    kind = clean(spec.title, 40) or f"{rar.title()} Degen"
    d.rounded_rectangle((48, ty, W - 48, ty + 40), 10, fill=(30, 30, 38))
    block(d, W / 2, ty + 4, kind.upper(), "oswald", 26, W - 130, 34, (255, 235, 150), 14, "SemiBold", max_lines=1)
    sy = ty + 58
    for i, (nm2, v) in enumerate(stats):
        yy = sy + i * 36
        d.text((52, yy), nm2, font=font("oswald", 22, "SemiBold"), fill=(30, 30, 38))
        bx0, bx1 = 190, W - 120
        d.rounded_rectangle((bx0, yy + 6, bx1, yy + 24), 8, fill=(205, 200, 188))
        d.rounded_rectangle((bx0, yy + 6, bx0 + max(16, int((bx1 - bx0) * v / 99)), yy + 24), 8, fill=frame,
                            outline=(30, 30, 38), width=2)
        d.text((W - 52, yy), str(v), font=font("oswald", 24, "Bold"), fill=(30, 30, 38), anchor="ra")
    by = sy + 5 * 36 + 8
    d.rounded_rectangle((48, by, W - 48, H - 78), 12, fill=(238, 232, 214), outline=(30, 30, 38), width=2)
    ab = clean(spec.caption, 140) or "Ability: Touches grass (once, by accident)."
    block(d, W / 2, by + 10, ab, "typewriter", 28, W - 130, H - 78 - by - 18, (40, 36, 30), 14, max_lines=4)
    d.text((52, H - 62), rar.upper(), font=font("anton", 26), fill=frame if rar != "common" else (90, 90, 96))
    d.text((W - 52, H - 60), f"DEGEN TCG  #{seed_of(spec.name) % 150 + 1:03d}/150", font=font("oswald", 20, "Medium"),
           fill=(70, 70, 78), anchor="ra")
    return img.convert("RGB")


# ---------------------------------------------------------------- 5. breaking news
def render_news(spec, avatar):
    W, H = 1000, 562
    img = gradient((W, H), (10, 18, 48), (4, 8, 24))
    pic = ImageEnhance.Contrast(fit_to(avatar, (H, H))).enhance(1.1)
    px0 = W - H + 20
    box = (px0, 0, px0 + H, H)
    under = img.crop(box)
    fade = Image.linear_gradient("L").rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT).resize((300, H))
    mask = Image.new("L", (H, H), 0)
    mask.paste(fade, (0, 0))
    img.paste(Image.composite(under, pic, mask), (px0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 54), fill=(8, 12, 30))
    d.rounded_rectangle((20, 12, 106, 42), 6, fill=(220, 20, 30))
    d.text((63, 14), "LIVE", font=font("anton", 24), fill=(255, 255, 255), anchor="ma")
    d.text((124, 13), "DEGEN NEWS NETWORK", font=font("oswald", 24, "SemiBold"), fill=(230, 235, 255))
    d.text((W - 24, 13), datetime.now().strftime("%I:%M %p").lstrip("0") + " ET", font=font("oswald", 24, "Medium"),
           fill=(230, 235, 255), anchor="ra")
    d.rectangle((0, 300, 560, 352), fill=(214, 20, 30))
    d.text((24, 300), "BREAKING NEWS", font=font("anton", 44), fill=(255, 255, 255))
    d.rectangle((0, 352, W - 120, 470), fill=(255, 255, 255))
    head = clean(spec.title or spec.caption, 110) or "LOCAL MAN DOES THING"
    block(d, 24, 358, head.upper(), "oswald", 50, W - 190, 106, (10, 14, 34), 24, "Bold", align="left", max_lines=2,
          spacing=0.95)
    d.rectangle((0, 470, W - 120, 508), fill=(24, 62, 160))
    sub = clean(spec.caption if spec.title else "", 120) or clean(spec.name, 40)
    block(d, 24, 474, sub, "oswald", 24, W - 190, 32, (255, 255, 255), 14, "Medium", align="left", max_lines=1)
    d.rectangle((0, 508, W, H), fill=(214, 20, 30))
    d.rectangle((0, 508, 150, H), fill=(255, 255, 255))
    d.text((75, 516), "DNN", font=font("anton", 34), fill=(214, 20, 30), anchor="ma")
    tick = "   +++   ".join([clean(x, 60).upper() for x in (spec.lines or []) if clean(x, 60)] or
                          ["MORE DETAILS TO FOLLOW", "STAY TUNED", "DEGEN SAYS IT'S FINE"])
    d.text((166, 516), tick[:90], font=font("oswald", 28, "SemiBold"), fill=(255, 255, 255))
    return img


# ---------------------------------------------------------------- 6. certificate
def render_certificate(spec, avatar):
    W, H = 1100, 800
    img = paper((W, H), (246, 236, 206), 0.06, 0.28).convert("RGBA")
    gold, dgold, ink = (186, 140, 40), (130, 94, 20), (50, 38, 24)
    d = ImageDraw.Draw(img)
    for inset, wd, col in ((26, 10, dgold), (46, 3, gold), (58, 1, dgold)):
        d.rectangle((inset, inset, W - inset, H - inset), outline=col, width=wd)
    for cx, cy in ((46, 46), (W - 46, 46), (46, H - 46), (W - 46, H - 46)):
        d.polygon(star_points(cx, cy, 24, 10, 8), fill=gold, outline=dgold)
    spaced(d, W / 2, 84, "CERTIFICATE OF", font("playfair", 30, "SemiBold"), ink, 8)
    ttl = clean(spec.title, 40).upper() or "ACHIEVEMENT"
    y = block(d, W / 2, 124, ttl, "playfair", 88, 880, 110, dgold, 34, "Black", max_lines=1)
    d.line((300, y + 6, 800, y + 6), fill=gold, width=3)
    d.text((W / 2, y + 22), "This certifies that", font=font("playfair", 28, "Regular"), fill=ink, anchor="ma")
    nm = clean(spec.name, 30) or "Somebody Important"
    y = block(d, W / 2, y + 66, nm, "pacifico", 96, 880, 128, (40, 30, 14), 40, max_lines=1)
    d.line((250, y + 2, 850, y + 2), fill=ink, width=2)
    why = clean(spec.caption, 160) or "for outstanding dedication to being a certified degenerate"
    block(d, W / 2, y + 22, why, "playfair", 30, 760, 110, ink, 18, "Medium", max_lines=3, spacing=1.05)
    # seal with avatar
    sx, sy = 190, 640
    d.polygon(star_points(sx, sy, 104, 90, 24), fill=gold, outline=dgold)
    d.ellipse((sx - 78, sy - 78, sx + 78, sy + 78), fill=(246, 236, 206), outline=dgold, width=4)
    img.alpha_composite(circle_crop(avatar, 140), (sx - 70, sy - 70))
    d = ImageDraw.Draw(img)
    d.text((W - 260, 694), "Degen", font=font("pacifico", 54), fill=ink, anchor="ms")
    d.line((W - 420, 702, W - 100, 702), fill=ink, width=2)
    d.text((W - 260, 710), "CHIEF OF DEGENERACY", font=font("oswald", 20, "Medium"), fill=ink, anchor="ma")
    d.text((W / 2, 712), now_str(), font=font("playfair", 22, "Regular"), fill=ink, anchor="ma")
    return img.convert("RGB")


# ---------------------------------------------------------------- 7. movie poster
def render_movie(spec, avatar):
    W, H = 800, 1200
    r = random.Random(seed_of(spec.title, spec.name))
    pal = [((10, 20, 50), (255, 150, 40)), ((30, 6, 12), (255, 70, 60)), ((6, 28, 30), (80, 230, 200)),
           ((22, 10, 44), (200, 110, 255)), ((18, 18, 18), (255, 215, 90))]
    dark, light = pal[r.randint(0, len(pal) - 1)]
    img = gradient((W, H), dark, tuple(int(c * 0.35) for c in dark))
    ph = 800
    pic = duotone(fit_to(avatar, (W, ph)), dark, light, mid=tuple((a + b) // 2 for a, b in zip(dark, light)))
    pic = ImageEnhance.Contrast(pic).enhance(1.15)
    fade = Image.linear_gradient("L").transpose(Image.FLIP_TOP_BOTTOM).resize((W, ph))
    fade = fade.point(lambda v: min(255, int(v * 1.4)))
    img.paste(pic, (0, 70), fade)
    d = ImageDraw.Draw(img)
    tag = clean(spec.caption, 90)
    if tag:
        block(d, W / 2, 28, tag.upper(), "oswald", 30, 700, 70, (240, 240, 240), 18, "Medium", max_lines=2)
    title = clean(spec.title, 40).upper() or clean(spec.name, 30).upper() or "THE MOVIE"
    f, lines = fit_lines(d, title, "anton", 720, 260, 190, 56, stroke=0, max_lines=3, spacing=0.92)
    lh = line_h(f) * 0.92
    ty = 790
    for ln in lines:
        d.text((W / 2 + 4, ty + 5), ln, font=f, fill=(0, 0, 0), anchor="ma")
        d.text((W / 2, ty), ln, font=f, fill=(250, 250, 250), anchor="ma", stroke_width=0)
        ty += lh
    ty = max(ty + 6, 1000)
    d.line((120, ty, W - 120, ty), fill=light, width=2)
    cast = [clean(x, 40) for x in (spec.lines or []) if clean(x, 40)]
    star = clean(spec.name, 30)
    credit = ("STARRING " + (star.upper() + (" - " + " - ".join(c.upper() for c in cast[:2]) if cast else ""))) if star \
        else " - ".join(c.upper() for c in cast[:3])
    if credit:
        block(d, W / 2, ty + 12, credit, "oswald", 26, 700, 60, (230, 230, 230), 14, "Medium", max_lines=2)
    d.text((W / 2, ty + 72), "A DEGEN PICTURES PRODUCTION", font=font("oswald", 20, "Regular"), fill=(170, 170, 170),
           anchor="ma")
    d.text((W / 2, H - 70), f"COMING {now_str('%B %Y').upper()}", font=font("anton", 40), fill=light, anchor="ma")
    d.rounded_rectangle((W - 140, H - 74, W - 40, H - 36), 4, outline=(220, 220, 220), width=2)
    d.text((W - 90, H - 71), "PG-13", font=font("oswald", 26, "Bold"), fill=(220, 220, 220), anchor="ma")
    return img


# ---------------------------------------------------------------- 8. approve / reject meme (Drake-style layout)
def render_drake(spec, avatar):
    W, H = 800, 800
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    lines = [clean(x, 70) for x in (spec.lines or []) if clean(x, 70)]
    no = lines[0] if lines else clean(spec.title, 70) or "doing the right thing"
    yes = lines[1] if len(lines) > 1 else clean(spec.caption, 70) or "doing it with degen"
    half = H // 2
    for i, (txt, ok) in enumerate(((no, False), (yes, True))):
        y0 = i * half
        pic = fit_to(avatar, (half, half))
        if not ok:
            pic = ImageEnhance.Brightness(ImageEnhance.Color(pic).enhance(0.25)).enhance(0.75)
        else:
            pic = ImageEnhance.Color(pic).enhance(1.2)
        img.paste(pic, (0, y0))
        d.rectangle((half, y0, W, y0 + half), fill=(255, 255, 255))
        block(d, half + (W - half) / 2, y0 + 40, txt, "oswald", 54, W - half - 50, half - 80, (20, 20, 24), 22, "Bold",
              max_lines=6)
        # badge
        bx, by = 56, y0 + 56
        col = (46, 190, 90) if ok else (225, 40, 50)
        d.ellipse((bx - 40, by - 40, bx + 40, by + 40), fill=col, outline=(255, 255, 255), width=5)
        if ok:
            d.line((bx - 20, by + 2, bx - 6, by + 18, bx + 22, by - 16), fill=(255, 255, 255), width=10, joint="curve")
        else:
            d.line((bx - 18, by - 18, bx + 18, by + 18), fill=(255, 255, 255), width=10)
            d.line((bx - 18, by + 18, bx + 18, by - 18), fill=(255, 255, 255), width=10)
    d.line((0, half, W, half), fill=(20, 20, 24), width=5)
    d.line((half, 0, half, H), fill=(20, 20, 24), width=5)
    return img


# ---------------------------------------------------------------- 9. generic captioned image
def render_generic(spec, avatar, with_avatar=True):
    W, H = 800, 800
    if with_avatar and spec.extras.get("use_avatar", True):
        img = fit_to(avatar, (W, H))
    else:
        r = random.Random(seed_of(spec.title, spec.caption))
        c1 = (r.randint(20, 140), r.randint(20, 140), r.randint(60, 200))
        c2 = (r.randint(120, 255), r.randint(60, 200), r.randint(40, 200))
        img = gradient((W, H), c1, c2, horizontal=r.random() < 0.5)
        dd = ImageDraw.Draw(img, "RGBA")
        for _ in range(9):
            x, y, s = r.randint(0, W), r.randint(0, H), r.randint(60, 260)
            dd.ellipse((x - s, y - s, x + s, y + s), fill=(255, 255, 255, 18))
    d = ImageDraw.Draw(img)
    top, bot = clean(spec.title, 90), clean(spec.caption, 120)
    if top and not bot:
        top, bot = "", top
    if not top and not bot:
        bot = clean(spec.name, 40) or "..."
    if top:
        block(d, W / 2, 18, top.upper(), "anton", 86, W - 40, 230, (255, 255, 255), 30, stroke=6,
              stroke_fill=(0, 0, 0), max_lines=3, spacing=0.95)
    if bot:
        block(d, W / 2, H - 18, bot.upper(), "anton", 86, W - 40, 230, (255, 255, 255), 30, stroke=6,
              stroke_fill=(0, 0, 0), max_lines=3, spacing=0.95, anchor_bottom=True)
    return img


# ---------------------------------------------------------------- 10. Big Terry's yard pass (prison-yard ID card, joke)
def render_yard(spec, avatar):
    W, H = 800, 1100
    img = gradient((W, H), (255, 138, 20), (214, 82, 6)).convert("RGBA")
    d = ImageDraw.Draw(img)
    for x in range(-H, W, 70):                                   # jumpsuit-orange diagonal stripes
        d.polygon([(x, 0), (x + 26, 0), (x + 26 + H, H), (x + H, H)], fill=(0, 0, 0, 22))
    cw, chh = 660, 960
    cx0, cy0 = (W - cw) // 2, 70
    shadow(img, (cx0, cy0, cx0 + cw, cy0 + chh), 16, (0, 12), 160)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((cx0, cy0, cx0 + cw, cy0 + chh), 28, fill=(244, 240, 228, 255), outline=(30, 30, 30, 255), width=8)
    d.rounded_rectangle((cx0, cy0, cx0 + cw, cy0 + 120), 28, fill=(24, 24, 28, 255))
    d.rectangle((cx0, cy0 + 70, cx0 + cw, cy0 + 120), fill=(24, 24, 28, 255))
    spaced(d, W / 2, cy0 + 16, "BIG TERRY'S YARD", font("anton", 44), (255, 170, 40), 3)
    d.text((W / 2, cy0 + 76), "OFFICIAL INMATE ID  -  PROPERTY OF BIG TERRY", font=font("oswald", 21, "Medium"), fill=(220, 220, 220), anchor="ma")
    ph = 400
    px, py = cx0 + 40, cy0 + 150
    pic = duotone(fit_to(avatar, (ph, ph)), (28, 14, 4), (255, 214, 150), mid=(150, 80, 20))
    img.paste(pic, (px, py))
    d = ImageDraw.Draw(img)
    d.rectangle((px - 4, py - 4, px + ph + 4, py + ph + 4), outline=(24, 24, 28, 255), width=8)
    for k in range(8):                                           # height chart ticks beside the photo
        d.line((px + ph + 16, py + k * 50 + 4, px + ph + 46 - (k % 2) * 16, py + k * 50 + 4), fill=(24, 24, 28, 255), width=3)
    num = seed_of(spec.name) % 900000 + 100000
    d.text((px + ph + 56, py + 4), "ID#", font=font("sansb", 18), fill=(90, 90, 90, 255))
    d.text((px + ph + 56, py + 28), str(num), font=font("typewriter", 26), fill=(24, 24, 28, 255))
    nm = clean(spec.name, 24).upper() or "NEW GUY"
    y = block(d, cx0 + cw / 2, py + ph + 24, nm, "anton", 70, cw - 60, 80, (24, 24, 28), 28, max_lines=1)
    aka = clean(spec.title, 40)
    d.text((cx0 + cw / 2, y + 6), ("a.k.a. " + aka) if aka else "a.k.a. Sweet Potato", font=font("typewriter", 28), fill=(170, 60, 10), anchor="ma")
    sent = clean(spec.caption, 110) or "life, plus snack tax"
    y = block(d, cx0 + cw / 2, y + 52, "SENTENCE: " + sent.upper(), "oswald", 28, cw - 70, 90, (24, 24, 28), 16, "SemiBold", max_lines=2)
    rules = [clean(x, 46) for x in (spec.lines or []) if clean(x, 46)][:3] or ["Inside voice in the yard", "Snacks are currency", "Respect the bunk"]
    d.text((cx0 + 40, y + 14), "YARD RULES:", font=font("oswald", 24, "SemiBold"), fill=(170, 60, 10, 255))
    for k, rl in enumerate(rules):
        d.text((cx0 + 40, y + 52 + k * 36), f"{k + 1}. {rl}", font=font("typewriter", 22), fill=(40, 40, 40, 255))
    stamp = Image.new("RGBA", (360, 100), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.rounded_rectangle((2, 2, 357, 97), 10, outline=(200, 30, 30, 235), width=6)
    sd.text((180, 50), "SNACK TAX: UNPAID", font=font("anton", 40), fill=(200, 30, 30, 235), anchor="mm")
    rotated_layer(img, stamp, (cx0 + cw - 190, cy0 + chh - 90), -12)
    return img.convert("RGB")


RENDERERS = {
    "wanted": render_wanted, "mugshot": render_mugshot, "magazine": render_magazine, "card": render_card,
    "news": render_news, "certificate": render_certificate, "movie": render_movie, "drake": render_drake,
    "yard": render_yard, "generic": render_generic,
}


def render(spec, avatar_bytes=None, with_avatar=True):
    """Render a Spec to a PIL image. Never raises for odd text; unknown template -> generic."""
    tpl = spec.template if spec.template in RENDERERS else "generic"
    av = load_avatar(avatar_bytes, spec.name or "?")
    try:
        if tpl == "generic":
            return render_generic(spec, av, with_avatar)
        return RENDERERS[tpl](spec, av)
    finally:
        av.close()
