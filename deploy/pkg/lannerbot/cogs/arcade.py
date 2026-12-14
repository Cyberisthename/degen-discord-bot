"""Arcade: mines, plinko, hi-lo, scratch cards, cartoon russian roulette, horse race, RPS and tic-tac-toe."""
import asyncio
import random

import discord
from discord import app_commands

from .. import games
from ..util import GameCog, OwnerView, coins, embed, GOLD, GREEN, RED, BLUE, PURPLE

MAX_BET = 1_000_000


class CashoutView(OwnerView):
    """Base for 'keep going or cash out' games. Subclasses set .mult and implement build()."""

    def __init__(self, cog, owner_id, guild_id, bet, timeout=120):
        super().__init__(owner_id, timeout=timeout)
        self.cog, self.guild_id, self.bet = cog, guild_id, bet
        self.mult = 1.0
        self.over = False

    def lock(self):
        self.over = True
        self.cog.busy.discard((self.guild_id, self.owner_id))
        for c in self.children:
            c.disabled = True
        self.stop()

    def settle(self, won: bool):
        back = int(self.bet * self.mult) if won else 0
        net = self.cog.finish(self.guild_id, self.owner_id, self.bet, back)
        self.lock()
        return back, net

    async def push(self, interaction, e):
        if interaction is not None:
            await interaction.response.edit_message(embed=e, view=self)
        elif self.message is not None:
            try:
                await self.message.edit(embed=e, view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        if not self.over:  # walked away: auto cash-out so coins never get stuck
            await self.cash_out(None)

    async def cash_out(self, interaction):
        raise NotImplementedError


# ------------------------------------------------------------------ mines
class MinesView(CashoutView):
    TOTAL = games.MINES_W * games.MINES_H

    def __init__(self, cog, owner_id, guild_id, bet, mines, board=None):
        super().__init__(cog, owner_id, guild_id, bet, timeout=180)
        self.mines = mines
        self.board = board if board is not None else games.mines_board(self.TOTAL, mines)
        self.picked = set()
        self.tiles = []
        for i in range(self.TOTAL):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // games.MINES_W)
            b.callback = self.make_cb(i)
            self.tiles.append(b)
            self.add_item(b)
        cash = discord.ui.Button(label="Cash out", style=discord.ButtonStyle.success, emoji="💰", row=4)
        cash.callback = self.cash_cb
        self.cash_btn = cash
        self.add_item(cash)

    def build(self, note=""):
        return embed("💣 Mines", f"Bet: {coins(self.bet)} · Mines: **{self.mines}**\nGems found: **{len(self.picked)}** · "
                                 f"Multiplier: **{self.mult:.2f}x** (cash out = {coins(int(self.bet * self.mult))})\n{note}", BLUE)

    def reveal_all(self):
        for i, b in enumerate(self.tiles):
            b.disabled = True
            if i in self.board:
                b.emoji, b.style = "💣", discord.ButtonStyle.danger
            elif i in self.picked:
                b.emoji, b.style = "💎", discord.ButtonStyle.success

    def make_cb(self, i):
        async def cb(interaction):
            if self.over or i in self.picked:
                return await interaction.response.defer()
            if i in self.board:
                self.reveal_all()
                self.tiles[i].label = None
                back, net = self.settle(False)
                e = self.build(f"\n💥 **BOOM.** You lost **{coins(self.bet)}**.")
                e.color = RED
                return await self.push(interaction, e)
            self.picked.add(i)
            self.mult = games.mines_multiplier(self.TOTAL, self.mines, len(self.picked))
            b = self.tiles[i]
            b.emoji, b.style, b.disabled = "💎", discord.ButtonStyle.success, True
            if len(self.picked) == self.TOTAL - self.mines:
                return await self.cash_out(interaction)
            await self.push(interaction, self.build())
        return cb

    async def cash_cb(self, interaction):
        if not self.picked:
            return await interaction.response.send_message("Pick at least one tile first.", ephemeral=True)
        await self.cash_out(interaction)

    async def cash_out(self, interaction):
        if self.over:
            return
        if not self.picked:  # timed out untouched: refund
            self.mult = 1.0
        self.reveal_all()
        back, net = self.settle(True)
        e = self.build(f"\n💰 Cashed out **{coins(back)}** ({net:+,}).")
        e.color = GREEN
        await self.push(interaction, e)


# ------------------------------------------------------------------ hi-lo
class HiLoView(CashoutView):
    def __init__(self, cog, owner_id, guild_id, bet, start=None):
        super().__init__(cog, owner_id, guild_id, bet, timeout=120)
        self.cur = start or random.randint(2, 14)
        self.streak = 0
        self.refresh()

    def refresh(self):
        self.higher.disabled = games.hilo_prob(self.cur, "higher") <= 0
        self.lower.disabled = games.hilo_prob(self.cur, "lower") <= 0
        self.cash.disabled = self.streak == 0

    def build(self, note=""):
        hi = games.hilo_step_mult(self.cur, "higher")
        lo = games.hilo_step_mult(self.cur, "lower")
        return embed("🃏 Higher or Lower", (
            f"Current card: **{games.card_name(self.cur)}**\nBet: {coins(self.bet)} · Streak: **{self.streak}** · "
            f"Multiplier: **{self.mult:.2f}x**\nHigher pays x{hi:.2f}, Lower pays x{lo:.2f} (ties lose)\n{note}"), BLUE)

    async def guess(self, interaction, which):
        nxt = random.randint(2, 14)
        if games.hilo_correct(self.cur, nxt, which):
            self.mult *= games.hilo_step_mult(self.cur, which)
            self.streak += 1
            note = f"✅ It was **{games.card_name(nxt)}**."
            self.cur = nxt
            self.refresh()
            return await self.push(interaction, self.build(note))
        self.cur = nxt
        self.settle(False)
        e = self.build(f"❌ It was **{games.card_name(nxt)}**. You lost **{coins(self.bet)}**.")
        e.color = RED
        await self.push(interaction, e)

    @discord.ui.button(label="Higher", style=discord.ButtonStyle.primary, emoji="⬆️")
    async def higher(self, interaction, button):
        await self.guess(interaction, "higher")

    @discord.ui.button(label="Lower", style=discord.ButtonStyle.primary, emoji="⬇️")
    async def lower(self, interaction, button):
        await self.guess(interaction, "lower")

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success, emoji="💰")
    async def cash(self, interaction, button):
        await self.cash_out(interaction)

    async def cash_out(self, interaction):
        if self.over:
            return
        if self.streak == 0:
            self.mult = 1.0
        back, net = self.settle(True)
        e = self.build(f"💰 Cashed out **{coins(back)}** ({net:+,}).")
        e.color = GREEN
        await self.push(interaction, e)


# ------------------------------------------------------------------ cartoon russian roulette
class RRView(CashoutView):
    def __init__(self, cog, owner_id, guild_id, bet, bullet=None):
        super().__init__(cog, owner_id, guild_id, bet, timeout=120)
        self.bullet = random.randrange(games.RR_CHAMBERS) if bullet is None else bullet
        self.pulls = 0
        self.cash.disabled = True

    def build(self, note=""):
        cham = "".join("🟡" if i < self.pulls else "⚪" for i in range(games.RR_CHAMBERS))
        nxt = games.rr_multiplier(self.pulls + 1)
        return embed("🤡 Cartoon Roulette", (
            f"One chamber has the **BANG flag** 🏴. Pull the trigger of the clown pistol and hope it's not that one.\n"
            f"{cham}\nBet: {coins(self.bet)} · Multiplier: **{self.mult:.2f}x** · next pull: x{nxt:.2f}\n{note}"), PURPLE)

    @discord.ui.button(label="Pull trigger", style=discord.ButtonStyle.danger, emoji="🔫")
    async def pull(self, interaction, button):
        if self.over:
            return await interaction.response.defer()
        if self.pulls == self.bullet:
            self.settle(False)
            e = self.build(f"🏴 **BANG!** The flag popped out. You lost **{coins(self.bet)}**.")
            e.color = RED
            return await self.push(interaction, e)
        self.pulls += 1
        self.mult = games.rr_multiplier(self.pulls)
        self.cash.disabled = False
        if self.pulls == games.RR_CHAMBERS - 1:  # only the bullet is left: auto cash out
            return await self.cash_out(interaction)
        await self.push(interaction, self.build("*click*. Safe."))

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success, emoji="💰")
    async def cash(self, interaction, button):
        await self.cash_out(interaction)

    async def cash_out(self, interaction):
        if self.over:
            return
        if self.pulls == 0:
            self.mult = 1.0
        back, net = self.settle(True)
        e = self.build(f"💰 Walked away with **{coins(back)}** ({net:+,}).")
        e.color = GREEN
        await self.push(interaction, e)


# ------------------------------------------------------------------ scratch card
class ScratchView(OwnerView):
    def __init__(self, cog, owner_id, guild_id, bet, cells=None):
        super().__init__(owner_id, timeout=120)
        self.cog, self.guild_id, self.bet = cog, guild_id, bet
        self.cells = cells or games.scratch_card()
        self.shown = set()
        self.done = False
        self.btns = []
        for i in range(6):
            b = discord.ui.Button(label="\u200b", emoji="🎟️", style=discord.ButtonStyle.secondary, row=i // 3)
            b.callback = self.make_cb(i)
            self.btns.append(b)
            self.add_item(b)
        reveal = discord.ui.Button(label="Reveal all", style=discord.ButtonStyle.primary, row=2)
        reveal.callback = self.reveal_all_cb
        self.add_item(reveal)

    def build(self, note=""):
        return embed("🎟️ Scratch Card", f"Bet: {coins(self.bet)}\nMatch **3 or more** of the same symbol to win.\n{note}", GOLD)

    def show(self, i):
        self.shown.add(i)
        b = self.btns[i]
        b.emoji, b.disabled, b.style = self.cells[i], True, discord.ButtonStyle.primary

    async def maybe_finish(self, interaction):
        if len(self.shown) < 6 or self.done:
            return await interaction.response.edit_message(embed=self.build(), view=self)
        await self.finish(interaction)

    async def finish(self, interaction):
        self.done = True
        for i in range(6):
            self.show(i)
        mult = games.scratch_multiplier(self.cells)
        back = int(self.bet * mult)
        net = self.cog.finish(self.guild_id, self.owner_id, self.bet, back)
        self.cog.busy.discard((self.guild_id, self.owner_id))
        for c in self.children:
            c.disabled = True
        self.stop()
        if mult:
            note = f"{'🎉' if net > 0 else '😐'} x{mult:g}: you get **{coins(back)}** ({net:+,})."
        else:
            note = f"Nothing. You lost **{coins(self.bet)}**."
        e = self.build(note)
        e.color = GREEN if net > 0 else RED
        if interaction is not None:
            await interaction.response.edit_message(embed=e, view=self)
        elif self.message is not None:
            try:
                await self.message.edit(embed=e, view=self)
            except discord.HTTPException:
                pass

    def make_cb(self, i):
        async def cb(interaction):
            if self.done or i in self.shown:
                return await interaction.response.defer()
            self.show(i)
            await self.maybe_finish(interaction)
        return cb

    async def reveal_all_cb(self, interaction):
        if not self.done:
            await self.finish(interaction)

    async def on_timeout(self):
        if not self.done:
            await self.finish(None)


# ------------------------------------------------------------------ rock paper scissors
class RPSView(discord.ui.View):
    def __init__(self, cog, guild_id, p1, p2, bet):
        super().__init__(timeout=90)
        self.cog, self.guild_id, self.p1, self.p2, self.bet = cog, guild_id, p1, p2, bet
        self.picks = {}
        self.message = None
        self.done = False
        for name in games.RPS:
            b = discord.ui.Button(label=name.title(), emoji=games.RPS_EMOJI[name], style=discord.ButtonStyle.primary)
            b.callback = self.make_cb(name)
            self.add_item(b)

    def make_cb(self, name):
        async def cb(interaction):
            uid = interaction.user.id
            if uid not in (self.p1.id, self.p2.id):
                return await interaction.response.send_message("Not your match.", ephemeral=True)
            if uid in self.picks or self.done:
                return await interaction.response.send_message("You already picked.", ephemeral=True)
            self.picks[uid] = name
            if len(self.picks) < 2:
                return await interaction.response.send_message(f"You picked {games.RPS_EMOJI[name]}. Waiting for the other player…", ephemeral=True)
            await interaction.response.defer()
            await self.resolve()
        return cb

    async def resolve(self):
        if self.done:
            return
        self.done = True
        self.stop()
        db, g, bet = self.cog.db, self.guild_id, self.bet
        a, b = self.picks.get(self.p1.id), self.picks.get(self.p2.id)
        if not a or not b:  # someone never picked: refund both
            for p in (self.p1, self.p2):
                db.credit(g, p.id, bet)
            text = "Someone froze. Match cancelled, stakes refunded."
        else:
            r = games.rps_winner(a, b)
            line = f"{self.p1.mention} {games.RPS_EMOJI[a]} vs {games.RPS_EMOJI[b]} {self.p2.mention}\n"
            if r == 0:
                for p in (self.p1, self.p2):
                    db.credit(g, p.id, bet)
                text = line + "**Draw.** Stakes returned."
            else:
                w, l = (self.p1, self.p2) if r == 1 else (self.p2, self.p1)
                if bet:
                    db.credit(g, w.id, bet * 2)
                    db.record_result(g, w.id, bet)
                    db.record_result(g, l.id, -bet)
                text = line + f"🏆 **{w.display_name}** wins" + (f" **{coins(bet * 2)}**!" if bet else "!")
        for c in self.children:
            c.disabled = True
        if self.message:
            try:
                await self.message.edit(content=text, view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        await self.resolve()


class RPSInvite(discord.ui.View):
    def __init__(self, cog, challenger, target, bet):
        super().__init__(timeout=60)
        self.cog, self.challenger, self.target, self.bet = cog, challenger, target, bet
        self.message = None
        self.answered = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message("Only the challenged player can answer.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction, button):
        if self.answered:
            return
        self.answered = True
        db, g = self.cog.db, interaction.guild.id
        if self.bet:
            if not db.debit(g, self.challenger.id, self.bet):
                self.stop()
                return await interaction.response.edit_message(content="Challenger can't cover the bet anymore.", view=None)
            if not db.debit(g, self.target.id, self.bet):
                db.credit(g, self.challenger.id, self.bet)
                self.stop()
                return await interaction.response.edit_message(content="You can't cover the bet.", view=None)
        self.stop()
        view = RPSView(self.cog, g, self.challenger, self.target, self.bet)
        await interaction.response.edit_message(
            content=f"✊ {self.challenger.mention} vs {self.target.mention} (bet {coins(self.bet)}). Both pick below, privately!", view=view)
        view.message = await interaction.original_response()

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction, button):
        self.answered = True
        self.stop()
        await interaction.response.edit_message(content=f"{self.target.display_name} declined.", view=None)

    async def on_timeout(self):
        if not self.answered and self.message:
            try:
                await self.message.edit(content="Challenge expired. 💤", view=None)
            except discord.HTTPException:
                pass


# ------------------------------------------------------------------ tic tac toe
class TTTView(discord.ui.View):
    def __init__(self, cog, guild_id, x, o, bet):
        super().__init__(timeout=180)
        self.cog, self.guild_id, self.x, self.o, self.bet = cog, guild_id, x, o, bet
        self.board = [None] * 9
        self.turn = "X"
        self.message = None
        self.over = False
        self.cells = []
        for i in range(9):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // 3)
            b.callback = self.make_cb(i)
            self.cells.append(b)
            self.add_item(b)

    def player(self, mark):
        return self.x if mark == "X" else self.o

    def header(self):
        return f"❌ {self.x.mention} vs ⭕ {self.o.mention} (bet {coins(self.bet)})\nTurn: **{self.player(self.turn).display_name}** ({self.turn})"

    def make_cb(self, i):
        async def cb(interaction):
            if self.over:
                return await interaction.response.defer()
            if interaction.user.id != self.player(self.turn).id:
                return await interaction.response.send_message("Not your turn.", ephemeral=True)
            if self.board[i]:
                return await interaction.response.send_message("Taken.", ephemeral=True)
            self.board[i] = self.turn
            b = self.cells[i]
            b.label, b.disabled = self.turn, True
            b.style = discord.ButtonStyle.danger if self.turn == "X" else discord.ButtonStyle.primary
            res = games.ttt_winner(self.board)
            if res:
                return await self.end(interaction, res)
            self.turn = "O" if self.turn == "X" else "X"
            await interaction.response.edit_message(content=self.header(), view=self)
        return cb

    async def end(self, interaction, res):
        self.over = True
        self.stop()
        db, g, bet = self.cog.db, self.guild_id, self.bet
        for c in self.cells:
            c.disabled = True
        if res == "draw":
            for p in (self.x, self.o):
                db.credit(g, p.id, bet)
            text = "🤝 **Draw!** Stakes returned."
        else:
            w = self.player(res)
            l = self.o if w is self.x else self.x
            if bet:
                db.credit(g, w.id, bet * 2)
                db.record_result(g, w.id, bet)
                db.record_result(g, l.id, -bet)
            text = f"🏆 **{w.display_name}** wins" + (f" **{coins(bet * 2)}**!" if bet else "!")
        if interaction is not None:
            await interaction.response.edit_message(content=text, view=self)
        elif self.message:
            try:
                await self.message.edit(content=text, view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        if not self.over:  # abandoned: refund
            self.over = True
            for p in (self.x, self.o):
                self.cog.db.credit(self.guild_id, p.id, self.bet)
            if self.message:
                try:
                    await self.message.edit(content="Game abandoned. Stakes refunded.", view=None)
                except discord.HTTPException:
                    pass


class TTTInvite(RPSInvite):
    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction, button):
        if self.answered:
            return
        self.answered = True
        db, g = self.cog.db, interaction.guild.id
        if self.bet:
            if not db.debit(g, self.challenger.id, self.bet):
                self.stop()
                return await interaction.response.edit_message(content="Challenger can't cover the bet anymore.", view=None)
            if not db.debit(g, self.target.id, self.bet):
                db.credit(g, self.challenger.id, self.bet)
                self.stop()
                return await interaction.response.edit_message(content="You can't cover the bet.", view=None)
        self.stop()
        view = TTTView(self.cog, g, self.challenger, self.target, self.bet)
        await interaction.response.edit_message(content=view.header(), view=view)
        view.message = await interaction.original_response()


class Arcade(GameCog):
    FEATURE = "casino"

    # ------------------------------------------------------------ mines
    @app_commands.command(description="Mines: reveal gems, dodge bombs, cash out whenever.")
    @app_commands.describe(bet="Amount to bet", mines="Bombs on the 4x5 board (1-10, more = bigger payouts)")
    async def mines(self, interaction: discord.Interaction, bet: str, mines: app_commands.Range[int, 1, 10] = 3):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        view = MinesView(self, u, g, amt, mines)
        await interaction.response.send_message(embed=view.build("Pick a tile!"), view=view)
        view.message = await interaction.original_response()

    # ------------------------------------------------------------ plinko
    @app_commands.command(description="Drop a ball down the plinko board. Pick your risk.")
    @app_commands.describe(bet="Amount to bet", risk="Low = safe, high = moonshots")
    @app_commands.choices(risk=[app_commands.Choice(name=r, value=r) for r in games.PLINKO])
    async def plinko(self, interaction: discord.Interaction, bet: str, risk: str = "med"):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        try:
            path = games.plinko_drop()
            slot = sum(path)
            mults = games.PLINKO[risk]
            row = " ".join(f"{m:g}x" for m in mults)
            await interaction.response.send_message(embed=embed("🔴 Plinko", f"Dropping the ball… ({risk} risk)\n`{row}`", BLUE))
            pos = 0
            for step in path[:-1]:
                await asyncio.sleep(0.5)
                pos += step
                await interaction.edit_original_response(embed=embed(
                    "🔴 Plinko", f"`{row}`\n" + "·" * (games.PLINKO_ROWS - 1) + f"\n{'▫️' * pos}🔴", BLUE))
            await asyncio.sleep(0.5)
            mult = mults[slot]
            net = self.finish(g, u, amt, int(amt * mult))
            marks = ["__" + f"{m:g}x" + "__" if i == slot else f"{m:g}x" for i, m in enumerate(mults)]
            e = embed("🔴 Plinko", f"`{' '.join(marks)}`\nLanded on **{mult:g}x**: "
                      f"{'won' if net > 0 else 'lost' if net < 0 else 'broke even'} **{coins(abs(net))}**.\n"
                      f"Balance: {coins(self.db.balance(g, u))}", GREEN if net > 0 else RED if net < 0 else BLUE)
            await interaction.edit_original_response(embed=e)
        finally:
            self.busy.discard((g, u))

    # ------------------------------------------------------------ hilo
    @app_commands.command(description="Higher or lower: guess the next card, build a streak, cash out.")
    @app_commands.describe(bet="Amount to bet")
    async def hilo(self, interaction: discord.Interaction, bet: str):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        view = HiLoView(self, u, g, amt)
        await interaction.response.send_message(embed=view.build(), view=view)
        view.message = await interaction.original_response()

    # ------------------------------------------------------------ scratch
    @app_commands.command(description="Buy a scratch card. Match 3 symbols to win.")
    @app_commands.describe(bet="Price of the card")
    async def scratch(self, interaction: discord.Interaction, bet: str):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        view = ScratchView(self, u, g, amt)
        await interaction.response.send_message(embed=view.build("Scratch the tiles!"), view=view)
        view.message = await interaction.original_response()

    # ------------------------------------------------------------ russian roulette (cartoon)
    @app_commands.command(name="russianroulette", description="Cartoon russian roulette: survive pulls for a growing multiplier.")
    @app_commands.describe(bet="Amount to bet")
    async def russianroulette(self, interaction: discord.Interaction, bet: str):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        view = RRView(self, u, g, amt)
        await interaction.response.send_message(embed=view.build(), view=view)
        view.message = await interaction.original_response()

    # ------------------------------------------------------------ horse race
    @app_commands.command(description="Bet on a horse and watch the race.")
    @app_commands.describe(bet="Amount to bet", horse="Which horse")
    @app_commands.choices(horse=[app_commands.Choice(name=f"{h[0]} {h[1]} (x{games.horse_odds(i)})", value=i)
                                 for i, h in enumerate(games.HORSES)])
    async def horserace(self, interaction: discord.Interaction, bet: str, horse: int):
        amt = await self.start_bet(interaction, bet, maximum=MAX_BET)
        if amt is None:
            return
        g, u = interaction.guild.id, interaction.user.id
        self.busy.add((g, u))
        try:
            winner, frames = games.horse_race()

            def render(pos, final=False):
                lines = []
                for i, (emo, name, _) in enumerate(games.HORSES):
                    lane = "·" * pos[i] + emo + "·" * (games.TRACK - pos[i])
                    lines.append(f"`{i + 1}` {lane}🏁 {'**' + name + '**' if i == horse else name}")
                return "\n".join(lines)

            await interaction.response.send_message(embed=embed("🏇 Race starting", render([0] * 5), BLUE))
            for pos in frames:
                await asyncio.sleep(1.0)
                await interaction.edit_original_response(embed=embed("🏇 They're off!", render(pos), BLUE))
            won = winner == horse
            back = int(amt * games.horse_odds(horse)) if won else 0
            net = self.finish(g, u, amt, back)
            wname = games.HORSES[winner]
            e = embed("🏁 Finish", render(frames[-1]) + f"\n\nWinner: {wname[0]} **{wname[1]}**\n" + (
                f"🎉 You won **{coins(back)}**!" if won else f"💸 You lost **{coins(amt)}**."), GREEN if won else RED)
            await interaction.edit_original_response(embed=e)
        finally:
            self.busy.discard((g, u))

    # ------------------------------------------------------------ rps / ttt
    @app_commands.command(description="Rock paper scissors vs the bot, or challenge someone (optional bet).")
    @app_commands.describe(opponent="Leave empty to play me", bet="Coins each (0 = for fun)")
    async def rps(self, interaction: discord.Interaction, opponent: discord.Member | None = None, bet: str = "0"):
        g, u = interaction.guild.id, interaction.user.id
        amt = 0
        if str(bet).strip() not in ("0", ""):
            amt = await self.bet_or_error(interaction, bet)
            if amt is None:
                return
        if opponent is None or opponent.bot:
            if amt and not self.db.debit(g, u, amt):
                return await interaction.response.send_message("Not enough coins.", ephemeral=True)
            view = BotRPSView(self, u, g, amt)
            return await interaction.response.send_message(f"✊ Rock paper scissors vs me (bet {coins(amt)}). Pick!", view=view)
        if opponent.id == u:
            return await interaction.response.send_message("Play someone else.", ephemeral=True)
        if self.db.balance(g, opponent.id) < amt:
            return await interaction.response.send_message(f"{opponent.display_name} can't cover {coins(amt)}.", ephemeral=True)
        view = RPSInvite(self, interaction.user, opponent, amt)
        await interaction.response.send_message(f"✊ {opponent.mention}, {interaction.user.mention} challenges you to RPS for {coins(amt)}!", view=view)
        view.message = await interaction.original_response()

    @app_commands.command(description="Tic-tac-toe against another member (optional bet).")
    @app_commands.describe(opponent="Who to play", bet="Coins each (0 = for fun)")
    async def tictactoe(self, interaction: discord.Interaction, opponent: discord.Member, bet: str = "0"):
        g, u = interaction.guild.id, interaction.user.id
        if opponent.bot or opponent.id == u:
            return await interaction.response.send_message("Pick a real opponent.", ephemeral=True)
        amt = 0
        if str(bet).strip() not in ("0", ""):
            amt = await self.bet_or_error(interaction, bet)
            if amt is None:
                return
        if self.db.balance(g, opponent.id) < amt:
            return await interaction.response.send_message(f"{opponent.display_name} can't cover {coins(amt)}.", ephemeral=True)
        view = TTTInvite(self, interaction.user, opponent, amt)
        await interaction.response.send_message(f"⭕ {opponent.mention}, {interaction.user.mention} wants a tic-tac-toe game for {coins(amt)}!", view=view)
        view.message = await interaction.original_response()


class BotRPSView(OwnerView):
    def __init__(self, cog, owner_id, guild_id, bet):
        super().__init__(owner_id, timeout=60)
        self.cog, self.guild_id, self.bet = cog, guild_id, bet
        self.done = False
        for name in games.RPS:
            b = discord.ui.Button(label=name.title(), emoji=games.RPS_EMOJI[name], style=discord.ButtonStyle.primary)
            b.callback = self.make_cb(name)
            self.add_item(b)

    def make_cb(self, name):
        async def cb(interaction):
            if self.done:
                return await interaction.response.defer()
            self.done = True
            self.stop()
            mine = random.choice(games.RPS)
            r = games.rps_winner(name, mine)
            back = {0: self.bet, 1: int(self.bet * 1.95), 2: 0}[r]
            net = self.cog.finish(self.guild_id, self.owner_id, self.bet, back) if self.bet else 0
            res = {0: "Draw.", 1: "You win!", 2: "I win. 😎"}[r]
            for c in self.children:
                c.disabled = True
            extra = f" ({net:+,})" if self.bet else ""
            await interaction.response.edit_message(
                content=f"You {games.RPS_EMOJI[name]} vs {games.RPS_EMOJI[mine]} me: **{res}**{extra}", view=self)
        return cb

    async def on_timeout(self):
        if not self.done and self.bet:
            self.done = True
            self.cog.db.credit(self.guild_id, self.owner_id, self.bet)


async def setup(bot):
    await bot.add_cog(Arcade(bot))
