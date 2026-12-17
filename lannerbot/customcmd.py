"""Custom Commands 2.0: name rules, template variables and the starter pack. Pure logic (no Discord calls)."""
from __future__ import annotations

import random
import re

from . import memory as mem

KINDS = ("text", "ai")
BODY_MAX = 1500
DESC_MAX = 100
COOLDOWN_MAX = 3600
# names that would clash with obvious bot words or look like other bots' prefixes
RESERVED = {"help", "cmd", "commands", "everyone", "here", "ai", "crew", "freak", "admin", "setup"}

TEMPLATE_HELP = ("{user} pings you · {username} your name · {target} first @mention (or first word) · {args} the rest · "
                 "{channel} channel · {count} times used · {random:1-100} · {choice:a|b|c}")

_RANDOM = re.compile(r"\{random:(-?\d{1,9})-(-?\d{1,9})\}", re.I)
_CHOICE = re.compile(r"\{choice:([^{}]{1,400})\}", re.I)
_MENTION = re.compile(r"<@!?(\d{15,21})>")


def normalize_name(raw):
    s = str(raw or "").strip().lower().lstrip("!/")
    s = re.sub(r"\s+", "-", s)
    return s


def name_problem(name):
    """None when the name is usable, else a short reason."""
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", name or ""):
        return "Names are 1-32 chars: letters, numbers, - or _ (no spaces)."
    if name in RESERVED:
        return f"`{name}` is reserved, pick another."
    return None


def body_problem(body):
    b = (body or "").strip()
    if not b:
        return "The response can't be empty."
    if len(b) > BODY_MAX:
        return f"Keep it under {BODY_MAX} characters."
    if re.search(r"(?i)@(everyone|here)", b) or re.search(r"<@&\d+>", b):
        return "No @everyone, @here or role pings in custom commands."
    if not mem.is_clean(b):
        return "That crosses one of Degen's hard lines (slurs, minors, real personal info, or real threats). Rewrite it."
    return None


def split_args(raw):
    """(target, rest) from the text after the command name. target is the first <@mention> if any, else the first word."""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    m = _MENTION.search(raw)
    if m:
        target = m.group(0)
        rest = (raw[:m.start()] + raw[m.end():]).strip()
    else:
        parts = raw.split(None, 1)
        target, rest = parts[0], (parts[1] if len(parts) > 1 else "")
    return target, re.sub(r"\s+", " ", rest)


def render(template, *, user="", username="", target="", args="", channel="", count=0, rng=None):
    """Fill template variables. Unknown {things} are left as-is."""
    rng = rng or random
    out = str(template or "")

    def _rand(m):
        a, b = int(m.group(1)), int(m.group(2))
        if a > b:
            a, b = b, a
        return str(rng.randint(a, b))

    def _choice(m):
        opts = [o.strip() for o in m.group(1).split("|") if o.strip()]
        return rng.choice(opts) if opts else ""

    out = _RANDOM.sub(_rand, out)
    out = _CHOICE.sub(_choice, out)
    vals = {"user": user, "username": username, "target": target or username, "args": args, "channel": channel, "count": str(count)}
    for k, v in vals.items():
        out = re.sub(r"\{" + k + r"\}", lambda _m, v=v: str(v), out, flags=re.I)
    out = re.sub(r"(?i)@(everyone|here)", lambda m: "@\u200b" + m.group(1), out)
    out = re.sub(r"<@&\d+>", "", out)
    return out.strip()[:1900]


def parse_trigger(content, prefix="!"):
    """'!name rest' -> (name, rest), else (None, None)."""
    c = (content or "").strip()
    if not c.startswith(prefix) or len(c) < 2:
        return None, None
    head, _sep, rest = c[len(prefix):].partition(" ")
    name = head.strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", name):
        return None, None
    return name, rest.strip()


# Starter pack: AI characters and hype templates that show off what custom commands can do.
STARTER_PACK = [
    ("terry", "ai", "Big Terry's verdict on {target}",
     "You are BIG TERRY, loud, swearing, shamelessly suspect and meme-freaky, with Deadpool's mouth, and you run this server. {username} just called you on "
     "{target}. Talk about yourself in the third person ('Big Terry about to fold your ass like a lawn chair', 'keep talking and Big Terry taking them "
     "cheeks'), size {target} up, give them a brand new snack nickname like Sugar Curl, Honey Bun or Cinnamon Roll, drop a shameless suspect meme threat or "
     "flirty-menace roast, swear naturally, hit one punchline off their words, drop a loud catchphrase like 'THIS AIN'T A FAMILY REUNION' or 'you don't "
     "eat Terry, Terry eat you' and end with a smug order. 2-3 punchy sentences, one ALL CAPS yell max. NO corny PG cartoon-guard jokes: never do yard taxes, fees, fines, refunds, 'inside voice', 'hype-man', cell block rules, yard rules, lunch-table seats or pudding-cup bits. Keep it raw, crude, funny "
     "Discord-server banter. Rules: crude, meme-level 'freaky' banter, suspect comedy, cursing, and joke threats like 'ima take ur butt' are totally fine; no explicit or graphic content, nothing near minors, no slurs, no doxxing, no real threats. Never random weirdness."),
    ("deadpool", "ai", "Deadpool narrates the moment",
     "You are Deadpool hijacking this Discord channel. Break the fourth wall, talk to the readers, roast {target} about '{args}', hype "
     "yourself up, and end with a smug aside about being written by a raccoon bot. 2-3 punchy sentences."),
    ("hype", "text", "Hype someone up",
     "📣 LADIES AND GENTLEMEN... {target} JUST WALKED IN. Aura level: **{random:900-9999}**. Certified {choice:menace|legend|main character|final boss|problem}. "
     "Everyone stand up. Not you {username}, you sit."),
    ("cooked", "text", "How cooked is someone",
     "🍳 {target} is **{random:0-100}% cooked**. Status: {choice:medium rare|well done|charcoal|raw (somehow)|microwave burnt}. "
     "Chef {username} says: {choice:no notes|send it back|absolutely not|we eating tonight}."),
    ("simp", "text", "Simp scanner",
     "🔍 Scanning {target}... simp levels at **{random:1-100}%**. {choice:Down catastrophically bad.|Mildly down bad.|Somehow not down bad. Suspicious.|Big Terry has been notified.}"),
    ("yap", "ai", "Degen answers in full menace mode",
     "Answer '{args}' for {username} like a cocky, shameless, fourth-wall-breaking menace (Deadpool energy). One useful answer, two punchlines, "
     "under 60 words."),
]
