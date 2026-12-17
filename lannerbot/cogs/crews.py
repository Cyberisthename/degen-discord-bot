"""Crews & Weekly Crew Wars: /crew create · join · invite · leave · info · war · quests.

Crew war points come from daily quests (/crew quests), roast battle wins and a small capped trickle for playing games / using AI.
Everything is cosmetic bragging rights plus coins from quests: nobody is ever punished or restricted."""
from __future__ import annotations

import io
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from .. import megadb as mdb
from .. import megagfx
from .. import memory as mem
from .. import personality as P
from ..util import BaseCog, in_thread, embed, GOLD, PURPLE, RED

log = logging.getLogger("lannerbot.crews")

COLORS = {"red": 0xE74C3C, "orange": 0xE67E22, "gold": 0xF1C40F, "green": 0x2ECC71, "teal": 0x1ABC9C, "blue": 0x3498DB,
          "purple": 0x9B59B6, "pink": 0xFF4FA3, "black": 0x23272A, "white": 0xECF0F1}
EMOJI_RE = re.compile(r"^(<a?:\w{2,32}:\d{15,21}>|[^\w\s<>@#:]{1,8})$")
GAME_CMDS = {"blackjack", "slots", "coinflip", "duel", "dice", "crash", "roulette", "mines", "plinko", "hilo", "rps", "tictactoe",
             "trivia", "hangman", "wordle", "horserace", "heist", "russianroulette", "scratch", "emojiguess", "counting", "lottery buy"}
AI_PREFIX = ("ai ", "jarvis", "debate", "scenario", "npc", "meme imagine", "meme transform", "make")
AI_CMDS = {"ask", "roast", "rizz", "cook", "aita", "brainrot", "story", "whatif", "fakenews", "fake_news", "plot_twist", "recap",
           "Roast This", "Freaky Rewrite", "rate", "ship"}
MONEY_CMDS = {"work", "daily", "weekly", "crime", "beg", "rob"}
SOCIAL_PREFIX = ("court", "trial", "confess", "wanted", "ship", "rate", "marry")
WAR_LINES = ["The war room smells like energy drinks and bad decisions.", "Points are points. Morals are optional.",
             "Somewhere, a crew is carrying. Somewhere else, a crew is being carried."]


def parse_color(raw):
    s = str(raw or "").strip().lower().lstrip("#")
    if s in COLORS:
        return COLORS[s]
    if re.fullmatch(r"[0-9a-f]{6}", s):
        return int(s, 16)
    return None


def valid_emoji(raw):
    return bool(EMOJI_RE.match(str(raw or "").strip()))


def clean_crew_name(raw):
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    s = re.sub(r"[@#<>`*_~|]", "", s)
    if not (2 <= len(s) <= 24) or not mem.is_clean(s):
        return None
    return s


def quest_kind_for(qualified_name):
    n = (qualified_name or "").strip()
    if n.startswith("cmd run"):
        return "custom"
    if n in GAME_CMDS:
        return "game"
    if n in AI_CMDS or n.startswith(AI_PREFIX):
        return "ai"
    if n in MONEY_CMDS:
        return "money"
    if n.startswith(SOCIAL_PREFIX):
        return "social"
    return None


def progress_bar(p, goal, width=10):
    fill = round(width * min(p, goal) / goal) if goal else width
    return "▰" * fill + "▱" * (width - fill)


class InviteView(discord.ui.View):
    def __init__(self, cog, guild_id, crew_id, invitee_id, timeout=600):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.crew_id, self.invitee = cog, guild_id, crew_id, invitee_id

    @discord.ui.button(label="Join the crew", emoji="🤝", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.invitee:
            return await interaction.response.send_message("That invite isn't yours. Get your own crew, freeloader.", ephemeral=True)
        res = mdb.crew_join(self.cog.db, self.g, interaction.user.id, self.crew_id)
        crew = mdb.crew_get(self.cog.db, self.g, self.crew_id)
        msg = {"ok": f"🤝 **{interaction.user.display_name}** is now part of **{crew['name'] if crew else 'the crew'}**. Welcome to the family.",
               "already": "You're already in a crew. `/crew leave` first, traitor.",
               "full": "That crew is full.", "missing": "That crew doesn't exist anymore."}[res]
        button.disabled = True
        await interaction.response.edit_message(content=msg, view=self if res != "ok" else None)


class LeaveView(discord.ui.View):
    def __init__(self, cog, guild_id, user_id, timeout=60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.u = cog, guild_id, user_id

    @discord.ui.button(label="Yes, leave", emoji="🚪", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.u:
            return await interaction.response.send_message("Not your button.", ephemeral=True)
        crew, outcome = mdb.crew_leave(self.cog.db, self.g, self.u)
        if crew is None:
            text = "You weren't in a crew."
        else:
            text = {"left": f"🚪 You left **{crew['name']}**. They'll talk about you in the group chat.",
                    "passed": f"🚪 You left **{crew['name']}**. Leadership passed to the next in line. Long live the new boss.",
                    "disbanded": f"💥 **{crew['name']}** disbanded. You were the last one standing."}[outcome]
        await interaction.response.edit_message(content=text, view=None)

    @discord.ui.button(label="Nah, stay", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.u:
            return await interaction.response.send_message("Not your button.", ephemeral=True)
        await interaction.response.edit_message(content="Loyalty. Respect.", view=None)


class RecapView(discord.ui.View):
    def __init__(self, cog, guild, timeout=300):
        super().__init__(timeout=timeout)
        self.cog, self.guild = cog, guild

    @discord.ui.button(label="AI War Recap", emoji="🎙️", style=discord.ButtonStyle.primary)
    async def recap(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.war_recap(interaction)


class Crews(BaseCog):
    crew = app_commands.Group(name="crew", description="Crews & Weekly Crew Wars: team up, run quests, win the week.", guild_only=True)

    # ------------------------------------------------------------ point hooks
    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction, command):
        """Daily quests + a capped trickle of crew war points from normal play. Never raises."""
        try:
            if interaction.guild is None:
                return
            name = getattr(command, "qualified_name", "") or getattr(command, "name", "")
            kind = quest_kind_for(name)
            if kind is None or kind == "custom":   # custom runs are counted by the custom-commands cog itself
                return
            g, u = interaction.guild.id, interaction.user.id
            if kind in ("game", "ai"):
                mdb.activity_points(self.db, g, u, 2)
            finished = mdb.quest_progress(self.db, g, u, kind)
            if finished:
                lines = [f"{q['emoji']} Quest done: **{q['label']}** · +{mdb.QUEST_COINS} coins, +{mdb.QUEST_POINTS} crew pts"
                         for q in finished if q["quest"] != "all"]
                if any(q["quest"] == "all" for q in finished):
                    lines.append(f"🏆 **ALL 3 DAILY QUESTS CLEARED** · +{mdb.ALL_DONE_BONUS} bonus coins")
                await interaction.followup.send("\n".join(lines), ephemeral=True)
        except Exception as exc:
            log.info("quest hook skipped: %s", type(exc).__name__)

    # ------------------------------------------------------------ commands
    @crew.command(name="create", description="Start a crew: name, emoji, color. You become the boss.")
    @app_commands.describe(name="Crew name (2-24 chars)", emoji="Crew emoji", color="red, gold, green, blue, purple, pink... or hex like ff4500",
                           motto="Optional crew motto")
    async def create(self, interaction: discord.Interaction, name: str, emoji: str, color: str | None = "purple",
                     motto: app_commands.Range[str, 0, 60] = ""):
        g, u = interaction.guild.id, interaction.user.id
        nm = clean_crew_name(name)
        if nm is None:
            return await interaction.response.send_message("Crew names are 2-24 characters and have to stay within the hard lines.", ephemeral=True)
        if not valid_emoji(emoji):
            return await interaction.response.send_message("Give me one emoji (normal or a server emoji).", ephemeral=True)
        col = parse_color(color) if color else COLORS["purple"]
        if col is None:
            return await interaction.response.send_message("Color: " + ", ".join(COLORS) + " or a hex like `ff4500`.", ephemeral=True)
        if motto and not mem.is_clean(motto):
            return await interaction.response.send_message("That motto crosses a hard line. Try again.", ephemeral=True)
        if mdb.crew_of(self.db, g, u) is not None:
            return await interaction.response.send_message("You're already in a crew. `/crew leave` first.", ephemeral=True)
        cid = mdb.crew_create(self.db, g, nm, emoji.strip(), col, u)
        if cid is None:
            return await interaction.response.send_message("That name's taken (or this server hit the crew cap).", ephemeral=True)
        if motto:
            mdb._w(self.db, "UPDATE crews SET motto=? WHERE guild_id=? AND id=?", (motto.strip(), g, cid))
        await interaction.response.defer()
        await self.send_info(interaction, mdb.crew_get(self.db, g, cid),
                             headline=f"{emoji.strip()} **{nm}** has been founded by {interaction.user.mention}. Recruit with `/crew invite`.")

    @crew.command(name="join", description="Join a crew by name.")
    async def join(self, interaction: discord.Interaction, name: str):
        g, u = interaction.guild.id, interaction.user.id
        crew = mdb.crew_by_name(self.db, g, name)
        if crew is None:
            return await interaction.response.send_message("No crew by that name. `/crew war` shows them all.", ephemeral=True)
        res = mdb.crew_join(self.db, g, u, crew["id"])
        if res != "ok":
            return await interaction.response.send_message({"already": "You're already in a crew. `/crew leave` first.",
                                                            "full": "That crew is full.", "missing": "That crew is gone."}[res], ephemeral=True)
        await interaction.response.send_message(embed=embed(f"{crew['emoji']} Welcome to {crew['name']}",
            f"{interaction.user.mention} just joined. Every quest you clear now feeds the war machine.", crew["color"]))

    @crew.command(name="invite", description="Invite someone to your crew with a join button.")
    async def invite(self, interaction: discord.Interaction, user: discord.Member):
        g = interaction.guild.id
        crew = mdb.crew_of(self.db, g, interaction.user.id)
        if crew is None:
            return await interaction.response.send_message("You're not in a crew. `/crew create` one first.", ephemeral=True)
        if getattr(user, "bot", False) or user.id == interaction.user.id:
            return await interaction.response.send_message("Invite a real human that isn't you.", ephemeral=True)
        await interaction.response.send_message(
            f"{user.mention}, **{interaction.user.display_name}** wants you in {crew['emoji']} **{crew['name']}**. You in?",
            view=InviteView(self, g, crew["id"], user.id),
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))

    @crew.command(name="leave", description="Leave your crew (asks to confirm).")
    async def leave(self, interaction: discord.Interaction):
        crew = mdb.crew_of(self.db, interaction.guild.id, interaction.user.id)
        if crew is None:
            return await interaction.response.send_message("You're not in a crew.", ephemeral=True)
        await interaction.response.send_message(f"Leave {crew['emoji']} **{crew['name']}**? Your points stay with them.",
                                                view=LeaveView(self, interaction.guild.id, interaction.user.id), ephemeral=True)

    async def send_info(self, interaction, crew, headline=""):
        g = interaction.guild.id
        members = mdb.crew_members(self.db, g, crew["id"])
        pts = mdb.crew_week_points(self.db, g, crew["id"])
        rank = mdb.crew_rank(self.db, g, crew["id"])
        total = mdb.crew_total_points(self.db, g, crew["id"])
        mvps = mdb.crew_mvps(self.db, g, crew["id"])
        e = discord.Embed(title=f"{crew['emoji']} {crew['name']}", color=crew["color"] or PURPLE,
                          description=(headline + "\n\n" if headline else "") + (f"*\"{crew['motto']}\"*\n" if crew.get("motto") else "")
                          + f"👑 Boss: <@{crew['owner_id']}>")
        e.add_field(name="⚔️ This week", value=f"**{pts:,}** pts · rank **#{rank or '-'}**", inline=True)
        e.add_field(name="🏦 All-time", value=f"**{total:,}** pts", inline=True)
        e.add_field(name=f"👥 Members ({len(members)})", value=" ".join(f"<@{m}>" for m in members[:30])[:1024] or "-", inline=False)
        if mvps:
            e.add_field(name="🔥 Week MVPs", value="\n".join(f"<@{u}> · {p:,} pts" for u, p in mvps), inline=False)
        kw = {"embed": e, "allowed_mentions": discord.AllowedMentions.none()}
        try:
            png = await in_thread(megagfx.crew_banner, crew["name"], crew["color"], len(members), pts, rank, crew.get("motto") or "", total)
            kw["file"] = discord.File(io.BytesIO(png), filename="crew_banner.png")
            e.set_image(url="attachment://crew_banner.png")
        except Exception as exc:
            log.warning("crew banner failed: %r", exc)
        await interaction.followup.send(**kw)

    @crew.command(name="info", description="A crew's banner, members, points and rank (yours by default).")
    async def info(self, interaction: discord.Interaction, name: str | None = None):
        g = interaction.guild.id
        crew = mdb.crew_by_name(self.db, g, name) if name else mdb.crew_of(self.db, g, interaction.user.id)
        if crew is None:
            return await interaction.response.send_message("No crew found. `/crew create` one or `/crew join` one.", ephemeral=True)
        await interaction.response.defer()
        await self.send_info(interaction, crew)

    @crew.command(name="war", description="This week's Crew War standings, scoreboard and AI war recap.")
    async def war(self, interaction: discord.Interaction):
        g = interaction.guild.id
        rows = mdb.war_standings(self.db, g)
        if not rows:
            return await interaction.response.send_message(embed=embed("⚔️ No crews yet", "Start the war: `/crew create`.", RED))
        await interaction.response.defer()
        wk = mdb.week_key()
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (c, p) in enumerate(rows[:10]):
            badge = medals[i] if i < 3 else "`#%d`" % (i + 1)
            lines.append(f"{badge} {c['emoji']} **{c['name']}** · {p:,} pts")
        import random as _r
        e = discord.Embed(title=f"⚔️ WEEKLY CREW WAR · {wk}", color=0x8E44AD,
                          description="\n".join(lines) + f"\n\n*{_r.choice(WAR_LINES)}*")
        e.set_footer(text="Earn points: /crew quests, roast battle wins, games & AI commands. Resets every Monday.")
        kw = {"embed": e, "view": RecapView(self, interaction.guild)}
        try:
            png = await in_thread(megagfx.war_board, [(c["name"], c["color"], p) for c, p in rows], wk)
            kw["file"] = discord.File(io.BytesIO(png), filename="crew_war.png")
            e.set_image(url="attachment://crew_war.png")
        except Exception as exc:
            log.warning("war board failed: %r", exc)
        await interaction.followup.send(**kw)

    async def war_recap(self, interaction):
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return
        g = interaction.guild.id
        rows = mdb.war_standings(self.db, g)[:6]
        facts = "; ".join(f"#{i} {c['name']} {p} pts" for i, (c, p) in enumerate(rows, 1)) or "no crews"
        text = await P.gen_text(self.bot, P.base_system(self.db, g, (
            "You're a hype war-correspondent covering this week's Crew War like a sports broadcast with Deadpool / Big Terry swagger. "
            "3-4 punchy sentences: crown the leader, roast the last place crew lovingly, predict a comeback. Only use the standings given."),
            "fun", interaction.user.id), f"Standings: {facts}", max_tokens=260)
        await interaction.followup.send(embed=embed("🎙️ CREW WAR RECAP", text or "The correspondent got lost in the trenches. Try again.", GOLD))

    @crew.command(name="quests", description="Your 3 daily quests: coins + crew war points.")
    async def quests(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        qs = mdb.quests_for(self.db, g, u)
        crew = mdb.crew_of(self.db, g, u)
        lines = []
        for q in qs:
            mark = "✅" if q["done"] else q["emoji"]
            lines.append(f"{mark} **{q['label']}**\n`{progress_bar(q['progress'], q['goal'])}` {q['progress']}/{q['goal']}")
        done = sum(1 for q in qs if q["done"])
        e = discord.Embed(title=f"📜 Daily Quests · {interaction.user.display_name}", description="\n\n".join(lines),
                          color=crew["color"] if crew else GOLD)
        e.add_field(name="Rewards", value=f"+{mdb.QUEST_COINS} coins & +{mdb.QUEST_POINTS} crew pts each · clear all 3 for +{mdb.ALL_DONE_BONUS} bonus",
                    inline=False)
        e.add_field(name="Crew", value=f"{crew['emoji']} {crew['name']}" if crew else "No crew (coins still pay). `/crew join` to feed a war.",
                    inline=False)
        e.set_footer(text=f"{done}/3 done · resets at midnight Eastern")
        await interaction.response.send_message(embed=e)

    async def _crew_ac(self, interaction: discord.Interaction, current: str):
        cur = (current or "").lower()
        try:
            rows = mdb.crew_list(self.db, interaction.guild.id)
        except Exception:
            return []
        return [app_commands.Choice(name=r["name"][:100], value=r["name"]) for r in rows if cur in r["name"].lower()][:25]

    join.autocomplete("name")(_crew_ac)
    info.autocomplete("name")(_crew_ac)


async def setup(bot):
    await bot.add_cog(Crews(bot))
