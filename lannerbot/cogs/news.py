"""Degen News Network (DNN): the Degen Gazette grown into an AI news broadcast. /news broadcast|desk|tip|schedule.

It reads the news wire (court verdicts, chaos events, scenarios, tips), recent achievements, the richest players, server lore and the
recent chat, and turns it into a TV-style broadcast with desks (Court Report, Drama Desk, Achievements, Community Events, Weather).
The daily Gazette (stage cog) still prints its front page; with /news schedule on, the daily edition also airs a DNN broadcast.
All stories are fictionalized comedy.
"""
from __future__ import annotations

import io
import logging
import time

import discord
from discord import app_commands

from .. import chatctx
from .. import featuredb as fdb
from .. import personality as P
from ..util import BaseCog, coins, embed, BLUE, RED

log = logging.getLogger("lannerbot.cog.news")
NO_PINGS = discord.AllowedMentions.none()
WIRE_HOURS = 48
DESKS = ("Court Report", "Drama Desk", "Achievements", "Community Events", "Weather")

DNN_ROLE = (
    "You are DAN DEGEN, lead anchor of the Degen News Network (DNN), a joke TV news broadcast about this Discord server. Write tonight's "
    "broadcast from the material given. Return ONLY JSON: {\"headline\":\"<=70 chars\",\"segments\":[{\"desk\":\"Court Report|Drama Desk|"
    "Achievements|Community Events|Weather\",\"script\":\"<=280 chars\"}] (3-5 segments, only desks with material, Weather is always a funny "
    "vibe forecast), \"signoff\":\"<=120 chars\"}. Dramatic TV voice, exaggerate for comedy, but only build on the facts given (never invent "
    "real accusations), use names exactly as written, nothing private, no slurs, nothing sexual."
)


def ach_name(key):
    try:
        from .. import games
        a = games.ACHIEVEMENTS.get(key)
        return f"{a[0]} {a[1]}" if a else key
    except Exception:
        return key


class News(BaseCog):
    FEATURE = "ai"

    def material(self, guild, lines):
        g = guild.id
        since = time.time() - WIRE_HOURS * 3600
        wire = fdb.news_recent(self.db, g, 12, since)
        name = lambda uid: getattr(guild.get_member(uid), "display_name", None) or "someone"
        parts = []
        court = [w["text"] for w in wire if w["kind"] == "court"]
        events = [w["text"] for w in wire if w["kind"] in ("event", "tip")]
        if court:
            parts.append("COURT WIRE: " + " | ".join(court[:5]))
        if events:
            parts.append("EVENTS / TIPS: " + " | ".join(events[:5]))
        achs = fdb.recent_achievements(self.db, g, since)
        if achs:
            parts.append("ACHIEVEMENTS UNLOCKED: " + "; ".join(f"{name(a['user_id'])} got {ach_name(a['key'])}" for a in achs[:6]))
        try:
            rich = self.db.top(g, "coins", 3)
            if rich:
                parts.append("RICHEST (fake coins): " + ", ".join(f"{name(r['user_id'])} {coins(r['coins'])}" for r in rich))
        except Exception:
            pass
        lore = [r["text"] for r in fdb.lore_list(self.db, g, 3)]
        if lore:
            parts.append("SERVER LORE: " + "; ".join(lore))
        if lines:
            parts.append("RECENT CHAT (drama source):\n" + "\n".join(lines[-30:]))
        return "\n".join(parts), wire, achs

    async def build(self, channel):
        guild = channel.guild
        try:
            msgs = [x async for x in channel.history(limit=40)]
            msgs.reverse()
            lines = [l for l in (chatctx.line_for(x, self.bot.user.id, 200) for x in msgs) if l]
        except Exception:
            lines = []
        text, wire, achs = self.material(guild, lines)
        data = await P.gen_json(self.bot, P.base_system(self.db, guild.id, DNN_ROLE, "fakenews"), text or "Slow news day. Nothing happened.", 700)
        return self.clean(data, wire, achs, guild)

    def clean(self, data, wire, achs, guild):
        d = data if isinstance(data, dict) else {}
        segs = []
        for sg in (d.get("segments") if isinstance(d.get("segments"), list) else [])[:5]:
            if isinstance(sg, dict):
                desk = sg.get("desk") if sg.get("desk") in DESKS else "Drama Desk"
                script = P.s(sg.get("script"), 300)
                if script:
                    segs.append((desk, script))
        if not segs:     # no AI: read the wire straight
            for w in wire[:3]:
                segs.append(("Court Report" if w["kind"] == "court" else "Community Events", P.s(w["text"], 300, "Something happened. Probably.")))
            for a in achs[:2]:
                who = getattr(guild.get_member(a["user_id"]), "display_name", "someone")
                segs.append(("Achievements", f"{who} unlocked {ach_name(a['key'])}. The crowd goes mild."))
            segs.append(("Weather", "Mostly sarcasm with scattered arguments. Bring an umbrella for the hot takes."))
        return {"headline": P.s(d.get("headline"), 80, "DNN TONIGHT: THE SERVER IS STILL HERE"), "segments": segs,
                "signoff": P.s(d.get("signoff"), 130, "I'm Dan Degen. Stay degenerate.")}

    async def broadcast(self, channel, interaction=None):
        b = await self.build(channel)
        stage = self.bot.get_cog("Stage")
        intro = f"Good evening, I'm Dan Degen, and this is the Degen News Network. Tonight's top story: {b['headline']}."
        if stage is not None and interaction is None:
            try:
                await stage.post_as(channel, "anchor", intro)
            except Exception:
                pass
        e = embed(f"📺 DNN · {b['headline']}"[:250], "", RED)
        e.description = "\n".join(f"**{desk}:** {script}" for desk, script in b["segments"])[:4000]
        e.set_footer(text=b["signoff"][:200] + " · All stories are fictionalized comedy.")
        if interaction is not None:
            await interaction.followup.send(content=f"🎙️ {intro}", embed=e, allowed_mentions=NO_PINGS)
        else:
            try:
                await channel.send(embed=e, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                return None
        return b

    news = app_commands.Group(name="news", description="Degen News Network: AI broadcasts about the server (evolved from the Gazette).", guild_only=True)

    @news.command(name="broadcast", description="Air a Degen News Network broadcast about the server right now.")
    @app_commands.describe(front_page="Also print the Degen Gazette front page image")
    async def broadcast_cmd(self, interaction: discord.Interaction, front_page: bool = False):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        await self.broadcast(interaction.channel, interaction)
        stage = self.bot.get_cog("Stage")
        if front_page and stage is not None:
            try:
                png, info = await stage.make_gazette(interaction.channel)
                if png is not None:
                    await interaction.followup.send(file=discord.File(io.BytesIO(png), filename="degen_gazette.png"))
            except Exception as exc:
                log.warning("gazette with broadcast failed: %r", exc)

    @news.command(name="desk", description="The DNN news wire: recent verdicts, events and tips.")
    async def desk(self, interaction: discord.Interaction):
        rows = fdb.news_recent(self.db, interaction.guild.id, 15)
        icon = {"court": "⚖️", "event": "🌋", "tip": "📨"}
        await interaction.response.send_message(embed=embed("🗞️ DNN news wire", "\n".join(f"{icon.get(r['kind'], '•')} {r['text'][:180]}" for r in rows)
                                                            or "The wire is quiet. Go make some news.", BLUE), allowed_mentions=NO_PINGS)

    @news.command(name="tip", description="Send DNN a news tip (keep it fun, nothing private).")
    async def tip(self, interaction: discord.Interaction, tip: app_commands.Range[str, 5, 200]):
        t = P.s(tip, 200)
        if not t:
            return await interaction.response.send_message("DNN can't run that (no private info, slurs or sexual stuff).", ephemeral=True)
        fdb.news_add(self.db, interaction.guild.id, "tip", f"Tip from {interaction.user.display_name}: {t}", interaction.user.id)
        await interaction.response.send_message("📨 Tip received. Our reporters are on it (they're raccoons).", ephemeral=True)

    @news.command(name="schedule", description="(Admin) Make the daily Gazette also air a DNN broadcast (set the time with /gazette).")
    @app_commands.choices(action=[app_commands.Choice(name=x, value=x) for x in ("status", "on", "off")])
    async def schedule(self, interaction: discord.Interaction, action: str = "status"):
        g = interaction.guild.id
        perms = getattr(interaction.user, "guild_permissions", None)
        if action != "status":
            if not getattr(perms, "manage_guild", False):
                return await interaction.response.send_message("That needs **Manage Server**.", ephemeral=True)
            self.db.set_setting(g, "dnn_broadcast", "1" if action == "on" else "0")
        on = self.db.get_setting(g, "dnn_broadcast", "0") == "1"
        await interaction.response.send_message(f"Daily DNN broadcast with the Gazette: **{'on' if on else 'off'}**. "
                                                "The daily time/channel comes from /gazette action:schedule.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(News(bot))
