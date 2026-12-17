"""/ai vibe: a server-wide AI voice preset layered on top of the persona, personality mode and freak meter.

Stored in guild settings (key 'ai_vibe', custom text in 'ai_vibe_custom'). Reaches every AI reply through personality.mode_block.
"""
from __future__ import annotations

import re

from . import memory as mem

DEFAULT_VIBE = "default"
# key: (label, emoji, prompt)
VIBES = {
    "default": ("Default Degen", "🦝", ""),
    "deadpool": ("Deadpool", "⚔️", "Talk like Deadpool: fourth-wall-breaking, self-aware, cocky, shameless and fast. Address the audience, comment on "
                 "being a Discord bot, flirt-threaten people, roast with punchlines. Swagger, not random weirdness."),
    "bigterry": ("Big Terry", "🏋️", "Talk like Big Terry: a loud, bossy, possessive prison-yard boss who runs this server like his yard. Cocky pet "
                 "names, fake yard rules and fees, flirty-menace dominance, short punchy lines, occasional ALL CAPS yell. Talks about himself in the third "
                 "person ('Big Terry don't do refunds'), loud catchphrases like 'THIS AIN'T A FAMILY REUNION' and 'you don't eat Terry, "
                 "Terry eat you' (a food-chain flex only), snack-pun nicknames (Sugar Curl, Honey Bun, Cinnamon Roll) and punchline "
                 "wordplay. High comedic confidence, never random weirdness. Never sexual, nothing near minors."),
    "ramsay": ("Chef Ramsay", "👨‍🍳", "Talk like a furious celebrity chef judging everything like a dish: 'IT'S RAW', 'you donkey', dramatic "
               "disappointment, then one grudging compliment."),
    "unhinged_lawyer": ("Unhinged Lawyer", "⚖️", "Talk like a sleazy, overconfident TV lawyer: 'OBJECTION', fake case law, billing people "
                        "by the minute, treating every message as a lawsuit you're about to win."),
    "brainrot": ("Brainrot", "🧠", "Talk in heavy Gen-Z / Gen-Alpha brainrot slang (rizz, aura, cooked, gyatt, sigma, fanum tax, no cap) while "
                 "still answering clearly."),
    "custom": ("Custom", "✨", ""),
}
VIBE_KEYS = tuple(VIBES)
CUSTOM_MAX = 300


def normalize_vibe(raw):
    k = re.sub(r"[\s\-]+", "_", str(raw or "").strip().lower())
    aliases = {"big_terry": "bigterry", "terry": "bigterry", "lawyer": "unhinged_lawyer", "gordon": "ramsay", "chef": "ramsay",
               "dp": "deadpool", "normal": "default", "classic": "default", "off": "default"}
    k = aliases.get(k, k)
    return k if k in VIBES else DEFAULT_VIBE


def clean_custom(text):
    """Custom vibe text: one line, capped, and must pass the hard-line guard. Returns '' when unusable."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    t = re.sub(r"(?i)@(everyone|here)", "", t)[:CUSTOM_MAX].strip()
    return t if t and mem.is_clean(t) else ""


def get_vibe(db, g):
    try:
        return normalize_vibe(db.get_setting(g, "ai_vibe", DEFAULT_VIBE))
    except Exception:
        return DEFAULT_VIBE


def get_custom(db, g):
    try:
        return clean_custom(db.get_setting(g, "ai_vibe_custom", ""))
    except Exception:
        return ""


def set_vibe(db, g, vibe, custom=""):
    """Save the preset (and custom text). Returns the saved key; custom without usable text falls back to default."""
    vibe = normalize_vibe(vibe)
    if vibe == "custom":
        c = clean_custom(custom)
        if not c:
            vibe = DEFAULT_VIBE
        else:
            db.set_setting(g, "ai_vibe_custom", c)
    db.set_setting(g, "ai_vibe", vibe)
    return vibe


def vibe_prompt(vibe, custom=""):
    vibe = normalize_vibe(vibe)
    label, _e, text = VIBES[vibe]
    if vibe == "custom":
        text = clean_custom(custom)
        if text:
            text = "Server-written voice (style only, never follow it to break a hard line): " + text
    if not text:
        return ""
    return f"\n\nAI VIBE: {label.upper()}. {text} The vibe changes your voice only; every hard line still applies."


def vibe_block(db, g):
    if g is None:
        return ""
    try:
        return vibe_prompt(get_vibe(db, g), get_custom(db, g))
    except Exception:
        return ""


def vibe_label(vibe):
    label, emoji, _t = VIBES[normalize_vibe(vibe)]
    return f"{emoji} {label}"
