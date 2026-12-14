"""Rarity wheel: spend coins, spin, win a rarity (a server role if mapped, otherwise a title kept in the db).

Pure logic lives here (odds, config, spin, role granting rules); the Discord glue is in cogs/wheel.py and the
animation is drawn by wheelgfx.py.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass

DEFAULT_COST = 250          # about one /daily
DEFAULT_COOLDOWN = 20       # seconds between spins per user
MIN_COST, MAX_COST = 10, 1_000_000
MAX_COOLDOWN = 3600


@dataclass(frozen=True)
class Rarity:
    key: str
    name: str
    weight: float           # percent chance
    color: tuple
    emoji: str
    refund: float           # share of the cost given back when you already own this one (duplicate)
    titles: tuple


RARITIES = (
    Rarity("common", "Common", 50.0, (150, 156, 166), "⚪", 0.10,
           ("Pocket Lint", "Loose Change", "Background NPC", "Bench Warmer")),
    Rarity("uncommon", "Uncommon", 25.0, (66, 196, 98), "🟢", 0.20,
           ("Side Quest Enjoyer", "Snack Thief", "Chat Regular", "Dice Roller")),
    Rarity("rare", "Rare", 15.0, (70, 140, 245), "🔵", 0.35,
           ("Certified Gambler", "Card Shark", "Lucky Charm", "Vault Peeker")),
    Rarity("epic", "Epic", 7.0, (176, 80, 236), "🟣", 0.50,
           ("High Roller", "Casino Menace", "Coin Goblin", "Jackpot Magnet")),
    Rarity("legendary", "Legendary", 2.5, (252, 176, 30), "🟡", 0.75,
           ("The Whale", "Degen Royalty", "Gold Tooth Gambler")),
    Rarity("mythic", "Mythic", 0.5, (240, 54, 86), "🔴", 1.00,
           ("The House Itself", "Degen God", "Touched By The RNG")),
)
BY_KEY = {r.key: r for r in RARITIES}
KEYS = tuple(r.key for r in RARITIES)

# the wheel you SEE (18 slices, spread out). The real odds are the weights above; the slices are just for show.
SEGMENT_ORDER = ("common", "uncommon", "common", "rare", "common", "uncommon", "epic", "common", "uncommon",
                 "rare", "common", "legendary", "uncommon", "common", "rare", "epic", "common", "mythic")


def rarity(key):
    return BY_KEY.get(key, RARITIES[0])


def odds_table():
    total = sum(r.weight for r in RARITIES)
    return [(r, r.weight / total * 100) for r in RARITIES]


def pick_rarity(rng=random):
    x = rng.random() * sum(r.weight for r in RARITIES)
    acc = 0.0
    for r in RARITIES:
        acc += r.weight
        if x < acc:
            return r
    return RARITIES[-1]


def pick_title(r, rng=random):
    return rng.choice(r.titles)


def segment_for(r, rng=random):
    """Which visible slice the animation should land on for this rarity."""
    idx = [i for i, k in enumerate(SEGMENT_ORDER) if k == r.key]
    return rng.choice(idx)


# ---------------------------------------------------------------- config (stored in the settings table)
def enabled(db, g):
    return db.get_setting(g, "wheel_on", "1") == "1"


def cost(db, g):
    try:
        return max(MIN_COST, min(MAX_COST, int(db.get_setting(g, "wheel_cost", DEFAULT_COST))))
    except (TypeError, ValueError):
        return DEFAULT_COST


def cooldown(db, g):
    try:
        return max(0, min(MAX_COOLDOWN, int(db.get_setting(g, "wheel_cd", DEFAULT_COOLDOWN))))
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN


def role_id(db, g, key):
    try:
        return int(db.get_setting(g, f"wheel_role_{key}", 0) or 0) or None
    except (TypeError, ValueError):
        return None


def set_role(db, g, key, rid):
    db.set_setting(g, f"wheel_role_{key}", int(rid) if rid else 0)


def roles_map(db, g):
    return {r.key: role_id(db, g, r.key) for r in RARITIES}


# ---------------------------------------------------------------- one spin
@dataclass
class SpinResult:
    ok: bool
    reason: str = ""        # why not ok: off / cooldown / broke
    wait: float = 0.0
    cost: int = 0
    rarity: Rarity | None = None
    title: str = ""
    segment: int = 0
    is_new: bool = False    # first time winning this rarity in this server
    count: int = 0          # times this exact title has been won
    refund: int = 0
    balance: int = 0


def spin(db, g, u, rng=random, now=None):
    """Charge the user and roll. Coins are removed in a single guarded UPDATE, so nobody can spend coins they
    don't have (even with two spins racing). The cooldown is stamped only after the charge succeeds."""
    if not enabled(db, g):
        return SpinResult(False, "off")
    c = cost(db, g)
    cd = cooldown(db, g)
    left = db.cd_remaining(g, u, "wheel", cd) if cd else 0
    if left > 0:
        return SpinResult(False, "cooldown", wait=left, cost=c)
    if not db.debit(g, u, c):
        return SpinResult(False, "broke", cost=c, balance=db.balance(g, u))
    db.cd_set(g, u, "wheel", now)
    r = pick_rarity(rng)
    title = pick_title(r, rng)
    seg = segment_for(r, rng)
    had = db.wheel_count_rarity(g, u, r.key)
    count = db.wheel_record(g, u, r.key, title)
    refund = int(c * r.refund) if had else 0
    if refund:
        db.credit(g, u, refund)
    db.stat_add(g, u, "wheel_spins")
    db.stat_add(g, u, "wheel_spent", c)
    return SpinResult(True, cost=c, rarity=r, title=title, segment=seg, is_new=not had, count=count,
                      refund=refund, balance=db.balance(g, u))


def _at_or_above(role, top):
    """role >= top by position. Works with real discord roles and with test doubles that only define __ge__."""
    rp, tp = getattr(role, "position", None), getattr(top, "position", None)
    if isinstance(rp, int) and isinstance(tp, int):
        return rp >= tp
    try:
        return bool(role >= top)
    except TypeError:
        return False


def role_problem(guild, role):
    """None if the bot can hand out this role, else a short human reason."""
    me = getattr(guild, "me", None)
    if role is None:
        return "that role no longer exists"
    if me is None:
        return "I can't see my own permissions"
    if not me.guild_permissions.manage_roles and not me.guild_permissions.administrator:
        return "I don't have the **Manage Roles** permission"
    if getattr(role, "managed", False):
        return "that role is managed by an integration"
    if role.is_default():
        return "that's @everyone"
    if _at_or_above(role, me.top_role):
        return f"{role.mention} is above my highest role (drag my role higher in Server Settings > Roles)"
    return None
