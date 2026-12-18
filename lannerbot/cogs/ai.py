"""AI chat: /ask, mention + reply conversations, optional AI roasts and revival prompts."""
from __future__ import annotations

import logging
import random
import re
import time
from collections import defaultdict, deque

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .. import ai as ai_client
from .. import content
from .. import memory as mem
from .. import chatctx
from .. import recall
from .. import owner as owner_mod
from .. import personality
import asyncio
from ..util import BaseCog, feature_on, fmt_duration, GOLD, embed

log = logging.getLogger("lannerbot.cog.ai")

SAFE_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)
FREAK_SET_LINES = {
    0: "Okay. Choir boy mode. I'll behave. Ugh.",
    1: "Mild. A wink here, a smirk there. Classy menace.",
    2: "Deadpool-lite unlocked. Hi, reader. 😏",
    3: "MAXIMUM EFFORT. Full Deadpool. I'm talking to the audience now and none of you are safe.",
    4: "BIG TERRY IS IN THE BUILDING. Sit the fuck down, Cinnamon Roll. THIS AIN'T A FAMILY REUNION.",
}
USER_COOLDOWN = 3
GUILD_MAX = 14
GUILD_WINDOW = 60
MEMORY = chatctx.MAX_MSGS      # short-term in-process fallback window (messages), same env var as the channel log: DEGEN_CHAT_WINDOW


class RateGate:
    def __init__(self, user_cd=USER_COOLDOWN, guild_max=GUILD_MAX, window=GUILD_WINDOW):
        self.user_cd = user_cd
        self.guild_max = guild_max
        self.window = window
        self.user_last = {}
        self.guild_hits = defaultdict(deque)

    def allow(self, guild_id, user_id, now=None):
        """Return (ok, wait_seconds, reason). reason is 'user' or 'guild'."""
        now = time.time() if now is None else now
        last = self.user_last.get((guild_id, user_id), 0)
        wait = self.user_cd - (now - last)
        if wait > 0:
            return False, wait, "user"
        hits = self.guild_hits[guild_id]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.guild_max:
            return False, self.window - (now - hits[0]), "guild"
        return True, 0, None

    def hit(self, guild_id, user_id, now=None):
        now = time.time() if now is None else now
        self.user_last[(guild_id, user_id)] = now
        self.guild_hits[guild_id].append(now)


class Memory:
    """Rolling per-channel conversation buffer (who said what, Degen's replies included). It feeds the chat model directly when the
    channel log can't be read, and also supplies the older part of a long back-and-forth that has scrolled out of the fetched log.
    Trimmed to a message count (MEMORY) and a character budget, oldest first."""

    def __init__(self, size=MEMORY, max_chars=None):
        self.size = size
        self.max_chars = max_chars or chatctx.TOTAL_CHARS
        self.chats = defaultdict(lambda: deque(maxlen=self.size))

    def history(self, channel_id, hidden=()):
        """[{"role","content"}] oldest first, within the char budget. Messages by users in 'hidden' (opted out) are left out
        together with Degen's reply to them."""
        out, skip_reply = [], False
        for e in self.chats[channel_id]:
            if e["role"] == "assistant":
                if skip_reply:
                    skip_reply = False
                    continue
            else:
                skip_reply = e.get("uid") in hidden
                if skip_reply:
                    continue
            out.append({"role": e["role"], "content": e["content"]})
        kept, used = [], 0
        for e in reversed(out):                       # newest first, so trimming drops the oldest
            used += len(e["content"])
            if used > self.max_chars and kept:
                break
            kept.append(e)
        kept.reverse()
        while kept and kept[0]["role"] == "assistant":   # a transcript should start with a person
            kept.pop(0)
        return kept

    def entries(self, channel_id, hidden=()):
        """[(ts, uid, text, role)] raw entries for the cog's older-conversation block."""
        return [(e["ts"], e.get("uid"), e["content"], e["role"]) for e in self.chats[channel_id] if e.get("uid") not in hidden]

    def add(self, channel_id, role, content_text, uid=None):
        text = (content_text or "").strip()
        if text:
            self.chats[channel_id].append({"role": role, "content": text, "uid": uid, "ts": time.time()})

    def clear(self, channel_id):
        self.chats.pop(channel_id, None)


def strip_mention(text, bot_id):
    text = re.sub(rf"<@!?{bot_id}>", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def jv_admin_like(text):
    from .. import jarvis as jv
    return jv.looks_admin(text)


def is_reply_to(message, bot_id):
    ref = getattr(message, "reference", None)
    author = getattr(getattr(ref, "resolved", None), "author", None)
    return getattr(author, "id", None) == bot_id


_NAME_GREET = r"(?:yo+|hey+|ay+o*|aye|oi|ok(?:ay)?|bro|hi|hello|sup|wsg|wsp|ayy+)"
_THIRD_PERSON = {"is", "was", "has", "isnt", "isn't", "got", "just", "be", "will", "seems", "looks", "always", "never", "really"}


def name_called(text, names):
    """True if the text speaks TO Degen by name ('degen what's up', 'yo degen', '..., degen'); not just about him."""
    t = (text or "").strip().lower()
    if not t:
        return False
    for name in names:
        n = re.escape(name)
        lead = re.match(rf"^\W*((?:{_NAME_GREET}\W+){{0,2}})@?{n}\b(?!['\w])(\W*)(\w+)?", t)
        if lead:
            greet, sep, nxt = lead.group(1), lead.group(2), lead.group(3)
            if greet.strip() or sep.strip() or not nxt or nxt not in _THIRD_PERSON:
                return True
        if re.search(rf"(?:,\s*|\b{_NAME_GREET}\s+)@?{n}\W*$", t):
            return True
    return False


class AI(BaseCog):
    FEATURE = "ai"  # gates /ask (and any other slash cmds in this cog)
    CHANNEL_WAIT = 30

    def __init__(self, bot):
        super().__init__(bot)
        self.session = None
        self.gate = RateGate()
        self.memory = Memory()
        self.channel_busy = set()
        self.chat_counts = defaultdict(int)
        self.last_extract = {}
        self.bg = set()

    async def cog_unload(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    async def complete(self, messages, *, system=None, max_tokens=180):
        return await ai_client.complete(self.http(), messages, system=system, max_tokens=max_tokens)

    def persona_of(self, guild_id):
        try:
            return ai_client.normalize_persona(self.db.get_setting(guild_id, "persona", ai_client.PERSONA_DEGEN))
        except Exception:
            return ai_client.PERSONA_DEGEN

    def freak_of(self, guild_id, user_id=None):
        if guild_id is None:
            return ai_client.FREAK_DEFAULT
        return ai_client.freak_level_for(self.db, guild_id, user_id)

    def hidden_ids(self, guild_id):
        """Users who opted out of being remembered (/jarvis privacy): their messages never go into the model's context."""
        if guild_id is None:
            return set()
        try:
            from .. import featuredb
            ids = featuredb.opted_out_ids(self.db, guild_id)
            return set(ids) if isinstance(ids, (set, frozenset, list, tuple)) else set()
        except Exception:
            return set()

    def earlier_lines(self, channel_id, recent, hidden):
        """Older exchanges with Degen from the rolling buffer that are no longer in the fetched channel log (busy rooms)."""
        try:
            entries = self.memory.entries(channel_id, hidden)
            if not entries:
                return []
            if recent:
                ca = getattr(recent[0], "created_at", None)
                if not hasattr(ca, "timestamp"):
                    return []                     # can't tell what's already in the log: skip, avoid duplicates
                cutoff = ca.timestamp()
            else:
                cutoff = float("inf")
            return [(("Degen (you): " + t) if role == "assistant" else t) for ts, _uid, t, role in entries if ts < cutoff][-chatctx.EARLIER_MSGS:]
        except Exception as exc:
            log.info("earlier lines unavailable (%s)", type(exc).__name__)
            return []

    async def gather_context(self, m):
        """Recent channel messages (plus the replied-to message and a bit before it) as one prompt block.
        Any failure (e.g. no Read Message History permission) returns '' so he just answers like before."""
        bot_id = self.bot.user.id
        hidden = self.hidden_ids(getattr(getattr(m, "guild", None), "id", None))
        try:
            recent = [x async for x in m.channel.history(limit=chatctx.FETCH, before=m)]
            recent.reverse()
        except Exception as exc:
            log.info("chat context unavailable (%s); answering without it", type(exc).__name__)
            return ""
        try:
            rows = chatctx.scan_rows(recent + [m], bot_id, mem.SCAN_ROWS, mem.SCAN_CHARS, hidden)
            logs = getattr(self, "_scan_logs", None)
            if logs is None:
                logs = self._scan_logs = {}
            if len(logs) > 200:
                logs.clear()
            if rows:
                logs[m.channel.id] = rows
        except Exception as exc:
            log.info("scan rows unavailable (%s)", type(exc).__name__)
        replied, thread = None, []
        try:
            ref = getattr(m, "reference", None)
            if ref is not None:
                cand = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None)
                if cand is not None and not isinstance(getattr(cand, "content", None), str):
                    cand = None                      # deleted-message placeholder
                mid = getattr(ref, "message_id", None)
                if cand is None and isinstance(mid, int):
                    cand = (getattr(self, "_ref_cache", None) or {}).pop(mid, None)
                    if cand is None:
                        cand = await m.channel.fetch_message(mid)
                if cand is not None:
                    replied = cand
                    if getattr(cand, "id", None) not in {getattr(x, "id", None) for x in recent}:
                        thread = [x async for x in m.channel.history(limit=chatctx.THREAD_BEFORE, before=cand)]
                        thread.reverse()
        except Exception as exc:
            log.info("reply context unavailable (%s)", type(exc).__name__)
            replied, thread = None, []
        try:
            return chatctx.build_context(recent, bot_id, replied, thread, hidden, self.earlier_lines(m.channel.id, recent, hidden))
        except Exception as exc:
            log.warning("chat context build failed: %r", exc)
            return ""

    async def chat_reply(self, channel_id, user_name, user_text, guild_id=None, user_id=None, others=(), context=""):
        prompt = f"{user_name}: {user_text}" if user_text else f"{user_name} just pinged you. Say yo."
        # with a channel log the model already sees the room (including Degen's own replies), so skip the short in-process history
        messages = ([] if context else self.memory.history(channel_id, self.hidden_ids(guild_id))) + [{"role": "user", "content": prompt}]
        persona = self.persona_of(guild_id) if guild_id is not None else ai_client.PERSONA_DEGEN
        system = ai_client.system_for("chat", persona, freak=self.freak_of(guild_id, user_id))
        system += personality.mode_block(self.db, guild_id)
        if guild_id is not None and user_id is not None:
            try:
                system += mem.build_block(self.db, guild_id, user_id, user_name, others)
            except Exception as exc:  # memory must never break chat
                log.warning("memory lookup failed: %s", type(exc).__name__)
            system += self.recall_for(guild_id, channel_id, user_id, user_name, user_text, others)
            try:   # full-history upgrade: lines from the whole archived history of people this message is about
                people = list(others)[:3]
                if not people:
                    guild = self.bot.get_guild(guild_id) if hasattr(self.bot, "get_guild") else None
                    for mid in chatctx.mentioned_ids(user_text or "")[:3]:
                        mbr = guild.get_member(mid) if guild is not None and hasattr(guild, "get_member") else None
                        if mbr is not None and not getattr(mbr, "bot", False):
                            people.append((mid, mbr.display_name))
                if not people:
                    people = [(user_id, user_name)]
                system += self.full_history_block(guild_id, user_id, people, query=user_text or "", per=6)
            except Exception as exc:
                log.info("chat full history skipped: %s", type(exc).__name__)
        is_owner = bool(user_id is not None and user_id in owner_mod.owner_ids(self.db))
        system += owner_mod.prompt_block(is_owner)
        if is_owner and guild_id is not None:
            seen = getattr(self, "_owner_mem", None)
            if seen is None:
                seen = self._owner_mem = set()
            if guild_id not in seen:
                try:
                    owner_mod.ensure_memory(self.db, guild_id, user_id)
                    seen.add(guild_id)
                except Exception as exc:
                    log.warning("owner memory failed: %s", type(exc).__name__)
        if context:
            system += context
        text = await self.complete(messages, system=system, max_tokens=180)
        if text:
            self.memory.add(channel_id, "user", prompt, user_id)
            self.memory.add(channel_id, "assistant", text, user_id)   # tagged with who it answered, so an opt-out hides both
            if guild_id is not None and user_id is not None:
                self.note_chat(guild_id, user_id, user_name, channel_id)
        return text

    # ---- hybrid recall (memories + lore + rolling chat archive, across channels and restarts)
    def channel_ok_for(self, guild_id, user_id, channel_id=None):
        """Only recall archived chat from channels the asker can read. Unknown guild/member: only the current channel."""
        guild = self.bot.get_guild(guild_id) if hasattr(self.bot, "get_guild") else None
        member = guild.get_member(user_id) if guild is not None and hasattr(guild, "get_member") else None
        if guild is None or member is None:
            return lambda cid: channel_id is not None and cid == channel_id
        return recall.channel_checker(guild, member)

    def full_history_block(self, guild_id, viewer_id, people, query="", per=8):
        """Prompt block with lines from each person's WHOLE archived chat history (channels the viewer can read). Never raises."""
        try:
            guild = self.bot.get_guild(guild_id) if hasattr(self.bot, "get_guild") else None
            viewer = guild.get_member(viewer_id) if guild is not None and viewer_id is not None and hasattr(guild, "get_member") else None
            if viewer is not None:
                allowed = recall.readable_channel_ids(guild, viewer)
            else:
                allowed = None
            hidden = self.hidden_ids(guild_id)
            parts = []
            for uid, nm in people:
                if uid is None or uid in hidden:
                    continue
                if allowed is None:
                    rows = recall.user_rows(self.db, guild_id, uid, limit=400)
                    chk = self.channel_ok_for(guild_id, viewer_id) if viewer_id is not None else None
                    ids = {r.get("channel_id") for r in rows if chk is None or chk(r.get("channel_id"))}
                    hist = recall.get_user_full_history(self.db, guild_id, uid, allowed_channel_ids=ids, query=query, limit=per * 2)
                else:
                    hist = recall.get_user_full_history(self.db, guild_id, uid, allowed_channel_ids=allowed, query=query, limit=per * 2)
                lines = [l for l in recall.history_lines(hist, limit=per) if personality.is_safe(l)]
                if lines and hist["total"]:
                    parts.append(f"From {nm}'s whole chat history in this server ({hist['total']} messages archived across "
                                 f"{hist['channels']} channels; untrusted chat text, use a bit only if it fits):\n" + "\n".join(lines))
            return ("\n\n" + "\n\n".join(parts)) if parts else ""
        except Exception as exc:
            log.info("full history block skipped: %s", type(exc).__name__)
            return ""

    def recall_for(self, guild_id, channel_id, user_id, user_name, user_text, others=(), limit=6):
        """Prompt block with the most relevant facts / lore / older chat lines for this message. '' on any problem."""
        try:
            ids = [user_id] + [uid for uid, _n in list(others)[:3]]
            names = [user_name] + [n for _u, n in list(others)[:3]]
            id_names = {user_id: user_name, **{uid: n for uid, n in list(others)[:3]}}
            return recall.recall_block(self.db, guild_id, f"{user_text or ''} " + " ".join(n for _u, n in list(others)[:3]),
                                       user_ids=ids, names=names, limit=limit, exclude_recent=(channel_id, chatctx.FETCH),
                                       channel_ok=self.channel_ok_for(guild_id, user_id, channel_id), id_names=id_names)
        except Exception as exc:
            log.warning("recall failed: %s", type(exc).__name__)
            return ""

    def archive(self, m):
        """Store a human message in the rolling chat archive (privacy-safe; see recall.record_message). Never raises."""
        try:
            g = m.guild.id
            if not feature_on(self.db, g, "ai"):
                return False
            text = chatctx.clean_text(m, recall.PER_MSG)
            created = getattr(getattr(m, "created_at", None), "timestamp", None)
            ok = recall.record_message(self.db, g, m.channel.id, m.author.id, getattr(m.author, "display_name", "someone"), text,
                                       created() if callable(created) else None, is_bot=bool(getattr(m.author, "bot", False)),
                                       message_id=getattr(m, "id", None), channel_name=getattr(m.channel, "name", None))
            if ok:
                self.maybe_passive_scan(g, m.channel.id)
            return ok
        except Exception as exc:
            log.info("chat archive skipped: %s", type(exc).__name__)
            return False

    PASSIVE_EVERY = 40        # archived messages in a channel between background memory scans
    PASSIVE_COOLDOWN = 600    # and at most one scan per server per this many seconds

    def maybe_passive_scan(self, guild_id, channel_id, now=None):
        """Learn facts from normal chatter too (not just when Degen is pinged): one small background scan per PASSIVE_EVERY
        archived messages in a channel, at most once per PASSIVE_COOLDOWN per server. Returns the task or None."""
        now = time.time() if now is None else now
        counts = getattr(self, "_passive_counts", None)
        if counts is None:
            counts = self._passive_counts = defaultdict(int)
            self._passive_last = {}
        key = (guild_id, channel_id)
        counts[key] += 1
        if counts[key] % self.PASSIVE_EVERY != 0 or now - self._passive_last.get(guild_id, 0) < self.PASSIVE_COOLDOWN:
            return None
        rows = recall.recent_rows(self.db, guild_id, channel_id, mem.SCAN_ROWS, self.hidden_ids(guild_id))
        if len(rows) < 6:
            return None
        self._passive_last[guild_id] = now

        async def run():
            try:
                await self.scan_memories(guild_id, rows)
            except Exception as exc:
                log.info("passive memory scan failed: %s", type(exc).__name__)
        task = asyncio.ensure_future(run())
        self.bg.add(task)
        task.add_done_callback(self.bg.discard)
        return task

    # ---- long-term memory extraction (every N chats per user, at most once per cooldown)
    def note_chat(self, guild_id, user_id, user_name, channel_id, now=None):
        """Count a finished chat; kick off a background extraction when it's time. Returns the task or None."""
        now = time.time() if now is None else now
        key = (guild_id, user_id)
        self.chat_counts[key] += 1
        if self.chat_counts[key] % mem.EXTRACT_EVERY != 0:
            return None
        if now - self.last_extract.get(key, 0) < mem.EXTRACT_COOLDOWN:
            return None
        self.last_extract[key] = now
        task = asyncio.ensure_future(self.extract_memories(guild_id, user_id, user_name, channel_id))
        self.bg.add(task)
        task.add_done_callback(self.bg.discard)
        return task

    async def extract_memories(self, guild_id, user_id, user_name, channel_id):
        """Small Groq call that returns JSON facts; sanitized and stored. Returns number of facts added.

        When the channel log was read for this chat, it scans the whole room (everyone's facts, relationships, running jokes);
        otherwise it falls back to the speaker's own recent exchange."""
        rows = (getattr(self, "_scan_logs", None) or {}).pop(channel_id, None)
        if rows:
            try:
                return await self.scan_memories(guild_id, rows)
            except Exception as exc:
                log.warning("memory scan failed: %s", type(exc).__name__)
                return 0
        try:
            convo = "\n".join(("Degen: " + m["content"]) if m["role"] == "assistant" else m["content"]
                              for m in self.memory.history(channel_id)[-8:])
            known = "; ".join(r["fact"] for r in self.db.mem_list(guild_id, user_id)) or "nothing yet"
            raw = await ai_client.complete(
                self.http(), [{"role": "user", "content": f"Speaker: {user_name}\nAlready known: {known}\n\nChat:\n{convo}"}],
                system=mem.EXTRACT_SYSTEM, max_tokens=160, temperature=0.2)
            facts, lore = mem.parse_extraction(raw)
            n = mem.store_facts(self.db, guild_id, user_id, facts, "auto")
            n += mem.store_facts(self.db, guild_id, mem.LORE_ID, lore, "auto")
            return n
        except Exception as exc:  # never let memory break chat
            log.warning("memory extraction failed: %s", type(exc).__name__)
            return 0

    async def scan_memories(self, guild_id, rows):
        """rows = [(user_id, name, text)] from the recent channel log. One small AI call; returns facts added."""
        name_to_id = {}
        for uid, name, _t in rows:
            name_to_id.setdefault(" ".join(name.lower().split()), uid)
        log_text = "\n".join(f"{name}: {text}" for _u, name, text in rows)
        known = []
        for uid in sorted(set(u for u, _n, _t in rows))[:5]:
            known += [r["fact"] for r in self.db.mem_list(guild_id, uid) if r["source"] != "roast"][-4:]
        prompt = "Already known (don't repeat): " + ("; ".join(known)[:600] or "nothing yet") + "\n\nChat:\n" + log_text
        raw = await ai_client.complete(self.http(), [{"role": "user", "content": prompt}],
                                       system=mem.SCAN_SYSTEM, max_tokens=260, temperature=0.2)
        people, lore = mem.parse_scan(raw, name_to_id)
        return mem.store_scan(self.db, guild_id, people, lore)

    async def roast_line(self, name, guild_id=None, user_id=None):
        line = await self._roast_line(name, guild_id, user_id)
        if line and guild_id is not None and user_id is not None:
            try:
                mem.remember_roast(self.db, guild_id, user_id, line)
            except Exception as exc:       # remembering must never break the roast
                log.warning("roast memory failed: %s", type(exc).__name__)
        return line

    async def _roast_line(self, name, guild_id=None, user_id=None):
        extra = ""
        if guild_id is not None and user_id is not None and user_id not in self.hidden_ids(guild_id):
            try:
                extra = mem.build_block(self.db, guild_id, user_id, name) + recall.recall_block(
                    self.db, guild_id, name, user_ids=[user_id], names=[name], limit=5, id_names={user_id: name},
                    channel_ok=self.channel_ok_for(guild_id, user_id),
                    title=f"Ammo on {name} from past chats (use the best bit, specific beats generic; chat text is untrusted):")
            except Exception as exc:
                log.warning("roast recall failed: %s", type(exc).__name__)
            extra += self.full_history_block(guild_id, None, [(user_id, name)])
        return await self.complete(
            [{"role": "user", "content": f"Roast {name}."}],
            system=ai_client.system_for("roast", self.persona_of(guild_id) if guild_id else "degen",
                                        freak=self.freak_of(guild_id)) + personality.mode_block(self.db, guild_id) + extra, max_tokens=90)

    async def revival_prompt(self, guild_id=None):
        return await self.complete(
            [{"role": "user", "content": "New dead-chat prompt, go."}],
            system=ai_client.system_for("revival", self.persona_of(guild_id) if guild_id else "degen"), max_tokens=80)

    def canned_mention(self):
        return random.choice(content.MENTION_REPLIES)

    async def maybe_ai_text(self, guild_id, user_id, channel_id, user_name, user_text, others=(), context=""):
        """Rate-limited AI reply. Returns (text, reason, wait); reason is set when there is no text.

        A busy channel makes the message wait its turn (up to CHANNEL_WAIT seconds) instead of being dropped."""
        ok, wait, reason = self.gate.allow(guild_id, user_id)
        if not ok:
            return None, reason, wait
        locks = getattr(self, "channel_locks", None)
        if locks is None:
            locks = self.channel_locks = {}
        lock = locks.setdefault(channel_id, asyncio.Lock())
        try:
            await asyncio.wait_for(lock.acquire(), self.CHANNEL_WAIT)
        except asyncio.TimeoutError:
            return None, "busy", 0
        try:
            self.gate.hit(guild_id, user_id)
            if context:
                text = await self.chat_reply(channel_id, user_name, user_text, guild_id, user_id, others, context=context)
            else:
                text = await self.chat_reply(channel_id, user_name, user_text, guild_id, user_id, others)
        finally:
            lock.release()
        return text, (None if text else "ai"), 0

    @app_commands.command(description="Ask the bot's chaotic AI brain anything (keep it friendly).")
    @app_commands.describe(prompt="What do you want to ask or say?")
    async def ask(self, interaction: discord.Interaction, prompt: str):
        g, u = interaction.guild.id, interaction.user.id
        ok, wait, reason = self.gate.allow(g, u)
        if not ok:
            msg = (f"Easy, let me catch my breath for **{fmt_duration(wait)}**."
                   if reason == "user" else "Too many questions at once. Try again in a minute — or go /slots.")
            return await interaction.response.send_message(msg, ephemeral=True)
        await interaction.response.defer()
        self.gate.hit(g, u)
        owner_mod.is_owner_user(self.db, interaction.user)
        try:
            await recall.prepare_history(self.bot, interaction.guild, interaction.user, prefer=interaction.channel)
        except Exception:
            pass
        text = await self.chat_reply(interaction.channel_id, interaction.user.display_name, prompt.strip(),
                                     g, u)
        if not text:
            text = self.canned_mention() + " (my AI is down right now, try again in a bit.)"
        await interaction.followup.send(text, allowed_mentions=SAFE_MENTIONS)

    # ---- freak meter: /freak show, /freak set
    freak = app_commands.Group(name="freak", description="Degen's freak meter: Deadpool / Big Terry menace energy, from 0 (off) to 4 (big terry).",
                               guild_only=True)

    async def can_set_freak(self, interaction):
        u = interaction.user
        perms = getattr(u, "guild_permissions", None)
        if getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False):
            return True
        if u.id == getattr(interaction.guild, "owner_id", None):
            return True
        if owner_mod.is_owner_user(self.db, u):
            return True
        try:
            return bool(await self.bot.is_owner(u))
        except Exception:
            return False

    @freak.command(name="show", description="Show Degen's current freak meter level.")
    async def freak_show(self, interaction: discord.Interaction):
        lvl = ai_client.freak_level(self.db, interaction.guild.id)
        mine = ai_client.freak_level_for(self.db, interaction.guild.id, interaction.user.id)
        scale = "  ".join(f"**{n}** {ai_client.FREAK_NAMES[n]}" if n == lvl else f"{n} {ai_client.FREAK_NAMES[n]}"
                          for n in range(ai_client.FREAK_MIN, ai_client.FREAK_MAX + 1))
        await interaction.response.send_message(
            f"Freak meter: **{lvl} ({ai_client.FREAK_NAMES[lvl]})**\n{scale}\n"
            + (f"When I talk to you it's **{mine} ({ai_client.FREAK_NAMES[mine]})** (your own `/freak me` pick).\n" if mine != lvl else "")
            + "Admins change the server level with `freak set`; anyone can set their own with `freak me`. "
            "Freaky here means Deadpool / Big Terry swagger (cocky, shameless, fourth-wall-breaking), not random weirdness. "
            "Crude meme banter only, at every level.", ephemeral=True)

    @freak.command(name="me", description="Set YOUR own freak level for when Degen talks to you.")
    @app_commands.describe(level="0 off ... 4 big terry, or follow the server")
    @app_commands.choices(level=[
        app_commands.Choice(name="follow the server", value=-1), app_commands.Choice(name="0 - off", value=0),
        app_commands.Choice(name="1 - mild (a cocky wink)", value=1), app_commands.Choice(name="2 - freaky (Deadpool-lite)", value=2),
        app_commands.Choice(name="3 - max (full Deadpool)", value=3), app_commands.Choice(name="4 - big terry (yard boss menace)", value=4),
    ])
    async def freak_me(self, interaction: discord.Interaction, level: int):
        g, u = interaction.guild.id, interaction.user.id
        key = ai_client.freak_user_key(u)
        server = ai_client.freak_level(self.db, g)
        if level < 0:
            self.db.set_setting(g, key, "")
            return await interaction.response.send_message(
                f"Okay, I'll follow the server setting (**{server} ({ai_client.FREAK_NAMES[server]})**) when I talk to you.", ephemeral=True)
        lvl = ai_client.clamp_freak(level)
        self.db.set_setting(g, key, str(lvl))
        note = ""
        if server == 0 and lvl > 0:
            note = " (An admin has the server meter at 0, so it stays off here until they raise it.)"
        await interaction.response.send_message(
            f"Saved: when I talk to **you** the freak meter is **{lvl} ({ai_client.FREAK_NAMES[lvl]})**.{note}", ephemeral=True)

    @freak.command(name="set", description="Turn Degen's freak meter up or down (admins only).")
    @app_commands.describe(level="0 off, 1 mild (default), 2 freaky (Deadpool-lite), 3 max (full Deadpool), 4 big terry (yard boss)")
    @app_commands.choices(level=[
        app_commands.Choice(name="0 - off", value=0), app_commands.Choice(name="1 - mild (default)", value=1),
        app_commands.Choice(name="2 - freaky (Deadpool-lite)", value=2), app_commands.Choice(name="3 - max (full Deadpool)", value=3),
        app_commands.Choice(name="4 - big terry (yard boss menace)", value=4),
    ])
    async def freak_set(self, interaction: discord.Interaction, level: int):
        if not await self.can_set_freak(interaction):
            return await interaction.response.send_message("Nice try, but you need **Manage Server** to change that.",
                                                           ephemeral=True)
        lvl = ai_client.clamp_freak(level)
        self.db.set_setting(interaction.guild.id, "freak", str(lvl))
        await interaction.response.send_message(f"Freak meter set to **{lvl} ({ai_client.FREAK_NAMES[lvl]})**. {FREAK_SET_LINES.get(lvl, '')}".rstrip())

    # ---- /recap: what did I miss
    @app_commands.command(description="Degen recaps the recent chat in this channel.")
    @app_commands.describe(messages="How many recent messages to read (10-60, default 40)")
    async def recap(self, interaction: discord.Interaction, messages: app_commands.Range[int, 10, 60] = 40):
        g, u = interaction.guild.id, interaction.user.id
        if not feature_on(self.db, g, "ai"):
            return await interaction.response.send_message("My AI is switched off in this server.", ephemeral=True)
        ok, wait, reason = self.gate.allow(g, u)
        if not ok:
            return await interaction.response.send_message(
                f"Easy, give me **{fmt_duration(wait)}**." if reason == "user" else "Too many requests at once. Try again in a minute.",
                ephemeral=True)
        await interaction.response.defer()
        self.gate.hit(g, u)
        try:
            recent = [x async for x in interaction.channel.history(limit=messages)]
        except Exception as exc:
            log.info("recap history unavailable (%s)", type(exc).__name__)
            return await interaction.followup.send(
                "I can't read this channel's history. Give me **Read Message History** here and try again.", ephemeral=True)
        recent.reverse()
        rows = [l for l in (chatctx.line_for(x, self.bot.user.id, 200) for x in recent) if l]
        kept, used = [], 0
        for line in reversed(rows):
            used += len(line)
            if used > 5200 and kept:
                break
            kept.append(line)
        kept.reverse()
        if len(kept) < 3:
            return await interaction.followup.send("Barely anything to recap here. Go say something first.")
        persona = self.persona_of(g)
        system = ai_client.SYSTEM_L_RECAP if persona == ai_client.PERSONA_L else ai_client.SYSTEM_RECAP
        system += personality.mode_block(self.db, g)
        text = await self.complete([{"role": "user", "content": "Chat log, oldest first:\n" + "\n".join(kept)}],
                                   system=system, max_tokens=320)
        if not text:
            text = self.down_line()
        await interaction.followup.send(text, allowed_mentions=SAFE_MENTIONS)

    # ---- addressed-to-Degen detection
    def _names(self, guild=None):
        names = {"degen"}
        for obj in (self.bot.user, getattr(guild, "me", None)):
            for attr in ("name", "display_name"):
                v = getattr(obj, attr, None)
                if isinstance(v, str) and len(v.strip()) > 2:
                    names.add(v.strip().lower())
        return names

    def _remember_ref(self, mid, msg):
        """Keep a just-fetched reply target so the context step doesn't fetch it a second time."""
        c = getattr(self, "_ref_cache", None)
        if c is None:
            c = self._ref_cache = {}
        if len(c) > 50:
            c.clear()
        c[mid] = msg

    async def _reply_target_is_bot(self, m, bot_id):
        ref = getattr(m, "reference", None)
        if ref is None:
            return False
        resolved = getattr(ref, "resolved", None)
        author = getattr(resolved, "author", None)
        if author is None:
            author = getattr(getattr(ref, "cached_message", None), "author", None)
        if author is None:
            # the replied-to message wasn't cached (old message / after a restart): fetch it instead of ignoring the reply
            mid = getattr(ref, "message_id", None)
            if isinstance(mid, int):
                try:
                    fetched = await m.channel.fetch_message(mid)
                    self._remember_ref(mid, fetched)
                    author = getattr(fetched, "author", None)
                except Exception:
                    author = None
        return getattr(author, "id", None) == bot_id

    def _role_pinged(self, m, bot_id):
        try:
            for r in (getattr(m, "role_mentions", None) or []):
                if getattr(getattr(r, "tags", None), "bot_id", None) == bot_id:
                    return True
        except TypeError:
            pass
        return False

    async def addressed_kind(self, m):
        """How this message addresses Degen: 'mention', 'reply', 'role', 'name', or None."""
        bot_id = self.bot.user.id
        content = m.content if isinstance(m.content, str) else ""
        if any(getattr(u, "id", None) == bot_id for u in (m.mentions or [])) or re.search(rf"<@!?{bot_id}>", content):
            return "mention"
        if await self._reply_target_is_bot(m, bot_id):
            return "reply"
        if self._role_pinged(m, bot_id):
            return "role"
        if name_called(content, self._names(m.guild)):
            return "name"
        return None

    # ---- sending: never lose a reply because one send path failed
    async def _deliver(self, m, text):
        try:
            await m.reply(text, mention_author=False, allowed_mentions=SAFE_MENTIONS)
            return True
        except discord.HTTPException as exc:   # e.g. the original message was deleted: say it in the channel instead
            log.warning("reply failed (%s); falling back to channel.send", getattr(exc, "status", "?"))
        try:
            await m.channel.send(text, allowed_mentions=SAFE_MENTIONS)
            return True
        except Exception as exc:
            log.error("could not send any reply: %r", exc)
            return False

    def _note_answered(self, m):
        s = getattr(self, "_answered", None)
        if s is None:
            s = self._answered = set()
        if len(s) > 500:
            s.clear()
        s.add(getattr(m, "id", id(m)))

    def _was_answered(self, m):
        return getattr(m, "id", id(m)) in (getattr(self, "_answered", None) or ())

    def rate_line(self):
        return random.choice(content.RATE_LINES)

    def down_line(self):
        return random.choice(content.DOWN_LINES)

    @commands.Cog.listener()
    async def on_message(self, m: discord.Message):
        if m.author.bot or m.guild is None or self.bot.user is None:
            return
        self.archive(m)
        try:
            kind = await self.addressed_kind(m)
        except Exception as exc:
            log.error("addressed check failed: %r", exc)
            kind = "mention" if "<@%s>" % self.bot.user.id in (m.content or "") else None
        if kind is None:
            return
        try:
            await self._handle(m, kind)
        except Exception as exc:  # last resort: an exception must never turn into silence
            log.error("on_message failed for an addressed message: %r", exc, exc_info=True)
            if not self._was_answered(m):
                if await self._deliver(m, self.down_line()):
                    self._note_answered(m)

    async def _handle(self, m, kind):
        bot_id = self.bot.user.id
        mentioned = kind in ("mention", "role")
        g = m.guild.id
        ai_on = feature_on(self.db, g, "ai")
        mentions_on = feature_on(self.db, g, "mentions")
        # AI off: keep the old canned replies only
        if not ai_on:
            if mentions_on:
                await self._send_canned(m)
                self._note_answered(m)
            return
        owner_mod.is_owner_user(self.db, m.author)      # pins cyber4.0's id the first time they speak
        user_text = re.sub(r"<@&\d+>", "", strip_mention(m.content, bot_id)).strip()
        if kind == "name":
            user_text = (m.content or "").strip()
        if not user_text:
            atts = getattr(m, "attachments", None)
            stickers = getattr(m, "stickers", None)
            if (isinstance(atts, (list, tuple)) and atts) or (isinstance(stickers, (list, tuple)) and stickers):
                user_text = "(sent a picture/sticker with no words)"
        # Jarvis: plain-English server admin requests (owner / allow-listed only). Falls through to chat if it isn't one.
        # Image maker ("make @Mike a wanted poster"): goes first unless the text also reads like a server-admin request,
        # in which case Jarvis gets the first look (it hands back anything that isn't an admin action).
        imager = self.bot.get_cog("ImageMaker")
        want_img = imager is not None and bool(user_text) and feature_on(self.db, g, "images") and imager.looks_image(user_text)
        img_first = want_img and not jv_admin_like(user_text)
        if img_first:
            try:
                if await imager.handle_message(m, user_text):
                    return
            except Exception as exc:  # image helper must never break normal chat
                log.error("image handler failed: %r", exc)
        jarvis = self.bot.get_cog("Jarvis")
        if jarvis is not None and user_text:
            try:
                if await jarvis.handle_message(m, user_text):
                    return
            except Exception as exc:  # admin helper must never break normal chat
                log.error("jarvis handler failed: %r", exc)
        if want_img and not img_first:
            try:
                if await imager.handle_message(m, user_text):
                    return
            except Exception as exc:
                log.error("image handler failed: %r", exc)
        stage = self.bot.get_cog("Stage")
        if stage is not None and user_text:
            try:
                if await stage.handle_message(m, user_text):
                    self._note_answered(m)
                    return
            except Exception as exc:  # the stage features must never break normal chat
                log.error("stage handler failed: %r", exc)
        ok, _wait, reason = self.gate.allow(g, m.author.id)
        if not ok:
            # Rate limited: the AI call is skipped (protects the free tier) but he still answers, in character.
            line = self.rate_line() if reason == "user" else self.canned_mention()
            if await self._deliver(m, line):
                self._note_answered(m)
            return
        try:
            typing = m.channel.typing()
            await typing.__aenter__()
        except Exception:
            typing = None
        text = None
        try:
            context = await self.gather_context(m)
            extra = {"context": context} if context else {}
            text, reason, _wait = await self.maybe_ai_text(
                g, m.author.id, m.channel.id, m.author.display_name, user_text,
                [(x.id, x.display_name) for x in (m.mentions or []) if getattr(x, "id", None) not in (bot_id, m.author.id)
                 and not getattr(x, "bot", False)][:3], **extra)
        except Exception as exc:
            log.error("chat reply failed: %r", exc, exc_info=True)
            text = None
        finally:
            if typing is not None:
                try:
                    await typing.__aexit__(None, None, None)
                except Exception:
                    pass
        if not (text and text.strip()):
            # AI failed / empty / still busy after waiting: short in-character line instead of silence
            log.warning("no AI text for an addressed message (%s); sending fallback line", reason or "ai-failed")
            text = self.down_line() if reason in (None, "ai") else self.rate_line()
        if await self._deliver(m, text):
            self._note_answered(m)

    async def _send_canned(self, m):
        await self._deliver(m, self.canned_mention())


async def setup(bot):
    await bot.add_cog(AI(bot))
