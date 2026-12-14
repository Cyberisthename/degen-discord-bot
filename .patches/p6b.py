
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)

p='lannerbot/imgspec.py'
s=open(p).read()
s=rep(s,r'''    "drake": "two-panel approve/reject meme (lines[0] = the thing they reject, lines[1] = the thing they approve)",''',r'''    "drake": "two-panel approve/reject meme (lines[0] = the thing they reject, lines[1] = the thing they approve)",
    "yard": "Big Terry's prison-yard inmate ID (title = silly nickname, caption = silly sentence, lines = up to 3 absurd yard rules)",''')
s=rep(s,r'''    "drake": r"\bdrake\b|hotline\s*bling|approve\s*/?\s*reject|\bno\s+vs\s+yes\b",
}''',r'''    "drake": r"\bdrake\b|hotline\s*bling|approve\s*/?\s*reject|\bno\s+vs\s+yes\b",
    "yard": (r"(big\s*terry|yard)\s*(pass|id|card|badge)\b|inmate\s*(id|card)|prison\s*id|"
             r"\bbig\s*terry\b.{0,20}\b(poster|image|picture|pic|card)\b|\b(poster|image|picture|pic|card)\b.{0,20}\bbig\s*terry\b"),
}''')
s=rep(s,'_ORDER = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake")','_ORDER = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "yard")')
s=rep(s,r'''def looks_image(text):
    """Cheap check so normal chat never hits the LLM: only explicit template words or 'make ... <image thing>'."""
    t = text or ""
    if any(rx.search(t) for rx in _STRONG_RE.values()):
        return True''',r'''# ---- avatar effects (goth, banish, death note ...): plain-English triggers, no LLM needed. They are image jokes only.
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
s=rep(s,r'''    elif tpl == "drake":
        parts = re.split''',r'''    elif tpl == "yard":
        f["title"] = "Sweet Potato"
        f["caption"] = rest or "life, plus snack tax"
        f["lines"] = ["Inside voice in the yard", "Snacks are currency", "Respect the bunk"]
    elif tpl == "drake":
        parts = re.split''')
open(p,'w').write(s)
