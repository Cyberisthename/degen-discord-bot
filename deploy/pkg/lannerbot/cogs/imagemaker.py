"""Image maker: "@Degen make @Mike a wanted poster", /make, /wanted. Rendered locally with Pillow (free)."""
from __future__ import annotations

import asyncio
import io
import logging
import re

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .. import ai as ai_client
from .. import fxgfx, imagegen, imgspec
from ..util import BaseCog, in_thread
from .ai import RateGate

log = logging.getLogger("lannerbot.cog.imagemaker")
NO_MENTIONS = discord.AllowedMentions.none()
TEMPLATE_CHOICES = [app_commands.Choice(name=n, value=n) for n in imagegen.TEMPLATES + fxgfx.EFFECTS]
EFFECT_CHOICES = [app_commands.Choice(name=n, value=n) for n in fxgfx.EFFECTS]
_SELF_WORDS = re.compile(r"\b(me|myself)\b|\bmy\s+(avatar|pfp|pic|picture|profile)\b", re.I)
EFFECT_BLURBS = {
    "banish": "**{n}** has been banished to the shadow realm. (just an image, nobody was kicked)",
    "deathnote": "**{n}** is in the notebook now. (cartoon only)",
}
MAX_AVATAR_BYTES = 4_000_000


def find_member(guild, ref):
    """Plain-name lookup: exact, then starts-with, then contains (case-insensitive)."""
    ref = (ref or "").strip().lstrip("@").casefold()
    if not ref or ref in ("me", "myself", "none", "null", "nobody", "everyone"):
        return None
    members = list(getattr(guild, "members", []) or [])
    if isinstance(getattr(guild, "members", None), dict):
        members = list(guild.members.values())
    names = lambda u: [str(getattr(u, a, "") or "").casefold() for a in ("display_name", "name", "global_name")]
    for test in (lambda n: n == ref, lambda n: n.startswith(ref), lambda n: ref in n):
        for u in members:
            if any(n and test(n) for n in names(u)):
                return u
    return None


class ImageMaker(BaseCog):
    FEATURE = "images"

    def __init__(self, bot):
        super().__init__(bot)
        self.gate = RateGate(user_cd=8, guild_max=10, window=60)
        self.session = None

    async def cog_unload(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    # ------------------------------------------------------------ helpers
    @staticmethod
    def looks_image(text):
        return imgspec.looks_image(text)

    async def avatar_bytes(self, user):
        try:
            asset = user.display_avatar.replace(size=512, format="png")
            data = await asyncio.wait_for(asset.read(), 8)
            return data if data and len(data) <= MAX_AVATAR_BYTES else None
        except Exception as exc:
            log.warning("avatar fetch failed: %s", type(exc).__name__)
            return None

    async def parse(self, text):
        return await ai_client.complete_json(
            self.http(), [{"role": "user", "content": text[:500]}], system=imgspec.system_prompt(), max_tokens=350)

    def bounty_for(self, guild_id, user):
        if getattr(user, "bot", False):
            return None
        try:
            return self.db.balance(guild_id, user.id) + self.db.bounty_total(guild_id, user.id)
        except Exception:
            return None

    async def make(self, guild, author, text, target=None, template=None, mention_users=(), use_llm=True):
        """Build + render. Returns (png_bytes, spec). Never raises for odd input."""
        bot_id = self.bot.user.id if self.bot.user else None
        users = [u for u in mention_users if getattr(u, "id", None) not in (bot_id,)]
        data = await self.parse(imgspec.mentions_to_names(text, users + [author])) if use_llm else None
        ref = str(data.get("target", "")).strip() if isinstance(data, dict) else ""
        who = target
        if who is None and users:
            who = next((u for u in users if u.id != author.id), users[0])
        if who is None and ref:
            who = find_member(guild, ref)
        if who is None and (imgspec.wants_self(text) or ref.lower() == "me"):
            who = author
        tpl_kw, _strong = imgspec.keyword_template(text)
        use_avatar = who is not None
        if who is None:
            who = author
            if (template or (data or {}).get("template") or tpl_kw) == "generic":
                use_avatar = False      # no one named -> plain captioned image, not a random person's face
        spec = imgspec.build_spec(data, text, name=who.display_name, template_hint=template)
        if spec.template == "generic":
            spec.name = who.display_name if use_avatar else ""
        if spec.template == "wanted" and "bounty" not in spec.extras:
            b = self.bounty_for(guild.id, who)
            if b is not None:
                spec.extras["bounty"] = b
        if imgspec.BLOCKED.search(" ".join([spec.title, spec.caption, *spec.lines, spec.name])):
            return None, spec
        av = await self.avatar_bytes(who) if use_avatar or spec.template != "generic" else None
        async with imagegen.render_lock():
            png = await in_thread(lambda: imagegen.to_png(imagegen.render(spec, av, with_avatar=use_avatar)))
        return png, spec

    # ------------------------------------------------------------ avatar effects (goth, banish, death note ...): image jokes only
    def effect_target(self, guild, author, text, mentions):
        """Who an effect is aimed at: a mentioned member, 'me', or a member named outright. None = nobody (then it's just chat)."""
        bot_id = self.bot.user.id if self.bot.user else None
        users = [u for u in mentions if getattr(u, "id", None) != bot_id and not getattr(u, "bot", False)]
        if users:
            return next((u for u in users if u.id != author.id), users[0])
        if bot_id is not None and any(getattr(u, "id", None) == bot_id for u in mentions) and re.search(
                r"\b(degen|you|yourself)\b", text or "", re.I) and not _SELF_WORDS.search(text or ""):
            return self.bot.user                       # aimed at Degen himself: handled as an uno reverse
        if _SELF_WORDS.search(text or ""):
            return author
        for word in re.findall(r"[A-Za-z0-9_.]{3,32}", text or ""):
            u = find_member(guild, word)
            if u is not None and any(str(getattr(u, a, "") or "").casefold() == word.casefold()
                                     for a in ("display_name", "name", "global_name")):
                return u
        return None

    async def make_effect(self, guild, author, who, effect):
        """Render an effect on someone's avatar. Returns (bytes, filename, caption_text). Never kicks/bans/times anyone out."""
        uno = bool(self.bot.user and getattr(who, "id", None) == self.bot.user.id)
        if uno:
            who = author
        name = who.display_name
        av = await self.avatar_bytes(who)
        async with imagegen.render_lock():
            if effect in fxgfx.ANIMATED:
                def work():
                    g = fxgfx.render_gif(effect, av, name)
                    if len(g) > fxgfx.MAX_GIF_BYTES:
                        return fxgfx.final_frame_png(effect, av, name), "png"
                    return g, "gif"
                data, ext = await in_thread(work)
            else:
                data = await in_thread(lambda: imagegen.to_png(fxgfx.render_static(effect, av, name)))
                ext = "png"
        text = EFFECT_BLURBS.get(effect, "").format(n=discord.utils.escape_markdown(name))
        if uno:
            text = ("nice try. uno reverse. " + text).strip()
        return data, f"degen_{effect}.{ext}", text

    async def _reply(self, m, **kw):
        try:
            return await m.reply(mention_author=False, allowed_mentions=NO_MENTIONS, **kw)
        except discord.HTTPException:
            try:
                return await m.channel.send(allowed_mentions=NO_MENTIONS, **kw)
            except discord.HTTPException:
                return None

    # ------------------------------------------------------------ @mention entry point (called by the AI cog)
    async def handle_message(self, m, text):
        """True if this was an image request (done or politely refused)."""
        g = m.guild
        if g is None or not text or not imgspec.looks_image(text):
            return False
        effect = imgspec.detect_effect(text)
        who = self.effect_target(g, m.author, imgspec.mentions_to_names(text, []), list(m.mentions or [])) if effect else None
        if effect and who is None:
            return False          # "what is goth music": no target, so it's just chat
        ok, wait, _reason = self.gate.allow(g.id, m.author.id)
        if not ok:
            return False          # fall through to normal chat handling / canned reply
        self.gate.hit(g.id, m.author.id)
        try:
            typing = m.channel.typing()
            await typing.__aenter__()
        except Exception:
            typing = None
        fx_result = None
        try:
            if effect:
                fx_result = await self.make_effect(g, m.author, who, effect)
                png, spec = True, None
            else:
                png, spec = await self.make(g, m.author, text, mention_users=list(m.mentions or []))
        except Exception as exc:
            log.error("image make failed: %r", exc)
            png, spec = False, None
        finally:
            if typing is not None:
                try:
                    await typing.__aexit__(None, None, None)
                except Exception:
                    pass
        if fx_result is not None:
            data, fname, note = fx_result
            await self._reply(m, content=note or None, file=discord.File(io.BytesIO(data), filename=fname))
        elif png is None:
            await self._reply(m, content="nah, i'm not making that one.")
        elif png is False:
            await self._reply(m, content="my art skills crashed on that one. try again?")
        else:
            await self._reply(m, file=discord.File(io.BytesIO(png), filename=f"degen_{spec.template}.png"))
        return True

    # ------------------------------------------------------------ slash commands
    async def _slash(self, interaction, text, user=None, template=None, use_llm=True):
        g, u = interaction.guild.id, interaction.user.id
        ok, wait, _r = self.gate.allow(g, u)
        if not ok:
            return await interaction.response.send_message(
                f"Easy, my paintbrush needs **{int(wait) + 1}s** to dry.", ephemeral=True)
        self.gate.hit(g, u)
        await interaction.response.defer()
        try:
            png, spec = await self.make(interaction.guild, interaction.user, text, target=user, template=template,
                                        use_llm=use_llm)
        except Exception as exc:
            log.error("image make failed: %r", exc)
            return await interaction.followup.send("My art skills crashed on that one. Try again?", ephemeral=True)
        if png is None:
            return await interaction.followup.send("Nah, I'm not making that one.", ephemeral=True)
        await interaction.followup.send(file=discord.File(io.BytesIO(png), filename=f"degen_{spec.template}.png"),
                                        allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="make", description="Describe an image in plain English and Degen draws it (poster, card, meme...).")
    @app_commands.describe(prompt="e.g. 'wanted poster for stealing snacks', 'breaking news: chat is dead'",
                           user="Whose avatar to use (default: you)", style="Force a template (optional)")
    @app_commands.choices(style=TEMPLATE_CHOICES)
    async def make_cmd(self, interaction: discord.Interaction, prompt: str, user: discord.Member | None = None,
                       style: str | None = None):
        text = prompt.strip()[:400]
        effect = style if style in fxgfx.EFFECTS else (imgspec.detect_effect(text) if user is not None else None)
        if effect:
            return await self._slash_effect(interaction, effect, user or interaction.user)
        if style and not imgspec.looks_image(text):
            text = f"{style} {text}"
        await self._slash(interaction, text, user=user, template=style)

    async def _slash_effect(self, interaction, effect, who):
        g, u = interaction.guild.id, interaction.user.id
        ok, wait, _r = self.gate.allow(g, u)
        if not ok:
            return await interaction.response.send_message(f"Easy, my paintbrush needs **{int(wait) + 1}s** to dry.", ephemeral=True)
        self.gate.hit(g, u)
        await interaction.response.defer()
        try:
            data, fname, note = await self.make_effect(interaction.guild, interaction.user, who, effect)
        except Exception as exc:
            log.error("effect failed: %r", exc)
            return await interaction.followup.send("My art skills crashed on that one. Try again?", ephemeral=True)
        await interaction.followup.send(content=note or None, file=discord.File(io.BytesIO(data), filename=fname),
                                        allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="fx", description="Avatar effects: goth, banish, death note, jail, king, freeze, burn, ascend (image jokes).")
    @app_commands.describe(effect="Which effect", user="Whose avatar (default: you)")
    @app_commands.choices(effect=EFFECT_CHOICES)
    async def fx_cmd(self, interaction: discord.Interaction, effect: str, user: discord.Member | None = None):
        await self._slash_effect(interaction, effect, user or interaction.user)

    @app_commands.command(description="Make someone a WANTED poster. The reward is their real coin balance.")
    @app_commands.describe(user="Who is wanted (default: you)", crime="What did they do?")
    async def wanted(self, interaction: discord.Interaction, user: discord.Member | None = None,
                     crime: str | None = None):
        who = user or interaction.user
        await self._slash(interaction, f"wanted poster for {(crime or 'being suspiciously cool').strip()[:120]}",
                          user=who, template="wanted", use_llm=False)


async def setup(bot):
    await bot.add_cog(ImageMaker(bot))
