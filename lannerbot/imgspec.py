"""Turn a plain-English image request into an imagegen.Spec.

The LLM does the understanding (template + wording); a keyword fallback makes sure something sensible is drawn even when the
free AI is rate limited. Nothing here touches Discord or the network, so it is easy to test.
"""
from __future__ import annotations

import re

from .imagegen import TEMPLATES, Spec, clean

TEMPLATE_INFO = {
    "wanted": "old-west WANTED poster (name, crime in caption, optional bounty coins)",
    "mugshot": "police mugshot with height chart (name, charge in caption)",
    "magazine": "magazine cover (title = magazine name, caption = big cover headline, lines = up to 3 side headlines)",
    "card": "collectible trading card (title = card type like 'Legendary Gambler', caption = ability text, rarity, stats)",
    "news": "breaking news broadcast (title = headline, caption = sub headline, lines = ticker items)",
    "certificate": "certificate/award (title = award name like 'Certified Goober', caption = reason)",
    "movie": "movie poster (title = movie name, caption = tagline, lines = extra cast names)",
    "drake": "two-panel approve/reject meme (lines[0] = the thing they reject, lines[1] = the thing they approve)",
    "yard": "Big Terry's prison-yard inmate ID (title = silly nickname, caption = silly sentence, lines = up to 3 absurd yard rules)",
    "generic": "captioned meme/picture (title = top text, caption = bottom text) for anything else",
}

_STRONG = {
    "wanted": r"wanted\s*(poster|sign|flyer)|bounty\s*poster|\bwanted\b.{0,20}\bposter\b|\bposter\b.{0,20}\bwanted\b",
    "mugshot": r"mug\s*-?shot|booking\s*photo|police\s*photo",
    "magazine": r"magazine(\s*cover)?|\bcover\s*(story|of)\b|\bon\s+the\s+cover\b",
    "card": r"trading\s*card|pok[eé]mon\s*card|yu-?gi-?oh\s*card|collectible\s*card|stat\s*card|\bgacha\s*card\b|\bcard\s+of\b",
    "news": r"breaking\s*news|news\s*(headline|report|broadcast|flash)",
    "certificate": r"certificate|diploma|\baward\s+for\b|\bcertified\b",
    "movie": r"(movie|film)\s*poster|\bnetflix\b|\bposter\s+for\s+a\s+(movie|film)\b",
    "drake": r"\bdrake\b|hotline\s*bling|approve\s*/?\s*reject|\bno\s+vs\s+yes\b",
    "yard": (r"(big\s*terry|yard)\s*(pass|id|card|badge)\b|inmate\s*(id|card)|prison\s*id|"
             r"\bbig\s*terry\b.{0,20}\b(poster|image|picture|pic|card)\b|\b(poster|image|picture|pic|card)\b.{0,20}\bbig\s*terry\b"),
}
_STRONG_RE = {k: re.compile(v, re.I) for k, v in _STRONG.items()}
_ORDER = ("wanted", "mugshot", "magazine", "card", "news", "certificate", "movie", "drake", "yard")

_MAKE = re.compile(r"\b(make|create|generate|draw|design|render|whip\s+up|give\s+me|do|build|edit|turn|put)\b", re.I)
_THING = re.compile(r"\b(poster|meme|image|picture|pic|photo|card|cover|certificate|thumbnail|banner|mugshot|"
                    r"headline|wallpaper|sticker|flyer|logo|edit)\b", re.I)

BLOCKED = re.compile(r"\bn[i1!]gg(a|er)|f[a4]gg?[o0]t|k[i1]ke\b|ch[i1]nk\b|tr[a4]nn(y|ie)|\bretard", re.I)


# ---- avatar effects (goth, banish, death note ...): plain-English triggers, no LLM needed. They are image jokes only.
_EFFECT_RE = (
    ("ryuk", re.compile(r"\bryuk\b|lightning\s*(?:strike|bolt)|\bstrike\b.{0,20}\blightning\b|\bzap\b", re.I)),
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
        return True
    return bool(_MAKE.search(t) and _THING.search(t))


def keyword_template(text):
    """(template, strong) from keywords. strong=True when the user named a template explicitly."""
    for k in _ORDER:
        if _STRONG_RE[k].search(text or ""):
            return k, True
    return "generic", False


def mentions_to_names(text, members):
    """Replace <@id> with @Name so the LLM sees names, not ids."""
    names = {getattr(u, "id", None): getattr(u, "display_name", "someone") for u in members or []}

    def sub(mo):
        return "@" + clean(names.get(int(mo.group(1)), "someone"), 32)
    return re.sub(r"<@!?(\d+)>", sub, text or "")


def wants_self(text):
    return bool(re.search(r"\b(me|myself|my|mine|i)\b", text or "", re.I))


def system_prompt():
    lines = "\n".join(f"- {k}: {v}" for k, v in TEMPLATE_INFO.items())
    return (
        "You turn a Discord user's image request into JSON for an image maker. Reply with JSON only:\n"
        '{"template":"<one of the ids>","target":"<me | the @Name they mention | a plain name | none>",'
        '"title":"","caption":"","lines":[],"bounty":null,"rarity":null}\n'
        "Templates:\n" + lines + "\n"
        "Pick the CLOSEST template; if nothing fits use generic. Write short punchy text (title <= 40 chars, caption <= 100, "
        "each line <= 50). Fill in funny, specific details yourself when the user is vague, in the spirit of the request. "
        "rarity (card only) is one of common, uncommon, rare, epic, legendary, mythic, else null. bounty (wanted only) is an "
        "integer only if the user gave a number, else null. target is who the picture is about: 'me' if the user means "
        "themself, the mentioned name, or none. No slurs, no sexual content, no real-person private info. Examples:\n"
        'make @Mike a wanted poster for stealing snacks -> {"template":"wanted","target":"Mike","caption":"stealing snacks",'
        '"title":"","lines":[],"bounty":null,"rarity":null}\n'
        'mugshot of me -> {"template":"mugshot","target":"me","title":"","caption":"being too cool","lines":[],"bounty":null,'
        '"rarity":null}\n'
        'breaking news: @Sam found a 20 dollar bill -> {"template":"news","target":"Sam","title":"Local man finds $20, '
        'refuses to share","caption":"Sam stays silent on the whereabouts","lines":["Wallets worldwide shaken"],"bounty":null,'
        '"rarity":null}\n'
        'certificate for @Lex best napper -> {"template":"certificate","target":"Lex","title":"Best Napper",'
        '"caption":"for sleeping through everything","lines":[],"bounty":null,"rarity":null}'
    )


def _s(v, n):
    return clean(v, n) if isinstance(v, (str, int, float)) else ""


def _rest(text):
    """The request with the leading verb/template words stripped, used by the fallback for wording."""
    t = re.sub(r"<@!?\d+>|@\w[\w .'-]{0,30}?(?=\s|$)", "", text or "")
    t = re.sub(r"^\s*(yo|hey|please|pls|can you|could you|degen)[ ,]*", "", t, flags=re.I)
    t = re.sub(r"\b(make|create|generate|draw|design|render|give|do|build)\b( me| us| him| her| them)?( an?| the)?", "", t,
               count=1, flags=re.I)
    for rx in _STRONG_RE.values():
        t = rx.sub("", t)
    t = re.sub(r"^\W*(an?\s+|the\s+)?(meme|image|picture|pic|photo|poster|card|cover|template)\b\W*", "", t.strip(), flags=re.I)
    t = re.sub(r"^\W*(of|for|with|about|that says|saying|where|as)\b\s*", "", t, count=1, flags=re.I)
    return clean(t.strip(" :-,.!?\"'"), 140)


def fallback_fields(tpl, rest, name=""):
    rest = clean(rest, 140)
    f = {"title": "", "caption": "", "lines": []}
    if tpl == "wanted":
        f["caption"] = rest or "being suspiciously cool"
    elif tpl == "mugshot":
        f["caption"] = rest or "being too goated"
    elif tpl == "magazine":
        f["title"] = "DEGEN WEEKLY"
        f["caption"] = rest or (name + " TAKES OVER" if name else "THE COVER STORY")
        f["lines"] = ["Inside: the secret stash", "Why everyone is talking"]
    elif tpl == "card":
        f["title"] = "Certified Menace"
        f["caption"] = ("Ability: " + rest) if rest else "Ability: Causes chaos (once per day)."
    elif tpl == "news":
        f["title"] = rest or f"{name or 'local man'} is doing something again"
        f["caption"] = "More details as the story develops"
        f["lines"] = ["Experts are confused", "Degen says it's fine"]
    elif tpl == "certificate":
        f["title"] = "Achievement"
        f["caption"] = ("for " + rest) if rest else "for outstanding dedication to being a certified degenerate"
    elif tpl == "movie":
        f["title"] = rest or (name + ": the movie" if name else "The Movie")
        f["caption"] = "This winter, nothing is safe"
    elif tpl == "yard":
        f["title"] = "Sweet Potato"
        f["caption"] = rest or "life, plus snack tax"
        f["lines"] = ["Inside voice in the yard", "Snacks are currency", "Respect the bunk"]
    elif tpl == "drake":
        parts = re.split(r"\s+(?:vs\.?|versus|instead of|over|not)\s+|\s*/\s*|\s*\|\s*", rest, maxsplit=1, flags=re.I)
        if len(parts) == 2:
            a, b = parts
            f["lines"] = [a, b] if not re.search(r"instead of|not", rest) else [b, a]
        else:
            f["lines"] = ["doing the normal thing", rest or "doing it the degen way"]
    else:
        parts = re.split(r"\s*\|\s*", rest, maxsplit=1)
        f["title"], f["caption"] = (parts[0], parts[1]) if len(parts) == 2 else ("", rest)
    return f


def build_spec(data, text, name="", template_hint=None):
    """data = parsed LLM JSON or None. Always returns a Spec."""
    kw_tpl, strong = keyword_template(text)
    tpl = None
    if isinstance(data, dict):
        t = str(data.get("template", "")).lower().strip()
        tpl = t if t in TEMPLATES else None
    if template_hint in TEMPLATES:
        tpl = template_hint
    elif strong:
        tpl = kw_tpl                      # the user named the template outright: trust that over the model
    tpl = tpl or kw_tpl
    spec = Spec(template=tpl, name=clean(name, 32))
    fb = fallback_fields(tpl, _rest(text), spec.name)
    if isinstance(data, dict):
        spec.title = _s(data.get("title"), 60) or ""
        spec.caption = _s(data.get("caption"), 140) or ""
        ln = data.get("lines")
        spec.lines = [_s(x, 60) for x in ln if _s(x, 60)][:4] if isinstance(ln, list) else []
        if isinstance(data.get("bounty"), (int, float)) and not isinstance(data.get("bounty"), bool) and data["bounty"] >= 0:
            spec.extras["bounty"] = int(min(data["bounty"], 10**12))
        r = str(data.get("rarity") or "").lower()
        if r in ("common", "uncommon", "rare", "epic", "legendary", "mythic"):
            spec.extras["rarity"] = r
    # anything the model left empty comes from the keyword fallback
    spec.title = spec.title or fb["title"]
    spec.caption = spec.caption or fb["caption"]
    spec.lines = spec.lines or fb["lines"]
    if tpl == "drake" and len(spec.lines) < 2:
        spec.lines = fb["lines"]
    return spec
