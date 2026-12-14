"""Animated GIF for the rarity wheel (Pillow only). ~45 frames, 40-colour shared palette, well under 1 MB."""
from __future__ import annotations

import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter

from . import wheel as wh
from .imagegen import clean, font, gradient, text_w, block

W, H = 420, 580
CX, CY, R = 210, 292, 160
SS = 3                     # supersample for the static disc
SPIN_SECONDS = 4.6         # how long the spin animation lasts (the result is shown after this)
_disc_cache = {}


def _disc():
    """The static wheel face (RGBA, 2R x 2R), drawn at 3x and shrunk for smooth edges. Cached."""
    if "d" in _disc_cache:
        return _disc_cache["d"]
    n = len(wh.SEGMENT_ORDER)
    size = R * 2 * SS
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    step = 360 / n
    box = (0, 0, size - 1, size - 1)
    for i, key in enumerate(wh.SEGMENT_ORDER):
        col = wh.rarity(key).color
        a0 = 270 + i * step
        d.pieslice(box, a0, a0 + step, fill=col + (255,), outline=(255, 255, 255, 255), width=SS * 2)
    # letters, pointing outwards
    lf = font("anton", 30 * SS)
    for i, key in enumerate(wh.SEGMENT_ORDER):
        mid = math.radians(270 + (i + 0.5) * step)
        rr = size / 2 * 0.80
        x, y = size / 2 + rr * math.cos(mid), size / 2 + rr * math.sin(mid)
        tile = Image.new("RGBA", (64 * SS, 64 * SS), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((32 * SS, 32 * SS), key[0].upper(), font=lf, fill=(255, 255, 255, 235), anchor="mm",
                                  stroke_width=SS * 2, stroke_fill=(0, 0, 0, 120))
        tile = tile.rotate(-(math.degrees(mid) + 90), resample=Image.BICUBIC)   # base of the letter faces the hub
        im.alpha_composite(tile, (int(x - tile.width / 2), int(y - tile.height / 2)))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, size - 1, size - 1), outline=(250, 250, 250, 255), width=SS * 8)
    d.ellipse((SS * 8, SS * 8, size - SS * 8, size - SS * 8), outline=(30, 30, 40, 255), width=SS * 2)
    im = im.resize((R * 2, R * 2), Image.LANCZOS)
    _disc_cache["d"] = im
    return im


def _background():
    if "bg" in _disc_cache:
        return _disc_cache["bg"].copy()
    bg = gradient((W, H), (34, 30, 66), (14, 14, 28)).convert("RGBA")
    d = ImageDraw.Draw(bg)
    d.ellipse((CX - R - 14, CY - R - 14, CX + R + 14, CY + R + 14), fill=(60, 52, 110, 255))
    bulbs = 24
    for i in range(bulbs):
        a = 2 * math.pi * i / bulbs
        x, y = CX + (R + 7) * math.cos(a), CY + (R + 7) * math.sin(a)
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=(255, 226, 120, 255))
    _disc_cache["bg"] = bg
    return bg.copy()


def _pointer(d, color=(255, 255, 255)):
    d.ellipse((CX - 32, CY - 32, CX + 32, CY + 32), fill=(26, 28, 40, 255), outline=color, width=4)
    d.text((CX, CY), "DEGEN", font=font("anton", 16), fill=(255, 215, 90, 255), anchor="mm")
    tip = CY - R + 16
    d.polygon([(CX - 20, tip - 42), (CX + 20, tip - 42), (CX, tip)], fill=(235, 40, 60, 255), outline=color, width=3)


def _header(d, name, cost):
    d.text((W / 2, 14), "DEGEN WHEEL", font=font("anton", 40), fill=(255, 215, 90), anchor="ma")
    nm = clean(name, 22)
    if nm:
        d.text((W / 2, 58), f"{nm}  -  {cost:,} coins", font=font("oswald", 20, "Medium"), fill=(210, 210, 235),
               anchor="ma")


def theta_final(segment, rng, turns=4):
    """Clockwise degrees to turn so that `segment` ends under the pointer (a little random offset inside the slice)."""
    n = len(wh.SEGMENT_ORDER)
    step = 360 / n
    centre = (segment + 0.5) * step
    jitter = rng.uniform(-0.32, 0.32) * step
    return turns * 360 + (360 - centre) + jitter


def frame_schedule(seconds=SPIN_SECONDS, first=45, last=190):
    """Frame durations (ms) that grow, so the wheel visibly slows down."""
    durs, t = [], 0
    k = 0
    while t < seconds * 1000:
        d = int(first + (last - first) * (k / 44) ** 1.3) if k < 44 else last
        d = min(d, last)
        durs.append(d)
        t += d
        k += 1
    return durs


def _result_banner(img, res, name):
    r = res.rarity
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((20, H - 104, W - 20, H - 16), 14, fill=(18, 18, 30, 255), outline=r.color + (255,), width=4)
    d.text((W / 2, H - 100), r.name.upper(), font=font("anton", 38), fill=r.color, anchor="ma")
    block(d, W / 2, H - 56, res.title, "oswald", 26, W - 70, 34, (255, 255, 255), 14, "SemiBold", max_lines=1)


def render_gif(res, name="", cost=0, seed=None):
    """Return GIF bytes for a SpinResult. Spins ~4.6 s, slows down, lands on res.segment, then holds the result."""
    rng = random.Random(seed)
    disc = _disc()
    total = theta_final(res.segment, rng)
    durs = frame_schedule()
    cum = [0]
    for dd in durs:
        cum.append(cum[-1] + dd)
    T = cum[-1]
    n_frames = len(durs) + 1

    def draw_frame(i):
        tau = min(1.0, cum[i] / T)
        theta = total * (1 - (1 - tau) ** 3)
        img = _background()
        rot = disc.rotate(-theta, resample=Image.BICUBIC)   # PIL rotates counter-clockwise; we spin clockwise
        img.alpha_composite(rot, (CX - R, CY - R))
        rot.close()
        d = ImageDraw.Draw(img)
        _pointer(d)
        _header(d, name, cost)
        if i == n_frames - 1:
            _result_banner(img, res, name)
        else:
            d.text((W / 2, H - 84), "spinning...", font=font("oswald", 26, "Medium"), fill=(190, 190, 225), anchor="ma")
        rgb = img.convert("RGB")
        img.close()
        return rgb

    # One shared palette (final frame + a spinning frame + a swatch strip so every rarity colour survives 64 colours).
    # Frames are quantized one at a time, so only paletted frames (~170 KB each) are ever kept: keeps RAM low on the host.
    mont = Image.new("RGB", (W, H * 2 + 120))
    for k, idx in enumerate((n_frames - 1, n_frames // 3)):
        f = draw_frame(idx)
        mont.paste(f, (0, H * k))
        f.close()
    sd = ImageDraw.Draw(mont)
    for i, r_ in enumerate(wh.RARITIES):
        sd.rectangle((i * 70, H * 2, i * 70 + 69, H * 2 + 119), fill=r_.color)
    pal = mont.quantize(colors=64, method=Image.MEDIANCUT, dither=Image.NONE)
    mont.close()
    q = []
    for i in range(n_frames):
        f = draw_frame(i)
        q.append(f.quantize(palette=pal, dither=Image.NONE))
        f.close()
    durations = durs + [6000]
    buf = io.BytesIO()
    q[0].save(buf, "GIF", save_all=True, append_images=q[1:], duration=durations, loop=0, optimize=False, disposal=1)
    for f in q:
        f.close()
    return buf.getvalue(), sum(durs) / 1000.0


def render_still(res, name="", cost=0):
    """Final frame only (used if the GIF can't be sent)."""
    img = _background()
    n = len(wh.SEGMENT_ORDER)
    theta = 360 - (res.segment + 0.5) * (360 / n)
    img.alpha_composite(_disc().rotate(-theta, resample=Image.BICUBIC), (CX - R, CY - R))
    d = ImageDraw.Draw(img)
    _pointer(d)
    _header(d, name, cost)
    _result_banner(img, res, name)
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()
