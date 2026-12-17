import logging
import random

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .. import changelog, content, logic
from ..util import BaseCog, embed, feature_on, GOLD, GREEN, RED, BLUE, PURPLE

log = logging.getLogger("lannerbot.fun")
MEME_URL = "https://meme-api.com/gimme"


async def fetch_meme(session):
    """Returns dict(title, url, link) or None. Skips NSFW / spoiler / sketchy-titled memes."""
    for _ in range(3):
        try:
            async with session.get(MEME_URL, timeout=aiohttp.ClientTimeout(total=6)) as r:
                if r.status != 200:
                    continue
                d = await r.json()
            title = d.get("title", "")
            if d.get("nsfw") or d.get("spoiler"):
                continue
            if any(w in title.lower() for w in content.BAD_TITLE_WORDS):
                continue
            url = d.get("url", "")
            if not url.startswith("https://"):
                continue
            return {"title": title, "url": url, "link": d.get("postLink", "")}
        except Exception:
            continue
    return None


class Fun(BaseCog):
    def __init__(self, bot):
        super().__init__(bot)
        self.session = None

    async def cog_unload(self):
        if self.session:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    def _canned_roast(self, user):
        return "🔥 " + random.choice(content.ROASTS).format(t=user.mention)

    @app_commands.command(description="Roast someone (savage but harmless).")
    @app_commands.describe(user="Who is getting cooked (default: you)")
    async def roast(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        if self.bot.user and user.id == self.bot.user.id:
            return await interaction.response.send_message(random.choice(content.ROAST_BOT))
        canned = self._canned_roast(user)
        ai = self.bot.get_cog("AI")
        if ai and feature_on(self.db, interaction.guild.id, "ai"):
            await interaction.response.defer()
            line = await ai.roast_line(user.display_name, guild_id=interaction.guild.id, user_id=user.id)
            if line:
                from ..cogs.ai import SAFE_MENTIONS
                return await interaction.followup.send(
                    f"🔥 {user.mention} {line}", allowed_mentions=SAFE_MENTIONS)
            return await interaction.followup.send(canned)
        await interaction.response.send_message(canned)

    @app_commands.command(name="8ball", description="Ask the magic 8-ball a question.")
    @app_commands.describe(question="Your burning question")
    async def eightball(self, interaction: discord.Interaction, question: str):
        await interaction.response.send_message(embed=embed("🎱 Magic 8-ball", f"**Q:** {question}\n**A:** {random.choice(content.BALL)}", PURPLE))

    @app_commands.command(description="Rate anything out of 10.")
    @app_commands.describe(thing="What should I rate?")
    async def rate(self, interaction: discord.Interaction, thing: str):
        score = logic.stable_percent("rate", thing) // 10
        comment = random.choice(logic.comment_for(content.RATE_COMMENTS, score))
        await interaction.response.send_message(embed=embed("⭐ Rating", f"I rate **{thing}** a **{score}/10**.\n_{comment}_", GOLD))

    @app_commands.command(description="Ship two members and see the compatibility.")
    @app_commands.describe(user1="First person", user2="Second person (default: you)")
    async def ship(self, interaction: discord.Interaction, user1: discord.Member, user2: discord.Member | None = None):
        user2 = user2 or interaction.user
        a, b = sorted([user1.id, user2.id])
        pct = logic.stable_percent("ship", a, b)
        bar = "❤️" * (pct // 10) + "🖤" * (10 - pct // 10)
        name = logic.ship_name(user1.display_name, user2.display_name)
        await interaction.response.send_message(embed=embed(
            f"💘 {user1.display_name} x {user2.display_name}",
            f"Ship name: **{name}**\n{bar} **{pct}%**\n{logic.comment_for(content.SHIP_COMMENTS, pct)}", 0xE91E63))

    @app_commands.command(description="What can Degen do? Command overview.")
    async def help(self, interaction: discord.Interaction):
        e = embed("🦝 Degen", "Server economy, games and chat reviver. Blunt on purpose. All coins are fake.", GOLD)
        e.add_field(name="💰 Economy", value="`/daily` `/weekly` `/work` `/beg` `/crime` `/bail` `/rob` `/heist` `/give` `/balance` "
                    "`/profile` `/achievements` `/leaderboard` `/lottery` `/bounty`", inline=False)
        e.add_field(name="🎰 Gambling", value="`/slots` `/coinflip` `/blackjack` `/roulette` `/dice` `/crash` `/duel` `/mines` `/plinko` "
                    "`/hilo` `/scratch` `/horserace` `/russianroulette` `/rps` `/tictactoe`", inline=False)
        e.add_field(name="📈 Life", value="`/market` `/shop` `/inventory` `/use` `/pet` `/marry` `/divorce`", inline=False)
        e.add_field(name="🎮 Games", value="`/wordle` `/hangman` `/emojiguess` `/counting` `/trivia` `/wouldyourather` `/poll`", inline=False)
        e.add_field(name="🤖 AI", value="`/ask` `/rizz` `/cook` `/story` `/aita` `/debate` `/brainrot` `/fakenews` `/roast` + ping me to chat", inline=False)
        e.add_field(name="🧠 Memory", value="`/memory show` `/memory forget` `/remember` `/recap` `/freak me`", inline=False)
        e.add_field(name="🎬 Stage", value="`/trial` `/gazette` `/fx` `/stage speak|voicemail|sticker|emoji|mystery|event` + right-click a member: "
                    "Degen: Banish, Death Note, Goth, Crown, Put on trial. Ping me: *put @Mike on trial for stealing my fries* (or `/trial user charge`; chat evidence and a real judge ruling), *make the gazette*, *banish @Mike*, "
                    "*have big terry talk*. All jokes, nobody gets punished.", inline=False)
        e.add_field(name="🕴️ Jarvis (owner/allowed only)", value="@mention me: `make a channel called memes`, `give Mike the VIP role`, "
                    "`timeout Jake 10 minutes`, `lock this channel`, `purge 20 messages`", inline=False)
        e.add_field(name="🛠️ Utility", value="`/giveaway` `/confess` `/afk` `/remind` `/snipe` `/editsnipe` `/rank` `/ship` `/rate` `/8ball` `/meme random`", inline=False)
        e.add_field(name="🤖 JARVIS", value="`/jarvis persona|roast|recap|explain|investigate|privacy` `/lore` `/debate me` `/whatif` "
                    "`/plot_twist` `/scenario` `/npc summon` `/chaos event` `/fake_news` `/wildcard` `/news broadcast` `/memory export`", inline=False)
        e.add_field(name="⚖️ Degen Court 2.0", value="`/court file|random|evidence|objection|jury|appeal|record|judge|docket` (joke court: nothing real happens)",
                    inline=False)
        e.add_field(name="🖼️ Memes", value="`/meme random|make|transform|imagine|templates`", inline=False)
        e.set_footer(text="Admins: /setup (persona, jarvis, revival, qotd, confessions, starboard, counting, toggle, status)")
        await interaction.response.send_message(embed=e)

    # /meme moved to cogs/memegen.py as the /meme group (/meme random is the old command)

    @app_commands.command(name="update", description="Everything Degen can do in the new update (tap through the sections).")
    async def update(self, interaction: discord.Interaction):
        view = changelog.UpdateView()
        await interaction.response.send_message(embed=changelog.section_embed("overview"), view=view,
                                                allowed_mentions=discord.AllowedMentions.none())
        try:
            view.message = await interaction.original_response()
        except Exception:
            view.message = None
        return view


async def setup(bot):
    await bot.add_cog(Fun(bot))
