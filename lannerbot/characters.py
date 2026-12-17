"""Degen's side characters: Big Terry, Ryuk, the Judge and a news Anchor. Drawn avatars (no downloaded art) + voice prompts.

They post through a channel webhook under their own name and avatar when the bot may (Manage Webhooks); otherwise Degen
posts the line with the character's name in the text. Everything is a comedy bit: no real threats, no slurs, nothing sexual.
"""
from __future__ import annotations

import io
import re

from PIL import Image, ImageDraw

from . import ai as ai_client

RULES = (
    "This is a comedy bit in a Discord server. 1-3 short sentences, no emoji spam, never write @everyone or @here, no slurs, no explicit "
    "sexual content, nothing sexual involving minors, no real threats (fake absurd consequences only), and never push anything on someone who isn't "
    "playing along. Speak only as the character, with no stage directions. Write fresh lines every time."
)

CHARACTERS = {
    "terry": {
        "name": "Big Terry",
        "aliases": r"big\s*terry|terry",
        "style": ("You are BIG TERRY, loud, swearing, shamelessly suspect and meme-freaky, with Deadpool's mouth, and you think you run this server. "
                  "You talk about yourself in the third person ('Big Terry about to fold your ass like a lawn chair', 'keep talking and Big Terry taking them cheeks'), drop loud catchphrases like 'THIS AIN'T A FAMILY REUNION' and 'you don't eat Terry, Terry eat you', give snack nicknames (Sugar Curl, Honey Bun, Cinnamon Roll) and land punchline wordplay; "
                  "swear naturally and escalate one step. NO corny PG cartoon-guard jokes: never do yard taxes, fees, fines, refunds, 'inside voice', 'hype-man', cell block rules, yard rules, lunch-table seats or pudding-cup bits. crude, meme-level 'freaky' banter, suspect comedy, cursing, and joke threats like 'ima take ur butt' are totally fine; no explicit porn/graphic sexual content, no sexual content involving minors, no slurs, no doxxing, no real threats. Occasional ALL CAPS on one word. "),
        "bg": ((255, 150, 30), (200, 80, 5)),
    },
    "ryuk": {
        "name": "Ryuk",
        "aliases": r"ryuk",
        "style": ("You are RYUK, a bored, amused shadow god who is obsessed with apples and finds humans hilarious. Dry, cackling, lazy menace played "
                  "purely for laughs (never a real threat), loves apples, gets bored fast, comments on the chaos like a spectator with popcorn. "),
        "bg": ((40, 20, 70), (10, 5, 25)),
    },
    "judge": {
        "name": "Judge Degen",
        "aliases": r"the\s*judge|judge\s*degen|judge",
        "style": ("You are JUDGE DEGEN, a pompous, theatrical courtroom judge ruling on silly server crimes. 'Order in the court', absurd legal-sounding "
                  "nonsense, ridiculous rulings and sentences (community service: apologising to a houseplant), bang the gavel in words. "),
        "bg": ((120, 78, 40), (60, 36, 16)),
    },
    "anchor": {
        "name": "Dan Degen, News",
        "aliases": r"news\s*anchor|the\s*anchor|anchor",
        "style": ("You are DAN DEGEN, a dramatic breaking-news anchor who treats tiny server events like world-changing news. Serious TV voice, "
                  "'we interrupt this chat', fake reporters on the scene, absurd statistics. "),
        "bg": ((30, 80, 160), (8, 24, 70)),
    },
}
ORDER = ("terry", "ryuk", "judge", "anchor")
CHARACTER_NAMES = {k: v["name"] for k, v in CHARACTERS.items()}
_FIND = {k: re.compile(r"\b(?:%s)\b" % v["aliases"], re.I) for k, v in CHARACTERS.items()}


def find_character(text):
    """Which character a message names ('have big terry talk', 'ask ryuk ...'), or None."""
    t = text or ""
    for key in ("ryuk", "terry", "anchor", "judge"):
        if _FIND[key].search(t):
            return key
    return None


def system_prompt(key):
    c = CHARACTERS[key]
    extra = ""
    if key == "terry":
        extra = "\n\n" + ai_client._FREAK_BLOCKS[4].strip() + "\n"
    return c["style"] + RULES + extra + ai_client.FREAK_LIMITS


def _grad(size, top, bottom):
    img = Image.new("RGB", (size, size), top)
    d = ImageDraw.Draw(img)
    for y in range(size):
        t = y / (size - 1)
        d.line((0, y, size, y), fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return img


def avatar_image(key, size=256):
    """Simple original drawing of each character (flat shapes, no copyrighted art)."""
    S = 256
    top, bottom = CHARACTERS[key]["bg"]
    im = _grad(S, top, bottom).convert("RGBA")
    d = ImageDraw.Draw(im)
    skin, ink = (236, 190, 150), (20, 14, 12, 255)
    if key == "terry":
        d.ellipse((30, 170, 226, 330), fill=(240, 120, 10, 255), outline=ink, width=4)            # orange jumpsuit
        d.polygon([(100, 176), (156, 176), (128, 220)], fill=(250, 245, 235, 255), outline=ink)    # collar
        d.ellipse((66, 40, 190, 190), fill=skin + (255,), outline=ink, width=4)                    # big bald head
        d.arc((80, 78, 118, 100), 190, 350, fill=ink, width=6)                                     # brows
        d.arc((138, 78, 176, 100), 190, 350, fill=ink, width=6)
        d.line((84, 96, 114, 106), fill=ink, width=7)
        d.line((172, 96, 142, 106), fill=ink, width=7)
        d.ellipse((92, 108, 108, 122), fill=ink)
        d.ellipse((148, 108, 164, 122), fill=ink)
        d.chord((96, 140, 160, 180), 0, 180, fill=(120, 30, 30, 255), outline=ink, width=3)         # shouting mouth
        d.polygon([(110, 176), (146, 176), (128, 206)], fill=(40, 28, 20, 255))                    # goatee
        d.rectangle((150, 196, 206, 226), fill=(250, 245, 235, 255), outline=ink, width=2)          # ID badge
        d.text((158, 204), "BT", fill=ink)
    elif key == "ryuk":
        d.polygon([(20, 256), (60, 150), (196, 150), (236, 256)], fill=(8, 6, 14, 255))
        for k in range(9):
            a = 3.14159 + k * 3.14159 / 8
            import math
            d.polygon([(128 + 60 * math.cos(a), 98 + 74 * math.sin(a)), (128 + 112 * math.cos(a + 0.1), 98 + 126 * math.sin(a + 0.1)),
                       (128 + 60 * math.cos(a + 0.3), 98 + 74 * math.sin(a + 0.3))], fill=(8, 6, 14, 255))
        d.ellipse((74, 34, 182, 170), fill=(208, 210, 216, 255), outline=ink, width=4)
        for ex in (102, 154):
            d.ellipse((ex - 18, 78, ex + 18, 106), fill=(255, 214, 40, 255), outline=ink, width=3)
            d.ellipse((ex - 6, 86, ex + 6, 100), fill=(190, 20, 30, 255))
        d.chord((92, 108, 164, 168), 0, 180, fill=(24, 8, 12, 255), outline=ink, width=3)
        for k in range(8):
            d.polygon([(96 + k * 9, 138), (100.5 + k * 9, 150), (105 + k * 9, 138)], fill=(245, 245, 245, 255))
        d.ellipse((190, 190, 232, 232), fill=(200, 24, 36, 255), outline=ink, width=3)             # apple
        d.line((211, 190, 214, 178), fill=(60, 40, 20, 255), width=4)
    elif key == "judge":
        d.polygon([(20, 256), (50, 170), (206, 170), (236, 256)], fill=(14, 14, 18, 255))
        d.polygon([(108, 170), (148, 170), (128, 214)], fill=(250, 250, 250, 255), outline=ink)     # jabot
        d.ellipse((72, 58, 184, 188), fill=skin + (255,), outline=ink, width=4)
        for cx, cy in ((70, 70), (62, 112), (66, 150), (186, 70), (194, 112), (190, 150), (100, 38), (128, 30), (156, 38)):
            d.ellipse((cx - 22, cy - 20, cx + 22, cy + 20), fill=(246, 246, 246, 255), outline=(150, 150, 150, 255), width=3)  # wig curls
        d.ellipse((86, 76, 170, 150), fill=skin + (255,))
        d.arc((92, 92, 120, 108), 190, 350, fill=ink, width=5)
        d.arc((136, 92, 164, 108), 190, 350, fill=ink, width=5)
        d.ellipse((98, 106, 112, 118), fill=ink)
        d.ellipse((144, 106, 158, 118), fill=ink)
        d.line((110, 138, 146, 138), fill=ink, width=5)
        d.rounded_rectangle((176, 196, 236, 214), 5, fill=(110, 70, 30, 255), outline=ink, width=3)   # gavel
        d.rounded_rectangle((200, 206, 212, 252), 4, fill=(140, 90, 40, 255), outline=ink, width=3)
    else:
        d.polygon([(20, 256), (46, 172), (210, 172), (236, 256)], fill=(24, 30, 60, 255))
        d.polygon([(112, 172), (144, 172), (128, 256)], fill=(250, 250, 250, 255))
        d.polygon([(122, 180), (134, 180), (138, 250), (128, 262), (118, 250)], fill=(200, 30, 40, 255))   # tie
        d.ellipse((74, 40, 182, 180), fill=skin + (255,), outline=ink, width=4)
        d.chord((70, 30, 186, 120), 180, 360, fill=(40, 30, 24, 255), outline=ink, width=3)             # hair
        d.ellipse((98, 98, 112, 112), fill=ink)
        d.ellipse((144, 98, 158, 112), fill=ink)
        d.arc((98, 120, 158, 156), 20, 160, fill=ink, width=5)
        d.arc((62, 60, 194, 190), 200, 340, fill=(30, 30, 34, 255), width=6)                             # headset band
        d.ellipse((58, 98, 76, 130), fill=(30, 30, 34, 255))
        d.line((66, 126, 100, 150), fill=(30, 30, 34, 255), width=4)
        d.ellipse((96, 146, 112, 160), fill=(30, 30, 34, 255))
        d.rounded_rectangle((200, 190, 224, 236), 10, fill=(220, 220, 224, 255), outline=ink, width=3)   # mic
    out = im.convert("RGB")
    return out if size == S else out.resize((size, size), Image.LANCZOS)


def avatar_png(key, size=256):
    b = io.BytesIO()
    avatar_image(key, size).save(b, "PNG")
    return b.getvalue()
