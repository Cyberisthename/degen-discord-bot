"""Drive the new Degen slash commands + views with fake interactions."""
import asyncio
import random
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import games, memory
from lannerbot.db import START_COINS
from lannerbot.cogs.arcade import MinesView, HiLoView, RRView, ScratchView
from tests.test_cogs import env, make_interaction, sent_text, member  # noqa: F401  (env is a fixture)

G = 100


def find(env, path):
    parts = path.split()
    cmd = env.bot.tree.get_command(parts[0])
    for p in parts[1:]:
        cmd = cmd.get_command(p)
    return cmd


async def run(env, path, as_=None, **kw):
    cmd = find(env, path)
    i = make_interaction(env.guild, as_ or env.a)
    i.channel.id = 55
    i.channel_id = 55
    i.original_response = AsyncMock(return_value=MagicMock(edit=AsyncMock(), id=4242))
    cog = cmd.binding
    assert await cog.interaction_check(i), sent_text(i)
    await cmd.callback(cog, i, **kw)
    return i


def bal(env, u=1):
    return env.db.balance(G, u)


def test_command_surface(env):
    names = {c.qualified_name for c in env.bot.tree.walk_commands()}
    new = {"weekly", "beg", "crime", "bail", "heist", "lottery buy", "lottery info", "bounty place", "bounty list", "bounty hunt",
           "profile", "achievements", "marry", "divorce", "shop list", "shop buy", "shop sell", "inventory", "use",
           "pet adopt", "pet feed", "pet play", "pet status", "market prices", "market buy", "market sell", "market portfolio",
           "mines", "plinko", "hilo", "scratch", "russianroulette", "horserace", "rps", "tictactoe",
           "hangman", "wordle", "emojiguess", "counting", "giveaway start", "giveaway end", "confess", "afk", "remind",
           "snipe", "editsnipe", "rizz", "cook", "story", "aita", "debate", "brainrot", "fakenews", "help",
           "memory view", "memory lore", "memory forget", "memory wipe", "memory addlore", "remember",
           "setup confessions", "setup starboard", "setup counting", "setup persona"}
    assert new <= names, new - names
    assert len(new) >= 55
    # Discord limits are per type: 100 top-level slash commands, 5 user and 5 message context menus
    assert len(env.bot.tree.get_commands(type=discord.AppCommandType.chat_input)) <= 100
    assert len(env.bot.tree.get_commands(type=discord.AppCommandType.user)) <= 5
    assert len(env.bot.tree.get_commands(type=discord.AppCommandType.message)) <= 5
    for c in env.bot.tree.walk_commands():
        assert len(c.description) <= 100, c.qualified_name


# ---------------------------------------------------------------- grind
async def test_weekly_beg(env):
    await run(env, "weekly")
    assert bal(env) == START_COINS + games.weekly_reward(1)
    i = await run(env, "weekly")
    assert "isn't ready" in sent_text(i)
    await run(env, "beg")
    assert bal(env) >= START_COINS + games.weekly_reward(1)
    i = await run(env, "beg")
    assert "Stop begging" in sent_text(i)


async def test_crime_jail_and_bail(env, monkeypatch):
    monkeypatch.setattr(games, "crime_outcome", lambda rng=random, bonus=0.0: ("jail", 0))
    i = await run(env, "crime")
    assert "jail" in sent_text(i).lower() and env.db.stat_get(G, 1, "jails") == 1
    cmd = env.bot.tree.get_command("rob")
    j = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, j, env.b)
    assert "jail" in sent_text(j)                       # jailed players can't rob
    env.db.cd_set(G, 1, "crime", 0)
    i = await run(env, "crime")
    assert "in jail" in sent_text(i)
    before = bal(env)
    await run(env, "bail")
    assert bal(env) == before - games.BAIL_COST
    i = await run(env, "bail")
    assert "not in jail" in sent_text(i)


async def test_crime_win_and_fine(env, monkeypatch):
    monkeypatch.setattr(games, "crime_outcome", lambda rng=random, bonus=0.0: ("win", 400))
    await run(env, "crime")
    assert bal(env) == START_COINS + 400
    env.db.cd_set(G, 1, "crime", 0)
    monkeypatch.setattr(games, "crime_outcome", lambda rng=random, bonus=0.0: ("fine", 200))
    await run(env, "crime")
    assert bal(env) == START_COINS + 200


async def test_bail_with_jail_card(env):
    env.db.cd_set(G, 1, "jail", time.time() + 600)
    env.db.inv_add(G, 1, "jailcard")
    b = bal(env)
    await run(env, "bail")
    assert bal(env) == b and env.db.inv_qty(G, 1, "jailcard") == 0


async def test_heist_success_and_fail_and_cancel(env, monkeypatch):
    monkeypatch.setattr(games, "heist_resolve", lambda n, rng=random: True)
    await run(env, "heist", stake="200")
    # nobody joined -> refunded
    assert bal(env) == START_COINS
    cog = env.bot.get_cog("Grind")
    from lannerbot.cogs.grind import HeistLobby
    lobby = HeistLobby(cog, G, 200)
    assert lobby.add(1) and lobby.add(2) and not lobby.add(2)
    assert bal(env) == START_COINS - 200
    await lobby.resolve()
    pay = int(200 * games.heist_multiplier(2))
    assert bal(env) == START_COINS - 200 + pay and env.db.stat_get(G, 1, "heists_won") == 1
    monkeypatch.setattr(games, "heist_resolve", lambda n, rng=random: False)
    lobby = HeistLobby(cog, G, 100)
    lobby.add(1); lobby.add(2)
    b = bal(env)
    await lobby.resolve()
    assert bal(env) == b and env.db.cd_remaining(G, 1, "jail", 0) > 0 and env.db.cd_remaining(G, 2, "jail", 0) > 0


async def test_lottery_buy_and_draw(env):
    i = await run(env, "lottery buy", tickets=3)
    assert bal(env) == START_COINS - 300 and "Pot" in sent_text(i)
    await run(env, "lottery buy", as_=env.b, tickets=1)
    i = await run(env, "lottery info")
    assert "400" in sent_text(i)
    chan = MagicMock(send=AsyncMock())
    env.guild.channels[55] = chan
    winner, pot = await env.bot.get_cog("Grind").run_draw(env.guild)
    assert winner in (1, 2) and pot == 400
    chan.send.assert_awaited()
    assert env.db.lottery_tickets(G) == {}
    assert bal(env, winner) >= START_COINS - 100 + 400 - (200 if winner == 1 else 0) - 0
    assert await env.bot.get_cog("Grind").run_draw(env.guild) == (None, 0)


async def test_lottery_ticker_draws_once_per_day(env):
    cog = env.bot.get_cog("Grind")
    env.bot._connection._guilds = {}
    env.db.lottery_add(G, 1, 2)
    calls = []
    async def fake_draw(guild, rng=random):
        calls.append(guild.id); return None, 0
    cog.run_draw = fake_draw
    env.bot.__class__.guilds = property(lambda self: [env.guild])
    try:
        from datetime import datetime
        from lannerbot.util import TZ
        await cog.lottery_tick(datetime(2026, 12, 7, 19, 0, tzinfo=TZ))   # too early
        assert calls == []
        await cog.lottery_tick(datetime(2026, 12, 7, 20, 5, tzinfo=TZ))
        await cog.lottery_tick(datetime(2026, 12, 7, 21, 0, tzinfo=TZ))   # same day: no second draw
        assert calls == [G]
    finally:
        del env.bot.__class__.guilds


async def test_bounty_flow(env, monkeypatch):
    i = await run(env, "bounty place", user=env.b, amount="200")  # Alice places on Bob (user kw is the target)
    assert env.db.bounty_total(G, 2) == 200 and bal(env) == START_COINS - 200
    i = await run(env, "bounty list")
    assert "Most Wanted" in sent_text(i)
    monkeypatch.setattr(random, "random", lambda: 0.0)
    carol = member(3, "Carol")
    env.guild.members[3] = carol
    cmd = find(env, "bounty hunt")
    j = make_interaction(env.guild, carol)
    await cmd.callback(cmd.binding, j, env.b)
    assert bal(env, 3) == START_COINS + 200 and env.db.bounty_total(G, 2) == 0 and env.db.stat_get(G, 3, "bounties") == 1
    j = make_interaction(env.guild, carol)
    await cmd.callback(cmd.binding, j, env.b)
    assert "no bounty" in sent_text(j)


# ---------------------------------------------------------------- life
async def test_shop_inventory_use(env):
    await run(env, "shop list")
    env.db.set_coins(G, 1, 10_000)
    await run(env, "shop buy", item="shield", quantity=2)
    assert bal(env) == 10_000 - 2 * games.ITEMS["shield"]["price"] and env.db.inv_qty(G, 1, "shield") == 2
    i = await run(env, "inventory")
    assert "Shield" in sent_text(i)
    i = await run(env, "shop buy", item="ring", quantity=50)
    assert "short" in sent_text(i)
    await run(env, "shop sell", item="shield", quantity=1)
    assert env.db.inv_qty(G, 1, "shield") == 1
    i = await run(env, "shop sell", item="shield", quantity=5)
    assert "don't have" in sent_text(i)
    # use items
    env.db.inv_add(G, 1, "charm"); env.db.inv_add(G, 1, "xpboost"); env.db.inv_add(G, 1, "lootbox")
    await run(env, "use", item="charm")
    assert env.db.cd_remaining(G, 1, "luck", 0) > 0
    await run(env, "use", item="xpboost")
    assert env.db.cd_remaining(G, 1, "xpboost", 0) > 0
    b = bal(env)
    await run(env, "use", item="lootbox")
    assert env.db.inv_qty(G, 1, "lootbox") == 0 and (bal(env) > b or sum(env.db.inv_all(G, 1).values()) > 1)
    i = await run(env, "use", item="jailcard")
    assert "don't own" in sent_text(i)


async def test_shield_blocks_rob(env):
    env.db.set_coins(G, 1, 1000); env.db.set_coins(G, 2, 1000)
    env.db.inv_add(G, 2, "shield")
    cmd = env.bot.tree.get_command("rob")
    j = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, j, env.b)
    assert "shield" in sent_text(j) and env.db.inv_qty(G, 2, "shield") == 0
    assert bal(env, 1) == 900 and bal(env, 2) == 1100


async def test_pet_and_work_bonus(env, monkeypatch):
    env.db.set_coins(G, 1, 5000)
    await run(env, "pet adopt", kind="cat", name="Mittens")
    assert bal(env) == 5000 - games.PET_PRICE and env.db.pet_get(G, 1)["name"] == "Mittens"
    i = await run(env, "pet adopt", kind="dog", name="x")
    assert "already" in sent_text(i)
    i = await run(env, "pet feed")
    assert "out of" in sent_text(i)
    env.db.inv_add(G, 1, "petfood")
    await run(env, "pet feed")
    assert env.db.pet_get(G, 1)["xp"] == 15
    await run(env, "pet play")
    assert env.db.pet_get(G, 1)["xp"] > 15
    i = await run(env, "pet play")
    assert "tired" in sent_text(i)
    i = await run(env, "pet status")
    assert "Mittens" in sent_text(i)
    # fed pet at level >1 boosts work
    env.db.pet_update(G, 1, xp=2000)
    monkeypatch.setattr(random, "random", lambda: 0.5)
    monkeypatch.setattr(random, "choice", lambda seq: (("job", 100, 100) if isinstance(seq[0], tuple) else seq[0]))
    monkeypatch.setattr(random, "randint", lambda a, b: 100)
    b = bal(env)
    await run(env, "work")
    assert bal(env) - b > 100


async def test_marriage_flow(env):
    i = await run(env, "marry", user=env.b)
    assert "Ring" in sent_text(i)
    env.db.inv_add(G, 1, "ring")
    i = await run(env, "marry", user=env.b)
    view = i.response.send_message.call_args.kwargs["view"]
    wrong = make_interaction(env.guild, env.a); wrong.user = env.a
    assert not await view.interaction_check(wrong)
    ok = make_interaction(env.guild, env.b)
    assert await view.interaction_check(ok)
    await view.accept.callback(ok)
    assert env.db.spouse_of(G, 1) == 2 and env.db.inv_qty(G, 1, "ring") == 0
    i = await run(env, "marry", user=env.b)
    assert "already taken" in sent_text(i)
    i = await run(env, "profile", user=env.b)
    await run(env, "divorce")
    assert env.db.spouse_of(G, 1) is None
    i = await run(env, "divorce")
    assert "not married" in sent_text(i)


async def test_market(env):
    cog = env.bot.get_cog("Life")
    cog.seed_market()
    i = await run(env, "market prices")
    assert "DEGE" in sent_text(i)
    env.db.set_coins(G, 1, 100_000)
    await run(env, "market buy", symbol="DEGE", shares=10)
    qty, cost = env.db.hold_get(G, 1, "DEGE")
    assert qty == 10 and cost == games.buy_cost(100, 10) and bal(env) == 100_000 - cost
    cog.tick_market(random.Random(1))
    new = env.db.market_get()["DEGE"]
    assert new["price"] != 100 and new["prev"] == 100
    i = await run(env, "market portfolio")
    assert "DEGE" in sent_text(i)
    await run(env, "market sell", symbol="DEGE", shares=4)
    assert env.db.hold_get(G, 1, "DEGE")[0] == 6
    i = await run(env, "market sell", symbol="DEGE", shares=99)
    assert "only own" in sent_text(i)
    env.db.set_coins(G, 2, 10)
    i = await run(env, "market buy", as_=env.b, symbol="BROK", shares=5)
    assert "can't afford" in sent_text(i) and env.db.hold_get(G, 2, "BROK")[0] == 0


async def test_achievements_granted_once(env):
    cog = env.bot.get_cog("Life")
    env.db.set_coins(G, 1, 20_000)
    env.db.record_result(G, 1, 6000)
    new = await cog.grant_new(G, 1)
    assert {"first_blood", "high_roller", "rich"} <= set(new)
    assert await cog.grant_new(G, 1) == []
    assert bal(env) >= 20_000 + 100 + 500 + 300
    i = await run(env, "achievements")
    assert "High Roller" in sent_text(i)
    # the global listener announces them
    env.db.stat_add(G, 1, "jails")
    inter = make_interaction(env.guild, env.a)
    await cog.on_app_command_completion(inter, MagicMock())
    assert "Jailbird" in sent_text(inter)


# ---------------------------------------------------------------- arcade
def arcade(env):
    return env.bot.get_cog("Arcade")


async def test_mines_cashout_and_boom(env):
    cog = arcade(env)
    env.db.debit(G, 1, 100)
    cog.busy.add((G, 1))
    v = MinesView(cog, 1, G, 100, 3, board={0, 1, 2})
    i = make_interaction(env.guild, env.a)
    await v.tiles[10].callback(i)
    await v.tiles[11].callback(make_interaction(env.guild, env.a))
    assert v.mult == games.mines_multiplier(20, 3, 2) > 1
    cash = make_interaction(env.guild, env.a)
    await v.cash_cb(cash)
    assert bal(env) == START_COINS - 100 + int(100 * v.mult) and (G, 1) not in cog.busy and v.over
    # boom
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    b = bal(env)
    v = MinesView(cog, 1, G, 100, 3, board={0, 1, 2})
    await v.tiles[0].callback(make_interaction(env.guild, env.a))
    assert bal(env) == b and v.over and env.db.user(G, 1)["lost"] >= 100
    # cashing out without picking is blocked
    v = MinesView(cog, 1, G, 100, 3, board={0, 1, 2})
    j = make_interaction(env.guild, env.a)
    await v.cash_cb(j)
    assert "at least one" in sent_text(j)


async def test_mines_timeout_autocashes(env):
    cog = arcade(env)
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = MinesView(cog, 1, G, 100, 3, board={0, 1, 2})
    await v.tiles[10].callback(make_interaction(env.guild, env.a))
    mult = v.mult
    await v.on_timeout()
    assert bal(env) == START_COINS - 100 + int(100 * mult) and (G, 1) not in cog.busy


async def test_mines_command_validates_bet(env):
    i = await run(env, "mines", bet="99999999")
    assert "only have" in sent_text(i)
    await run(env, "mines", bet="100", mines=3)
    assert bal(env) == START_COINS - 100 and (G, 1) in arcade(env).busy
    i = await run(env, "mines", bet="100")
    assert "current game" in sent_text(i)


async def test_hilo_flow(env, monkeypatch):
    cog = arcade(env)
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = HiLoView(cog, 1, G, 100, start=8)
    monkeypatch.setattr(random, "randint", lambda a, b: 12)
    await v.higher.callback(make_interaction(env.guild, env.a))
    assert v.streak == 1 and v.cur == 12 and v.mult == pytest.approx(games.hilo_step_mult(8, "higher"))
    assert not v.cash.disabled
    await v.cash.callback(make_interaction(env.guild, env.a))
    assert bal(env) == START_COINS - 100 + int(100 * v.mult)
    # loss
    env.db.debit(G, 1, 100); cog.busy.add((G, 1)); b = bal(env)
    v = HiLoView(cog, 1, G, 100, start=8)
    monkeypatch.setattr(random, "randint", lambda a, b: 3)
    await v.higher.callback(make_interaction(env.guild, env.a))
    assert v.over and bal(env) == b
    # extremes disable the impossible button
    assert HiLoView(cog, 1, G, 1, start=14).higher.disabled and HiLoView(cog, 1, G, 1, start=2).lower.disabled


async def test_russian_roulette(env):
    cog = arcade(env)
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = RRView(cog, 1, G, 100, bullet=3)
    for _ in range(2):
        await v.pull.callback(make_interaction(env.guild, env.a))
    assert v.pulls == 2 and v.mult == games.rr_multiplier(2)
    await v.cash.callback(make_interaction(env.guild, env.a))
    assert bal(env) == START_COINS - 100 + int(100 * games.rr_multiplier(2))
    env.db.debit(G, 1, 100); cog.busy.add((G, 1)); b = bal(env)
    v = RRView(cog, 1, G, 100, bullet=0)
    j = make_interaction(env.guild, env.a)
    await v.pull.callback(j)
    assert v.over and bal(env) == b and (G, 1) not in cog.busy
    # surviving to the last chamber auto-cashes out
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = RRView(cog, 1, G, 100, bullet=5)
    for _ in range(5):
        await v.pull.callback(make_interaction(env.guild, env.a))
    assert v.over


async def test_scratch(env):
    cog = arcade(env)
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = ScratchView(cog, 1, G, 100, cells=["💎"] * 3 + ["🪙", "🍀", "🔥"])
    await v.btns[0].callback(make_interaction(env.guild, env.a))
    assert 0 in v.shown and not v.done
    await v.children[-1].callback(make_interaction(env.guild, env.a))  # reveal all
    assert v.done and bal(env) == START_COINS - 100 + 200
    env.db.debit(G, 1, 100); cog.busy.add((G, 1))
    v = ScratchView(cog, 1, G, 100, cells=["🪙", "🍀", "💎", "👑", "🔥", "🪙"])
    await v.on_timeout()
    assert v.done and (G, 1) not in cog.busy


async def test_plinko_horserace_dont_leak_coins(env):
    random.seed(4)
    for risk in ("low", "med", "high"):
        await run(env, "plinko", bet="50", risk=risk)
        assert (G, 1) not in arcade(env).busy
    for h in range(5):
        await run(env, "horserace", bet="50", horse=h)
        assert (G, 1) not in arcade(env).busy
    assert bal(env) >= 0 and env.db.stat_get(G, 1, "games") == 8


async def test_rps_vs_bot_and_player(env, monkeypatch):
    i = await run(env, "rps", bet="100")
    view = i.response.send_message.call_args.kwargs["view"]
    assert bal(env) == START_COINS - 100
    monkeypatch.setattr(random, "choice", lambda seq: "scissors")
    j = make_interaction(env.guild, env.a)
    await view.children[0].callback(j)  # rock beats scissors
    assert bal(env) == START_COINS - 100 + 195
    # player vs player: paper beats rock, winner takes both stakes
    from lannerbot.cogs.arcade import RPSView
    cog = arcade(env)
    a0, b0 = bal(env, 1), bal(env, 2)
    env.db.debit(G, 1, 50); env.db.debit(G, 2, 50)
    v = RPSView(cog, G, env.a, env.b, 50)
    v.message = MagicMock(edit=AsyncMock())
    await v.make_cb("paper")(make_interaction(env.guild, env.a))
    await v.make_cb("rock")(make_interaction(env.guild, env.b))
    assert v.done and bal(env, 1) == a0 + 50 and bal(env, 2) == b0 - 50


async def test_tictactoe_win_and_refund(env):
    from lannerbot.cogs.arcade import TTTView
    cog = arcade(env)
    env.db.debit(G, 1, 100); env.db.debit(G, 2, 100)
    v = TTTView(cog, G, env.a, env.b, 100)
    v.message = MagicMock(edit=AsyncMock())
    moves = [(1, env.a), (3, env.b), (0, env.a), (4, env.b), (2, env.a)]  # X: 0,1,2
    for cell, who in moves:
        await v.cells[cell].callback(make_interaction(env.guild, who))
    assert v.over and bal(env, 1) == START_COINS + 100 and bal(env, 2) == START_COINS - 100
    # wrong turn rejected
    v = TTTView(cog, G, env.a, env.b, 0)
    j = make_interaction(env.guild, env.b)
    await v.cells[0].callback(j)
    assert "Not your turn" in sent_text(j)
    # abandoned game refunds
    env.db.debit(G, 1, 40); env.db.debit(G, 2, 40); b1, b2 = bal(env, 1), bal(env, 2)
    v = TTTView(cog, G, env.a, env.b, 40)
    v.message = MagicMock(edit=AsyncMock())
    await v.on_timeout()
    assert bal(env, 1) == b1 + 40 and bal(env, 2) == b2 + 40


# ---------------------------------------------------------------- party
async def test_hangman_wordle_emoji(env, monkeypatch):
    from lannerbot.cogs.party import HangmanView, WordleView
    cog = env.bot.get_cog("Party")
    v = HangmanView(cog, "pizza")
    for ch in "pizx":
        await v.handle(make_interaction(env.guild, env.a), ch)
    assert v.wrong == {"x"} and v.guessed == set("piz")
    j = make_interaction(env.guild, env.a)
    await v.handle(j, "p")
    assert "Already" in sent_text(j)
    await v.handle(make_interaction(env.guild, env.b), "a")
    assert v.over and bal(env, 2) == START_COINS + 150
    v = HangmanView(cog, "pizza")
    for ch in "qwerty"[:6]:
        await v.handle(make_interaction(env.guild, env.a), ch)
    assert v.over and bal(env) == START_COINS
    # wordle
    w = WordleView(cog, 1, G, "crane")
    await w.handle(make_interaction(env.guild, env.a), "slate")
    j = make_interaction(env.guild, env.a)
    await w.handle(j, "abc")
    assert "Five letters" in sent_text(j)
    await w.handle(make_interaction(env.guild, env.a), "CRANE")
    assert w.over and bal(env) == START_COINS + 600 and env.db.stat_get(G, 1, "wordles") == 1
    # wordle cooldown through the command
    await run(env, "wordle")
    i = await run(env, "wordle")
    assert "Next wordle" in sent_text(i)
    # emoji guess
    monkeypatch.setattr(random, "choice", lambda seq: ("🦁👑", "lion king"))
    msg = NS(author=env.b, content="Lion King!", channel=NS(id=55))
    env.bot.wait_for = AsyncMock(return_value=msg)
    i = await run(env, "emojiguess")
    assert bal(env, 2) >= START_COINS + 150
    assert games.emoji_answer_ok("Lion  King!", "lion king")
    env.bot.wait_for = AsyncMock(side_effect=asyncio.TimeoutError)
    i = await run(env, "emojiguess")
    assert "Nobody got it" in sent_text(i)


def fake_msg(author, content, channel_id=77):
    m = MagicMock()
    m.author, m.content, m.guild = author, content, NS(id=G)
    m.author.bot = False
    m.channel = MagicMock(id=channel_id, send=AsyncMock())
    m.add_reaction, m.reply = AsyncMock(), AsyncMock()
    m.mentions = []
    return m


async def test_counting_game(env):
    cog = env.bot.get_cog("Party")
    env.db.set_setting(G, "counting_channel", 77)
    for n, who in [("1", env.a), ("2", env.b), ("3", env.a)]:
        assert await cog.handle_counting(fake_msg(who, n))
    assert cog.counting_state(G)[0] == 3
    assert not await cog.handle_counting(fake_msg(env.a, "lol hi"))        # chatter ignored
    assert not await cog.handle_counting(fake_msg(env.a, "4", channel_id=1))  # other channel ignored
    m = fake_msg(env.a, "4")                                              # same user twice in a row
    await cog.handle_counting(m)
    assert cog.counting_state(G)[0] == 0 and cog.counting_state(G)[2] == 3 and "twice" in m.channel.send.call_args.args[0]
    await cog.handle_counting(fake_msg(env.a, "1"))
    m = fake_msg(env.b, "5")
    await cog.handle_counting(m)
    assert cog.counting_state(G)[0] == 0 and "instead of 2" in m.channel.send.call_args.args[0]
    # milestone reward
    env.db.kv_set(f"count:{G}", 99); env.db.kv_set(f"countlast:{G}", 2)
    b = bal(env)
    await cog.handle_counting(fake_msg(env.a, "100"))
    assert bal(env) == b + 100


async def test_giveaway_lifecycle(env):
    cog = env.bot.get_cog("Party")
    env.bot.get_guild = lambda i: env.guild
    chan = MagicMock(send=AsyncMock()); env.guild.channels[55] = chan
    env.db.set_coins(G, 1, 2000)
    i = await run(env, "giveaway start", prize="500", duration="1m", winners=2)
    await run(env, "giveaway start", prize="300", duration="30s")
    await run(env, "giveaway start", prize="a cool hat", duration="5m")
    assert bal(env) == 2000 - 800
    gid = 1
    assert env.db.giveaway_get(gid)["message_id"] == 4242
    for u in (2, 3, 4):
        env.db.giveaway_enter(gid, u)
    winners = await cog.finish_giveaway(env.db.giveaway_get(gid))
    assert len(winners) == 2 and set(winners) <= {2, 3, 4}
    assert sum(env.db.balance(G, w) - START_COINS for w in winners) == 500
    # nobody enters: host refunded
    await cog.finish_giveaway(env.db.giveaway_get(2))
    assert bal(env) == 2000 - 500
    # bad duration / bad prize
    i = await run(env, "giveaway start", prize="500", duration="never")
    assert "Duration" in sent_text(i)
    i = await run(env, "giveaway start", prize="99999999", duration="5m")
    assert "only have" in sent_text(i)
    assert env.db.giveaway_get(3)["prize_coins"] == 0 and env.db.giveaway_get(3)["prize_text"] == "a cool hat"


async def test_confess_afk_remind_snipe(env):
    cog = env.bot.get_cog("Party")
    i = await run(env, "confess", text="i secretly like pineapple pizza")
    assert "No confessions channel" in sent_text(i)
    chan = MagicMock(send=AsyncMock()); env.guild.channels[9] = chan
    env.db.set_setting(G, "confession_channel", 9)
    i = await run(env, "confess", text="i secretly like pineapple pizza @everyone")
    e = chan.send.call_args.kwargs["embed"]
    assert "#1" in e.title and "pineapple" in e.description and "@everyone" not in e.description.replace("@\u200beveryone", "")
    assert "Alice" not in str(e.to_dict())                              # anonymous
    i = await run(env, "confess", text="another one right away")
    assert "Slow down" in sent_text(i)
    i = await run(env, "confess", as_=env.b, text="my phone number is 555-123-4567")
    assert "clean" in sent_text(i).lower()
    # afk
    await run(env, "afk", reason="eating")
    ping = fake_msg(env.b, "yo <@1>")
    ping.mentions = [env.a]
    await cog.on_message(ping)
    assert "AFK" in ping.reply.call_args.args[0] and "eating" in ping.reply.call_args.args[0]
    back = fake_msg(env.a, "im back")
    await cog.on_message(back)
    assert env.db.afk_get(G, 1) is None and "Welcome back" in back.channel.send.call_args.args[0]
    # remind
    i = await run(env, "remind", when="nonsense", what="x")
    assert "Give me a time" in sent_text(i)
    i = await run(env, "remind", when="1m", what="take out trash")
    assert env.db.remind_pending_count(1) == 1
    env.bot.get_guild = lambda i: env.guild
    chan2 = MagicMock(send=AsyncMock()); env.guild.channels[55] = chan2
    await cog.party_tick(now=time.time() + 120)
    assert "take out trash" in chan2.send.call_args.args[0] and env.db.remind_pending_count(1) == 0
    # snipe
    i = await run(env, "snipe")
    assert "Nothing to snipe" in sent_text(i)
    deleted = fake_msg(env.a, "oops wrong chat", channel_id=55)
    await cog.on_message_delete(deleted)
    i = await run(env, "snipe")
    assert "oops wrong chat" in sent_text(i)
    before, after = fake_msg(env.a, "teh cat", 55), fake_msg(env.a, "the cat", 55)
    await cog.on_message_edit(before, after)
    i = await run(env, "editsnipe")
    assert "teh cat" in sent_text(i) and "the cat" in sent_text(i)


async def test_starboard(env):
    cog = env.bot.get_cog("Party")
    env.db.set_setting(G, "starboard_channel", 9); env.db.set_setting(G, "starboard_min", 2)
    board = MagicMock(send=AsyncMock(), id=9); env.guild.channels[9] = board
    origin = MagicMock(id=55)
    msg = MagicMock(content="iconic message", author=env.b, attachments=[], jump_url="https://x/y",
                    reactions=[NS(emoji="⭐", count=2)])
    env.b.display_avatar = NS(url="https://a/b.png")
    origin.fetch_message = AsyncMock(return_value=msg)
    env.guild.channels[55] = origin
    env.bot.get_guild = lambda i: env.guild
    payload = NS(emoji="⭐", guild_id=G, channel_id=55, message_id=1234)
    await cog.on_raw_reaction_add(payload)
    board.send.assert_awaited_once()
    assert bal(env, 2) == START_COINS + 50
    await cog.on_raw_reaction_add(payload)           # no double posts
    board.send.assert_awaited_once()


# ---------------------------------------------------------------- AI fun + memory
async def test_ai_commands_use_model_and_gate(env):
    ai = env.bot.get_cog("AI")
    ai.complete = AsyncMock(return_value="6/10, needs work\n\"are you a loan? you have my interest\"")
    for path, kw in [("rizz", {"user": env.b}), ("cook", {"a": env.a, "b": env.b}), ("story", {"prompt": "a raccoon casino"}),
                     ("aita", {"situation": "i ate my roommates leftovers"}), ("debate both", {"topic": "pineapple on pizza"}),
                     ("brainrot", {"text": "hello how are you"}), ("fakenews", {"user": env.b})]:
        ai.gate.user_last.clear()
        i = await run(env, path, **kw)
        assert i.followup.send.await_count == 1, path
        assert i.followup.send.call_args.kwargs["embed"].description, path
    sys_prompts = [c.kwargs["system"] for c in ai.complete.call_args_list]
    assert any("roast battle" in s for s in sys_prompts) and any("brainrot" in s.lower() for s in sys_prompts)
    assert all("slurs" in s.lower() or "gen-z" in s.lower() for s in sys_prompts)
    # cooldown
    i = await run(env, "story", prompt="again please")
    assert "Easy" in sent_text(i)
    # model down -> friendly fallback, no crash
    ai.gate.user_last.clear()
    ai.complete = AsyncMock(return_value=None)
    i = await run(env, "story", prompt="third time")
    assert "lagged" in sent_text(i)
    i = await run(env, "cook", a=env.a, b=env.a)
    assert "two different" in sent_text(i)


async def test_ai_commands_inject_memory(env):
    ai = env.bot.get_cog("AI")
    memory.store_facts(env.db, G, 2, ["is scared of pigeons"])
    ai.complete = AsyncMock(return_value="fine")
    await run(env, "fakenews", user=env.b)
    assert "scared of pigeons" in ai.complete.call_args.kwargs["system"]


async def test_memory_commands(env):
    i = await run(env, "memory view")
    assert "don't remember" in sent_text(i)
    i = await run(env, "remember", fact="main is Jett")
    assert env.db.mem_list(G, 1)[0]["source"] == "manual"
    i = await run(env, "remember", fact="main is Jett")
    assert "already" in sent_text(i)
    i = await run(env, "remember", fact="my phone number is 407-555-0199")
    assert "Can't store" in sent_text(i) and len(env.db.mem_list(G, 1)) == 1
    i = await run(env, "remember", fact="lives at 42 Wallaby Way")
    assert "Can't store" in sent_text(i)
    i = await run(env, "memory view", user=env.a)
    assert "main is Jett" in sent_text(i)
    await run(env, "remember", as_=env.b, fact="hates mondays")
    i = await run(env, "memory view", user=env.b)                     # view someone else's
    assert "hates mondays" in sent_text(i)
    await run(env, "memory addlore", fact="the server runs on spite")
    i = await run(env, "memory lore")
    assert "spite" in sent_text(i)
    # cap of 20 per user
    for n in range(30):
        env.db.mem_add(G, 1, f"fact {chr(97 + n)}{chr(97 + n)}{chr(97 + n)} zzz", "auto", memory.USER_CAP)
    assert len(env.db.mem_list(G, 1)) == memory.USER_CAP
    # forget wipes only me
    i = await run(env, "memory forget")
    assert env.db.mem_list(G, 1) == [] and env.db.mem_list(G, 2)
    # admin wipe: single user, guarded full wipe
    i = await run(env, "memory wipe", user=env.b)
    assert env.db.mem_list(G, 2) == []
    i = await run(env, "memory wipe")
    assert "confirm" in sent_text(i) and env.db.mem_list(G, memory.LORE_ID)
    i = await run(env, "memory wipe", confirm="YES")
    assert env.db.mem_list(G, memory.LORE_ID) == []


async def test_memory_extraction_after_n_chats(env, monkeypatch):
    from lannerbot import ai as ai_client
    ai = env.bot.get_cog("AI")
    ai.complete = AsyncMock(return_value="lol")
    monkeypatch.setattr(ai_client, "complete", AsyncMock(return_value=
        '{"facts": ["plays valorant", "phone is 555-123-4567", "calls Jake a bozo"], "lore": ["the server hates Mondays"]}'))
    tasks = []
    for n in range(memory.EXTRACT_EVERY):
        text = await ai.chat_reply(55, "Alice", f"message {n}", G, 1)
        assert text == "lol"
    await asyncio.gather(*list(ai.bg))
    facts = [r["fact"] for r in env.db.mem_list(G, 1)]
    assert facts == ["plays valorant", "calls Jake a bozo"]            # phone number filtered out
    assert [r["fact"] for r in env.db.mem_list(G, 0)] == ["the server hates Mondays"]
    # cooldown: another full batch right away doesn't trigger a second extraction
    ai_client.complete.reset_mock()
    for n in range(memory.EXTRACT_EVERY):
        await ai.chat_reply(55, "Alice", f"again {n}", G, 1)
    assert not ai.bg and ai_client.complete.await_count == 0


async def test_chat_prompt_includes_memories_and_survives_failure(env):
    ai = env.bot.get_cog("AI")
    memory.store_facts(env.db, G, 1, ["is addicted to roulette"])
    memory.store_facts(env.db, G, 2, ["Alice's rival"])
    memory.store_facts(env.db, G, 0, ["we all hate Kevin"])
    ai.complete = AsyncMock(return_value="ok")
    await ai.chat_reply(55, "Alice", "yo", G, 1, [(2, "Bob")])
    system = ai.complete.call_args.kwargs["system"]
    assert "Degen" in system and "addicted to roulette" in system and "Alice's rival" in system and "hate Kevin" in system
    # no memory for DMs/unknown ids: plain persona
    ai.complete.reset_mock()
    await ai.chat_reply(56, "Zed", "yo")
    assert "remember" not in ai.complete.call_args.kwargs["system"]
    # DB failure must not break chat
    ai.db = MagicMock(); ai.db.mem_list.side_effect = RuntimeError("boom")
    assert await ai.chat_reply(57, "Alice", "yo", G, 1) == "ok"


async def test_persona_is_degen_with_hard_lines():
    from lannerbot import ai as ai_client
    assert "Chat Revive" not in ai_client.SYSTEM_CHAT and "Degen" in ai_client.SYSTEM_CHAT
    for s in (ai_client.SYSTEM_FUN, ai_client.SYSTEM_BRAINROT, ai_client.HARD_LINES):
        assert "slurs" in s and "self-harm" in s


async def test_leaderboard_new_sorts(env):
    env.db.record_result(G, 1, -700); env.db.record_result(G, 2, 400)
    env.db.set_fields(G, 2, streak=5)
    cmd = env.bot.tree.get_command("leaderboard")
    for sort in ("coins", "xp", "streak", "won", "lost", "bigwin", "bigloss", "games"):
        i = make_interaction(env.guild, env.a)
        await cmd.callback(cmd.binding, i, sort)
        assert i.response.send_message.await_count == 1, sort
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "bigloss")
    assert "700" in sent_text(i)


async def test_setup_commands_and_help(env):
    chan = NS(id=9, mention="<#9>")
    i = await run(env, "setup confessions", channel=chan)
    assert env.db.get_setting(G, "confession_channel") == "9"
    await run(env, "setup starboard", channel=chan, stars=4)
    assert env.db.get_setting(G, "starboard_min") == "4"
    await run(env, "setup counting", channel=chan)
    assert env.db.get_setting(G, "counting_channel") == "9"
    i = await run(env, "help")
    assert "Degen" in sent_text(i)
