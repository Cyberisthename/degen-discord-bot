"""Jarvis: @mention Degen with a plain-English server admin request and he does it (owner/allow-listed users only)."""
from __future__ import annotations

import logging
import re

import aiohttp
import discord
from discord.ext import commands

from .. import ai as ai_client
from .. import jarvis as jv
from ..util import OwnerView, feature_on
from .ai import RateGate

log = logging.getLogger("lannerbot.cog.jarvis")

NO_MENTIONS = discord.AllowedMentions.none()
CONFIRM_TIMEOUT = 30


_QUESTION = re.compile(r"\?\s*$|^\s*(what|whats|what's|who|whose|when|where|why|how|which|is|are|do|does|did|can|could|"
                       r"should|would|will)\b", re.I)


def _looks_like_question(text):
    return bool(_QUESTION.search(text or ""))


class ConfirmView(OwnerView):
    """Confirm / Cancel buttons that only the requester can press."""

    def __init__(self, user_id, timeout=CONFIRM_TIMEOUT):
        super().__init__(user_id, timeout=timeout)
        self.result = None  # True confirm, False cancel, None timed out

    def _lock(self):
        for child in self.children:
            child.disabled = True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.result = True
        self._lock()
        await interaction.response.edit_message(content="on it...", view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.result = False
        self._lock()
        await interaction.response.edit_message(content="cancelled. nothing happened.", view=self)
        self.stop()

    async def on_timeout(self):
        self.result = None
        self._lock()
        if self.message is not None:
            try:
                await self.message.edit(content="no answer, so i cancelled it. nothing happened.", view=self)
            except discord.HTTPException:
                pass


class Jarvis(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.gate = RateGate(user_cd=3, guild_max=8, window=60)  # Groq's free tier is token-limited
        self.pending = set()
        self.session = None

    async def cog_unload(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    # ---------------------------------------------------------------- who may use it
    async def is_bot_owner(self, user):
        from .. import owner as owner_mod
        if owner_mod.is_owner_user(self.db, user):
            return True
        try:
            return bool(await self.bot.is_owner(user))
        except Exception:
            return False

    async def can_manage(self, user, guild):
        """Who may change Jarvis settings: the server owner or the bot owner."""
        return user.id == getattr(guild, "owner_id", None) or await self.is_bot_owner(user)

    async def is_authorized(self, member, guild):
        if await self.can_manage(member, guild):
            return True
        if member.id in jv.jarvis_users(self.db, guild.id):
            return True
        allowed_roles = jv.jarvis_roles(self.db, guild.id)
        return bool(allowed_roles and any(getattr(r, "id", None) in allowed_roles for r in getattr(member, "roles", [])))

    # ---------------------------------------------------------------- the LLM step
    async def classify(self, text):
        return await ai_client.complete_json(
            self.http(), [{"role": "user", "content": text[:700]}], system=jv.system_prompt())

    async def _say(self, m, text, **kw):
        try:
            return await m.reply(text, mention_author=False, allowed_mentions=NO_MENTIONS, **kw)
        except discord.HTTPException:
            try:
                return await m.channel.send(text, allowed_mentions=NO_MENTIONS, **kw)
            except discord.HTTPException:
                return None

    def _target_finder(self, m):
        async def find(channel, newest_pin):
            if newest_pin:
                try:
                    async for p in channel.pins(limit=1):
                        return p
                    return None
                except TypeError:  # discord.py < 2.6 returned a coroutine
                    pins = await channel.pins()
                    return pins[0] if pins else None
            res = getattr(getattr(m, "reference", None), "resolved", None)
            if isinstance(res, discord.Message):
                return res
            kw = {"before": m} if channel.id == m.channel.id else {}
            async for x in channel.history(limit=5, **kw):
                return x
            return None
        return find

    # ---------------------------------------------------------------- entry point (called by the AI cog)
    async def handle_message(self, m, text):
        """Return True if this message was an admin request that we handled (or refused)."""
        guild = m.guild
        if guild is None or not text or not jv.jarvis_enabled(self.db, guild.id) or not (
                jv.looks_admin(text) or jv.wants_wheel_roles(text)):
            return False
        ok, _wait, _reason = self.gate.allow(guild.id, m.author.id)
        if not ok:
            return False
        self.gate.hit(guild.id, m.author.id)
        persona = ai_client.normalize_persona(self.db.get_setting(guild.id, "persona", ai_client.PERSONA_DEGEN))
        authorized = await self.is_authorized(m.author, guild)
        wheel_roles = jv.wants_wheel_roles(text)
        if wheel_roles and authorized:
            data = {"actions": [{"action": "setup_wheel_roles", "args": {}}]}   # unambiguous: skip the LLM
        else:
            data = await self.classify(text)
        if data is None:
            if authorized:
                await self._say(m, "my brain's offline or rate limited rn, couldn't parse that. try again in a minute."
                                if persona != "l" else "My reasoning is unavailable at the moment. Try again shortly.")
                return True
            return False
        plan = jv.parse_plan(data)
        if not plan:
            # The text looked like an admin request but no action came out. For someone allowed to use Jarvis, say so
            # instead of letting normal chat reply with something like "no."
            if authorized and jv.looks_admin(text) and not _looks_like_question(text):
                await self._say(m, jv.not_understood(persona))
                return True
            return False  # not an admin action: normal chat
        if not authorized:
            await self._say(m, jv.refusal(persona))
            return True
        key = (guild.id, m.author.id)
        if key in self.pending:
            await self._say(m, "finish the last confirmation first.")
            return True
        me = getattr(guild, "me", None)
        if me is None:
            return False
        ctx = jv.Ctx(guild=guild, requester=m.author, me=me, channel=m.channel, message=m, db=self.db,
                     persona=persona, find_target=self._target_finder(m))
        try:
            steps = []
            for spec, raw in plan:
                step = jv.build_step(ctx, spec, raw)
                jv.check_step(ctx, step)
                steps.append(step)
        except jv.JarvisError as exc:
            await self._say(m, str(exc))
            return True
        if any(s.spec.destructive for s in steps):
            self.pending.add(key)
            try:
                return await self._confirm_and_run(m, ctx, steps)
            finally:
                self.pending.discard(key)
        lines, ok = await self._run(ctx, steps)
        await self._say(m, jv.flavor(persona, lines, ok))
        return True

    async def _run(self, ctx, steps):
        lines, ok = [], True
        for s in steps:
            try:
                lines.append(await jv.run_step(ctx, s))
            except jv.JarvisError as exc:
                lines.append(f"couldn't {s.summary.replace('**', '')}: {exc}")
                ok = False
                break
            except Exception as exc:  # never crash the listener
                log.error("jarvis step %s failed: %r", s.spec.name, exc)
                lines.append(f"{s.spec.name} broke on my end")
                ok = False
                break
        return lines, ok

    async def _confirm_and_run(self, m, ctx, steps):
        listing = "\n".join(f"• {s.summary}" for s in steps)
        view = ConfirmView(m.author.id, CONFIRM_TIMEOUT)
        msg = await self._say(m, f"you sure? i'm about to:\n{listing}\n\npress confirm within {CONFIRM_TIMEOUT}s.", view=view)
        if msg is None:
            return True
        view.message = msg
        await view.wait()
        if view.result is not True:
            return True
        try:  # state may have changed while we waited
            for s in steps:
                jv.check_step(ctx, s)
        except jv.JarvisError as exc:
            await self._edit(msg, f"called it off: {exc}")
            return True
        lines, ok = await self._run(ctx, steps)
        await self._edit(msg, jv.flavor(ctx.persona, lines, ok))
        return True

    async def _edit(self, msg, text):
        try:
            await msg.edit(content=text, view=None, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            try:
                await msg.channel.send(text, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Jarvis(bot))
