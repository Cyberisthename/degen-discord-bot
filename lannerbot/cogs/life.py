"""Life sim: profile, achievements, shop/inventory, pets, marriage and the fake stock market."""
import logging
import random
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import games
from ..util import (BaseCog, coins, embed, fmt_duration, jail_left, in_thread, GOLD, GREEN, RED, BLUE, PURPLE)

log = logging.getLogger("lannerbot.life")
PLAY_CD = 3600
ITEM_CHOICES = [app_commands.Choice(name=f"{v['emoji']} {v['name']}", value=k) for k, v in games.ITEMS.items()]
SYM_CHOICES = [app_commands.Choice(name=f"{k} ({v[0]})", value=k) for k, v in games.SYMBOLS.items()]
PET_CHOICES = [app_commands.Choice(name=f"{e} {k}", value=k) for k, e in games.PETS.items()]


def snapshot(db, g, u):
    row = db.user(g, u)
    st = lambda k: db.stat_get(g, u, k)
    return {
        "coins": row["coins"], "level": row["level"], "streak": row["streak"], "won": row["won"],
        "bigwin": st("bigwin"), "bigloss": st("bigloss"), "games": st("games"), "crimes": st("crimes"),
        "jails": st("jails"), "heists_won": st("heists_won"), "bounties": st("bounties"), "wordles": st("wordles"),
        "married": db.spouse_of(g, u) is not None, "pet": db.pet_get(g, u) is not None,
        "shares": sum(q for q, _ in db.hold_all(g, u).values()),
    }


def pet_is_hungry(pet, now=None):
    return (now or time.time()) - (pet["fed_ts"] or 0) > games.PET_HUNGRY_AFTER


class Life(BaseCog):
    async def cog_load(self):
        self.market_ticker.start()
        self.seed_market()

    async def cog_unload(self):
        self.market_ticker.cancel()

    # ------------------------------------------------------------ achievements (global listener)
    async def grant_new(self, g, u):
        """Grant & pay any newly earned achievements. Returns list of keys."""
        earned = games.new_achievements(snapshot(self.db, g, u), self.db.ach_has(g, u))
        out = []
        for k in earned:
            if self.db.ach_grant(g, u, k):
                self.db.credit(g, u, games.ACHIEVEMENTS[k][3])
                out.append(k)
        return out

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction, command):
        if interaction.guild is None:
            return
        try:
            new = await self.grant_new(interaction.guild.id, interaction.user.id)
            if new:
                lines = [f"{games.ACHIEVEMENTS[k][0]} **{games.ACHIEVEMENTS[k][1]}** (+{coins(games.ACHIEVEMENTS[k][3])})"
                         for k in new]
                await interaction.followup.send("🏆 **Achievement unlocked!**\n" + "\n".join(lines), ephemeral=True)
        except Exception:
            log.exception("achievement check failed")

    @app_commands.command(description="See your achievements (and what's left to unlock).")
    async def achievements(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        have = self.db.ach_has(interaction.guild.id, user.id)
        lines = []
        for k, (emo, name, desc, reward, _) in games.ACHIEVEMENTS.items():
            lines.append(f"{emo} **{name}** ✅ {desc}" if k in have else f"🔒 {name}: {desc} (+{reward:,})")
        await interaction.response.send_message(embed=embed(
            f"🏆 {user.display_name}: {len(have)}/{len(games.ACHIEVEMENTS)}", "\n".join(lines), GOLD))

    # ------------------------------------------------------------ profile
    @app_commands.command(description="Show a full profile card.")
    async def profile(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild.id
        row = self.db.user(g, user.id)
        snap = snapshot(self.db, g, user.id)
        pet = self.db.pet_get(g, user.id)
        sp = self.db.spouse_of(g, user.id)
        worth = row["coins"] + self.portfolio_value(g, user.id)
        e = embed(f"{user.display_name}'s profile", None, PURPLE)
        e.add_field(name="💰 Net worth", value=coins(worth))
        e.add_field(name="⭐ Level", value=f"{row['level']} ({row['xp']:,} xp)")
        e.add_field(name="🔥 Streak", value=str(row["streak"]))
        e.add_field(name="🎰 Gambling", value=f"+{row['won']:,} / -{row['lost']:,}\nBest win {snap['bigwin']:,}\nWorst loss {snap['bigloss']:,}")
        e.add_field(name="💍 Partner", value=f"<@{sp}>" if sp else "single")
        e.add_field(name="🐾 Pet", value=(f"{games.PETS.get(pet['kind'], '🐾')} {pet['name']} (lvl {games.pet_level(pet['xp'])})" if pet else "none"))
        e.add_field(name="🏆 Achievements", value=f"{len(self.db.ach_has(g, user.id))}/{len(games.ACHIEVEMENTS)}")
        bounty = self.db.bounty_total(g, user.id)
        if bounty:
            e.add_field(name="🎯 Bounty", value=coins(bounty))
        spins = self.db.stat_get(g, user.id, "wheel_spins")
        if spins:
            from .. import wheel as wheel_mod
            best = next((r for r in reversed(wheel_mod.RARITIES) if self.db.wheel_count_rarity(g, user.id, r.key)), None)
            e.add_field(name="🎡 Wheel", value=f"{spins} spin(s)" + (f"\nBest: {best.emoji} {best.name}" if best else ""))
        if jail_left(self.db, g, user.id):
            e.set_footer(text="⛓️ currently in jail")
        await interaction.response.send_message(embed=e)

    # ------------------------------------------------------------ shop / inventory
    shop = app_commands.Group(name="shop", description="Spend your coins on stuff.", guild_only=True)

    @shop.command(name="list", description="See what's for sale.")
    async def shop_list(self, interaction: discord.Interaction):
        lines = [f"{v['emoji']} **{v['name']}** (`{k}`): {coins(v['price'])}\n  {v['desc']}" for k, v in games.ITEMS.items()]
        await interaction.response.send_message(embed=embed("🛒 Degen's Shop", "\n".join(lines), GOLD))

    @shop.command(name="buy", description="Buy an item.")
    @app_commands.choices(item=ITEM_CHOICES)
    async def shop_buy(self, interaction: discord.Interaction, item: str, quantity: app_commands.Range[int, 1, 50] = 1):
        g, u = interaction.guild.id, interaction.user.id
        it = games.ITEMS.get(item)
        if not it:
            return await interaction.response.send_message("Never heard of that item.", ephemeral=True)
        cost = it["price"] * quantity
        if not self.db.debit(g, u, cost):
            return await interaction.response.send_message(f"That's {coins(cost)}. You're short.", ephemeral=True)
        self.db.inv_add(g, u, item, quantity)
        await interaction.response.send_message(f"{it['emoji']} Bought **{quantity}x {it['name']}** for {coins(cost)}.")

    @shop.command(name="sell", description="Sell an item back for half price.")
    @app_commands.choices(item=ITEM_CHOICES)
    async def shop_sell(self, interaction: discord.Interaction, item: str, quantity: app_commands.Range[int, 1, 50] = 1):
        g, u = interaction.guild.id, interaction.user.id
        it = games.ITEMS.get(item)
        if not it or not self.db.inv_take(g, u, item, quantity):
            return await interaction.response.send_message("You don't have that many.", ephemeral=True)
        pay = int(it["price"] * games.SELL_RATE) * quantity
        self.db.credit(g, u, pay)
        await interaction.response.send_message(f"Sold **{quantity}x {it['name']}** for {coins(pay)}.")

    @app_commands.command(description="See what you're carrying.")
    async def inventory(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        inv = self.db.inv_all(interaction.guild.id, user.id)
        if not inv:
            return await interaction.response.send_message(f"{user.display_name}'s bag is empty. `/shop list`.", ephemeral=True)
        lines = [f"{games.ITEMS[k]['emoji']} **{games.ITEMS[k]['name']}** x{q}" for k, q in inv.items() if k in games.ITEMS]
        await interaction.response.send_message(embed=embed(f"🎒 {user.display_name}'s inventory", "\n".join(lines), BLUE))

    @app_commands.command(name="use", description="Use an item from your inventory.")
    @app_commands.choices(item=ITEM_CHOICES)
    async def use(self, interaction: discord.Interaction, item: str):
        g, u = interaction.guild.id, interaction.user.id
        it = games.ITEMS.get(item)
        if not it:
            return await interaction.response.send_message("Unknown item.", ephemeral=True)
        if self.db.inv_qty(g, u, item) < 1:
            return await interaction.response.send_message(f"You don't own a {it['name']}. `/shop buy`.", ephemeral=True)
        send = interaction.response.send_message
        if item == "shield":
            return await send("🛡️ Shields are passive: it'll block the next rob against you automatically.", ephemeral=True)
        if item == "ring":
            return await send("💍 Rings are used with `/marry`.", ephemeral=True)
        if item == "charm":
            self.db.inv_take(g, u, item)
            self.db.cd_set(g, u, "luck", time.time() + 1800)
            return await send("🍀 Lucky charm active for **30 minutes**: +15% on crime, rob and bounty hunts.")
        if item == "xpboost":
            self.db.inv_take(g, u, item)
            self.db.cd_set(g, u, "xpboost", time.time() + 3600)
            return await send("⚡ Double XP for **1 hour**. Go touch chat.")
        if item == "jailcard":
            if not jail_left(self.db, g, u):
                return await send("You're not in jail. Save it.", ephemeral=True)
            self.db.inv_take(g, u, item)
            self.db.cd_set(g, u, "jail", 0)
            return await send("🃏 You flash the card and walk out of jail.")
        if item == "petfood":
            return await self.feed_pet(interaction)
        if item == "lootbox":
            self.db.inv_take(g, u, item)
            kind, val = games.lootbox_roll()
            if kind == "coins":
                bal = self.db.credit(g, u, val)
                return await send(f"📦 You opened a loot box and found **{coins(val)}**! (balance {coins(bal)})")
            self.db.inv_add(g, u, val)
            return await send(f"📦 RARE DROP: **{games.ITEMS[val]['emoji']} {games.ITEMS[val]['name']}**!")

    # ------------------------------------------------------------ pets
    pet = app_commands.Group(name="pet", description="Adopt and raise a pet that boosts your /work pay.", guild_only=True)

    @pet.command(name="adopt", description="Adopt a pet (1,000 coins).")
    @app_commands.choices(kind=PET_CHOICES)
    async def pet_adopt(self, interaction: discord.Interaction, kind: str, name: app_commands.Range[str, 1, 20]):
        g, u = interaction.guild.id, interaction.user.id
        if self.db.pet_get(g, u):
            return await interaction.response.send_message("You already have a pet. Be responsible.", ephemeral=True)
        if kind not in games.PETS:
            return await interaction.response.send_message("Pick a pet from the list.", ephemeral=True)
        if not self.db.debit(g, u, games.PET_PRICE):
            return await interaction.response.send_message(f"Adoption costs {coins(games.PET_PRICE)}.", ephemeral=True)
        clean = discord.utils.escape_mentions(discord.utils.escape_markdown(name.strip()))
        self.db.pet_create(g, u, kind, clean)
        await interaction.response.send_message(f"{games.PETS[kind]} You adopted **{clean}** the {kind}! Feed it with `/pet feed`.")

    async def feed_pet(self, interaction):
        g, u = interaction.guild.id, interaction.user.id
        pet = self.db.pet_get(g, u)
        if not pet:
            return await interaction.response.send_message("You don't have a pet. `/pet adopt`.", ephemeral=True)
        if not self.db.inv_take(g, u, "petfood"):
            return await interaction.response.send_message("You're out of 🍖 Pet Food. `/shop buy petfood`.", ephemeral=True)
        self.db.pet_update(g, u, fed_ts=time.time(), xp=pet["xp"] + 15)
        await interaction.response.send_message(f"🍖 **{pet['name']}** devoured it. Happy and fed (+15 xp).")

    @pet.command(name="feed", description="Feed your pet one Pet Food.")
    async def pet_feed(self, interaction: discord.Interaction):
        await self.feed_pet(interaction)

    @pet.command(name="play", description="Play with your pet (every hour) for pet XP.")
    async def pet_play(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        pet = self.db.pet_get(g, u)
        if not pet:
            return await interaction.response.send_message("You don't have a pet. `/pet adopt`.", ephemeral=True)
        left = self.db.cd_remaining(g, u, "petplay", PLAY_CD)
        if left:
            return await interaction.response.send_message(f"{pet['name']} is tired. Try in **{fmt_duration(left)}**.", ephemeral=True)
        gain = random.randint(20, 40)
        self.db.cd_set(g, u, "petplay")
        self.db.pet_update(g, u, xp=pet["xp"] + gain)
        await interaction.response.send_message(f"{games.PETS.get(pet['kind'], '🐾')} You played with **{pet['name']}** (+{gain} xp).")

    @pet.command(name="status", description="Check on your pet.")
    async def pet_status(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        pet = self.db.pet_get(interaction.guild.id, user.id)
        if not pet:
            return await interaction.response.send_message(f"{user.display_name} has no pet.", ephemeral=True)
        lvl, hungry = games.pet_level(pet["xp"]), pet_is_hungry(pet)
        bonus = int(games.pet_work_bonus(lvl, hungry) * 100)
        await interaction.response.send_message(embed=embed(
            f"{games.PETS.get(pet['kind'], '🐾')} {pet['name']}",
            f"Level **{lvl}** ({pet['xp']} xp)\nMood: {'😫 starving (no bonus!)' if hungry else '😋 fed'}\n/work bonus: **+{bonus}%**", GREEN))

    # ------------------------------------------------------------ marriage
    @app_commands.command(description="Propose to someone (needs a 💍 Ring from the shop).")
    async def marry(self, interaction: discord.Interaction, user: discord.Member):
        g, u = interaction.guild.id, interaction.user.id
        if user.bot or user.id == u:
            return await interaction.response.send_message("Marrying yourself? Bold. No.", ephemeral=True)
        if self.db.spouse_of(g, u) or self.db.spouse_of(g, user.id):
            return await interaction.response.send_message("One of you is already taken.", ephemeral=True)
        if self.db.inv_qty(g, u, "ring") < 1:
            return await interaction.response.send_message("You need a 💍 Ring. `/shop buy ring`.", ephemeral=True)
        view = ProposalView(self, interaction.user, user)
        await interaction.response.send_message(f"💍 {user.mention}, {interaction.user.mention} is proposing! Do you accept?", view=view)
        view.message = await interaction.original_response()

    @app_commands.command(description="Divorce your partner (they get a small settlement).")
    async def divorce(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        sp = self.db.spouse_of(g, u)
        if not sp:
            return await interaction.response.send_message("You're not married.", ephemeral=True)
        settle = min(1000, self.db.balance(g, u) // 10)
        if settle:
            self.db.transfer(g, u, sp, settle)
        self.db.divorce(g, u)
        await interaction.response.send_message(f"💔 {interaction.user.mention} divorced <@{sp}> and paid **{coins(settle)}** in the settlement.")

    # ------------------------------------------------------------ market
    market = app_commands.Group(name="market", description="Fake stock/crypto market. Prices move every 5 minutes.", guild_only=True)

    def seed_market(self):
        cur = self.db.market_get()
        for sym, (_, base, _) in games.SYMBOLS.items():
            if sym not in cur:
                self.db.market_set(sym, base, base)

    def tick_market(self, rng=random):
        cur = self.db.market_get()
        for sym, (_, base, vol) in games.SYMBOLS.items():
            row = cur.get(sym)
            price = row["price"] if row else base
            self.db.market_set(sym, games.step_price(price, base, vol, rng), price)

    @tasks.loop(minutes=5)
    async def market_ticker(self):
        try:
            await in_thread(self.tick_market)
        except Exception:
            log.exception("market tick failed")

    @market_ticker.before_loop
    async def _before_market(self):
        await self.bot.wait_until_ready()

    def prices(self):
        m = self.db.market_get()
        return {s: m[s]["price"] if s in m else v[1] for s, v in games.SYMBOLS.items()}

    def portfolio_value(self, g, u):
        p = self.prices()
        return sum(games.sell_value(p.get(sym, 0), q) for sym, (q, _) in self.db.hold_all(g, u).items())

    @market.command(name="prices", description="See current prices.")
    async def market_prices(self, interaction: discord.Interaction):
        m = self.db.market_get()
        lines = []
        for sym, (name, base, _) in games.SYMBOLS.items():
            row = m.get(sym)
            price, prev = (row["price"], row["prev"]) if row else (base, base)
            ch = (price / prev - 1) * 100 if prev else 0
            lines.append(f"{'📈' if ch >= 0 else '📉'} **{sym}** {name}: **{price:,.2f}** ({ch:+.1f}%)")
        await interaction.response.send_message(embed=embed("📊 Degen Exchange", "\n".join(lines) + "\n\n_1% fee on buys and sells. Fake money, real feelings._", BLUE))

    @market.command(name="buy", description="Buy shares.")
    @app_commands.choices(symbol=SYM_CHOICES)
    async def market_buy(self, interaction: discord.Interaction, symbol: str, shares: app_commands.Range[int, 1, 100000]):
        g, u = interaction.guild.id, interaction.user.id
        if symbol not in games.SYMBOLS:
            return await interaction.response.send_message("Unknown symbol.", ephemeral=True)
        price = self.prices()[symbol]
        cost = games.buy_cost(price, shares)
        if not self.db.debit(g, u, cost):
            return await interaction.response.send_message(f"{shares} {symbol} costs {coins(cost)}. You can't afford it.", ephemeral=True)
        q, c = self.db.hold_get(g, u, symbol)
        self.db.hold_set(g, u, symbol, q + shares, c + cost)
        await interaction.response.send_message(f"📈 Bought **{shares} {symbol}** @ {price:,.2f} for {coins(cost)}.")

    @market.command(name="sell", description="Sell shares.")
    @app_commands.choices(symbol=SYM_CHOICES)
    async def market_sell(self, interaction: discord.Interaction, symbol: str, shares: app_commands.Range[int, 1, 100000]):
        g, u = interaction.guild.id, interaction.user.id
        q, c = self.db.hold_get(g, u, symbol)
        if symbol not in games.SYMBOLS or q < shares:
            return await interaction.response.send_message(f"You only own {q} {symbol}.", ephemeral=True)
        price = self.prices()[symbol]
        val = games.sell_value(price, shares)
        cost_part = c * shares // q
        self.db.hold_set(g, u, symbol, q - shares, c - cost_part)
        self.db.credit(g, u, val)
        pl = val - cost_part
        await interaction.response.send_message(f"📉 Sold **{shares} {symbol}** @ {price:,.2f} for {coins(val)} ({pl:+,} P/L).")

    @market.command(name="portfolio", description="See your holdings and profit/loss.")
    async def market_portfolio(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild.id
        hold, p = self.db.hold_all(g, user.id), self.prices()
        if not hold:
            return await interaction.response.send_message(f"{user.display_name} owns nothing. `/market buy`.", ephemeral=True)
        lines, total, cost = [], 0, 0
        for sym, (q, c) in hold.items():
            val = games.sell_value(p[sym], q)
            total += val
            cost += c
            lines.append(f"**{sym}** x{q}: {coins(val)} ({val - c:+,})")
        lines.append(f"\n**Total:** {coins(total)} ({total - cost:+,})")
        await interaction.response.send_message(embed=embed(f"💼 {user.display_name}'s portfolio", "\n".join(lines), GREEN if total >= cost else RED))


class ProposalView(discord.ui.View):
    def __init__(self, cog, proposer, target):
        super().__init__(timeout=90)
        self.cog, self.proposer, self.target = cog, proposer, target
        self.message = None
        self.done = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message("This proposal isn't for you.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="I do", style=discord.ButtonStyle.success, emoji="💍")
    async def accept(self, interaction, button):
        if self.done:
            return
        self.done = True
        g, db = interaction.guild.id, self.cog.db
        if db.spouse_of(g, self.proposer.id) or db.spouse_of(g, self.target.id) or not db.inv_take(g, self.proposer.id, "ring"):
            self.stop()
            return await interaction.response.edit_message(content="Proposal fell through (someone's taken, or no ring).", view=None)
        db.marry(g, self.proposer.id, self.target.id)
        self.stop()
        await interaction.response.edit_message(
            content=f"💒 {self.proposer.mention} and {self.target.mention} are now married! Congrats 🎉", view=None)

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def decline(self, interaction, button):
        self.done = True
        self.stop()
        await interaction.response.edit_message(content=f"💔 {self.target.display_name} said no. Ouch.", view=None)

    async def on_timeout(self):
        if not self.done and self.message:
            try:
                await self.message.edit(content="Left on read. Proposal expired. 💤", view=None)
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Life(bot))
