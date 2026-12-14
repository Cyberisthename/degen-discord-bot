"""The grind: weekly, beg, crime, bail, heists, lottery and bounties (fake coins only)."""
import asyncio
import logging
import random
import time
from datetime import datetime

import discord
from discord import app_commands
from discord.ext import tasks

from .. import games
from ..util import (BaseCog, coins, embed, fmt_duration, jail_left, send_to_jail, luck_bonus, TZ,
                    GOLD, GREEN, RED, BLUE, PURPLE, feature_on)

log = logging.getLogger("lannerbot.grind")
WEEKLY_CD = 6.5 * 86400
BEG_CD = 5 * 60
HEIST_WAIT = 45
HEIST_MAX_STAKE = 2000
HEIST_CD = 3600

CRIME_WIN = ["hacked a vending machine", "sold fake sneakers to a guy named Todd", "ran an illegal lemonade stand",
             "stole a garden gnome and ransomed it", "scalped tickets to a school assembly",
             "pickpocketed a mannequin (it had money, somehow)", "ran a pyramid scheme in a group chat",
             "sold your cousin's Xbox without telling him"]
CRIME_FINE = ["tripped the alarm while stealing a Roomba", "got caught by a very fast grandma",
              "left your wallet at the crime scene", "got snitched on by your own group chat"]
BEG_LINES = ["a stranger felt bad for you", "a pigeon dropped a coin (it was a tip)", "your mom Venmo'd you out of pity",
             "someone mistook you for a street performer", "a guy threw a coin and ran"]
BEG_NONE = ["everyone walked past you like you were an NPC.", "a dog looked at you with disappointment.",
            "someone said 'get a job'. rude."]


class Grind(BaseCog):
    def __init__(self, bot):
        super().__init__(bot)
        self.heists = {}  # channel_id -> HeistLobby

    async def cog_load(self):
        self.lottery_ticker.start()

    async def cog_unload(self):
        self.lottery_ticker.cancel()

    # ------------------------------------------------------------ weekly
    @app_commands.command(description="Claim your big weekly payout.")
    async def weekly(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "weekly", WEEKLY_CD)
        if left:
            return await interaction.response.send_message(
                f"Weekly isn't ready. Come back in **{fmt_duration(left)}**.", ephemeral=True)
        last = self.db.cd_get(g, u, "weekly")
        if last and time.time() - last < 14 * 86400:
            streak = self.db.stat_add(g, u, "weekly_streak")
        else:
            self.db.stat_set(g, u, "weekly_streak", 1)
            streak = 1
        reward = games.weekly_reward(streak)
        self.db.cd_set(g, u, "weekly")
        bal = self.db.credit(g, u, reward)
        await interaction.response.send_message(embed=embed(
            "📅 Weekly payout", f"**+{coins(reward)}** (weekly streak **{streak}**)\nBalance: {coins(bal)}", GREEN))

    # ------------------------------------------------------------ beg
    @app_commands.command(description="Beg for spare change. Dignity not included.")
    async def beg(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "beg", BEG_CD)
        if left:
            return await interaction.response.send_message(f"Stop begging for **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "beg")
        amt = games.beg_outcome()
        if not amt:
            return await interaction.response.send_message(f"💀 {random.choice(BEG_NONE)} **+0**")
        bal = self.db.credit(g, u, amt)
        await interaction.response.send_message(f"🙏 {random.choice(BEG_LINES)}. **+{coins(amt)}** (balance {coins(bal)})")

    # ------------------------------------------------------------ crime + jail
    @app_commands.command(description="Commit a (fake) crime for coins. Might land you in jail.")
    async def crime(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        if not feature_on(self.db, g, "rob"):
            return await interaction.response.send_message("Crime is turned off here.", ephemeral=True)
        jl = jail_left(self.db, g, u)
        if jl:
            return await interaction.response.send_message(
                f"⛓️ You're in jail for **{fmt_duration(jl)}**. `/bail` gets you out.", ephemeral=True)
        left = self.db.cd_remaining(g, u, "crime", games.CRIME_COOLDOWN)
        if left:
            return await interaction.response.send_message(
                f"Heat's still on. Lay low for **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "crime")
        self.db.stat_add(g, u, "crimes")
        kind, amt = games.crime_outcome(bonus=luck_bonus(self.db, g, u))
        if kind == "win":
            bal = self.db.credit(g, u, amt)
            return await interaction.response.send_message(embed=embed(
                "🦹 Crime pays", f"You {random.choice(CRIME_WIN)}.\n**+{coins(amt)}** (balance {coins(bal)})", GREEN))
        if kind == "jail":
            send_to_jail(self.db, g, u, games.JAIL_TIME)
            return await interaction.response.send_message(embed=embed(
                "🚔 Busted", f"You got caught and were thrown in jail for **{fmt_duration(games.JAIL_TIME)}**.\n"
                             f"`/bail` ({coins(games.BAIL_COST)}) or `/use jailcard` to get out.", RED))
        paid = min(amt, self.db.balance(g, u))
        self.db.debit(g, u, paid)
        await interaction.response.send_message(embed=embed(
            "🚨 Crime failed", f"You {random.choice(CRIME_FINE)}. Fined **{coins(paid)}**.", RED))

    @app_commands.command(description="Pay bail (or use a jail card) to get out of jail.")
    async def bail(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        jl = jail_left(self.db, g, u)
        if not jl:
            return await interaction.response.send_message("You're not in jail. Yet.", ephemeral=True)
        if self.db.inv_take(g, u, "jailcard"):
            self.db.cd_set(g, u, "jail", 0)
            return await interaction.response.send_message("🃏 Used a Get Out of Jail Free card. You're out.")
        if not self.db.debit(g, u, games.BAIL_COST):
            return await interaction.response.send_message(
                f"Bail is {coins(games.BAIL_COST)} and you're too broke. Do **{fmt_duration(jl)}** like a champ.", ephemeral=True)
        self.db.cd_set(g, u, "jail", 0)
        await interaction.response.send_message(f"💸 Paid **{coins(games.BAIL_COST)}** bail. You're free.")

    # ------------------------------------------------------------ heist
    @app_commands.command(description="Start a multiplayer heist. Others join with a button; more crew = better odds.")
    @app_commands.describe(stake="Coins each crew member puts in (max 2k)")
    async def heist(self, interaction: discord.Interaction, stake: str):
        g, u, ch = interaction.guild.id, interaction.user.id, interaction.channel.id
        if not feature_on(self.db, g, "rob"):
            return await interaction.response.send_message("Heists are turned off here.", ephemeral=True)
        if ch in self.heists:
            return await interaction.response.send_message("There's already a heist planning in this channel.", ephemeral=True)
        if jail_left(self.db, g, u):
            return await interaction.response.send_message("You're in jail. Hard to plan a heist from there.", ephemeral=True)
        left = self.db.cd_remaining(g, u, "heist", HEIST_CD)
        if left:
            return await interaction.response.send_message(f"Lay low for **{fmt_duration(left)}**.", ephemeral=True)
        amt = await self.bet_or_error(interaction, stake, 100)
        if amt is None:
            return
        if amt > HEIST_MAX_STAKE:
            return await interaction.response.send_message(f"Max stake is {coins(HEIST_MAX_STAKE)}.", ephemeral=True)
        lobby = HeistLobby(self, g, amt)
        self.heists[ch] = lobby
        try:
            lobby.add(u)
            await interaction.response.send_message(embed=lobby.embed(), view=lobby)
            lobby.message = await interaction.original_response()
            await asyncio.sleep(HEIST_WAIT)
            await lobby.resolve()
        finally:
            self.heists.pop(ch, None)

    # ------------------------------------------------------------ lottery
    lottery = app_commands.Group(name="lottery", description="Daily lottery (draws 8pm Eastern).", guild_only=True)

    def lottery_pot(self, g):
        return sum(self.db.lottery_tickets(g).values()) * games.LOTTERY_PRICE

    @lottery.command(name="buy", description="Buy lottery tickets (100 coins each).")
    @app_commands.describe(tickets="How many tickets (max 50 per person)")
    async def lottery_buy(self, interaction: discord.Interaction, tickets: app_commands.Range[int, 1, 50] = 1):
        g, u = interaction.guild.id, interaction.user.id
        have = self.db.lottery_tickets(g).get(u, 0)
        if have + tickets > games.LOTTERY_MAX_TICKETS:
            return await interaction.response.send_message(
                f"Max {games.LOTTERY_MAX_TICKETS} tickets each. You have {have}.", ephemeral=True)
        cost = tickets * games.LOTTERY_PRICE
        if not self.db.debit(g, u, cost):
            return await interaction.response.send_message(f"That costs {coins(cost)}. You can't afford it.", ephemeral=True)
        self.db.lottery_add(g, u, tickets)
        if not self.db.get_setting(g, "lottery_channel"):
            self.db.set_setting(g, "lottery_channel", interaction.channel.id)
        await interaction.response.send_message(
            f"🎟️ Bought **{tickets}** ticket(s) for {coins(cost)}. Pot is now **{coins(self.lottery_pot(g))}**. Draw at 8pm Eastern.")

    @lottery.command(name="info", description="See the lottery pot and your tickets.")
    async def lottery_info(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        t = self.db.lottery_tickets(g)
        await interaction.response.send_message(embed=embed(
            "🎟️ Lottery",
            f"Pot: **{coins(self.lottery_pot(g))}**\nTickets sold: **{sum(t.values())}** from {len(t)} player(s)\n"
            f"Your tickets: **{t.get(u, 0)}**\nWinner takes the whole pot, drawn daily at **8pm Eastern**.", GOLD))

    async def run_draw(self, guild, rng=random):
        """Draw the lottery for one guild. Returns (winner_id, pot) or (None, 0)."""
        g = guild.id
        t = self.db.lottery_tickets(g)
        winner, total = games.lottery_pick(t, rng)
        if winner is None:
            return None, 0
        pot = total * games.LOTTERY_PRICE
        self.db.credit(g, winner, pot)
        self.db.lottery_clear(g)
        ch = guild.get_channel(int(self.db.get_setting(g, "lottery_channel", 0) or 0))
        if ch:
            try:
                await ch.send(f"🎟️ **Lottery draw!** <@{winner}> won **{coins(pot)}** "
                              f"({t[winner]}/{total} tickets). Tickets for tomorrow are open: `/lottery buy`.")
            except discord.HTTPException:
                pass
        return winner, pot

    async def lottery_tick(self, now=None):
        now = now or datetime.now(TZ)
        today = now.strftime("%Y-%m-%d")
        if now.hour < 20:
            return
        for guild in list(self.bot.guilds):
            if self.db.kv_get(f"lotdraw:{guild.id}") == today:
                continue
            self.db.kv_set(f"lotdraw:{guild.id}", today)
            await self.run_draw(guild)

    @tasks.loop(minutes=1)
    async def lottery_ticker(self):
        try:
            await self.lottery_tick()
        except Exception:
            log.exception("lottery tick failed")

    @lottery_ticker.before_loop
    async def _before_lottery(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ bounties
    bounty = app_commands.Group(name="bounty", description="Put a price on someone's head (fake coins).", guild_only=True)

    @bounty.command(name="place", description="Put a bounty on someone. The hunter who gets them takes it.")
    @app_commands.describe(user="Target", amount="Coins (min 100)")
    async def bounty_place(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        g, u = interaction.guild.id, interaction.user.id
        if user.bot or user.id == u:
            return await interaction.response.send_message("Pick someone else.", ephemeral=True)
        amt = await self.bet_or_error(interaction, amount, 100)
        if amt is None:
            return
        self.db.debit(g, u, amt)
        self.db.bounty_add(g, user.id, u, amt)
        await interaction.response.send_message(
            f"🎯 {interaction.user.mention} put **{coins(amt)}** on {user.mention}'s head. "
            f"Total bounty: **{coins(self.db.bounty_total(g, user.id))}**. Use `/bounty hunt`.")

    @bounty.command(name="list", description="See the most wanted people in the server.")
    async def bounty_list(self, interaction: discord.Interaction):
        rows = self.db.bounty_list(interaction.guild.id)
        if not rows:
            return await interaction.response.send_message("Nobody's wanted. Boring.", ephemeral=True)
        lines = [f"`{i + 1}.` <@{r['target']}>: **{coins(r['total'])}**" for i, r in enumerate(rows)]
        await interaction.response.send_message(embed=embed("🎯 Most Wanted", "\n".join(lines), RED))

    @bounty.command(name="hunt", description="Hunt someone with a bounty. 40% to catch them, otherwise you pay a fine.")
    async def bounty_hunt(self, interaction: discord.Interaction, user: discord.Member):
        g, u = interaction.guild.id, interaction.user.id
        total = self.db.bounty_total(g, user.id)
        if user.id == u:
            return await interaction.response.send_message("You can't hunt yourself.", ephemeral=True)
        if not total:
            return await interaction.response.send_message(f"{user.display_name} has no bounty.", ephemeral=True)
        if jail_left(self.db, g, u):
            return await interaction.response.send_message("You're in jail. Bounty hunting is on hold.", ephemeral=True)
        left = self.db.cd_remaining(g, u, "hunt", 20 * 60)
        if left:
            return await interaction.response.send_message(f"Reload your gear for **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "hunt")
        if random.random() < 0.40 + luck_bonus(self.db, g, u):
            got = self.db.bounty_claim(g, user.id)
            self.db.credit(g, u, got)
            self.db.stat_add(g, u, "bounties")
            return await interaction.response.send_message(
                f"🎯 {interaction.user.mention} caught {user.mention} and collected **{coins(got)}**!")
        fine = min(self.db.balance(g, u), max(50, total // 10))
        self.db.debit(g, u, fine)
        await interaction.response.send_message(f"💨 {user.mention} slipped away. You paid **{coins(fine)}** in expenses.")


class HeistLobby(discord.ui.View):
    def __init__(self, cog, guild_id, stake):
        super().__init__(timeout=HEIST_WAIT + 30)
        self.cog, self.guild_id, self.stake = cog, guild_id, stake
        self.crew = []
        self.message = None
        self.closed = False

    def add(self, uid):
        """Debit stake and add. Returns False if broke / already in / closed."""
        if self.closed or uid in self.crew or len(self.crew) >= 8:
            return False
        if not self.cog.db.debit(self.guild_id, uid, self.stake):
            return False
        self.crew.append(uid)
        self.cog.db.cd_set(self.guild_id, uid, "heist")
        return True

    def embed(self):
        n = len(self.crew)
        return embed("💼 Heist planning", (
            f"Stake: **{coins(self.stake)}** each · Crew: **{n}**/8 ({', '.join(f'<@{c}>' for c in self.crew)})\n"
            f"Success chance: **{int(games.heist_chance(n) * 100)}%** · Payout: **{games.heist_multiplier(n):.2f}x**\n"
            f"Hit **Join** within {HEIST_WAIT}s. Need at least 2 people. If it fails, everyone goes to jail."), PURPLE)

    @discord.ui.button(label="Join the crew", style=discord.ButtonStyle.danger, emoji="🦹")
    async def join(self, interaction: discord.Interaction, button):
        uid = interaction.user.id
        if jail_left(self.cog.db, self.guild_id, uid):
            return await interaction.response.send_message("You're in jail.", ephemeral=True)
        if uid in self.crew:
            return await interaction.response.send_message("You're already in.", ephemeral=True)
        if not self.add(uid):
            return await interaction.response.send_message(
                f"Can't join (need {coins(self.stake)}, or the crew is full/closed).", ephemeral=True)
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def resolve(self, rng=random):
        self.closed = True
        self.stop()
        db, g, n = self.cog.db, self.guild_id, len(self.crew)
        for c in self.children:
            c.disabled = True
        if n < 2:
            for uid in self.crew:
                db.credit(g, uid, self.stake)
            text = "Nobody joined. Heist cancelled, stake refunded. 😴"
            e = embed("💼 Heist cancelled", text, BLUE)
        elif games.heist_resolve(n, rng):
            pay = int(self.stake * games.heist_multiplier(n))
            for uid in self.crew:
                db.credit(g, uid, pay)
                db.stat_add(g, uid, "heists_won")
                db.record_result(g, uid, pay - self.stake)
            e = embed("💼 Heist SUCCESS", f"The crew ({n}) cracked the vault! Everyone gets **{coins(pay)}**.\n"
                      + " ".join(f"<@{c}>" for c in self.crew), GREEN)
        else:
            for uid in self.crew:
                send_to_jail(db, g, uid, games.JAIL_TIME)
                db.record_result(g, uid, -self.stake)
            e = embed("💼 Heist FAILED", f"The cops showed up. Everyone lost **{coins(self.stake)}** and is in jail "
                      f"for {fmt_duration(games.JAIL_TIME)}.\n" + " ".join(f"<@{c}>" for c in self.crew), RED)
        if self.message is not None:
            try:
                await self.message.edit(embed=e, view=self)
            except discord.HTTPException:
                pass
        return e


async def setup(bot):
    await bot.add_cog(Grind(bot))
