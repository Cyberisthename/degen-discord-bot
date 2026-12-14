import random
import time

import discord
from discord import app_commands

from .. import content, logic
from .. import games as logic_games
from ..util import feature_on, BaseCog, coins, embed, fmt_duration, jail_left, luck_bonus, GOLD, GREEN, RED, BLUE

DAILY_CD = 20 * 3600
WORK_CD = 30 * 60
ROB_CD = 30 * 60


class Economy(BaseCog):
    @app_commands.command(description="Check your coins (or someone else's).")
    @app_commands.describe(user="Whose wallet to peek at")
    async def balance(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        row = self.db.user(interaction.guild.id, user.id)
        e = embed(f"{user.display_name}'s wallet", color=GOLD)
        e.add_field(name="Coins", value=coins(row["coins"]))
        e.add_field(name="Level", value=str(row["level"]))
        e.add_field(name="Daily streak", value=f"{row['streak']} 🔥")
        e.add_field(name="Gambling", value=f"+{row['won']:,} / -{row['lost']:,}")
        await interaction.response.send_message(embed=e)

    @app_commands.command(description="Claim your daily coins. Streaks give bonuses!")
    async def daily(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "daily", DAILY_CD)
        if left:
            return await interaction.response.send_message(
                f"Impatient much? Come back in **{fmt_duration(left)}**.", ephemeral=True)
        row = self.db.user(g, u)
        last = self.db.cd_get(g, u, "daily")
        now = time.time()
        streak = logic.next_streak(last, now, row["streak"])
        reward = logic.daily_reward(streak)
        self.db.set_fields(g, u, streak=streak)
        self.db.cd_set(g, u, "daily", now)
        bal = self.db.credit(g, u, reward)
        msg = f"You claimed **{coins(reward)}**!\nStreak: **{streak}** 🔥 (keep claiming within 48h)"
        if streak % 7 == 0:
            msg += "\n**7-day streak bonus: +500!** Absolute legend."
        msg += f"\nBalance: {coins(bal)}"
        await interaction.response.send_message(embed=embed("Daily reward", msg, GREEN))

    @app_commands.command(description="Do a silly job for coins (every 30 min).")
    async def work(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "work", WORK_CD)
        if left:
            return await interaction.response.send_message(
                f"You're tired. Rest for **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "work")
        if random.random() < 0.08:
            return await interaction.response.send_message(random.choice(content.WORK_FAILS))
        text, lo, hi = random.choice(content.JOBS)
        pay = random.randint(lo, hi)
        pet = self.db.pet_get(g, u)
        if pet:
            lvl = logic_games.pet_level(pet["xp"])
            hungry = time.time() - (pet["fed_ts"] or 0) > logic_games.PET_HUNGRY_AFTER
            pay = int(pay * (1 + logic_games.pet_work_bonus(lvl, hungry)))
        bal = self.db.credit(g, u, pay)
        await interaction.response.send_message(
            embed=embed("Work shift", f"{text}\n\n**+{coins(pay)}** (balance: {coins(bal)})", BLUE))

    @app_commands.command(description="Give some of your coins to someone.")
    @app_commands.describe(user="Who gets the coins", amount="How many (or 'all' / 'half')")
    async def give(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        if user.bot or user.id == interaction.user.id:
            return await interaction.response.send_message(
                "You can't give coins to yourself or a bot. That's just sad.", ephemeral=True)
        amt = await self.bet_or_error(interaction, amount)
        if amt is None:
            return
        if not self.db.transfer(interaction.guild.id, interaction.user.id, user.id, amt):
            return await interaction.response.send_message("Transfer failed (not enough coins).", ephemeral=True)
        await interaction.response.send_message(
            f"{interaction.user.mention} gave **{coins(amt)}** to {user.mention}. What a legend.")

    @app_commands.command(description="See who's rich and who's broke.")
    @app_commands.describe(sort="What to rank by")
    @app_commands.choices(sort=[app_commands.Choice(name="coins", value="coins"),
                                app_commands.Choice(name="level / xp", value="xp"),
                                app_commands.Choice(name="daily streak", value="streak"),
                                app_commands.Choice(name="gambling winnings", value="won"),
                                app_commands.Choice(name="gambling losses (hall of shame)", value="lost"),
                                app_commands.Choice(name="biggest single win", value="bigwin"),
                                app_commands.Choice(name="biggest single loss", value="bigloss"),
                                app_commands.Choice(name="games played", value="games")])
    async def leaderboard(self, interaction: discord.Interaction, sort: str = "coins"):
        g = interaction.guild.id
        if sort in ("bigwin", "bigloss", "games"):
            rows = [(r["user_id"], r["value"]) for r in self.db.top_stat(g, sort, 10)]
        else:
            rows = [(r["user_id"], r) for r in self.db.top(g, sort, 10)]
        if not rows:
            return await interaction.response.send_message("Nobody's here yet. Be the first!")
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (uid, val) in enumerate(rows):
            m = interaction.guild.get_member(uid)
            name = m.display_name if m else f"<@{uid}>"
            if sort == "coins":
                shown = coins(val["coins"])
            elif sort == "xp":
                shown = f"Level {val['level']} ({val['xp']:,} xp)"
            elif sort == "streak":
                shown = f"{val['streak']} 🔥"
            elif sort in ("won", "lost"):
                shown = coins(val[sort])
            else:
                shown = f"{val:,}" if sort == "games" else coins(val)
            lines.append(f"{medals[i] if i < 3 else f'`{i + 1}.`'} **{name}**: {shown}")
        titles = {"coins": "Richest in the server", "xp": "Biggest chat addicts", "streak": "Longest daily streaks",
                  "won": "Biggest winners", "lost": "Hall of shame (most lost)", "bigwin": "Biggest single wins",
                  "bigloss": "Biggest single losses", "games": "Most degenerate (games played)"}
        await interaction.response.send_message(embed=embed(titles[sort], "\n".join(lines)))

    @app_commands.command(description="Try to rob someone. Might get you fined!")
    @app_commands.describe(user="Your victim")
    async def rob(self, interaction: discord.Interaction, user: discord.Member):
        g, u = interaction.guild.id, interaction.user.id
        if not feature_on(self.db, g, "rob"):
            return await interaction.response.send_message("Robbing is turned off here.", ephemeral=True)
        if user.bot or user.id == u:
            return await interaction.response.send_message("Robbing yourself? Even I can't help you.", ephemeral=True)
        jl = jail_left(self.db, g, u)
        if jl:
            return await interaction.response.send_message(
                f"⛓️ You're in jail for **{fmt_duration(jl)}**. `/bail` to get out.", ephemeral=True)
        left = self.db.cd_remaining(g, u, "rob", ROB_CD)
        if left:
            return await interaction.response.send_message(
                f"The cops are still looking for you. Lay low for **{fmt_duration(left)}**.", ephemeral=True)
        mine = self.db.balance(g, u)
        theirs = self.db.balance(g, user.id)
        if mine < 100:
            return await interaction.response.send_message("You need at least 100 coins to afford the getaway car.", ephemeral=True)
        if theirs < 100:
            return await interaction.response.send_message(f"{user.display_name} is too broke to rob. Have some mercy.", ephemeral=True)
        self.db.cd_set(g, u, "rob")
        if self.db.inv_take(g, user.id, "shield"):
            fine = min(mine, 100)
            self.db.transfer(g, u, user.id, fine)
            return await interaction.response.send_message(
                f"🛡️ {user.mention}'s **shield** blocked {interaction.user.mention}'s rob! They got fined **{coins(fine)}**.")
        ok, amt = logic.rob_outcome(mine, theirs, success_chance=0.45 + luck_bonus(self.db, g, u))
        if ok:
            self.db.transfer(g, user.id, u, amt)
            lines = [f"{interaction.user.mention} snuck up on {user.mention} and swiped **{coins(amt)}**!",
                     f"{interaction.user.mention} pulled off a heist on {user.mention} for **{coins(amt)}**. Smooth.",
                     f"{user.mention} blinked and **{coins(amt)}** vanished into {interaction.user.mention}'s pockets."]
            await interaction.response.send_message(random.choice(lines))
        else:
            self.db.transfer(g, u, user.id, amt)
            lines = [f"{interaction.user.mention} tripped over a cat, got caught, and paid {user.mention} **{coins(amt)}** in fines.",
                     f"{interaction.user.mention} got busted by security and had to hand {user.mention} **{coins(amt)}**.",
                     f"The rob failed. {interaction.user.mention} lost **{coins(amt)}** to {user.mention}. Embarrassing."]
            await interaction.response.send_message(random.choice(lines))


async def setup(bot):
    await bot.add_cog(Economy(bot))
