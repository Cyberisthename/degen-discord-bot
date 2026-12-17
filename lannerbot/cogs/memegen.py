"""/meme: random memes (meme-api), the Pillow meme maker, and the optional AI avatar transform / imagine.

/meme random      a random meme (the old /meme)
/meme make        caption an uploaded image, an image URL, someone's avatar, an Imgflip template or a built-in blank; captions are yours
                  or JARVIS writes them (in the server's personality mode) about the subject you name
/meme transform   turn someone's profile picture into "<prompt>" with free image-to-image (FLUX Kontext Space -> AI Horde -> HF); falls back to a captioned avatar
/meme imagine     free text-to-image (Pollinations -> FLUX Space -> AI Horde -> HF), captioned; falls back to a captioned template
/meme templates   list Imgflip templates
transform + imagine take a style preset (anime, cinematic, comic, gta, oil painting, pixel, deep fried), polish short prompts with a fast
Groq call first (falls back to the raw prompt), and every result gets Reroll / Next style buttons plus a style picker.
Everything SFW: sexual/NSFW requests are refused, captions go through a content guard.
"""
from __future__ import annotations

import io
import logging
import random

import aiohttp
import discord
from discord import app_commands

from .. import chatctx
from .. import content
from .. import featuredb as fdb
from .. import memegen as mg
from .. import personality as P
from ..imagegen import render_lock
from ..util import BaseCog, embed, feature_on, in_thread, GOLD, PURPLE
from .ai import RateGate

log = logging.getLogger("lannerbot.cog.memegen")
NO_PINGS = discord.AllowedMentions.none()

CAPTION_ROLE = (
    "Write a classic two-line meme caption about the subject. Return ONLY JSON {\"top\":\"<=60 chars\",\"bottom\":\"<=60 chars\"}. "
    "Punchy, relatable, internet-meme style, the joke lands on the bottom line. Roast-level is fine, but no slurs, nothing sexual, "
    "nothing about identity (race, religion, gender, sexuality, disability), no real threats, no private info."
)


class Memes(BaseCog):
    def __init__(self, bot):
        super().__init__(bot)
        self.session = None
        self.ai_gate = RateGate(user_cd=45, guild_max=5, window=600)   # protects the free image services

    async def cog_unload(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(headers={"User-Agent": "DegenBot/1.0 (Discord meme maker)"})
        return self.session

    meme = app_commands.Group(name="meme", description="Memes: random ones, a meme maker, and AI avatar transforms.", guild_only=True)

    async def _feature(self, interaction, feature):
        if not feature_on(self.db, interaction.guild.id, feature):
            await interaction.response.send_message(f"The **{feature}** feature is turned off here.", ephemeral=True)
            return False
        return True

    # ------------------------------------------------------------ /meme random (the old /meme)
    @meme.command(name="random", description="Get a random meme.")
    async def random_meme(self, interaction: discord.Interaction):
        if not await self._feature(interaction, "memes"):
            return
        from .fun import fetch_meme
        await interaction.response.defer()
        m = await fetch_meme(self.http())
        if m:
            e = embed(m["title"][:250], None, GOLD)
            e.set_image(url=m["url"])
            if m["link"]:
                e.set_footer(text="via meme-api.com")
            return await interaction.followup.send(embed=e)
        await interaction.followup.send(embed=embed("😂 Meme (offline edition)", random.choice(content.MEME_FALLBACK), GOLD))

    # ------------------------------------------------------------ captions
    async def ai_caption(self, g, subject, user_id):
        data = await P.gen_json(self.bot, P.base_system(self.db, g, CAPTION_ROLE, "fun", user_id), f"Subject: {subject or 'this image'}", 160, 0.95)
        top = (data or {}).get("top") if isinstance(data, dict) else ""
        bottom = (data or {}).get("bottom") if isinstance(data, dict) else ""
        top, bottom = (top if isinstance(top, str) else ""), (bottom if isinstance(bottom, str) else "")
        if (top or bottom) and mg.caption_ok(top) and mg.caption_ok(bottom):
            return top[:80], bottom[:80], True
        return (*mg.fallback_caption(), False)

    async def avatar_bytes(self, member, size=1024):
        """High-res static PNG of the member's server/global avatar (first frame for animated ones)."""
        asset = getattr(member, "display_avatar", None)
        for kw in ({"size": size, "format": "png"}, {"size": size, "static_format": "png"}, {"size": 512}):
            try:
                return await asset.replace(**kw).read()
            except Exception:
                continue
        return None

    async def render(self, img, top, bottom, placement):
        async with render_lock():
            out = await in_thread(lambda: mg.to_bytes(mg.render_meme(img, top, bottom, placement)))
        return out

    # ------------------------------------------------------------ /meme make
    @meme.command(name="make", description="Make a meme: your image/URL/avatar/template + your captions (or JARVIS writes them).")
    @app_commands.describe(top="Top text (leave both empty and JARVIS writes captions)", bottom="Bottom text",
                           image="Upload an image", image_url="Or an https image link", user="Or use someone's avatar",
                           template="Or an Imgflip template name (see /meme templates) or blank-dark/blank-fire/...",
                           subject="What the meme is about (helps JARVIS write captions)", placement="Where the text goes")
    @app_commands.choices(placement=[app_commands.Choice(name=p.replace("_", " "), value=p) for p in mg.PLACEMENTS])
    async def make(self, interaction: discord.Interaction, top: app_commands.Range[str, 0, 120] = "", bottom: app_commands.Range[str, 0, 120] = "",
                   image: discord.Attachment | None = None, image_url: str = "", user: discord.Member | None = None,
                   template: str = "", subject: app_commands.Range[str, 0, 120] = "", placement: str = "top_bottom"):
        if not await self._feature(interaction, "images"):
            return
        if not (mg.caption_ok(top) and mg.caption_ok(bottom) and mg.caption_ok(subject)):
            return await interaction.response.send_message("Can't caption that (no slurs, sexual stuff, threats or private info).", ephemeral=True)
        await interaction.response.defer()
        g = interaction.guild.id
        img, src = await self.pick_image(interaction, image, image_url, user, template)
        if img is None:
            return await interaction.followup.send(src or "I couldn't load that image. Try another one.", ephemeral=True)
        note = ""
        if not top and not bottom:
            ai = self.bot.get_cog("AI")
            ok = ai is not None and feature_on(self.db, g, "ai") and ai.gate.allow(g, interaction.user.id)[0]
            if ok:
                ai.gate.hit(g, interaction.user.id)
                top, bottom, used_ai = await self.ai_caption(g, subject or (user.display_name if user else src), interaction.user.id)
                note = f" · captions by JARVIS ({P.mode_label(P.get_mode(self.db, g))})" if used_ai else " · (AI captions unavailable, classic one used)"
            else:
                top, bottom = mg.fallback_caption()
        data = await self.render(img, top, bottom, placement)
        await interaction.followup.send(content=f"🖼️ Meme from {src}{note}", file=discord.File(io.BytesIO(data), filename="meme.jpg"),
                                        allowed_mentions=NO_PINGS)

    async def pick_image(self, interaction, image, image_url, user, template):
        """(PIL image, source label) or (None, error text)."""
        if image is not None:
            if not (image.content_type or "").startswith("image/") or (image.size or 0) > mg.MAX_DOWNLOAD:
                return None, "Upload a normal image (under 8 MB)."
            try:
                data = await image.read()
            except discord.HTTPException:
                data = None
            return (mg.open_image(data), "your upload") if data else (None, "Couldn't read your upload.")
        if image_url:
            if not mg.safe_url(image_url):
                return None, "Use a public https image link."
            data = await mg.download(self.http(), image_url)
            return (mg.open_image(data), "your link") if data else (None, "Couldn't download that link as an image.")
        if user is not None:
            data = await self.avatar_bytes(user)
            return (mg.open_image(data), f"{user.display_name}'s avatar") if data else (None, "Couldn't grab their avatar.")
        t = (template or "").strip()
        if t.lower() in mg.BUILTIN:
            return mg.builtin_template(t.lower()), f"the {t.lower()} template"
        if t:
            tpls = await mg.imgflip_templates(self.http())
            hit = mg.find_template(tpls, t)
            if hit:
                data = await mg.download(self.http(), hit["url"])
                if data:
                    return mg.open_image(data), f"the '{hit['name']}' template"
            return mg.builtin_template(random.choice(list(mg.BUILTIN))), "a built-in template (couldn't find that one)"
        return mg.builtin_template(random.choice(list(mg.BUILTIN))), "a built-in template"

    @make.autocomplete("template")
    async def template_auto(self, interaction: discord.Interaction, current: str):
        tpls = await mg.imgflip_templates(self.http())
        names = list(mg.BUILTIN) + [t["name"] for t in tpls]
        cur = (current or "").lower()
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names if cur in n.lower()][:25]

    @meme.command(name="templates", description="Classic meme templates you can use with /meme make.")
    async def templates(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        tpls = await mg.imgflip_templates(self.http())
        names = ", ".join(t["name"] for t in tpls[:40]) or "(Imgflip is unreachable right now)"
        await interaction.followup.send(embed=embed("🖼️ Meme templates", f"**Built-in:** {', '.join(mg.BUILTIN)}\n**Imgflip:** {names}"[:4000], PURPLE),
                                        ephemeral=True)

    # ------------------------------------------------------------ AI: avatar transform + imagine (optional, free HF tier)
    def _ai_gate(self, interaction):
        ok, wait, _r = self.ai_gate.allow(interaction.guild.id, interaction.user.id)
        if not ok:
            return f"The AI image machine needs **{int(wait) + 1}s** to cool down (free tier)."
        self.ai_gate.hit(interaction.guild.id, interaction.user.id)
        return None

    # ------------------------------------------------------------ shared generators (slash commands + Reroll / Style buttons)
    async def build_prompt(self, raw, style, kind, cache=None):
        """(prompt for the chain, polished?) — Groq polisher first (cached per style for rerolls), then the style preset text.
        The backends wrap it in mg.safe_prompt, which always ends with 'fully clothed, SFW'."""
        style = mg.normalize_style(style)
        if cache is not None and style in cache:
            return cache[style]
        polished, used = await mg.enhance_prompt(self.http(), raw, style=style, kind=kind)
        if mg.transform_refusal(polished) is not None:
            polished, used = raw, False
        text = polished
        look = mg.style_text(style)
        if look and look.lower() not in text.lower():
            text = f"{text}. {look}"
        out = (text, used)
        if cache is not None:
            cache[style] = out
        return out

    async def make_imagine(self, subject, style="auto", top="", bottom="", seed=None, cache=None):
        """(jpeg bytes, status text, ai_ok)."""
        style = mg.normalize_style(style)
        prompt, polished = await self.build_prompt(subject, style, "new", cache)
        data, backend, trail = await mg.imagine_chain(self.http(), prompt, seed=seed)
        img = mg.open_image(data, side=mg.AI_SIDE) if data else None
        tried = f"; skipped {mg.trail_text(trail)}" if trail and img is not None else ""
        extras = (f" · {mg.style_label(style)}" if style != "auto" else "") + (" · prompt polished by JARVIS" if polished else "")
        note = f"(AI via {mg.BACKEND_LABELS.get(backend, backend)}{tried}{extras})"
        ok = img is not None
        if img is None:
            img = mg.builtin_template(random.choice(list(mg.BUILTIN)))
            note = f"⚠️ AI image unavailable ({mg.trail_text(trail) or mg.reason_text('bad_image')}), so it's on a template"
        else:
            img = await in_thread(lambda: mg.apply_style_post(img, style))
        out = await self.render(img, top, bottom, "top_bottom")
        return out, f"🎨 {discord.utils.escape_markdown(subject)} {note}", ok

    async def make_transform(self, member, prompt, style="auto", caption="", seed=None, cache=None, av=None):
        """(jpeg bytes, status text, ai_ok) or (None, error, False) when the avatar can't be fetched."""
        style = mg.normalize_style(style)
        av = av if av is not None else await self.avatar_bytes(member, 1024)
        if av is None:
            return None, "Couldn't grab their avatar.", False
        p = " ".join(prompt.split())
        want = p if p.lower().startswith("as ") else f"as {p}"
        chain_prompt, polished = await self.build_prompt(want, style, "edit", cache)
        data, backend, trail = await mg.transform_chain(self.http(), av, chain_prompt, seed=seed)
        label = discord.utils.escape_markdown(member.display_name)
        reason = trail[-1][1] if trail else None
        if data is not None:
            img = mg.open_image(data, side=mg.AI_SIDE)
            if img is not None:
                img = await in_thread(lambda: mg.apply_style_post(img, style))
                out = await self.render(img, caption.upper() if caption else "", "", "caption_bar" if caption else "top")
                via = mg.BACKEND_LABELS.get(backend, backend)
                tried = f"; skipped {mg.trail_text(trail)}" if trail else ""
                extras = (f" · {mg.style_label(style)}" if style != "auto" else "") + (" · prompt polished by JARVIS" if polished else "")
                return out, f"✨ **{label}** as {discord.utils.escape_markdown(p)} (AI via {via}{tried}{extras})", True
            reason = "bad_image"
        img = mg.open_image(av)
        out = await self.render(img, caption or f"{member.display_name}", want, "top_bottom")
        why = mg.trail_text(trail) if trail else mg.reason_text(reason)
        return out, f"⚠️ AI transform unavailable ({why}), so here's the classic meme version.", False

    @meme.command(name="transform", description="AI-transform someone's profile picture, e.g. 'as a maid' or 'as a medieval knight' (SFW only).")
    @app_commands.describe(user="Whose avatar", prompt="What to turn them into, e.g. 'a maid', 'a femboy', 'a pirate captain'",
                           caption="Optional caption text on the result", style="Art style (default: auto)")
    @app_commands.choices(style=[app_commands.Choice(name=mg.style_label(k), value=k) for k in mg.STYLE_KEYS])
    async def transform(self, interaction: discord.Interaction, user: discord.Member, prompt: app_commands.Range[str, 2, 120],
                        caption: app_commands.Range[str, 0, 100] = "", style: str = "auto"):
        if not await self._feature(interaction, "images"):
            return
        why = mg.transform_refusal(prompt)
        if why:
            return await interaction.response.send_message(f"🚫 {why}", ephemeral=True)
        if not mg.caption_ok(caption):
            return await interaction.response.send_message("Can't put that caption on it.", ephemeral=True)
        if user.id != interaction.user.id and fdb.is_opted_out(self.db, interaction.guild.id, user.id):
            return await interaction.response.send_message(f"**{user.display_name}** opted out, so their avatar is off-limits.", ephemeral=True)
        err = self._ai_gate(interaction)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        await interaction.response.defer()
        av = await self.avatar_bytes(user, 1024)
        if av is None:
            return await interaction.followup.send("Couldn't grab their avatar.", ephemeral=True)
        view = ImageView(self, "transform", interaction.user.id, prompt=prompt, style=style, caption=caption, member=user)
        out, text, ok = await self.make_transform(user, prompt, style, caption, cache=view.cache, av=av)
        msg = await interaction.followup.send(content=text, file=discord.File(io.BytesIO(out), filename="transform.jpg"),
                                              allowed_mentions=NO_PINGS, view=view, wait=True)
        view.message = msg

    @meme.command(name="imagine", description="AI-generate a meme picture of anything (SFW), captioned. Falls back to a template.")
    @app_commands.describe(subject="What to picture, e.g. 'a raccoon running a casino'", top="Top text (optional)", bottom="Bottom text (optional)",
                           style="Art style (default: auto)")
    @app_commands.choices(style=[app_commands.Choice(name=mg.style_label(k), value=k) for k in mg.STYLE_KEYS])
    async def imagine(self, interaction: discord.Interaction, subject: app_commands.Range[str, 3, 150], top: app_commands.Range[str, 0, 100] = "",
                      bottom: app_commands.Range[str, 0, 100] = "", style: str = "auto"):
        if not await self._feature(interaction, "images"):
            return
        why = mg.transform_refusal(subject)
        if why:
            return await interaction.response.send_message(f"🚫 {why}", ephemeral=True)
        if not (mg.caption_ok(top) and mg.caption_ok(bottom)):
            return await interaction.response.send_message("Can't put that caption on it.", ephemeral=True)
        err = self._ai_gate(interaction)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        await interaction.response.defer()
        g = interaction.guild.id
        subject = chatctx.resolve_mentions(subject, interaction.guild).replace("@", "")
        if not top and not bottom:
            top, bottom, _used = await self.ai_caption(g, subject, interaction.user.id)
        view = ImageView(self, "imagine", interaction.user.id, prompt=subject, style=style, top=top, bottom=bottom)
        out, text, ok = await self.make_imagine(subject, style, top, bottom, cache=view.cache)
        msg = await interaction.followup.send(content=text, file=discord.File(io.BytesIO(out), filename="imagine.jpg"),
                                              allowed_mentions=NO_PINGS, view=view, wait=True)
        view.message = msg


class StyleSelect(discord.ui.Select):
    def __init__(self, view_ref):
        self.view_ref = view_ref
        super().__init__(placeholder="🎨 Switch style…", min_values=1, max_values=1, row=1,
                         options=[discord.SelectOption(label=mg.STYLES[k][0], value=k, emoji=mg.STYLES[k][1]) for k in mg.STYLE_KEYS])

    async def callback(self, interaction: discord.Interaction):
        await self.view_ref.regenerate(interaction, style=self.values[0])


class ImageView(discord.ui.View):
    """🔄 Reroll (new seed, same prompt) + 🎨 style switcher under every /meme imagine and /meme transform result.
    Every click goes through the same free-tier AI image gate as the slash commands; a few remixes per result max."""
    MAX_REMIXES = 6

    def __init__(self, cog, kind, owner_id, *, prompt, style="auto", caption="", top="", bottom="", member=None, timeout=900):
        super().__init__(timeout=timeout)
        self.cog, self.kind, self.owner_id = cog, kind, owner_id
        self.prompt, self.style = prompt, mg.normalize_style(style)
        self.caption, self.top, self.bottom, self.member = caption, top, bottom, member
        self.cache = {}
        self.remixes = 0
        self.message = None
        self.add_item(StyleSelect(self))

    async def regenerate(self, interaction, style=None):
        cog = self.cog
        g = interaction.guild.id if interaction.guild else 0
        if self.remixes >= self.MAX_REMIXES:
            return await interaction.response.send_message("This one's been remixed enough. Run the command again for a fresh one.",
                                                           ephemeral=True)
        if self.kind == "transform" and self.member is not None and self.member.id != interaction.user.id \
                and fdb.is_opted_out(cog.db, g, self.member.id):
            return await interaction.response.send_message("They opted out, so their avatar is off-limits now.", ephemeral=True)
        if not feature_on(cog.db, g, "images"):
            return await interaction.response.send_message("The **images** feature is turned off here.", ephemeral=True)
        ok, wait, _r = cog.ai_gate.allow(g, interaction.user.id)
        if not ok:
            return await interaction.response.send_message(f"The AI image machine needs **{int(wait) + 1}s** to cool down (free tier).",
                                                           ephemeral=True)
        cog.ai_gate.hit(g, interaction.user.id)
        self.remixes += 1
        new_style = mg.normalize_style(style) if style else self.style
        seed = random.randint(1, 2_000_000_000)
        await interaction.response.defer()
        if self.kind == "transform":
            out, text, _ok = await cog.make_transform(self.member, self.prompt, new_style, self.caption, seed=seed, cache=self.cache)
            name = "transform.jpg"
        else:
            out, text, _ok = await cog.make_imagine(self.prompt, new_style, self.top, self.bottom, seed=seed, cache=self.cache)
            name = "imagine.jpg"
        if out is None:
            return await interaction.followup.send(text, ephemeral=True)
        verb = "🔄 Reroll" if not style else f"🎨 Remix ({mg.style_label(new_style)})"
        child = ImageView(cog, self.kind, self.owner_id, prompt=self.prompt, style=new_style, caption=self.caption, top=self.top,
                          bottom=self.bottom, member=self.member)
        child.cache, child.remixes = self.cache, self.remixes
        msg = await interaction.followup.send(content=f"{verb} by {discord.utils.escape_markdown(interaction.user.display_name)} · {text}"[:1900],
                                              file=discord.File(io.BytesIO(out), filename=name), allowed_mentions=NO_PINGS, view=child, wait=True)
        child.message = msg

    @discord.ui.button(label="Reroll", emoji="🔄", style=discord.ButtonStyle.primary, row=0)
    async def reroll(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.regenerate(interaction)

    @discord.ui.button(label="Next style", emoji="🎨", style=discord.ButtonStyle.secondary, row=0)
    async def cycle(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.regenerate(interaction, style=mg.next_style(self.style))

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        try:
            if self.message is not None:
                await self.message.edit(view=self)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(Memes(bot))
