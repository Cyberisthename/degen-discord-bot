"""Jarvis: whitelisted natural-language server admin actions.

The LLM only ever picks an action *name* plus plain arguments from the table below. Everything else
(name resolution, permission checks, role hierarchy, execution) is plain code, so a model can never run
arbitrary API calls or code. Pure-ish helpers live here; the Discord event wiring is in cogs/jarvis.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Awaitable, Callable, Optional

import discord

MAX_ACTIONS = 5
MAX_MASS = 100
MAX_PURGE = 100

# ------------------------------------------------------------------ settings (per guild, in the settings table)


def _ids(raw):
    out = set()
    for part in str(raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


def jarvis_enabled(db, g):
    return db.get_setting(g, "jarvis_on", "1") == "1"


def jarvis_users(db, g):
    return _ids(db.get_setting(g, "jarvis_users", ""))


def jarvis_roles(db, g):
    return _ids(db.get_setting(g, "jarvis_roles", ""))


def _store(db, g, key, ids):
    db.set_setting(g, key, ",".join(str(i) for i in sorted(ids)))


def set_enabled(db, g, on):
    db.set_setting(g, "jarvis_on", "1" if on else "0")


def allow_user(db, g, uid, allow=True):
    ids = jarvis_users(db, g)
    (ids.add if allow else ids.discard)(uid)
    _store(db, g, "jarvis_users", ids)


def allow_role(db, g, rid, allow=True):
    ids = jarvis_roles(db, g)
    (ids.add if allow else ids.discard)(rid)
    _store(db, g, "jarvis_roles", ids)


# ------------------------------------------------------------------ action table
@dataclass(frozen=True)
class Spec:
    name: str
    doc: str
    args: tuple = ()                 # ((arg_name, kind, required), ...)
    destructive: bool = False
    user_perms: tuple = ()
    bot_perms: tuple = ()
    perm_channel: Optional[str] = None   # arg whose channel scopes the permission check (None = server-wide)
    default_channel: tuple = ()          # channel args that default to the current channel when omitted


def _s(name, doc, args=(), **kw):
    return Spec(name, doc, tuple(args), **kw)


CH = ("manage_channels",)
SPECS = {s.name: s for s in [
    _s("create_text_channel", "make a text channel", [("name", "str", 1), ("category", "category", 0), ("topic", "str", 0)],
       user_perms=CH, bot_perms=CH),
    _s("create_voice_channel", "make a voice channel", [("name", "str", 1), ("category", "category", 0)],
       user_perms=CH, bot_perms=CH),
    _s("create_category", "make a channel category", [("name", "str", 1)], user_perms=CH, bot_perms=CH),
    _s("delete_channel", "delete a channel, voice channel or category (channel='current' for this one)",
       [("channel", "channel", 1)], destructive=True, user_perms=CH, bot_perms=CH, perm_channel="channel"),
    _s("rename_channel", "rename a channel", [("channel", "channel", 1), ("name", "str", 1)],
       user_perms=CH, bot_perms=CH, perm_channel="channel"),
    _s("set_topic", "set a text channel's topic", [("channel", "channel", 0), ("topic", "text", 1)],
       user_perms=CH, bot_perms=CH, perm_channel="channel", default_channel=("channel",)),
    _s("set_slowmode", "set slowmode in seconds (0 turns it off, max 21600)", [("channel", "channel", 0), ("seconds", "int", 1)],
       user_perms=CH, bot_perms=CH, perm_channel="channel", default_channel=("channel",)),
    _s("lock_channel", "stop @everyone from sending/joining in a channel", [("channel", "channel", 0)],
       user_perms=("manage_roles",), bot_perms=("manage_roles", "manage_channels"), perm_channel="channel",
       default_channel=("channel",)),
    _s("unlock_channel", "undo lock_channel", [("channel", "channel", 0)],
       user_perms=("manage_roles",), bot_perms=("manage_roles", "manage_channels"), perm_channel="channel",
       default_channel=("channel",)),
    _s("move_channel", "move a channel into a category", [("channel", "channel", 1), ("category", "category", 1)],
       user_perms=CH, bot_perms=CH, perm_channel="channel"),
    _s("create_role", "make a role (no permissions); color is a name like red or a hex like #ff0000",
       [("name", "str", 1), ("color", "str", 0), ("hoist", "bool", 0)], user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("setup_wheel_roles", "create the six rarity roles for the coin wheel (Common, Uncommon, Rare, Epic, Legendary, Mythic) "
       "and link each to its wheel rarity. Use this for 'make the wheel roles', 'make the roles for the wheel spin', "
       "'set up wheel roles'. Custom names go in the rarity args",
       [(k, "str", 0) for k in ("common", "uncommon", "rare", "epic", "legendary", "mythic")],
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("delete_role", "delete a role", [("role", "role", 1)], destructive=True,
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("rename_role", "rename a role", [("role", "role", 1), ("name", "str", 1)],
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("set_role_color", "change a role's color", [("role", "role", 1), ("color", "str", 1)],
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("give_role", "give a member a role", [("member", "member", 1), ("role", "role", 1)],
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("remove_role", "take a role from a member", [("member", "member", 1), ("role", "role", 1)],
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("mass_role", "give or take a role for lots of members; mode is add or remove; scope is everyone, humans or bots",
       [("role", "role", 1), ("mode", "str", 1), ("scope", "str", 1)], destructive=True,
       user_perms=("manage_roles",), bot_perms=("manage_roles",)),
    _s("kick_member", "kick a member", [("member", "member", 1), ("reason", "str", 0)], destructive=True,
       user_perms=("kick_members",), bot_perms=("kick_members",)),
    _s("ban_member", "ban a member", [("member", "member", 1), ("reason", "str", 0)], destructive=True,
       user_perms=("ban_members",), bot_perms=("ban_members",)),
    _s("unban_member", "unban someone by name or id", [("user", "str", 1)],
       user_perms=("ban_members",), bot_perms=("ban_members",)),
    _s("timeout_member", "timeout (mute) a member for N minutes (max 40320)",
       [("member", "member", 1), ("minutes", "int", 1), ("reason", "str", 0)],
       user_perms=("moderate_members",), bot_perms=("moderate_members",)),
    _s("untimeout_member", "remove a member's timeout", [("member", "member", 1)],
       user_perms=("moderate_members",), bot_perms=("moderate_members",)),
    _s("set_nickname", "change a member's nickname (empty nickname resets it)",
       [("member", "member", 1), ("nickname", "str", 0)], user_perms=(), bot_perms=("manage_nicknames",)),
    _s("move_member", "move a member who is in voice to another voice channel",
       [("member", "member", 1), ("channel", "voice", 1)], user_perms=("move_members",), bot_perms=("move_members",)),
    _s("disconnect_member", "kick a member out of voice chat", [("member", "member", 1)],
       user_perms=("move_members",), bot_perms=("move_members",)),
    _s("pin_message", "pin a message ('pin this': the message being replied to, else the one just above)", [("channel", "channel", 0)],
       user_perms=("manage_messages",), bot_perms=("manage_messages",), perm_channel="channel", default_channel=("channel",)),
    _s("unpin_message", "unpin a message (replied-to one, else the newest pin)", [("channel", "channel", 0)],
       user_perms=("manage_messages",), bot_perms=("manage_messages",), perm_channel="channel", default_channel=("channel",)),
    _s("purge_messages", "bulk delete the last N messages (max 100), optionally only from one member",
       [("count", "int", 1), ("member", "member", 0), ("channel", "channel", 0)], destructive=True,
       user_perms=("manage_messages",), bot_perms=("manage_messages", "read_message_history"),
       perm_channel="channel", default_channel=("channel",)),
    _s("send_message", "make the bot say something in a channel (never pings anyone)",
       [("channel", "channel", 0), ("text", "text", 1)],
       user_perms=("manage_messages",), bot_perms=("send_messages",), perm_channel="channel", default_channel=("channel",)),
]}

PERM_LABEL = {
    "manage_channels": "Manage Channels", "manage_roles": "Manage Roles", "manage_messages": "Manage Messages",
    "moderate_members": "Timeout Members", "kick_members": "Kick Members", "ban_members": "Ban Members",
    "move_members": "Move Members", "manage_nicknames": "Manage Nicknames", "change_nickname": "Change Nickname",
    "read_message_history": "Read Message History", "send_messages": "Send Messages",
}

# Permissions the bot needs for the full action set (used for the invite link).
BOT_INVITE_PERMS = (
    "view_channel", "send_messages", "embed_links", "read_message_history", "add_reactions", "change_nickname",
    "manage_nicknames", "manage_channels", "manage_roles", "manage_messages", "moderate_members",
    "kick_members", "ban_members", "move_members",
)


def system_prompt():
    lines = []
    for s in SPECS.values():
        argtxt = ", ".join(f"{n}{'' if req else '?'}:{k}" for n, k, req in s.args)
        lines.append(f"- {s.name}({argtxt}): {s.doc}")
    return (
        "Turn a Discord moderator's request into JSON: "
        '{"actions":[{"action":"<name>","args":{...}}]}. Use {"actions":[]} if it is NOT a request to change the server '
        "(chat, questions, jokes, coins/games, anything unsure). Max 5 actions, in order. Allowed actions only:\n"
        + "\n".join(lines) + "\n"
        "Copy mentions (<@1>, <#2>, <@&3>) and ids exactly; otherwise give the plain name without # or @. "
        "Use \"current\" for 'this channel'/'here'. Numbers are integers ('10 minutes' -> minutes:10, '5s' -> seconds:5). "
        "Omit optional args the user did not imply. Never output permissions or anything not listed. "
        "'set up / make / create the wheel roles (or the roles for the wheel, or one role per wheel rarity)' is setup_wheel_roles. "
        "Only use {\"actions\":[]} for chat. Examples:\n"
        'make a role VIP in red -> {"actions":[{"action":"create_role","args":{"name":"VIP","color":"red"}}]}\n'
        'timeout Jake 10 min -> {"actions":[{"action":"timeout_member","args":{"member":"Jake","minutes":10}}]}\n'
        'make the roles for the wheel spin -> {"actions":[{"action":"setup_wheel_roles","args":{}}]}\n'
        'set up wheel roles -> {"actions":[{"action":"setup_wheel_roles","args":{}}]}\n'
        'create a role for each wheel rarity -> {"actions":[{"action":"setup_wheel_roles","args":{}}]}\n'
        'lol tell me a joke -> {"actions":[]}'
    )


# ------------------------------------------------------------------ wheel-role requests: deterministic shortcut (no LLM needed)
_WHEEL_WORD = re.compile(r"\bwheels?\b", re.I)
_ROLE_WORD = re.compile(r"\b(roles?|ranks?|tiers?)\b", re.I)
_WHEEL_MAKE = re.compile(r"\b(make|create|add|setup|set|build|generate|give me|need|want|do)\b", re.I)
_DELETE_WORD = re.compile(r"\b(delete|remove|destroy|clear)\b", re.I)
_RARITY_WORD = re.compile(r"\b(common|uncommon|rare|epic|legendary|mythic)\b", re.I)


def wants_wheel_roles(text):
    """'make the roles for the wheel spin', 'make the wheel roles', 'create roles for each wheel rarity', 'set up wheel roles'..."""
    t = text or ""
    if not (_WHEEL_WORD.search(t) and _ROLE_WORD.search(t)) or _DELETE_WORD.search(t):
        return False
    return bool(_WHEEL_MAKE.search(t) or _RARITY_WORD.search(t) or re.search(r"\brarity|rarities\b", t, re.I))


# ------------------------------------------------------------------ heuristics (skip the LLM for normal chat)
_STANDALONE = re.compile(
    r"\b(un)?ban\b|\bkick\b|\btime[- ]?out\b|\buntimeout\b|\bpurge\b|\bslow[- ]?mode\b|\b(un)?lock\b|\b(un)?pin\b|"
    r"\bnuke\b|\bmute\b|\bunmute\b|\bdisconnect\b", re.I)
_VERB = re.compile(r"\b(make|create|add|new|delete|remove|rename|move|give|set|change|assign|take|strip|clear|"
                   r"say|announce|send|post|recolor|colou?r)\b", re.I)
_NOUN = re.compile(r"\b(channel|channels|category|categories|role|roles|voice|vc|nick|nickname|topic|chat|room|"
                   r"messages?|everyone|members?|name)\b|<#\d+>|<@&\d+>", re.I)


def looks_admin(text):
    t = text or ""
    return bool(_STANDALONE.search(t) or (_VERB.search(t) and _NOUN.search(t)))


# ------------------------------------------------------------------ plan data structures
@dataclass
class Ctx:
    guild: Any
    requester: Any
    me: Any
    channel: Any
    message: Any = None
    persona: str = "degen"
    db: Any = None
    find_target: Optional[Callable[[Any, bool], Awaitable[Any]]] = None   # (channel, newest_pin) -> message


@dataclass
class Step:
    spec: Spec
    args: dict = field(default_factory=dict)
    summary: str = ""


class JarvisError(Exception):
    """A user-facing problem (bad name, missing permission...)."""


# ------------------------------------------------------------------ resolution
def _norm(s):
    return re.sub(r"[\s_\-]+", " ", str(s or "")).strip().lower().lstrip("#@")


def _pick(items, ref, keys, label):
    ref_n = _norm(ref)
    if not ref_n:
        raise JarvisError(f"Which {label}?")
    tiers = (lambda k: k == ref_n, lambda k: k.startswith(ref_n), lambda k: ref_n in k)
    for tier in tiers:
        hits = [it for it in items if any(tier(_norm(k)) for k in keys(it) if k)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            names = ", ".join(f"`{keys(h)[0]}`" for h in hits[:5])
            raise JarvisError(f"More than one {label} matches **{ref}** ({names}). Be more specific or @mention it.")
    raise JarvisError(f"I can't find a {label} called **{ref}**.")


_ID = re.compile(r"^<(?:@[!&]?|#)(\d+)>$|^(\d{15,22})$")


def _ref_id(ref):
    m = _ID.match(str(ref).strip())
    return int(m.group(1) or m.group(2)) if m else None


def resolve_member(ctx, ref):
    r = str(ref).strip().lower()
    if r in ("me", "myself", "i", "self"):
        return ctx.requester
    rid = _ref_id(ref)
    if rid is not None:
        m = ctx.guild.get_member(rid)
        if m is None:
            raise JarvisError("I can't find that member in this server.")
        return m
    return _pick(list(ctx.guild.members), ref,
                 lambda m: [getattr(m, "display_name", None), getattr(m, "name", None),
                            getattr(m, "global_name", None), getattr(m, "nick", None)], "member")


def resolve_role(ctx, ref):
    rid = _ref_id(ref)
    if rid is not None:
        role = ctx.guild.get_role(rid)
        if role is None:
            raise JarvisError("I can't find that role.")
        return role
    if _norm(ref) in ("everyone", "here"):
        raise JarvisError("I won't touch the @everyone role.")
    roles = [r for r in ctx.guild.roles if not r.is_default()]
    return _pick(roles, ref, lambda r: [r.name], "role")


def resolve_channel(ctx, ref, kinds=None, label="channel"):
    r = _norm(ref)
    if r in ("current", "this", "here", "this channel", "current channel"):
        ch = ctx.channel
    else:
        rid = _ref_id(ref)
        if rid is not None:
            ch = ctx.guild.get_channel(rid)
            if ch is None:
                raise JarvisError(f"I can't find that {label}.")
        else:
            pool = [c for c in ctx.guild.channels if kinds is None or isinstance(c, kinds)]
            ch = _pick(pool, ref, lambda c: [c.name], label)
    if kinds is not None and not isinstance(ch, kinds):
        raise JarvisError(f"That isn't a {label}.")
    return ch


def resolve_category(ctx, ref):
    rid = _ref_id(ref)
    if rid is not None:
        c = ctx.guild.get_channel(rid)
        if isinstance(c, discord.CategoryChannel):
            return c
        raise JarvisError("I can't find that category.")
    return _pick(list(ctx.guild.categories), ref, lambda c: [c.name], "category")


COLORS = {
    "red": 0xE74C3C, "blue": 0x3498DB, "green": 0x2ECC71, "yellow": 0xF1C40F, "orange": 0xE67E22, "purple": 0x9B59B6,
    "pink": 0xFF69B4, "white": 0xFFFFFF, "black": 0x010101, "gray": 0x95A5A6, "grey": 0x95A5A6, "gold": 0xFFD700,
    "cyan": 0x1ABC9C, "teal": 0x1ABC9C, "magenta": 0xE91E63, "brown": 0x8B4513, "lime": 0x00FF00,
}


def parse_color(raw):
    s = str(raw or "").strip().lower().lstrip("#")
    if s in COLORS:
        return COLORS[s]
    if re.fullmatch(r"[0-9a-f]{6}", s):
        return int(s, 16)
    raise JarvisError(f"I don't know the color **{raw}**. Use a basic name (red, blue...) or a hex like #ff0000.")


def clean_name(s, kind="role"):
    s = re.sub(r"\s+", " ", str(s or "")).strip().replace("@", "")
    if kind == "text":
        s = re.sub(r"\s+", "-", s.lower())
    s = s[:100]
    if not s:
        raise JarvisError("That name came out empty.")
    return s


def _coerce(kind, val):
    if kind in ("str", "text"):
        s = str(val).strip()
        if not s:
            return None
        return s[: 1800 if kind == "text" else 200]
    if kind == "int":
        try:
            return int(float(val))
        except (TypeError, ValueError):
            raise JarvisError("I need a plain number for that.")
    if kind == "bool":
        return val if isinstance(val, bool) else str(val).strip().lower() in ("1", "true", "yes", "y")
    s = str(val).strip()
    return s or None


def parse_plan(data):
    """Validate the model's JSON. Returns [(Spec, raw_args)] (possibly empty). Unknown actions are dropped entirely."""
    if not isinstance(data, dict):
        return []
    acts = data.get("actions")
    if acts is None and "action" in data:
        acts = [data]
    if not isinstance(acts, list):
        return []
    out = []
    for a in acts[:MAX_ACTIONS]:
        if not isinstance(a, dict):
            return []
        spec = SPECS.get(str(a.get("action", "")).strip())
        if spec is None:
            return []  # anything outside the whitelist voids the whole plan
        args = a.get("args") if isinstance(a.get("args"), dict) else {}
        out.append((spec, args))
    return out


def build_step(ctx, spec, raw):
    """Resolve names to Discord objects. Raises JarvisError with a friendly message."""
    args = {}
    for name, kind, req in spec.args:
        val = raw.get(name)
        if val is None or (isinstance(val, str) and not val.strip()):
            if name in spec.default_channel:
                val = "current"
            elif req:
                raise JarvisError(f"I need the **{name}** for `{spec.name}`. Say it again with that.")
            else:
                continue
        val = _coerce(kind, val)
        if val is None:
            if req:
                raise JarvisError(f"I need the **{name}** for that.")
            continue
        if kind == "member":
            val = resolve_member(ctx, val)
        elif kind == "role":
            val = resolve_role(ctx, val)
        elif kind == "category":
            val = resolve_category(ctx, val)
        elif kind == "voice":
            val = resolve_channel(ctx, val, (discord.VoiceChannel, discord.StageChannel), "voice channel")
        elif kind == "channel":
            kinds = (discord.TextChannel,) if spec.name in (
                "set_topic", "set_slowmode", "pin_message", "unpin_message", "purge_messages", "send_message") else None
            val = resolve_channel(ctx, val, kinds, "text channel" if kinds else "channel")
        args[name] = val
    step = Step(spec, args)
    _normalize(ctx, step)
    step.summary = summarize(step)
    return step


def _normalize(ctx, step):
    s, a = step.spec.name, step.args
    if s in ("create_text_channel",):
        a["name"] = clean_name(a["name"], "text")
    elif s in ("create_voice_channel", "create_category", "create_role", "rename_role"):
        a["name"] = clean_name(a["name"])
    elif s == "rename_channel":
        kind = "text" if isinstance(a["channel"], discord.TextChannel) else "voice"
        a["name"] = clean_name(a["name"], kind)
    if s in ("create_role", "set_role_color") and a.get("color") is not None:
        a["color"] = parse_color(a["color"])
    if s == "set_slowmode":
        a["seconds"] = max(0, min(21600, a["seconds"]))
    if s == "timeout_member":
        if a["minutes"] < 1:
            raise JarvisError("A timeout has to be at least 1 minute.")
        a["minutes"] = min(40320, a["minutes"])
    if s == "purge_messages":
        if a["count"] < 1:
            raise JarvisError("Purge at least 1 message.")
        a["count"] = min(MAX_PURGE, a["count"])
    if s == "mass_role":
        mode = _norm(a["mode"])
        scope = _norm(a["scope"])
        if mode not in ("add", "remove"):
            raise JarvisError("Mass role mode must be add or remove.")
        if scope not in ("everyone", "humans", "bots"):
            raise JarvisError("Mass role scope must be everyone, humans or bots.")
        a["mode"], a["scope"] = mode, scope
        a["targets"] = _mass_targets(ctx, a["role"], mode, scope)
        if len(a["targets"]) > MAX_MASS:
            raise JarvisError(f"That would change {len(a['targets'])} members. My cap is {MAX_MASS} at a time.")
        if not a["targets"]:
            raise JarvisError("Nobody would be affected by that.")


def _mass_targets(ctx, role, mode, scope):
    out = []
    for m in ctx.guild.members:
        is_bot = bool(getattr(m, "bot", False))
        if (scope == "humans" and is_bot) or (scope == "bots" and not is_bot):
            continue
        has = role in getattr(m, "roles", [])
        if (mode == "add") == has:
            continue
        out.append(m)
    return out


def _nm(x):
    return getattr(x, "name", None) or getattr(x, "display_name", None) or "?"


def _wheel_role_names(a):
    """The name to use for each rarity role (custom name from the args, else the rarity's name)."""
    from . import wheel as wh
    out = []
    for r in wh.RARITIES:
        nm = str(a.get(r.key) or "").strip().replace("@", "")
        out.append((r, (nm or r.name)[:80]))
    return out


def summarize(step):
    s, a = step.spec.name, step.args
    if s == "setup_wheel_roles":
        return "set up the wheel rarity roles (" + ", ".join(f"**{n}**" for _r, n in _wheel_role_names(a)) + ")"
    ch = a.get("channel")
    chn = f"**{_nm(ch)}**" if ch is not None else ""
    mem = f"**{a['member'].display_name}**" if "member" in a else ""
    rol = f"**{a['role'].name}**" if "role" in a else ""
    return {
        "create_text_channel": f"create text channel **#{a.get('name')}**",
        "create_voice_channel": f"create voice channel **{a.get('name')}**",
        "create_category": f"create category **{a.get('name')}**",
        "delete_channel": f"DELETE {chn}",
        "rename_channel": f"rename {chn} to **{a.get('name')}**",
        "set_topic": f"set {chn} topic",
        "set_slowmode": f"set slowmode in {chn} to {a.get('seconds')}s",
        "lock_channel": f"lock {chn}",
        "unlock_channel": f"unlock {chn}",
        "move_channel": f"move {chn} into **{_nm(a.get('category'))}**",
        "create_role": f"create role **{a.get('name')}**",
        "delete_role": f"DELETE role {rol}",
        "rename_role": f"rename role {rol} to **{a.get('name')}**",
        "set_role_color": f"recolor role {rol}",
        "give_role": f"give {rol} to {mem}",
        "remove_role": f"take {rol} from {mem}",
        "mass_role": f"{a.get('mode')} role {rol} for {len(a.get('targets', []))} {a.get('scope')}",
        "kick_member": f"KICK {mem}",
        "ban_member": f"BAN {mem}",
        "unban_member": f"unban **{a.get('user')}**",
        "timeout_member": f"timeout {mem} for {a.get('minutes')} min",
        "untimeout_member": f"remove timeout from {mem}",
        "set_nickname": f"set {mem}'s nickname to **{a.get('nickname') or '(reset)'}**",
        "move_member": f"move {mem} to {chn}",
        "disconnect_member": f"disconnect {mem} from voice",
        "pin_message": f"pin a message in {chn}",
        "unpin_message": f"unpin a message in {chn}",
        "purge_messages": f"DELETE the last {a.get('count')} messages in {chn}"
                          + (f" from {mem}" if mem else ""),
        "send_message": f"say something in {chn}",
    }[s]


# ------------------------------------------------------------------ permission + hierarchy checks
def _has(member, channel, perm):
    perms = channel.permissions_for(member) if channel is not None else member.guild_permissions
    return perms.administrator or getattr(perms, perm)


def _is_guild_owner(ctx, member):
    return getattr(member, "id", None) == getattr(ctx.guild, "owner_id", object())


def _top(member):
    return member.top_role.position


def _check_role(ctx, role, *, escalation=False):
    if role.is_default():
        raise JarvisError("I won't touch the @everyone role.")
    if getattr(role, "managed", False):
        raise JarvisError(f"**{role.name}** is managed by an integration, so I can't change it.")
    if role.position >= _top(ctx.me):
        raise JarvisError(f"**{role.name}** is above (or equal to) my top role. Drag my role higher in Server Settings > Roles.")
    if not _is_guild_owner(ctx, ctx.requester):
        if role.position >= _top(ctx.requester):
            raise JarvisError(f"**{role.name}** is above (or equal to) your top role, so no.")
        if escalation:
            extra = role.permissions.value & ~ctx.requester.guild_permissions.value
            if extra:
                what = "Administrator" if role.permissions.administrator else "permissions you don't have"
                raise JarvisError(f"**{role.name}** carries {what}. I won't hand out powers you don't have yourself.")


def _check_target(ctx, member, *, allow_self=False):
    if member.id == ctx.me.id:
        raise JarvisError("Not doing that to myself.")
    if _is_guild_owner(ctx, member):
        raise JarvisError("That's the server owner. Untouchable.")
    if member.id == ctx.requester.id:
        if allow_self:
            return
        raise JarvisError("You can't do that to yourself.")
    if _top(member) >= _top(ctx.me):
        raise JarvisError(f"**{member.display_name}** has a role at or above mine, so I can't touch them.")
    if not _is_guild_owner(ctx, ctx.requester) and _top(member) >= _top(ctx.requester):
        raise JarvisError(f"**{member.display_name}** has a role at or above yours, so no.")


def check_step(ctx, step):
    """Raise JarvisError if the requester or the bot can't legally do this step."""
    spec, a = step.spec, step.args
    ch = a.get(spec.perm_channel) if spec.perm_channel else None
    user_perms = spec.user_perms
    if spec.name == "set_nickname":
        user_perms = ("change_nickname",) if a["member"].id == ctx.requester.id else ("manage_nicknames",)
    for p in user_perms:
        if not _has(ctx.requester, ch, p):
            raise JarvisError(f"You need **{PERM_LABEL.get(p, p)}** yourself to ask for that.")
    for p in spec.bot_perms:
        if not _has(ctx.me, ch, p):
            raise JarvisError(f"I'm missing **{PERM_LABEL.get(p, p)}**{' in that channel' if ch is not None else ''}. "
                              "Re-invite me with the updated link or fix my role.")
    n = spec.name
    if n in ("delete_role", "rename_role", "set_role_color"):
        _check_role(ctx, a["role"])
    elif n in ("give_role", "remove_role"):
        _check_role(ctx, a["role"], escalation=(n == "give_role"))
        if a["member"].id == ctx.me.id:
            raise JarvisError("Not changing my own roles.")
    elif n == "mass_role":
        _check_role(ctx, a["role"], escalation=(a["mode"] == "add"))
    elif n in ("kick_member", "ban_member", "timeout_member", "untimeout_member"):
        _check_target(ctx, a["member"])
    elif n == "set_nickname":
        _check_target(ctx, a["member"], allow_self=True)
    elif n in ("move_member", "disconnect_member"):
        if a["member"].id == ctx.me.id:
            raise JarvisError("Not moving myself.")
        if getattr(getattr(a["member"], "voice", None), "channel", None) is None:
            raise JarvisError(f"**{a['member'].display_name}** isn't in a voice channel.")
    elif n == "purge_messages" and not isinstance(a["channel"], discord.TextChannel):
        raise JarvisError("I can only purge text channels.")
    elif n in ("delete_channel", "rename_channel", "move_channel"):
        if getattr(ctx.guild, "rules_channel", None) is not None and a["channel"].id in (
                getattr(ctx.guild.rules_channel, "id", None), getattr(getattr(ctx.guild, "public_updates_channel", None), "id", None)):
            raise JarvisError("That's a community-required channel; Discord won't let me change it.")
        if n == "move_channel" and isinstance(a["channel"], discord.CategoryChannel):
            raise JarvisError("Categories can't go inside categories.")
    elif n in ("lock_channel", "unlock_channel") and not isinstance(
            a["channel"], (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
        raise JarvisError("I can only lock text or voice channels.")
    elif n == "create_text_channel" and not (a.get("name")):
        raise JarvisError("That name came out empty.")


# ------------------------------------------------------------------ execution
def _reason(ctx):
    return f"Jarvis: requested by {ctx.requester} ({ctx.requester.id})"[:480]


async def run_step(ctx, step):
    """Run one already-checked step. Returns a short result line. Raises JarvisError on a Discord refusal."""
    n, a, g, why = step.spec.name, step.args, ctx.guild, _reason(ctx)
    try:
        return await _EXEC[n](ctx, a, g, why)
    except discord.Forbidden:
        raise JarvisError("Discord blocked that. My role is probably too low or I'm missing a permission there.")
    except discord.NotFound:
        raise JarvisError("That thing doesn't exist anymore.")
    except discord.HTTPException as exc:
        raise JarvisError(f"Discord said no: {str(getattr(exc, 'text', exc))[:120]}")


async def _x_create_text(ctx, a, g, why):
    kw = {k: a[k] for k in ("category", "topic") if a.get(k)}
    ch = await g.create_text_channel(a["name"], reason=why, **kw)
    return f"made {ch.mention}"


async def _x_create_voice(ctx, a, g, why):
    kw = {"category": a["category"]} if a.get("category") else {}
    ch = await g.create_voice_channel(a["name"], reason=why, **kw)
    return f"made voice channel **{ch.name}**"


async def _x_create_cat(ctx, a, g, why):
    c = await g.create_category(a["name"], reason=why)
    return f"made category **{c.name}**"


async def _x_delete_channel(ctx, a, g, why):
    name = a["channel"].name
    await a["channel"].delete(reason=why)
    return f"deleted **{name}**"


async def _x_rename_channel(ctx, a, g, why):
    old = a["channel"].name
    await a["channel"].edit(name=a["name"], reason=why)
    return f"renamed **{old}** to **{a['name']}**"


async def _x_topic(ctx, a, g, why):
    await a["channel"].edit(topic=a["topic"][:1024], reason=why)
    return f"topic set in {a['channel'].mention}"


async def _x_slowmode(ctx, a, g, why):
    await a["channel"].edit(slowmode_delay=a["seconds"], reason=why)
    return (f"slowmode in {a['channel'].mention} is now {a['seconds']}s" if a["seconds"]
            else f"slowmode off in {a['channel'].mention}")


async def _x_lock(ctx, a, g, why, lock=True):
    ch = a["channel"]
    key = "send_messages" if isinstance(ch, discord.TextChannel) else "connect"
    await ch.set_permissions(g.default_role, reason=why, **{key: (False if lock else None)})
    return f"{'locked' if lock else 'unlocked'} {ch.mention}"


async def _x_unlock(ctx, a, g, why):
    return await _x_lock(ctx, a, g, why, lock=False)


async def _x_move_channel(ctx, a, g, why):
    await a["channel"].edit(category=a["category"], reason=why)
    return f"moved **{a['channel'].name}** into **{a['category'].name}**"


async def _x_create_role(ctx, a, g, why):
    kw = {"name": a["name"], "permissions": discord.Permissions.none(), "hoist": bool(a.get("hoist")), "reason": why}
    if a.get("color") is not None:
        kw["colour"] = discord.Colour(a["color"])
    role = await g.create_role(**kw)
    return f"made role **{role.name}**" + (f" (#{a['color']:06x})" if a.get("color") is not None else "")


async def _x_delete_role(ctx, a, g, why):
    name = a["role"].name
    await a["role"].delete(reason=why)
    return f"deleted role **{name}**"


async def _x_rename_role(ctx, a, g, why):
    old = a["role"].name
    await a["role"].edit(name=a["name"], reason=why)
    return f"renamed role **{old}** to **{a['name']}**"


async def _x_role_color(ctx, a, g, why):
    await a["role"].edit(colour=discord.Colour(a["color"]), reason=why)
    return f"recolored **{a['role'].name}** to #{a['color']:06x}"


async def _x_give_role(ctx, a, g, why):
    if a["role"] in a["member"].roles:
        return f"**{a['member'].display_name}** already has **{a['role'].name}**"
    await a["member"].add_roles(a["role"], reason=why)
    return f"gave **{a['role'].name}** to **{a['member'].display_name}**"


async def _x_remove_role(ctx, a, g, why):
    if a["role"] not in a["member"].roles:
        return f"**{a['member'].display_name}** doesn't have **{a['role'].name}**"
    await a["member"].remove_roles(a["role"], reason=why)
    return f"took **{a['role'].name}** from **{a['member'].display_name}**"


async def _x_mass_role(ctx, a, g, why):
    done = 0
    for m in a["targets"]:
        try:
            if a["mode"] == "add":
                await m.add_roles(a["role"], reason=why)
            else:
                await m.remove_roles(a["role"], reason=why)
            done += 1
        except discord.HTTPException:
            continue
    verb = "gave" if a["mode"] == "add" else "took"
    prep = "to" if a["mode"] == "add" else "from"
    return f"{verb} **{a['role'].name}** {prep} {done}/{len(a['targets'])} members"


async def _x_kick(ctx, a, g, why):
    await a["member"].kick(reason=(f"{a['reason']} | {why}")[:480] if a.get("reason") else why)
    return f"kicked **{a['member'].display_name}**"


async def _x_ban(ctx, a, g, why):
    await g.ban(a["member"], reason=(f"{a['reason']} | {why}")[:480] if a.get("reason") else why, delete_message_seconds=0)
    return f"banned **{a['member'].display_name}**"


async def _x_unban(ctx, a, g, why):
    ref = a["user"]
    rid = _ref_id(ref)
    want = _norm(ref)
    async for entry in g.bans(limit=1000):
        u = entry.user
        if (rid is not None and u.id == rid) or (rid is None and want in (_norm(u.name), _norm(getattr(u, "global_name", None)))):
            await g.unban(u, reason=why)
            return f"unbanned **{u.name}**"
    raise JarvisError(f"**{ref}** isn't on the ban list (I need their exact username or id).")


async def _x_timeout(ctx, a, g, why):
    await a["member"].timeout(timedelta(minutes=a["minutes"]),
                              reason=(f"{a['reason']} | {why}")[:480] if a.get("reason") else why)
    return f"timed out **{a['member'].display_name}** for {a['minutes']} min"


async def _x_untimeout(ctx, a, g, why):
    await a["member"].timeout(None, reason=why)
    return f"removed **{a['member'].display_name}**'s timeout"


async def _x_nick(ctx, a, g, why):
    nick = (a.get("nickname") or "")[:32] or None
    await a["member"].edit(nick=nick, reason=why)
    return f"nickname for **{a['member'].display_name}** " + (f"is now **{nick}**" if nick else "reset")


async def _x_move_member(ctx, a, g, why):
    await a["member"].move_to(a["channel"], reason=why)
    return f"moved **{a['member'].display_name}** to **{a['channel'].name}**"


async def _x_disconnect(ctx, a, g, why):
    await a["member"].move_to(None, reason=why)
    return f"disconnected **{a['member'].display_name}** from voice"


async def _x_pin(ctx, a, g, why, pin=True):
    msg = await ctx.find_target(a["channel"], not pin) if ctx.find_target else None
    if msg is None:
        raise JarvisError("I can't tell which message. Reply to the one you mean when you ask." if pin
                          else "There's nothing pinned here.")
    await (msg.pin(reason=why) if pin else msg.unpin(reason=why))
    return "pinned it" if pin else "unpinned it"


async def _x_unpin(ctx, a, g, why):
    return await _x_pin(ctx, a, g, why, pin=False)


async def _x_purge(ctx, a, g, why):
    who = a.get("member")
    kw = {"limit": a["count"], "reason": why}
    if who:
        kw["check"] = lambda m: m.author.id == who.id
    if ctx.message is not None:
        kw["before"] = ctx.message
    deleted = await a["channel"].purge(**kw)
    return f"deleted {len(deleted)} message(s) in {a['channel'].mention}"


async def _x_send(ctx, a, g, why):
    await a["channel"].send(a["text"], allowed_mentions=discord.AllowedMentions.none())
    return f"said it in {a['channel'].mention}"



async def _x_setup_wheel_roles(ctx, a, g, why):
    """Create (or reuse) one role per wheel rarity and link it, exactly like /wheel setup rarity:<r> role:<role>."""
    from . import wheel as wh
    made, reused, kept, problems = [], [], [], []
    for r, name in _wheel_role_names(a):
        mapped_id = wh.role_id(ctx.db, g.id, r.key) if ctx.db is not None else None
        role = g.get_role(mapped_id) if mapped_id else None
        how = "kept" if role is not None else None
        if role is None:
            role = next((x for x in g.roles if not x.is_default() and x.name.casefold() == name.casefold()), None)
            how = "reused"
        if role is None:
            col = (r.color[0] << 16) | (r.color[1] << 8) | r.color[2]
            try:
                role = await g.create_role(name=name, permissions=discord.Permissions.none(), colour=discord.Colour(col),
                                           reason=why)
            except discord.Forbidden:
                raise JarvisError("Discord wouldn't let me create roles. I'm missing **Manage Roles** or my role is too low.")
            how = "made"
        if ctx.db is not None and mapped_id != role.id:
            wh.set_role(ctx.db, g.id, r.key, role.id)
        {"made": made, "reused": reused, "kept": kept}[how].append(f"{r.name}: {role.mention}")
        problem = wh.role_problem(g, role)
        if problem:
            problems.append(f"{r.name}: {problem}")
    parts = []
    if made:
        parts.append("made " + ", ".join(made))
    if reused:
        parts.append("used existing " + ", ".join(reused))
    if kept:
        parts.append("already set up " + ", ".join(kept))
    line = "wheel rarity roles: " + "; ".join(parts) + ". each is linked to its rarity, so wheel winners get it."
    if problems:
        line += "\nheads up: " + "; ".join(dict.fromkeys(problems))
    return line



_EXEC = {
    "create_text_channel": _x_create_text, "create_voice_channel": _x_create_voice, "create_category": _x_create_cat,
    "delete_channel": _x_delete_channel, "rename_channel": _x_rename_channel, "set_topic": _x_topic,
    "set_slowmode": _x_slowmode, "lock_channel": _x_lock, "unlock_channel": _x_unlock, "move_channel": _x_move_channel,
    "setup_wheel_roles": _x_setup_wheel_roles,
    "create_role": _x_create_role, "delete_role": _x_delete_role, "rename_role": _x_rename_role,
    "set_role_color": _x_role_color, "give_role": _x_give_role, "remove_role": _x_remove_role, "mass_role": _x_mass_role,
    "kick_member": _x_kick, "ban_member": _x_ban, "unban_member": _x_unban, "timeout_member": _x_timeout,
    "untimeout_member": _x_untimeout, "set_nickname": _x_nick, "move_member": _x_move_member,
    "disconnect_member": _x_disconnect, "pin_message": _x_pin, "unpin_message": _x_unpin,
    "purge_messages": _x_purge, "send_message": _x_send,
}
assert set(_EXEC) == set(SPECS)


# ------------------------------------------------------------------ persona flavor
def flavor(persona, lines, ok=True):
    body = "\n".join(f"• {l}" for l in lines)
    if str(persona).lower() == "l":
        head = "It is done." if ok else "Partially done. One step failed."
        return f"{head}\n{body}"
    head = "done." if ok else "got partway, then it broke."
    return f"{head}\n{body}"


def not_understood(persona):
    if str(persona).lower() == "l":
        return ("That sounded like a server request, but I could not work out what to do. Try something like "
                "'make a channel called memes', 'make a role called VIP in red', or 'make the wheel roles'.")
    return ("that sounded like a server thing but i couldn't tell what you want me to do. try something like "
            "'make a channel called memes', 'make a role called VIP in red', or 'make the wheel roles'")


def refusal(persona):
    if str(persona).lower() == "l":
        return "I only take server orders from the owner and people they have approved. You are neither. Ask the owner."
    return "nah, only the server owner and people they approved can boss me around like that. ask them"
