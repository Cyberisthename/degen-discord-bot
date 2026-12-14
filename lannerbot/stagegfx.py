"""Pictures for the stage features: courtroom, Degen Gazette front page, mystery clue cards + suspect lineup, server stickers/emoji.

Pillow only. Text is always clipped/escaped through imagegen.clean so odd names can't break a render.
"""
from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .imagegen import (block, circle_crop, clean, duotone, fit_to, font, gradient, load_avatar, paper, rotated_layer, seed_of,
                       shadow, spaced, now_str)


def png_bytes(img, optimize=True):
    b = io.BytesIO()
    img.save(b, "PNG", optimize=optimize)
    return b.getvalue()


# ---------------------------------------------------------------- courtroom
def render_court(avatar_bytes, name, charge, case_no=None):
    W, H = 800, 560
    img = gradient((W, H), (92, 62, 36), (52, 32, 18)).convert("RGBA")
    d = ImageDraw.Draw(img)
    for x in range(0, W, 80):                                         # wood panelling
        d.rectangle((x, 0, x + 4, H), fill=(40, 24, 12, 255))
    d.rectangle((0, 380, W, H), fill=(70, 44, 24, 255))
    d.polygon([(0, 380), (W, 380), (W, 392), (0, 392)], fill=(36, 22, 10, 255))
    # judge's bench with a seal
    d.rectangle((250, 90, 550, 210), fill=(110, 70, 36, 255), outline=(30, 18, 8, 255), width=5)
    d.ellipse((370, 110, 430, 170), fill=(210, 170, 70, 255), outline=(30, 18, 8, 255), width=4)
    d.text((400, 140), "§", font=font("playfair", 40, "Black"), fill=(70, 40, 10), anchor="mm")
    d.rectangle((300, 188, 500, 202), fill=(60, 36, 16, 255))
    # witness stand with the defendant
    d.rectangle((260, 330, 540, 470), fill=(120, 78, 40, 255), outline=(30, 18, 8, 255), width=5)
    av = load_avatar(avatar_bytes, name, 360)
    face = circle_crop(av, 170)
    img.alpha_composite(face, (315, 190))
    d = ImageDraw.Draw(img)
    d.ellipse((315, 190, 485, 360), outline=(250, 200, 80, 255), width=5)
    d.rectangle((260, 330, 540, 352), fill=(120, 78, 40, 255))        # stand rail covers the shoulders
    d.rectangle((260, 330, 540, 335), fill=(40, 24, 10, 255))
    plate = Image.new("RGBA", (300, 54), (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    pd.rounded_rectangle((0, 0, 299, 53), 6, fill=(240, 232, 205, 255), outline=(40, 24, 10, 255), width=4)
    block(pd, 150, 6, "DEFENDANT: " + (clean(name, 18).upper() or "JOHN DOE"), "anton", 30, 280, 42, (30, 20, 10, 255), 14, max_lines=1)
    img.alpha_composite(plate, (250, 400))
    # gavel + banner with the charge
    d = ImageDraw.Draw(img)
    spaced(d, W / 2, 16, "DEGEN COURT", font("anton", 44), (250, 220, 120), 6)
    d.rectangle((0, 478, W, H), fill=(18, 12, 8, 235))
    block(d, W / 2, 486, "THE PEOPLE vs " + (clean(name, 16).upper() or "JOHN DOE"), "oswald", 22, W - 40, 26, (230, 200, 120), 12, "SemiBold", max_lines=1)
    block(d, W / 2, 512, "CHARGE: " + clean(charge, 120), "typewriter", 24, W - 60, 44, (255, 255, 255), 12, max_lines=2)
    d.text((W - 16, 56), "CASE #%05d" % ((case_no or seed_of(name, charge)) % 100000), font=font("sansb", 16), fill=(230, 200, 120), anchor="ra")
    return img.convert("RGB")


# ---------------------------------------------------------------- mystery night
def render_suspects(names, avatars=None, title="WHO DID IT?"):
    """Lineup of up to 5 suspects. avatars = list of bytes/None matching names."""
    names = [clean(n, 14) for n in names][:5] or ["?"]
    n = len(names)
    W, H = 900, 380
    img = gradient((W, H), (40, 44, 56), (20, 22, 30)).convert("RGBA")
    d = ImageDraw.Draw(img)
    for k in range(0, H, 38):                                          # height-chart lines
        d.line((0, k + 40, W, k + 40), fill=(60, 64, 78, 255), width=1)
    spaced(d, W / 2, 10, title, font("anton", 38), (250, 220, 120), 6)
    cw = W // n
    for i, nm in enumerate(names):
        cx = cw * i + cw // 2
        av = load_avatar((avatars or [None] * n)[i] if avatars and i < len(avatars) else None, nm, 256)
        pic = duotone(fit_to(av, (150, 150)), (10, 10, 18), (235, 230, 215), mid=(110, 108, 120)).convert("RGBA")
        img.alpha_composite(pic, (cx - 75, 80))
        d = ImageDraw.Draw(img)
        d.rectangle((cx - 75, 80, cx + 75, 230), outline=(240, 240, 240, 255), width=4)
        d.rectangle((cx - 60, 246, cx + 60, 300), fill=(16, 16, 18, 255), outline=(235, 235, 235, 255), width=3)
        block(d, cx, 252, nm.upper(), "anton", 28, 112, 40, (255, 255, 255, 255), 12, max_lines=1)
        d.text((cx, 322), "SUSPECT %d" % (i + 1), font=font("sansb", 18), fill=(250, 220, 120, 255), anchor="ma")
    return img.convert("RGB")


def render_clue(number, text, title="EVIDENCE"):
    W, H = 760, 420
    img = paper((W, H), (232, 222, 196), 0.06, 0.3).convert("RGBA")
    d = ImageDraw.Draw(img)
    d.rectangle((14, 14, W - 14, H - 14), outline=(90, 60, 30, 255), width=4)
    tag = Image.new("RGBA", (260, 70), (0, 0, 0, 0))
    td = ImageDraw.Draw(tag)
    td.rounded_rectangle((0, 0, 259, 69), 8, fill=(190, 30, 30, 235), outline=(100, 10, 10, 255), width=4)
    td.text((130, 35), "%s #%d" % (clean(title, 10).upper(), number), font=font("anton", 38), fill=(255, 255, 255, 255), anchor="mm")
    rotated_layer(img, tag, (150, 60), -6)
    d = ImageDraw.Draw(img)
    block(d, 60, 120, clean(text, 220), "typewriter", 34, W - 120, H - 190, (40, 28, 20, 255), 16, align="left", max_lines=7)
    d.text((W - 40, H - 44), "DEGEN DETECTIVE AGENCY", font=font("oswald", 18, "Medium"), fill=(120, 90, 60, 255), anchor="ra")
    return img.convert("RGB")


# ---------------------------------------------------------------- the Degen Gazette
def render_gazette(data, photos):
    """data: dict(headline, subhead, stories[{title, body}], wanted{name, reason}, freak{name, reason}, weather, ad, date)
    photos: dict name -> avatar bytes (the people named in the paper). Returns an RGB image 900x1250."""
    W, H = 900, 1250
    ink = (28, 22, 16)
    img = paper((W, H), (236, 226, 198), 0.07, 0.35).convert("RGBA")
    d = ImageDraw.Draw(img)
    d.rectangle((24, 24, W - 24, H - 24), outline=ink, width=3)
    block(d, W / 2, 40, "THE DEGEN GAZETTE", "playfair", 92, W - 80, 110, ink, 40, "Black", max_lines=1)
    d.line((40, 156, W - 40, 156), fill=ink, width=5)
    d.line((40, 164, W - 40, 164), fill=ink, width=1)
    d.text((44, 170), clean(data.get("date") or now_str("%A, %B %d, %Y"), 40).upper(), font=font("oswald", 18, "Medium"), fill=ink)
    d.text((W / 2, 170), "ALL THE CHAT THAT'S FIT TO PRINT", font=font("oswald", 18, "Medium"), fill=ink, anchor="ma")
    d.text((W - 44, 170), "PRICE: 0 COINS", font=font("oswald", 18, "Medium"), fill=ink, anchor="ra")
    d.line((40, 196, W - 40, 196), fill=ink, width=2)
    y = block(d, W / 2, 210, clean(data.get("headline") or "CHAT STILL GOING, EXPERTS SHOCKED", 90).upper(), "anton", 70, W - 90, 170,
              ink, 34, max_lines=2, spacing=0.95)
    y = block(d, W / 2, y + 4, clean(data.get("subhead") or "", 140), "playfair", 26, W - 110, 70, (70, 56, 40), 16, "Italic", max_lines=2)
    d = ImageDraw.Draw(img)
    d.line((40, y + 8, W - 40, y + 8), fill=ink, width=2)
    top = int(y + 22)
    names = list(photos.keys())
    # lead photo
    colw = 560
    if names:
        pic = duotone(fit_to(load_avatar(photos[names[0]], names[0], 400), (colw, 250)), (14, 12, 10), (236, 226, 200), mid=(120, 108, 90)).convert("RGBA")
        img.alpha_composite(pic, (40, top))
        d = ImageDraw.Draw(img)
        d.rectangle((40, top, 40 + colw, top + 250), outline=ink, width=3)
        d.text((40, top + 256), "Pictured: " + clean(names[0], 24) + ", reportedly still talking", font=font("playfair", 17, "Italic"), fill=(70, 56, 40))
    cy = top + 290
    stories = (data.get("stories") or [])[:2]
    for k, st in enumerate(stories):
        x0 = 40 + k * (colw // 2 + 6)
        cwid = colw // 2 - 12
        yy = block(d, x0, cy, clean(st.get("title"), 60).upper(), "anton", 26, cwid, 70, ink, 16, align="left", max_lines=3)
        block(d, x0, yy + 4, clean(st.get("body"), 330), "playfair", 19, cwid, 440 - (yy - cy), (40, 32, 24), 13, "Regular", align="left", max_lines=14, spacing=1.0)
    # sidebar: Most Wanted + Freak of the Day
    sx, sw = 40 + colw + 24, W - 40 - (40 + colw + 24)
    wy = top
    d.rectangle((sx, wy, sx + sw, wy + 256), fill=(240, 214, 160, 255), outline=ink, width=4)
    block(d, sx + sw / 2, wy + 8, "MOST WANTED", "anton", 40, sw - 16, 48, (150, 30, 20), 20, max_lines=1)
    wname = clean((data.get("wanted") or {}).get("name"), 22)
    if wname:
        wp = duotone(fit_to(load_avatar(photos.get(wname) or photos.get(next(iter(photos), "")), wname, 300), (100, 100)), (40, 20, 6), (240, 214, 170),
                     mid=(150, 100, 50)).convert("RGBA")
        img.alpha_composite(wp, (int(sx + sw / 2 - 50), wy + 52))
        d = ImageDraw.Draw(img)
        d.rectangle((sx + sw / 2 - 50, wy + 52, sx + sw / 2 + 50, wy + 154), outline=ink, width=3)
        block(d, sx + sw / 2, wy + 160, wname.upper(), "anton", 28, sw - 16, 34, ink, 14, max_lines=1)
        block(d, sx + sw / 2, wy + 192, clean((data.get("wanted") or {}).get("reason"), 90), "typewriter", 16, sw - 22, 70, (60, 40, 20), 11, max_lines=3)
    fy = wy + 270
    d.rectangle((sx, fy, sx + sw, fy + 256), fill=(60, 30, 90, 255), outline=ink, width=4)
    block(d, sx + sw / 2, fy + 8, "FREAK OF THE DAY", "anton", 32, sw - 16, 44, (255, 220, 120), 16, max_lines=1)
    fname = clean((data.get("freak") or {}).get("name"), 22)
    if fname:
        fp = duotone(fit_to(load_avatar(photos.get(fname) or photos.get(next(iter(photos), "")), fname, 300), (100, 100)), (20, 4, 40), (240, 210, 255),
                     mid=(130, 70, 190)).convert("RGBA")
        img.alpha_composite(fp, (int(sx + sw / 2 - 50), fy + 52))
        d = ImageDraw.Draw(img)
        d.rectangle((sx + sw / 2 - 50, fy + 52, sx + sw / 2 + 50, fy + 154), outline=(255, 220, 120), width=3)
        block(d, sx + sw / 2, fy + 160, fname.upper(), "anton", 28, sw - 16, 34, (255, 255, 255), 14, max_lines=1)
        block(d, sx + sw / 2, fy + 192, clean((data.get("freak") or {}).get("reason"), 90), "typewriter", 16, sw - 22, 70, (230, 210, 250), 11, max_lines=3)
    # footer strip: weather + ad
    fy2 = H - 210
    d.line((40, fy2, W - 40, fy2), fill=ink, width=3)
    d.rectangle((40, fy2 + 14, 40 + 380, fy2 + 140), outline=ink, width=2)
    d.text((54, fy2 + 22), "WEATHER IN THE SERVER", font=font("oswald", 20, "SemiBold"), fill=ink)
    block(d, 54, fy2 + 56, clean(data.get("weather") or "Mostly sarcasm with a chance of arguments.", 110), "playfair", 22, 352, 96, (40, 32, 24), 14, "Regular", align="left", max_lines=4)
    d.rectangle((440, fy2 + 14, W - 40, fy2 + 140), fill=(30, 24, 18, 255))
    d.text((W - 54, fy2 + 22), "ADVERTISEMENT", font=font("oswald", 16, "Medium"), fill=(200, 180, 140), anchor="ra")
    block(d, 660, fy2 + 56, clean(data.get("ad") or "SNACKS: now 40% less stolen.", 90).upper(), "anton", 30, 380, 92, (250, 220, 120), 16, max_lines=3)
    d.text((W / 2, H - 46), "Printed by Degen. No refunds, no corrections, no regrets.", font=font("playfair", 16, "Italic"), fill=(70, 56, 40), anchor="ma")
    return img.convert("RGB")


# ---------------------------------------------------------------- server expressions
def render_sticker(avatar_bytes, name=""):
    """320x320 sticker: avatar circle with a white die-cut border and a soft shadow. PNG with alpha, well under 512 KB."""
    S = 320
    av = load_avatar(avatar_bytes, name, 300)
    face = circle_crop(av, 268)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    border = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(border).ellipse((10, 10, S - 10, S - 10), fill=(255, 255, 255, 255))
    sh = border.filter(ImageFilter.GaussianBlur(6))
    sh = Image.merge("RGBA", (Image.new("L", (S, S), 0),) * 3 + (sh.getchannel("A").point(lambda v: v // 3),))
    out.alpha_composite(sh, (0, 3))
    out.alpha_composite(border)
    out.alpha_composite(face, ((S - 268) // 2, (S - 268) // 2))
    nm = clean(name, 12)
    if nm:
        d = ImageDraw.Draw(out)
        block(d, S / 2, S - 70, nm.upper(), "anton", 42, S - 60, 50, (255, 255, 255, 255), 18, stroke=5, stroke_fill=(20, 20, 24, 255), max_lines=1)
    return out


def render_emoji(avatar_bytes, name=""):
    """128x128 emoji: circle-cropped avatar."""
    av = load_avatar(avatar_bytes, name, 256)
    return circle_crop(av, 128)
