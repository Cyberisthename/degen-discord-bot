"""Avatar effects for Degen: static edits (goth, jail, king) and short animated GIFs (banish, deathnote, freeze, burn, ascend).

Pillow only, no network, no Discord. Everything is a joke image: nothing here touches a member, a role or a ban list.
GIFs are 320 px, ~24 frames, one shared 96-colour palette (so they stay well under 1 MB) and frames are built one at a time
so memory stays small on the 256 MB host.
"""
from __future__ import annotations

import io
import math
import random

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .imagegen import block, circle_crop, clean, font, gradient, load_avatar, seed_of

STATIC = ("goth", "jail", "king")
ANIMATED = ("banish", "deathnote", "freeze", "burn", "ascend", "ryuk", "lockup", "coronation")
EFFECTS = STATIC + ANIMATED
EFFECT_INFO = {
    "goth": "goth makeover of the avatar (dark makeup, black hair, choker)",
    "jail": "avatar behind bars with an inmate plate",
    "king": "avatar crowned king/queen",
    "banish": "GIF: sucked into a portal and banished to the shadow realm",
    "deathnote": "GIF: a cartoon Death Note drops, opens and writes their name",
    "freeze": "GIF: frozen solid in ice",
    "burn": "GIF: set on fire (roasted)",
    "ascend": "GIF: floats up to heaven with a halo",
    "ryuk": "GIF (3 scenes): a shadow god drops the notebook, writes the name, lightning zaps the avatar",
    "lockup": "GIF: jail bars slam down on the avatar",
    "coronation": "GIF: a crown drops onto the avatar",
}
GIF_SIZE = 320
GIF_FRAMES = 24
MAX_GIF_BYTES = 7_000_000

SILLY_FATES = ("will lose every rock-paper-scissors game for a week", "must say 'ok' after every sentence",
               "gets the last slice, but it's the crust", "forever hears their own ringtone in public",
               "laughs at their own joke, alone", "steps on one lego, once, dramatically")


def _ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _seg(t, a, b):
    """0..1 progress of t inside [a, b]."""
    return _ease((t - a) / (b - a)) if b > a else 1.0


def _rgba(size, color=(0, 0, 0, 0)):
    return Image.new("RGBA", (size, size) if isinstance(size, int) else size, color)


def _caption(img, top_text, sub_text="", color=(255, 255, 255), band=(0, 0, 0, 170)):
    """Bottom banner with a big word and an optional smaller line. img is RGBA."""
    W, H = img.size
    h = int(H * (0.22 if sub_text else 0.16))
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.rectangle((0, H - h, W, H), fill=band)
    out = Image.alpha_composite(img, lay)
    d = ImageDraw.Draw(out)
    top_h = int(h * (0.62 if sub_text else 0.9))
    block(d, W / 2, H - h + int(h * 0.06), clean(top_text, 30).upper(), "anton", int(H * 0.11), W - 30, top_h, color, 16,
          stroke=2, stroke_fill=(0, 0, 0), max_lines=1)
    if sub_text:
        block(d, W / 2, H - int(h * 0.36), clean(sub_text, 60), "oswald", int(H * 0.05), W - 30, int(h * 0.34),
              (230, 230, 230), 10, "Medium", max_lines=1)
    return out


# ================================================================ static edits
def render_goth(avatar, name=""):
    S = 512
    orig = avatar.convert("RGB").resize((S, S))
    g = ImageOps.autocontrast(ImageOps.grayscale(orig), cutoff=2)
    pale = ImageOps.colorize(g, (6, 0, 14), (214, 198, 226), mid=(70, 46, 92))
    im = Image.blend(pale, ImageEnhance.Color(orig).enhance(0.25), 0.22)
    im = ImageEnhance.Contrast(im).enhance(1.3)
    im = ImageEnhance.Brightness(im).enhance(0.82).convert("RGBA")
    r = random.Random(seed_of(name or "goth"))
    # black hair: heavy top fringe plus two long curtains, drawn with strands so it doesn't look like a flat blob
    hair = _rgba(S)
    d = ImageDraw.Draw(hair)
    d.ellipse((-S * 0.15, -S * 0.55, S * 1.15, S * 0.30), fill=(8, 6, 12, 238))
    for side in (0, 1):
        for k in range(9):
            x0 = (S * 0.02 + k * 11) if side == 0 else (S * 0.98 - k * 11)
            bend = r.randint(-18, 18)
            end_y = S * r.uniform(0.62, 0.95)
            d.polygon([(x0 - 14, 0), (x0 + 14, 0), (x0 + bend + 8, end_y), (x0 + bend - 8, end_y)], fill=(10, 8, 14, 235))
    for k in range(11):                       # fringe spikes over the forehead
        x = S * (0.18 + 0.064 * k)
        d.polygon([(x - 18, S * 0.12), (x + 18, S * 0.12), (x + r.randint(-14, 14), S * r.uniform(0.27, 0.36))], fill=(8, 6, 12, 235))
    im = Image.alpha_composite(im, hair.filter(ImageFilter.GaussianBlur(1.2)))
    # dark smudged eye makeup + wings, black lipstick
    paint = _rgba(S)
    d = ImageDraw.Draw(paint)
    for cx in (S * 0.36, S * 0.64):
        d.ellipse((cx - 56, S * 0.40, cx + 56, S * 0.49), fill=(0, 0, 0, 175))
    smudge = paint.filter(ImageFilter.GaussianBlur(9))
    im = Image.alpha_composite(im, smudge)
    liner = _rgba(S)
    d = ImageDraw.Draw(liner)
    d.line((S * 0.25, S * 0.455, S * 0.18, S * 0.405), fill=(0, 0, 0, 255), width=7)
    d.line((S * 0.75, S * 0.455, S * 0.82, S * 0.405), fill=(0, 0, 0, 255), width=7)
    d.ellipse((S * 0.44, S * 0.635, S * 0.56, S * 0.675), fill=(18, 0, 22, 215))
    # choker with spikes, bats
    d.rectangle((S * 0.22, S * 0.80, S * 0.78, S * 0.845), fill=(8, 8, 10, 255))
    for k in range(9):
        x = S * (0.25 + 0.06 * k)
        d.polygon([(x - 8, S * 0.80), (x + 8, S * 0.80), (x, S * 0.765)], fill=(190, 190, 205, 255))
    d.ellipse((S * 0.5 - 14, S * 0.845, S * 0.5 + 14, S * 0.845 + 28), outline=(190, 190, 205, 255), width=4)
    for bx, by, bs in ((S * 0.12, S * 0.12, 1.0), (S * 0.86, S * 0.2, 0.8), (S * 0.7, S * 0.07, 0.6)):
        d.polygon([(bx, by), (bx - 30 * bs, by - 14 * bs), (bx - 16 * bs, by + 2 * bs), (bx, by + 12 * bs),
                   (bx + 16 * bs, by + 2 * bs), (bx + 30 * bs, by - 14 * bs)], fill=(5, 5, 8, 255))
    d.ellipse((S * 0.8, S * 0.06, S * 0.8 + 56, S * 0.06 + 56), fill=(176, 120, 210, 150))
    im = Image.alpha_composite(im, liner)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, S - 1, S - 1), outline=(120, 70, 160, 255), width=6)
    d.rectangle((9, 9, S - 10, S - 10), outline=(0, 0, 0, 255), width=3)
    nm = clean(name, 22)
    im = _caption(im, ("goth " + nm) if nm else "goth mode", "eternally misunderstood", (230, 205, 255), (8, 0, 16, 205))
    return im.convert("RGB")


def render_jail(avatar, name=""):
    S = 512
    orig = avatar.convert("RGB").resize((S, S))
    im = ImageEnhance.Contrast(ImageEnhance.Color(orig).enhance(0.25)).enhance(1.15)
    im = ImageEnhance.Brightness(im).enhance(0.8).convert("RGBA")
    bars = _rgba(S)
    d = ImageDraw.Draw(bars)
    for x in range(30, S, 76):
        d.rectangle((x, 0, x + 20, S), fill=(52, 54, 60, 255))
        d.rectangle((x + 3, 0, x + 8, S), fill=(140, 144, 154, 255))
        d.rectangle((x + 16, 0, x + 20, S), fill=(24, 25, 29, 255))
    d.rectangle((0, 40, S, 62), fill=(44, 46, 52, 255))
    d.rectangle((0, S * 0.68, S, S * 0.68 + 22), fill=(44, 46, 52, 255))
    sh = bars.filter(ImageFilter.GaussianBlur(6))
    im = Image.alpha_composite(im, Image.merge("RGBA", (Image.new("L", (S, S), 0),) * 3 + (sh.getchannel("A").point(lambda v: v // 2),)))
    im = Image.alpha_composite(im, bars)
    d = ImageDraw.Draw(im)
    pw, ph = 330, 100
    px, py = (S - pw) // 2, int(S * 0.74)
    d.rounded_rectangle((px, py, px + pw, py + ph), 8, fill=(16, 16, 18, 255), outline=(235, 235, 235, 255), width=4)
    nm = clean(name, 18).upper() or "JOHN DOE"
    block(d, S / 2, py + 8, "INMATE: " + nm, "anton", 40, pw - 24, 50, (255, 255, 255), 16, max_lines=1)
    d.text((S / 2, py + 62), "ID# %06d  |  SENTENCE: UNTIL SNACKS" % (seed_of(name) % 900000 + 100000), font=font("sansb", 13),
           fill=(255, 214, 90), anchor="ma")
    return im.convert("RGB")


def _crown(d, cx, top, w, h):
    base = top + h
    pts = [(cx - w / 2, base), (cx - w / 2, top + h * 0.28), (cx - w * 0.25, top + h * 0.62), (cx, top), (cx + w * 0.25, top + h * 0.62),
           (cx + w / 2, top + h * 0.28), (cx + w / 2, base)]
    d.polygon(pts, fill=(246, 190, 40, 255), outline=(150, 100, 10, 255))
    d.rectangle((cx - w / 2, base - h * 0.18, cx + w / 2, base), fill=(214, 150, 20, 255), outline=(150, 100, 10, 255))
    for x, y, col in ((cx - w / 2, top + h * 0.28, (230, 50, 60)), (cx, top, (60, 140, 240)), (cx + w / 2, top + h * 0.28, (230, 50, 60))):
        d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=col + (255,), outline=(255, 255, 255, 255))
    for k in range(3):
        x = cx + (k - 1) * w * 0.28
        d.ellipse((x - 6, base - h * 0.14, x + 6, base - h * 0.03), fill=(255, 255, 255, 255))


def render_king(avatar, name=""):
    S = 512
    bg = gradient((S, S), (110, 10, 30), (40, 0, 14)).convert("RGBA")
    d = ImageDraw.Draw(bg)
    for k in range(18):                                   # sunburst
        a0 = k * math.pi / 9
        d.polygon([(S / 2, S * 0.5), (S / 2 + S * math.cos(a0), S * 0.5 + S * math.sin(a0)),
                   (S / 2 + S * math.cos(a0 + 0.12), S * 0.5 + S * math.sin(a0 + 0.12))], fill=(255, 200, 70, 28))
    cape = _rgba(S)
    d = ImageDraw.Draw(cape)
    d.polygon([(S * 0.1, S), (S * 0.22, S * 0.62), (S * 0.78, S * 0.62), (S * 0.9, S)], fill=(150, 14, 34, 255))
    d.polygon([(S * 0.1, S), (S * 0.22, S * 0.62), (S * 0.3, S * 0.64), (S * 0.22, S)], fill=(238, 238, 238, 255))
    d.polygon([(S * 0.9, S), (S * 0.78, S * 0.62), (S * 0.7, S * 0.64), (S * 0.78, S)], fill=(238, 238, 238, 255))
    bg = Image.alpha_composite(bg, cape)
    av = circle_crop(avatar, 300)
    bg.alpha_composite(av, ((S - 300) // 2, 120))
    d = ImageDraw.Draw(bg)
    d.ellipse(((S - 300) // 2 - 4, 116, (S + 300) // 2 + 4, 424), outline=(246, 190, 40, 255), width=8)
    _crown(d, S / 2, 36, 210, 116)
    nm = clean(name, 18)
    bg = _caption(bg, ("long live " + nm) if nm else "long live the king", "all hail, bow down", (255, 214, 90), (60, 0, 12, 215))
    return bg.convert("RGB")


# ================================================================ animated GIFs
def _spiral(d, cx, cy, r, phase, hue=0):
    for k in range(16):
        rr = r * (1 - k / 16.0)
        shade = 0.5 + 0.5 * math.sin(phase + k * 0.7)
        col = (int(40 + 150 * shade), int(10 + 40 * shade), int(90 + 150 * shade), 255)
        d.ellipse((cx - rr, cy - rr * 0.55, cx + rr, cy + rr * 0.55), fill=col)
    for k in range(26):
        a = phase * 2 + k * 0.62
        rad = r * (0.12 + 0.88 * ((k * 0.0385 + phase * 0.08) % 1.0))
        x, y = cx + rad * math.cos(a), cy + rad * 0.55 * math.sin(a)
        d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(235, 200, 255, 255))


def _frame_banish(i, n, av, name):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (14, 2, 30), (44, 6, 64)).convert("RGBA")
    p = _seg(t, 0.0, 0.25) * (1 - _seg(t, 0.84, 1.0))
    cx, cy = S / 2, S * 0.60
    lay = _rgba(S)
    d = ImageDraw.Draw(lay)
    if p > 0.02:
        _spiral(d, cx, cy, S * 0.36 * p, t * 14)
    img = Image.alpha_composite(img, lay)
    a = _seg(t, 0.22, 0.78)
    if a < 0.995:
        size = max(8, int(S * 0.46 * (1 - a)))
        piece = circle_crop(av, size).rotate(560 * a, resample=Image.BICUBIC, expand=True)
        y = (S * 0.30) + (cy - S * 0.30) * a
        img.alpha_composite(piece, (int(cx - piece.width / 2), int(y - piece.height / 2)))
    txt = _seg(t, 0.80, 0.95)
    if txt > 0.01:
        d = ImageDraw.Draw(img)
        col = (255, int(255 * (1 - 0.35 * txt)), 255, int(255 * txt))
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        block(ld, S / 2, S * 0.10, "BANISHED", "anton", 62, S - 30, 80, col, 20, stroke=3, stroke_fill=(30, 0, 50, int(255 * txt)), max_lines=1)
        block(ld, S / 2, S * 0.30, clean(name, 22), "oswald", 28, S - 30, 40, (230, 200, 255, int(255 * txt)), 12, "Medium", max_lines=1)
        block(ld, S / 2, S * 0.40, "to the shadow realm", "oswald", 18, S - 30, 30, (190, 160, 230, int(255 * txt)), 10, "Regular", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _book(w, h, label=True):
    b = _rgba((w, h))
    d = ImageDraw.Draw(b)
    d.rounded_rectangle((0, 0, w - 1, h - 1), 8, fill=(18, 18, 22, 255), outline=(150, 150, 165, 255), width=3)
    d.rectangle((0, 0, 14, h), fill=(8, 8, 10, 255))
    if label:
        block(d, w / 2 + 6, h * 0.12, "DEATH", "anton", int(h * 0.22), w - 30, int(h * 0.26), (240, 240, 240, 255), 14, max_lines=1)
        block(d, w / 2 + 6, h * 0.36, "NOTE", "anton", int(h * 0.22), w - 30, int(h * 0.26), (240, 240, 240, 255), 14, max_lines=1)
        d.ellipse((w / 2 - 8, h * 0.68, w / 2 + 20, h * 0.68 + 28), outline=(190, 190, 205, 255), width=3)
    return b


def _frame_deathnote(i, n, av, name, fate):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (14, 14, 18), (46, 10, 16)).convert("RGBA")
    d = ImageDraw.Draw(img)
    for k in range(14):                                        # dim falling pages in the background
        rr = random.Random(k)
        x, y = rr.randint(0, S), (rr.randint(0, S) + t * S * 0.6 * (1 + k % 3)) % S
        d.rectangle((x, y, x + 8, y + 11), fill=(70, 70, 76, 255))
    bw, bh = 150, 200
    cx, cy = S / 2, S * 0.46
    fall = _seg(t, 0.0, 0.30)
    if t < 0.40:
        y = -bh + (cy + bh * 0.0 + bh) * fall
        bounce = math.sin(_seg(t, 0.30, 0.40) * math.pi) * 14
        ang = 28 * (1 - fall) + math.sin(t * 22) * 3 * (1 - fall)
        b = _book(bw, bh).rotate(ang, resample=Image.BICUBIC, expand=True)
        img.alpha_composite(b, (int(cx - b.width / 2), int(y - bounce - b.height / 2)))
    elif t < 0.56:
        o = _seg(t, 0.40, 0.56)
        w = max(2, int(bw * abs(1 - 2 * o))) if o < 0.5 else max(2, int(bw * 1.7 * (2 * o - 1)))
        src = _book(bw, bh) if o < 0.5 else _book(int(bw * 1.7), bh, False)
        b = src.resize((w, bh))
        img.alpha_composite(b, (int(cx - w / 2), int(cy - bh / 2 + bh * 0.04)))
    else:
        pw, ph = 262, 232
        page = _rgba((pw, ph))
        pd = ImageDraw.Draw(page)
        pd.rounded_rectangle((0, 0, pw - 1, ph - 1), 6, fill=(238, 234, 220, 255), outline=(120, 110, 90, 255), width=3)
        pd.line((pw / 2, 0, pw / 2, ph), fill=(150, 140, 120, 255), width=2)
        for k in range(7):
            pd.line((14, 48 + k * 24, pw / 2 - 10, 48 + k * 24), fill=(170, 165, 150, 255), width=1)
            pd.line((pw / 2 + 10, 48 + k * 24, pw - 14, 48 + k * 24), fill=(170, 165, 150, 255), width=1)
        page.alpha_composite(circle_crop(av, 62), (pw // 2 - 31 + pw // 4, 12 + 0))
        typed = clean(name, 18)
        shown = typed[: int(len(typed) * _seg(t, 0.58, 0.82) + 0.999)] if t > 0.58 else ""
        pd.text((18, 22), "NAME:", font=font("typewriter", 18), fill=(40, 30, 30, 255))
        if shown:
            pd.text((18, 52), shown, font=font("typewriter", 26), fill=(150, 10, 20, 255))
        if t > 0.84:
            fate_txt = clean(fate, 80)
            block(pd, pw * 0.25, 112, "FATE: " + fate_txt, "typewriter", 17, pw / 2 - 28, 110, (40, 30, 30, 255), 10, max_lines=5, align="center")
        img.alpha_composite(page, (int(cx - pw / 2), int(cy - ph / 2)))
    if t > 0.88:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        block(ld, S / 2, S * 0.84, "it's in the notebook now.", "oswald", 22, S - 20, 34, (235, 235, 235, 255), 12, "Medium", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _frame_freeze(i, n, av, name):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (120, 170, 215), (30, 60, 110)).convert("RGBA")
    size = int(S * 0.62)
    face = circle_crop(av, size).convert("RGB")
    ice = ImageEnhance.Color(face).enhance(1 - 0.8 * t)
    tint = Image.new("RGB", face.size, (150, 215, 255))
    ice = Image.blend(ice, tint, 0.62 * _seg(t, 0.1, 0.9))
    ice = ice.convert("RGBA")
    ice.putalpha(circle_crop(av, size).getchannel("A"))
    shake = math.sin(i * 3.1) * 5 * (1 - _seg(t, 0.4, 0.7))
    img.alpha_composite(ice, (int((S - size) / 2 + shake), int(S * 0.14)))
    lay = _rgba(S)
    d = ImageDraw.Draw(lay)
    grow = _seg(t, 0.15, 0.85)
    r = random.Random(7)
    for k in range(34):                                       # frost crystals creeping in from the edges
        a = r.uniform(0, 2 * math.pi)
        edge = (S / 2 + S * 0.62 * math.cos(a), S * 0.45 + S * 0.62 * math.sin(a))
        ln = S * r.uniform(0.18, 0.40) * grow
        tip = (edge[0] + (S / 2 - edge[0]) * ln / (S * 0.62), edge[1] + (S * 0.45 - edge[1]) * ln / (S * 0.62))
        wdt = 6 + 8 * r.random()
        nx, ny = -(tip[1] - edge[1]), (tip[0] - edge[0])
        nl = math.hypot(nx, ny) or 1
        d.polygon([edge, (tip[0] + nx / nl * wdt, tip[1] + ny / nl * wdt), tip, (tip[0] - nx / nl * wdt, tip[1] - ny / nl * wdt)],
                  fill=(225, 245, 255, 215))
    if t > 0.7:                                               # glossy ice block outline + shine
        k = _seg(t, 0.7, 0.9)
        d.rounded_rectangle((S * 0.12, S * 0.10, S * 0.88, S * 0.80), 26, outline=(235, 250, 255, int(255 * k)), width=6,
                            fill=(190, 230, 255, int(70 * k)))
        d.line((S * 0.2, S * 0.2, S * 0.2, S * 0.5), fill=(255, 255, 255, int(220 * k)), width=7)
    img = Image.alpha_composite(img, lay)
    if t > 0.45:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.45, 0.7))
        block(ld, S / 2, S * 0.82, "FROZEN", "anton", 58, S - 20, 70, (235, 250, 255, a), 20, stroke=3, stroke_fill=(20, 60, 120, a), max_lines=1)
        block(ld, S / 2, S * 0.945 - 4, clean(name, 24), "oswald", 17, S - 20, 24, (225, 240, 255, a), 10, "Medium", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _flame(d, x, y, w, h, hot):
    pts = [(x - w / 2, y), (x - w * 0.34, y - h * 0.45), (x - w * 0.08, y - h * 0.62), (x, y - h),
           (x + w * 0.1, y - h * 0.62), (x + w * 0.36, y - h * 0.4), (x + w / 2, y)]
    d.polygon(pts, fill=hot)


def _frame_burn(i, n, av, name):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (20, 8, 8), (70, 24, 10)).convert("RGBA")
    size = int(S * 0.6)
    face = circle_crop(av, size)
    dark = ImageEnhance.Brightness(face.convert("RGB")).enhance(1 - 0.55 * _seg(t, 0.2, 1))
    char = Image.blend(dark, Image.new("RGB", dark.size, (30, 18, 12)), 0.35 * _seg(t, 0.3, 1)).convert("RGBA")
    char.putalpha(face.getchannel("A"))
    img.alpha_composite(char, (int((S - size) / 2 + math.sin(i * 2.2) * 3 * t), int(S * 0.12)))
    rise = _seg(t, 0.0, 0.55)
    r = random.Random(i * 31 + 5)
    for layer, (col, scale) in enumerate((((214, 40, 10, 235), 1.0), ((255, 130, 20, 235), 0.72), ((255, 224, 90, 240), 0.42))):
        lay = _rgba(S)
        d = ImageDraw.Draw(lay)
        for k in range(11):
            x = S * (0.04 + 0.092 * k) + r.uniform(-9, 9)
            h = S * (0.18 + 0.34 * rise) * scale * r.uniform(0.7, 1.25) * (1.2 - abs(k - 5) * 0.09)
            _flame(d, x, S * 0.88, S * 0.2 * (0.8 + 0.3 * scale), h, col)
        img = Image.alpha_composite(img, lay)
    if t > 0.5:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.5, 0.75))
        block(ld, S / 2, S * 0.04, "ROASTED", "anton", 60, S - 20, 72, (255, 240, 200, a), 20, stroke=3, stroke_fill=(110, 20, 0, a), max_lines=1)
        block(ld, S / 2, S * 0.2, clean(name, 24), "oswald", 20, S - 20, 28, (255, 214, 160, a), 10, "Medium", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _frame_ascend(i, n, av, name):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (255, 245, 200), (110, 175, 235)).convert("RGBA")
    rays = _rgba(S)
    d = ImageDraw.Draw(rays)
    for k in range(9):
        a0 = -math.pi / 2 - 0.7 + k * 0.175 + math.sin(t * 3) * 0.02
        d.polygon([(S / 2, -S * 0.1), (S / 2 + S * 1.2 * math.cos(a0), -S * 0.1 + S * 1.2 * math.sin(a0)),
                   (S / 2 + S * 1.2 * math.cos(a0 + 0.07), -S * 0.1 + S * 1.2 * math.sin(a0 + 0.07))], fill=(255, 255, 255, 80))
    img = Image.alpha_composite(img, rays)
    cl = _rgba(S)
    d = ImageDraw.Draw(cl)
    for k, (x, y, w) in enumerate(((0.1, 0.78, 150), (0.5, 0.84, 190), (0.85, 0.76, 140), (0.3, 0.92, 170), (0.7, 0.95, 160))):
        cx = (x * S + t * 40 * (1 if k % 2 else -1)) % (S + 120) - 60
        cy = y * S + t * S * 0.22
        d.ellipse((cx - w / 2, cy - 22, cx + w / 2, cy + 26), fill=(255, 255, 255, 235))
        d.ellipse((cx - w * 0.3, cy - 40, cx + w * 0.2, cy + 10), fill=(255, 255, 255, 235))
    img = Image.alpha_composite(img, cl)
    rise = _seg(t, 0.05, 0.85)
    size = int(S * (0.46 - 0.16 * rise))
    y = S * (0.60 - 0.50 * rise)
    face = circle_crop(av, size)
    glow = _rgba(S)
    gd = ImageDraw.Draw(glow)
    gd.ellipse((S / 2 - size * 0.8, y - size * 0.8, S / 2 + size * 0.8, y + size * 0.8), fill=(255, 255, 220, 150))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(18)))
    img.alpha_composite(face, (int(S / 2 - size / 2), int(y - size / 2)))
    d = ImageDraw.Draw(img)
    hy = y - size / 2 - 8 + math.sin(i * 0.9) * 2
    d.ellipse((S / 2 - size * 0.32, hy - 7, S / 2 + size * 0.32, hy + 7), outline=(255, 214, 60, 255), width=5)
    wing = _rgba(S)
    wd = ImageDraw.Draw(wing)
    flap = 0.8 + 0.2 * math.sin(i * 1.4)
    for sgn in (-1, 1):
        wd.polygon([(S / 2 + sgn * size * 0.4, y), (S / 2 + sgn * size * (0.4 + 0.75 * flap), y - size * 0.45),
                    (S / 2 + sgn * size * (0.4 + 0.55 * flap), y + size * 0.05), (S / 2 + sgn * size * 0.4, y + size * 0.3)],
                   fill=(255, 255, 255, 235), outline=(210, 220, 235, 255))
    img = Image.alpha_composite(wing, img) if False else Image.alpha_composite(img, wing)
    if t > 0.55:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.55, 0.8))
        block(ld, S / 2, S * 0.70, "ASCENDED", "anton", 52, S - 20, 62, (255, 255, 255, a), 20, stroke=3, stroke_fill=(70, 120, 190, a), max_lines=1)
        block(ld, S / 2, S * 0.865, clean(name, 24), "oswald", 20, S - 20, 28, (60, 90, 150, a), 10, "Medium", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


_FRAMES = {"banish": _frame_banish, "freeze": _frame_freeze, "burn": _frame_burn, "ascend": _frame_ascend}


def _ryuk_figure(d, x, y, s, sway):
    """Simple original shadow-god silhouette: black cloak, pale spiky-haired head, big grin. (x, y) = neck base."""
    cloak = [(x - 70 * s, y + 150 * s), (x - 40 * s + sway, y), (x + 40 * s + sway, y), (x + 80 * s, y + 150 * s)]
    d.polygon(cloak, fill=(8, 6, 14, 255))
    for k in range(5):                                                  # ragged hem
        d.polygon([(x - 70 * s + k * 30 * s, y + 150 * s), (x - 55 * s + k * 30 * s, y + 175 * s), (x - 40 * s + k * 30 * s, y + 150 * s)],
                  fill=(8, 6, 14, 255))
    hx, hy = x + sway * 1.2, y - 44 * s
    for k in range(7):                                                  # spiky hair
        a = math.pi + k * math.pi / 6
        d.polygon([(hx + 30 * s * math.cos(a), hy + 34 * s * math.sin(a)),
                   (hx + 62 * s * math.cos(a + 0.12), hy + 66 * s * math.sin(a + 0.12)),
                   (hx + 30 * s * math.cos(a + 0.35), hy + 34 * s * math.sin(a + 0.35))], fill=(8, 6, 14, 255))
    d.ellipse((hx - 34 * s, hy - 44 * s, hx + 34 * s, hy + 44 * s), fill=(206, 208, 214, 255), outline=(8, 6, 14, 255), width=3)
    for ex in (-14, 14):
        d.ellipse((hx + ex * s - 9 * s, hy - 16 * s, hx + ex * s + 9 * s, hy - 2 * s), fill=(255, 214, 40, 255), outline=(8, 6, 14, 255))
        d.ellipse((hx + ex * s - 3 * s, hy - 12 * s, hx + ex * s + 3 * s, hy - 6 * s), fill=(190, 20, 30, 255))
    d.chord((hx - 24 * s, hy + 2 * s, hx + 24 * s, hy + 36 * s), 0, 180, fill=(20, 8, 12, 255), outline=(8, 6, 14, 255))
    for k in range(7):
        tx = hx - 20 * s + k * 6.6 * s
        d.polygon([(tx, hy + 19 * s), (tx + 3.3 * s, hy + 26 * s), (tx + 6.6 * s, hy + 19 * s)], fill=(240, 240, 240, 255))


def _bolt(d, x0, y0, x1, y1, seed, w=5):
    r = random.Random(seed)
    pts = [(x0, y0)]
    steps = 7
    for k in range(1, steps):
        t = k / steps
        pts.append((x0 + (x1 - x0) * t + r.uniform(-26, 26), y0 + (y1 - y0) * t))
    pts.append((x1, y1))
    d.line(pts, fill=(255, 250, 190, 255), width=w * 3)
    d.line(pts, fill=(255, 255, 255, 255), width=w)


def _frame_ryuk(i, n, av, name, fate=None):
    S = GIF_SIZE
    t = i / (n - 1)
    sky = gradient((S, S), (8, 6, 22), (34, 12, 48)).convert("RGBA")
    d = ImageDraw.Draw(sky)
    for k in range(10):
        rr = random.Random(k)
        cx, cy = rr.randint(0, S), rr.randint(0, int(S * 0.5))
        d.ellipse((cx - 50, cy - 16, cx + 50, cy + 16), fill=(24, 18, 44, 255))
    img = sky
    lay = _rgba(S)
    ld = ImageDraw.Draw(lay)
    _ryuk_figure(ld, S * 0.22, S * 0.30 + math.sin(i * 0.6) * 4, 0.62, math.sin(i * 0.5) * 5)
    img = Image.alpha_composite(img, lay)
    cx, cy = S * 0.5, S * 0.60
    # scene 1: the notebook drops from Ryuk's hand
    drop = _seg(t, 0.04, 0.30)
    scene2 = _seg(t, 0.30, 0.52)
    away = _seg(t, 0.56, 0.68)
    if t < 0.68:
        bw, bh = 104, 140
        if scene2 < 0.02:
            by = S * 0.30 + (cy - S * 0.30) * drop
            b = _book(bw, bh).rotate(24 * (1 - drop) + math.sin(i * 1.5) * 4 * (1 - drop), resample=Image.BICUBIC, expand=True)
            px, py = S * 0.30 + (cx - S * 0.30) * drop, by
            img.alpha_composite(b, (int(px - b.width / 2), int(py - b.height / 2)))
        else:
            pw, ph = int(210 * (1 - away * 0.5)), int(150 * (1 - away * 0.5))
            page = _rgba((210, 150))
            pd = ImageDraw.Draw(page)
            pd.rounded_rectangle((0, 0, 209, 149), 6, fill=(238, 234, 220, 255), outline=(120, 110, 90, 255), width=3)
            for k in range(5):
                pd.line((12, 52 + k * 18, 198, 52 + k * 18), fill=(170, 165, 150, 255), width=1)
            pd.text((14, 12), "NAME:", font=font("typewriter", 15), fill=(40, 30, 30, 255))
            typed = clean(name, 16)
            shown = typed[: int(len(typed) * _seg(t, 0.34, 0.52) + 0.999)]
            if shown:
                pd.text((14, 30), shown, font=font("typewriter", 24), fill=(150, 10, 20, 255))
            page = page.resize((max(2, pw), max(2, ph)))
            img.alpha_composite(page, (int(cx - pw / 2), int(cy - ph / 2 - away * 70)))
    # scene 3: lightning strikes the avatar
    asize = int(S * 0.36)
    ax, ay = S * 0.5, S * 0.66
    if t >= 0.5:
        appear = _seg(t, 0.5, 0.6)
        face = circle_crop(av, asize)
        struck = i in (int(n * 0.70), int(n * 0.72), int(n * 0.76))
        if struck:
            inv = ImageOps.invert(face.convert("RGB")).convert("RGBA")
            inv.putalpha(face.getchannel("A"))
            face = inv
        shake = (random.Random(i).uniform(-6, 6), random.Random(i + 9).uniform(-4, 4)) if 0.70 <= t < 0.84 else (0, 0)
        if t >= 0.84:                                                   # dazed: dizzy swirl eyes
            fd = ImageDraw.Draw(face)
            for ex in (0.36, 0.64):
                ecx, ecy = asize * ex, asize * 0.42
                for rr in (14, 9, 4):
                    fd.ellipse((ecx - rr, ecy - rr, ecx + rr, ecy + rr), outline=(255, 255, 255, 255), width=3)
        face.putalpha(face.getchannel("A").point(lambda v: int(v * appear)))
        img.alpha_composite(face, (int(ax - asize / 2 + shake[0]), int(ay - asize / 2 + shake[1])))
    flash = {int(n * 0.68): 90, int(n * 0.70): 200, int(n * 0.71): 60, int(n * 0.76): 150}.get(i, 0)
    if i in (int(n * 0.70), int(n * 0.72), int(n * 0.76)):
        bl = _rgba(S)
        _bolt(ImageDraw.Draw(bl), S * 0.5 + (i % 3 - 1) * 24, 0, ax, ay - asize * 0.4, i)
        img = Image.alpha_composite(img, bl)
    if flash:
        img = Image.alpha_composite(img, Image.new("RGBA", (S, S), (255, 255, 255, flash)))
    if t >= 0.84:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.84, 0.95))
        block(ld, S / 2, S * 0.05, "ZAPPED", "anton", 58, S - 20, 70, (255, 240, 120, a), 20, stroke=3, stroke_fill=(40, 10, 60, a), max_lines=1)
        block(ld, S / 2, S * 0.90, clean(name, 22) + " got the notebook treatment", "oswald", 16, S - 16, 24, (230, 220, 255, a), 10, "Medium", max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _frame_lockup(i, n, av, name, fate=None):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (150, 156, 162), (92, 98, 106)).convert("RGBA")
    size = int(S * 0.62)
    gray = ImageEnhance.Color(circle_crop(av, size).convert("RGB")).enhance(1 - 0.85 * _seg(t, 0.2, 0.9))
    face = gray.convert("RGBA")
    face.putalpha(circle_crop(av, size).getchannel("A"))
    img.alpha_composite(face, (int((S - size) / 2), int(S * 0.12)))
    bars = _rgba(S)
    d = ImageDraw.Draw(bars)
    for k, x in enumerate(range(18, S, 46)):
        drop = _seg(t, 0.05 + k * 0.045, 0.30 + k * 0.045)
        h = S * drop
        d.rectangle((x, 0, x + 14, h), fill=(48, 50, 56, 255))
        d.rectangle((x + 2, 0, x + 5, h), fill=(150, 154, 164, 255))
    img = Image.alpha_composite(img, bars)
    if t > 0.6:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.6, 0.8))
        ld.rounded_rectangle((S * 0.1, S * 0.72, S * 0.9, S * 0.92), 8, fill=(16, 16, 18, a), outline=(235, 235, 235, a), width=3)
        block(ld, S / 2, S * 0.735, "INMATE: " + (clean(name, 16).upper() or "JOHN DOE"), "anton", 34, S * 0.76, 40, (255, 255, 255, a), 14, max_lines=1)
        block(ld, S / 2, S * 0.845, "SENTENCE: UNTIL SNACKS", "sansb", 14, S * 0.76, 20, (255, 214, 90, a), 9, max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


def _frame_coronation(i, n, av, name, fate=None):
    S = GIF_SIZE
    t = i / (n - 1)
    img = gradient((S, S), (110, 10, 30), (40, 0, 14)).convert("RGBA")
    d = ImageDraw.Draw(img)
    for k in range(16):
        a0 = k * math.pi / 8 + t * 0.4
        d.polygon([(S / 2, S * 0.5), (S / 2 + S * math.cos(a0), S * 0.5 + S * math.sin(a0)),
                   (S / 2 + S * math.cos(a0 + 0.11), S * 0.5 + S * math.sin(a0 + 0.11))], fill=(255, 200, 70, 30))
    size = int(S * 0.48)
    face = circle_crop(av, size)
    img.alpha_composite(face, (int((S - size) / 2), int(S * 0.20)))
    d = ImageDraw.Draw(img)
    d.ellipse(((S - size) / 2 - 3, S * 0.20 - 3, (S + size) / 2 + 3, S * 0.20 + size + 3), outline=(246, 190, 40, 255), width=6)
    fall = _seg(t, 0.1, 0.5)
    bounce = math.sin(_seg(t, 0.5, 0.65) * math.pi) * 10
    top = -90 + (S * 0.20 - 58 + 90) * fall - bounce
    lay = _rgba(S)
    _crown(ImageDraw.Draw(lay), S / 2, top, 130, 72)
    img = Image.alpha_composite(img, lay)
    if t > 0.5:                                                         # twinkles
        d = ImageDraw.Draw(img)
        for k in range(10):
            rr = random.Random(k + 3)
            x, y = rr.randint(10, S - 10), rr.randint(10, int(S * 0.8))
            ph = (math.sin(t * 18 + k) + 1) / 2
            r_ = 3 + 7 * ph
            d.polygon([(x, y - r_), (x + r_ * 0.3, y - r_ * 0.3), (x + r_, y), (x + r_ * 0.3, y + r_ * 0.3),
                       (x, y + r_), (x - r_ * 0.3, y + r_ * 0.3), (x - r_, y), (x - r_ * 0.3, y - r_ * 0.3)], fill=(255, 245, 190, 255))
    if t > 0.6:
        lay = _rgba(S)
        ld = ImageDraw.Draw(lay)
        a = int(255 * _seg(t, 0.6, 0.85))
        block(ld, S / 2, S * 0.71, "LONG LIVE", "anton", 34, S - 20, 40, (255, 214, 90, a), 14, max_lines=1)
        block(ld, S / 2, S * 0.79, clean(name, 22).upper(), "anton", 46, S - 20, 54, (255, 255, 255, a), 16, stroke=2, stroke_fill=(60, 0, 12, a), max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


_FRAMES.update({"ryuk": _frame_ryuk, "lockup": _frame_lockup, "coronation": _frame_coronation})
FRAME_COUNTS = {"ryuk": 36}


def render_frames(effect, avatar, name="", n=GIF_FRAMES, fate=None):
    """List of RGB frames for an animated effect (built lazily one at a time by the caller if memory matters)."""
    av = avatar.convert("RGB").resize((GIF_SIZE, GIF_SIZE))
    fate = fate or SILLY_FATES[seed_of(name) % len(SILLY_FATES)]
    n = FRAME_COUNTS.get(effect, n) if n == GIF_FRAMES else n
    for i in range(n):
        if effect == "deathnote":
            yield _frame_deathnote(i, n, av, name, fate)
        else:
            yield _FRAMES[effect](i, n, av, name)


def render_gif(effect, avatar_bytes, name="", n=GIF_FRAMES):
    n = FRAME_COUNTS.get(effect, n) if n == GIF_FRAMES else n
    """GIF bytes for an animated effect. A shared palette is built from a few key frames; frames are quantized one by one."""
    if effect not in ANIMATED:
        raise ValueError("not an animated effect: %r" % effect)
    avatar = load_avatar(avatar_bytes, name or "?", 360)
    try:
        keys = {}
        want = {0, n // 3, (2 * n) // 3, n - 1}
        for i, fr in enumerate(render_frames(effect, avatar, name, n)):
            if i in want:
                keys[i] = fr.resize((GIF_SIZE // 2, GIF_SIZE // 2))
        mont = Image.new("RGB", (GIF_SIZE, GIF_SIZE))
        for j, k in enumerate(sorted(keys)):
            mont.paste(keys[k], ((j % 2) * GIF_SIZE // 2, (j // 2) * GIF_SIZE // 2))
        pal = mont.quantize(colors=96, method=Image.MEDIANCUT, dither=Image.NONE)
        frames = [fr.quantize(palette=pal, dither=Image.NONE) for fr in render_frames(effect, avatar, name, n)]
    finally:
        avatar.close()
    durs = [70] * (n - 1) + [4000]
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=durs, loop=0, optimize=False, disposal=1)
    return buf.getvalue()


def render_static(effect, avatar_bytes, name=""):
    """PNG-ready PIL image for goth / jail / king."""
    avatar = load_avatar(avatar_bytes, name or "?", 512)
    try:
        return {"goth": render_goth, "jail": render_jail, "king": render_king}[effect](avatar, name)
    finally:
        avatar.close()


def final_frame_png(effect, avatar_bytes, name=""):
    """Last frame as PNG: used when a GIF is too big or fails."""
    avatar = load_avatar(avatar_bytes, name or "?", 360)
    try:
        last = None
        for last in render_frames(effect, avatar, name):
            pass
        out = io.BytesIO()
        last.save(out, "PNG", optimize=True)
        return out.getvalue()
    finally:
        avatar.close()
