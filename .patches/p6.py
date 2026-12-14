
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)

p='lannerbot/imagegen.py'
s=open(p).read()
s=rep(s,'TEMPLATES = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "generic")',
        'TEMPLATES = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "yard", "generic")')
yard = r'''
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

'''
s=rep(s,'\nRENDERERS = {', yard + '\nRENDERERS = {')
s=rep(s,'"news": render_news, "certificate": render_certificate, "movie": render_movie, "drake": render_drake,\n    "generic": render_generic,',
        '"news": render_news, "certificate": render_certificate, "movie": render_movie, "drake": render_drake,\n    "yard": render_yard, "generic": render_generic,')
open(p,'w').write(s)

p='lannerbot/imgspec.py'
s=open(p).read()
s=rep(s,'''    "drake": "two-panel approve/reject meme (lines[0] = the thing they reject, lines[1] = the thing they approve)",''','''    "drake": "two-panel approve/reject meme (lines[0] = the thing they reject, lines[1] = the thing they approve)",
    "yard": "Big Terry's prison-yard inmate ID (title = silly nickname, caption = silly sentence, lines = up to 3 absurd yard rules)",''')
s=rep(s,'''    "drake": r"\bdrake\b|hotline\s*bling|approve\s*/?\s*reject|\bno\s+vs\s+yes\b",
}''','''    "drake": r"\bdrake\b|hotline\s*bling|approve\s*/?\s*reject|\bno\s+vs\s+yes\b",
    "yard": (r"(big\s*terry|yard)\s*(pass|id|card|badge)\b|inmate\s*(id|card)|prison\s*id|"
             r"\bbig\s*terry\b.{0,20}\b(poster|image|picture|pic|card)\b|\b(poster|image|picture|pic|card)\b.{0,20}\bbig\s*terry\b"),
}''')
s=rep(s,'_ORDER = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake")','_ORDER = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "yard")')
s=rep(s,'''def looks_image(text):
    """Cheap check so normal chat never hits the LLM: only explicit template words or 'make ... <image thing>'."""
    t = text or ""
    if any(rx.search(t) for rx in _STRONG_RE.values()):
        return True''','''# ---- avatar effects (goth, banish, death note ...): plain-English triggers, no LLM needed. They are image jokes only.
_EFFECT_RE = (
    ("deathnote", re.compile(r"death\s*-?\s*note", re.I)),
    ("banish", re.compile(r"\bbanish(?:ed|ing|es)?\b|shadow\s*realm|\bsend\b.{0,30}\b(?:to|into)\b.{0,15}\b(?:the\s+)?(?:void|portal)\b", re.I)),
    ("goth", re.compile(r"\bgoth(?:ic|ify|ified)?\b|\bemo\s*(?:me|him|her|them|version|makeover)\b", re.I)),
    ("jail", re.compile(r"\bjail(?:ed)?\b|\bbehind\s+bars\b|\bsend\b.{0,25}\bto\s+prison\b", re.I)),
    ("king", re.compile(r"\bcrown(?:ed)?\b|\b(?:make|turn|name)\b.{0,30}\b(?:king|queen|emperor|empress)\b", re.I)),
    ("freeze", re.compile(r"\bfreeze\b|\bfrozen\b|\bdeep\s*freeze\b", re.I)),
    ("burn", re.compile(r"\bburn(?:ed|ing|t)?\b|\bon\s+fire\b|\bincinerate\b|\bset\b.{0,20}\bablaze\b", re.I)),
    ("ascend", re.compile(r"\bascend(?:s|ed|ing)?\b|\bheaven\b|\brapture\b", re.I)),
)
EFFECT_NAMES = tuple(n for n, _ in _EFFECT_RE)


def detect_effect(text):
    """Name of the avatar effect a message asks for, or None. An explicit template word (wanted poster, mugshot...) wins."""
    t = text or ""
    if any(rx.search(t) for rx in _STRONG_RE.values()):
        return None
    for name, rx in _EFFECT_RE:
        if rx.search(t):
            return name
    return None


def looks_image(text):
    """Cheap check so normal chat never hits the LLM: only explicit template words or 'make ... <image thing>'."""
    t = text or ""
    if any(rx.search(t) for rx in _STRONG_RE.values()) or detect_effect(t):
        return True''')
s=rep(s,'''    elif tpl == "drake":
        parts = re.split''','''    elif tpl == "yard":
        f["title"] = "Sweet Potato"
        f["caption"] = rest or "life, plus snack tax"
        f["lines"] = ["Inside voice in the yard", "Snacks are currency", "Respect the bunk"]
    elif tpl == "drake":
        parts = re.split''')
open(p,'w').write(s)
