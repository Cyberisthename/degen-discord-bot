
# appended to lannerbot/fxgfx.py by p10.py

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
    size = int(S * 0.56)
    face = circle_crop(av, size)
    img.alpha_composite(face, (int((S - size) / 2), int(S * 0.26)))
    d = ImageDraw.Draw(img)
    d.ellipse(((S - size) / 2 - 3, S * 0.26 - 3, (S + size) / 2 + 3, S * 0.26 + size + 3), outline=(246, 190, 40, 255), width=6)
    fall = _seg(t, 0.1, 0.5)
    bounce = math.sin(_seg(t, 0.5, 0.65) * math.pi) * 10
    top = -90 + (S * 0.26 - 66 + 90) * fall - bounce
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
        block(ld, S / 2, S * 0.80, "LONG LIVE", "anton", 34, S - 20, 40, (255, 214, 90, a), 14, max_lines=1)
        block(ld, S / 2, S * 0.88, clean(name, 22).upper(), "anton", 46, S - 20, 54, (255, 255, 255, a), 16, stroke=2, stroke_fill=(60, 0, 12, a), max_lines=1)
        img = Image.alpha_composite(img, lay)
    return img.convert("RGB")


_FRAMES.update({"ryuk": _frame_ryuk, "lockup": _frame_lockup, "coronation": _frame_coronation})
FRAME_COUNTS = {"ryuk": 36}
