import asyncio
import random

import discord
from discord import app_commands

from .. import logic
from ..util import BaseCog, OwnerView, coins, embed, GOLD, GREEN, RED, BLUE, PURPLE

ROULETTE_OPTIONS = ["red", "black", "odd", "even", "low", "high"] + [str(i) for i in range(37)]


class Casino(BaseCog):
    FEATURE = "casino"

    def __init__(self, bot):
        super().__init__(bot)
        self.busy = set()  # (guild, user) with a live blackjack / crash game

    def finish(self, g, u, bet, returned):
        """Pay out `returned` coins for a bet that was already debited. Returns net."""
        if returned:
            self.db.credit(g, u, returned)
        net = returned - bet
        self.db.record_result(g, u, net)
        return net

    # ------------------------------------------------------------ slots
    @app_commands.command(description="Spin the slot machine with fake coins.")
    @app_commands.describe(bet="Amount to bet (number, '2k', 'half' or 'all')")
    async def slots(self, interaction: discord.Interaction, bet: str):
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        reels = logic.spin_slots()
        mult = logic.slot_multiplier(reels)
        returned = int(amt * mult)
        await interaction.response.send_message(embed=embed("🎰 Slots", "| 🎰 | 🎰 | 🎰 |\nSpinning...", PURPLE))
        await asyncio.sleep(1.2)
        net = self.finish(g, u, amt, returned)
        if mult >= 25:
            verdict, color = f"**JACKPOT!!! {mult}x** You won **{coins(net)}**!!!", GOLD
        elif mult > 1:
            verdict, color = f"**{mult}x!** You won **{coins(net)}**!", GREEN
        elif mult == 1:
            verdict, color = "Two of a kind. You got your bet back. Boring but alive.", BLUE
        else:
            verdict, color = f"Nothing. You lost **{coins(amt)}**. The machine says thanks.", RED
        e = embed("🎰 Slots", f"| {' | '.join(reels)} |\n\n{verdict}\nBalance: {coins(self.db.balance(g, u))}", color)
        await interaction.edit_original_response(embed=e)

    # ------------------------------------------------------------ coinflip
    @app_commands.command(description="Flip a coin. Double or nothing.")
    @app_commands.describe(bet="Amount to bet", side="Heads or tails")
    @app_commands.choices(side=[app_commands.Choice(name="heads", value="heads"),
                                app_commands.Choice(name="tails", value="tails")])
    async def coinflip(self, interaction: discord.Interaction, bet: str, side: str):
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        result = logic.flip()
        win = result == side
        net = self.finish(g, u, amt, amt * 2 if win else 0)
        text = (f"🪙 It landed **{result}**. You won **{coins(net)}**!" if win
                else f"🪙 It landed **{result}**. You lost **{coins(amt)}**. Skill issue.")
        await interaction.response.send_message(
            embed=embed("Coinflip", f"{text}\nBalance: {coins(self.db.balance(g, u))}", GREEN if win else RED))

    # ------------------------------------------------------------ dice
    @app_commands.command(description="Roll 2 dice against the bot. Higher total wins.")
    @app_commands.describe(bet="Amount to bet")
    async def dice(self, interaction: discord.Interaction, bet: str):
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        mine, theirs = logic.roll_2d6(), logic.roll_2d6()
        ms, ts = sum(mine), sum(theirs)
        if ms > ts:
            net, verdict, color = self.finish(g, u, amt, amt * 2), "You win!", GREEN
        elif ms == ts:
            net, verdict, color = self.finish(g, u, amt, amt), "Tie. Bet returned.", BLUE
        else:
            net, verdict, color = self.finish(g, u, amt, 0), "Bot wins. Sorry not sorry.", RED
        desc = (f"🎲 You: {mine[0]} + {mine[1]} = **{ms}**\n🤖 Bot: {theirs[0]} + {theirs[1]} = **{ts}**\n\n"
                f"{verdict} ({'+' if net > 0 else ''}{net:,} 🪙)\nBalance: {coins(self.db.balance(g, u))}")
        await interaction.response.send_message(embed=embed("Dice duel", desc, color))

    # ------------------------------------------------------------ roulette
    async def roulette_autocomplete(self, interaction, current: str):
        cur = current.lower()
        opts = [o for o in ROULETTE_OPTIONS if cur in o][:25]
        return [app_commands.Choice(name=o, value=o) for o in opts]

    @app_commands.command(description="Roulette: bet on red/black/odd/even/low/high or a number 0-36.")
    @app_commands.describe(bet="Amount to bet", bet_on="red, black, odd, even, low (1-18), high (19-36) or a number 0-36")
    @app_commands.autocomplete(bet_on=roulette_autocomplete)
    async def roulette(self, interaction: discord.Interaction, bet: str, bet_on: str):
        choice = logic.parse_roulette_bet(bet_on)
        if choice is None:
            return await interaction.response.send_message(
                "Bet on `red`, `black`, `odd`, `even`, `low`, `high` or a number 0-36.", ephemeral=True)
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        n = logic.spin_roulette()
        mult = logic.roulette_multiplier(choice, n)
        net = self.finish(g, u, amt, amt * mult)
        color = logic.roulette_color(n)
        emoji = {"red": "🔴", "black": "⚫", "green": "🟢"}[color]
        verdict = f"You won **{coins(net)}**!" if mult else f"You lost **{coins(amt)}**."
        await interaction.response.send_message(embed=embed(
            "🎡 Roulette", f"The ball landed on {emoji} **{n}** ({color}).\nYou bet on **{choice}**. {verdict}\n"
            f"Balance: {coins(self.db.balance(g, u))}", GREEN if mult else RED))

    # ------------------------------------------------------------ blackjack
    @app_commands.command(description="Play blackjack with buttons. Blackjack pays 3:2.")
    @app_commands.describe(bet="Amount to bet")
    async def blackjack(self, interaction: discord.Interaction, bet: str):
        g, u = interaction.guild.id, interaction.user.id
        if (g, u) in self.busy:
            return await interaction.response.send_message("Finish your current game first!", ephemeral=True)
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        game = logic.Blackjack(amt)
        view = BlackjackView(self, interaction.user.id, g, game)
        self.busy.add((g, u))
        await interaction.response.send_message(embed=view.build(), view=view)
        view.message = await interaction.original_response()
        if game.done:  # natural blackjack (either side)
            await view.finalize(None)

    # ------------------------------------------------------------ crash
    @app_commands.command(description="Crash: the multiplier climbs. Cash out before it explodes!")
    @app_commands.describe(bet="Amount to bet")
    async def crash(self, interaction: discord.Interaction, bet: str):
        g, u = interaction.guild.id, interaction.user.id
        if (g, u) in self.busy:
            return await interaction.response.send_message("Finish your current game first!", ephemeral=True)
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        if not self.db.debit(g, u, amt):
            return await interaction.response.send_message("Not enough coins.", ephemeral=True)
        self.busy.add((g, u))
        view = CrashView(interaction.user.id)
        await interaction.response.send_message(
            embed=embed("🚀 Crash", f"Bet: {coins(amt)}\nMultiplier: **1.00x**\nHit **Cash out** before it explodes!", BLUE), view=view)
        try:
            await self.run_crash(interaction, view, g, u, amt)
        finally:
            self.busy.discard((g, u))

    async def run_crash(self, interaction, view, g, u, amt, delay=1.2, rng=random):
        point = logic.crash_point(rng)
        tick, shown = 0, 1.0
        while True:
            tick += 1
            mult = logic.crash_multiplier(tick)
            if mult >= point:
                break
            shown = mult
            await asyncio.sleep(delay)
            if view.cashed:
                break
            try:
                await interaction.edit_original_response(embed=embed(
                    "🚀 Crash", f"Bet: {coins(amt)}\nMultiplier: **{shown:.2f}x**\nPotential: {coins(int(amt * shown))}", BLUE), view=view)
            except discord.HTTPException:
                pass
        view.stop()
        for child in view.children:
            child.disabled = True
        if view.cashed:
            mult = view.cashed_at
            returned = int(amt * mult)
            net = self.finish(g, u, amt, returned)
            e = embed("🚀 Crash: CASHED OUT", f"You got out at **{mult:.2f}x** and won **{coins(net)}**!\n"
                      f"(It would have crashed at {point:.2f}x)\nBalance: {coins(self.db.balance(g, u))}", GREEN)
        else:
            self.finish(g, u, amt, 0)
            e = embed("💥 CRASHED", f"It exploded at **{point:.2f}x**. You lost **{coins(amt)}**.\n"
                      f"Balance: {coins(self.db.balance(g, u))}", RED)
        try:
            await interaction.edit_original_response(embed=e, view=view)
        except discord.HTTPException:
            pass
        return e

    # ------------------------------------------------------------ duel
    @app_commands.command(description="Bet coins against another member. Winner takes all.")
    @app_commands.describe(user="Who you challenge", bet="Amount each side puts in")
    async def duel(self, interaction: discord.Interaction, user: discord.Member, bet: str):
        g = interaction.guild.id
        if user.bot or user.id == interaction.user.id:
            return await interaction.response.send_message("Pick a real opponent that isn't you.", ephemeral=True)
        amt = await self.bet_or_error(interaction, bet)
        if amt is None:
            return
        if self.db.balance(g, user.id) < amt:
            return await interaction.response.send_message(f"{user.display_name} can't afford that bet.", ephemeral=True)
        view = DuelView(self, interaction.user, user, amt)
        await interaction.response.send_message(
            f"⚔️ {user.mention}, **{interaction.user.display_name}** challenges you to a duel for **{coins(amt)}** each! Accept?", view=view)
        view.message = await interaction.original_response()


class BlackjackView(OwnerView):
    def __init__(self, cog, owner_id, guild_id, game):
        super().__init__(owner_id, timeout=120)
        self.cog, self.guild_id, self.game = cog, guild_id, game

    def build(self, final=False):
        g = self.game
        done = g.done or final
        pv, dv = logic.hand_value(g.player), logic.hand_value(g.dealer)
        desc = (f"**Your hand** ({pv}): {logic.show_hand(g.player)}\n"
                f"**Dealer** ({dv if done else '?'}): {logic.show_hand(g.dealer, hide_second=not done)}\n"
                f"Bet: {coins(g.stake)}")
        return embed("🃏 Blackjack", desc, BLUE)

    async def finalize(self, interaction):
        g = self.game
        res, back = g.settle()
        net = self.cog.finish(self.guild_id, self.owner_id, g.stake, back)
        self.cog.busy.discard((self.guild_id, self.owner_id))
        texts = {"blackjack": f"**BLACKJACK!** 3:2 payout, you won **{coins(net)}**!",
                 "win": f"You win **{coins(net)}**!", "push": "Push. Bet returned.",
                 "bust": f"Bust! You lost **{coins(g.stake)}**.", "lose": f"Dealer wins. You lost **{coins(g.stake)}**."}
        color = GREEN if net > 0 else (BLUE if net == 0 else RED)
        e = self.build(final=True)
        e.color = color
        e.description += f"\n\n{texts[res]}\nBalance: {coins(self.cog.db.balance(self.guild_id, self.owner_id))}"
        for c in self.children:
            c.disabled = True
        self.stop()
        if interaction is not None:
            await interaction.response.edit_message(embed=e, view=self)
        elif self.message is not None:
            await self.message.edit(embed=e, view=self)
        return e

    async def after(self, interaction):
        if self.game.done:
            await self.finalize(interaction)
        else:
            await interaction.response.edit_message(embed=self.build(), view=self)

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction, button):
        self.game.hit()
        await self.after(interaction)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction, button):
        self.game.stand()
        await self.after(interaction)

    @discord.ui.button(label="Double", style=discord.ButtonStyle.success)
    async def double(self, interaction, button):
        if len(self.game.player) != 2:
            return await interaction.response.send_message("You can only double on your first move.", ephemeral=True)
        if not self.cog.db.debit(self.guild_id, self.owner_id, self.game.bet):
            return await interaction.response.send_message("Not enough coins to double.", ephemeral=True)
        self.game.double()
        await self.after(interaction)

    async def on_timeout(self):
        if not self.game.done:
            self.game.stand()
        if self.game.result is None:
            try:
                await self.finalize(None)
            except discord.HTTPException:
                pass


class CrashView(OwnerView):
    def __init__(self, owner_id):
        super().__init__(owner_id, timeout=300)
        self.cashed = False
        self.cashed_at = 1.0
        self.tick_mult = 1.0

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success, emoji="💰")
    async def cash(self, interaction, button):
        if self.cashed:
            return await interaction.response.defer()
        self.cashed = True
        # use the multiplier currently displayed in the message
        try:
            text = interaction.message.embeds[0].description
            self.cashed_at = float(text.split("**")[1].rstrip("x"))
        except Exception:
            self.cashed_at = 1.0
        button.disabled = True
        await interaction.response.edit_message(view=self)


class DuelView(discord.ui.View):
    def __init__(self, cog, challenger, target, amount):
        super().__init__(timeout=60)
        self.cog, self.challenger, self.target, self.amount = cog, challenger, target, amount
        self.message = None
        self.resolved = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message("Only the challenged player can answer this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="⚔️")
    async def accept(self, interaction, button):
        if self.resolved:
            return
        self.resolved = True
        db, g, amt = self.cog.db, interaction.guild.id, self.amount
        if not db.debit(g, self.challenger.id, amt):
            self.stop()
            return await interaction.response.edit_message(
                content=f"{self.challenger.display_name} can't afford it anymore. Duel cancelled.", view=None)
        if not db.debit(g, self.target.id, amt):
            db.credit(g, self.challenger.id, amt)
            self.stop()
            return await interaction.response.edit_message(
                content=f"{self.target.display_name} can't afford it. Duel cancelled.", view=None)
        await interaction.response.edit_message(content="⚔️ Swords out... 3... 2... 1...", view=None)
        await asyncio.sleep(1.5)
        winner, loser = random.sample([self.challenger, self.target], 2)
        db.credit(g, winner.id, amt * 2)
        db.record_result(g, winner.id, amt)
        db.record_result(g, loser.id, -amt)
        self.stop()
        await interaction.edit_original_response(
            content=f"🏆 **{winner.display_name}** wins the duel and takes **{coins(amt * 2)}**! "
                    f"{loser.mention} has been humbled.")

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction, button):
        self.resolved = True
        self.stop()
        await interaction.response.edit_message(
            content=f"{self.target.display_name} chickened out. 🐔", view=None)

    async def on_timeout(self):
        if not self.resolved and self.message:
            try:
                await self.message.edit(content="Nobody answered. Duel expired. 💤", view=None)
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Casino(bot))
