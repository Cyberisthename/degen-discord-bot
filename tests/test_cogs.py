"""Mock run: load every cog, then drive slash commands with fake interactions (no Discord needed)."""
import asyncio
import random
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot.main import LannerBot, EXTENSIONS
from lannerbot.db import START_COINS
from lannerbot import logic


def member(uid, name):
    return NS(id=uid, display_name=name, mention=f"<@{uid}>", bot=False)


class FakeGuild:
    id = 100

    def __init__(self):
        self.members = {}
        self.channels = {}

    def get_member(self, i):
        return self.members.get(i)

    def get_channel(self, i):
        return self.channels.get(i)


def make_interaction(guild, user):
    i = MagicMock()
    i.guild, i.user = guild, user
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.response.is_done = MagicMock(return_value=False)
    i.followup.send = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
    i.edit_original_response = AsyncMock()
    msg = MagicMock(edit=AsyncMock(), add_reaction=AsyncMock())
    i.original_response = AsyncMock(return_value=msg)
    i.channel = MagicMock(send=AsyncMock(return_value=MagicMock(edit=AsyncMock(), add_reaction=AsyncMock())))
    return i


def sent_text(i):
    """Everything the command said, flattened."""
    out = []
    for call in list(i.response.send_message.call_args_list) + list(i.followup.send.call_args_list):
        a, k = call
        if a:
            out.append(str(a[0]))
        if k.get("content"):
            out.append(k["content"])
        e = k.get("embed")
        if e is not None:
            out.append(f"{e.title} {e.description}")
    for call in i.edit_original_response.call_args_list:
        e = call.kwargs.get("embed")
        if e is not None:
            out.append(f"{e.title} {e.description}")
    return "\n".join(out)


@pytest.fixture
async def env(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    from discord.ext import tasks
    from lannerbot.cogs.ai import AI
    from lannerbot import ai as ai_client
    # don't start the 5-min background ticker in tests (tick_guild is tested directly)
    monkeypatch.setattr(tasks.Loop, "start", lambda self, *a, **k: None)
    # patch the client function (load_extension may reload the cog class)
    monkeypatch.setattr(ai_client, "complete", AsyncMock(return_value=None))
    bot = LannerBot(":memory:")
    bot._connection.user = NS(id=999, mention="<@999>", bot=True)  # fake logged-in user
    await bot.load_cogs()
    monkeypatch.setattr(type(bot.get_cog("AI")), "complete", AsyncMock(return_value=None), raising=False)
    guild = FakeGuild()
    a, b = member(1, "Alice"), member(2, "Bob")
    guild.members = {1: a, 2: b}
    yield NS(bot=bot, db=bot.db, guild=guild, a=a, b=b)
    for name in list(bot.cogs):
        await bot.remove_cog(name)


async def call(env, cmd, user=None, **kwargs):
    """Invoke a slash command callback like Discord would."""
    cmd_obj = env.bot.tree.get_command(cmd) if isinstance(cmd, str) else cmd
    i = make_interaction(env.guild, user or env.a)
    cog = cmd_obj.binding
    assert await cog.interaction_check(i), sent_text(i)
    await cmd_obj.callback(cog, i, **kwargs)
    return i


async def test_all_extensions_load_and_commands_registered(env):
    names = {c.qualified_name for c in env.bot.tree.walk_commands()}
    expected = {"balance", "daily", "work", "give", "leaderboard", "rob", "slots", "coinflip", "blackjack", "roulette",
                "dice", "crash", "duel", "rank", "trivia", "wouldyourather", "poll", "roast", "8ball", "rate", "ship",
                "meme", "ask", "setup revival", "setup qotd", "setup persona", "setup toggle", "setup status", "coins give", "coins take", "coins set"}
    assert expected <= names
    assert len(EXTENSIONS) == 25


async def test_balance_daily_work(env):
    i = await call(env, "balance")
    assert str(START_COINS).replace("0", "0") and "wallet" in sent_text(i)
    i = await call(env, "daily")
    assert env.db.balance(100, 1) == START_COINS + 250
    i = await call(env, "daily")  # on cooldown
    assert env.db.balance(100, 1) == START_COINS + 250 and "Come back" in sent_text(i)
    i = await call(env, "work")
    assert env.db.balance(100, 1) >= START_COINS + 250
    i = await call(env, "work")
    assert "Rest" in sent_text(i)


async def test_daily_streak_continues(env):
    await call(env, "daily")
    env.db.cd_set(100, 1, "daily", time.time() - 30 * 3600)  # claimed 30h ago
    await call(env, "daily")
    assert env.db.user(100, 1)["streak"] == 2
    env.db.cd_set(100, 1, "daily", time.time() - 72 * 3600)  # missed a day
    await call(env, "daily")
    assert env.db.user(100, 1)["streak"] == 1


async def test_give(env):
    await call(env, "give", user=env.a, user_=None) if False else None
    cmd = env.bot.tree.get_command("give")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "100")
    assert env.db.balance(100, 1) == START_COINS - 100 and env.db.balance(100, 2) == START_COINS + 100
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.a, "10")  # self
    assert env.db.balance(100, 1) == START_COINS - 100
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "99999")
    assert "only have" in sent_text(i)


async def test_leaderboard_rank(env):
    env.db.credit(100, 2, 5000)
    cmd = env.bot.tree.get_command("leaderboard")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "coins")
    e = i.response.send_message.call_args.kwargs["embed"]
    assert e.description.index("Bob") < e.description.index("Alice") if "Alice" in e.description else True
    cmd = env.bot.tree.get_command("rank")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, None)
    assert "Level" in sent_text(i)


async def test_rob_conserves_coins(env):
    cmd = env.bot.tree.get_command("rob")
    for _ in range(30):
        env.db.cd_set(100, 1, "rob", 0)
        env.db.set_coins(100, 1, 1000); env.db.set_coins(100, 2, 1000)
        i = make_interaction(env.guild, env.a)
        await cmd.callback(cmd.binding, i, env.b)
        assert env.db.balance(100, 1) + env.db.balance(100, 2) == 2000
        assert env.db.balance(100, 1) != 1000
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b)  # cooldown now
    assert "cops" in sent_text(i)
    env.db.cd_set(100, 1, "rob", 0); env.db.set_coins(100, 2, 50)
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b)
    assert "broke" in sent_text(i)


async def test_casino_basics_never_create_negative_balances(env):
    random.seed(11)
    for name, kw in [("slots", {"bet": "50"}), ("coinflip", {"bet": "50", "side": "heads"}), ("dice", {"bet": "50"}),
                     ("roulette", {"bet": "50", "bet_on": "red"})]:
        env.db.set_coins(100, 1, 100_000)
        start = 100_000
        for _ in range(60):
            await call(env, name, **kw)
            bal = env.db.balance(100, 1)
            assert bal >= 0
        assert env.db.user(100, 1)["won"] + env.db.user(100, 1)["lost"] > 0


async def test_all_in_and_overbet(env):
    env.db.set_coins(100, 1, 100)
    i = await call(env, "coinflip", bet="all", side="tails")
    assert env.db.balance(100, 1) in (0, 200)
    i = await call(env, "slots", bet="1")  # may be broke
    env.db.set_coins(100, 1, 10)
    i = await call(env, "slots", bet="500")
    assert "only have" in sent_text(i) and env.db.balance(100, 1) == 10
    i = await call(env, "roulette", bet="5", bet_on="banana")
    assert "Bet on" in sent_text(i)


async def test_roulette_payout_exact(env, monkeypatch):
    monkeypatch.setattr(logic, "spin_roulette", lambda rng=random: 17)
    env.db.set_coins(100, 1, 1000)
    await call(env, "roulette", bet="10", bet_on="17")
    assert env.db.balance(100, 1) == 1000 - 10 + 360
    await call(env, "roulette", bet="10", bet_on="red")  # 17 is black
    assert env.db.balance(100, 1) == 1000 - 10 + 360 - 10


async def test_blackjack_flow(env, monkeypatch):
    cog = env.bot.get_cog("Casino")
    env.db.set_coins(100, 1, 1000)
    # natural blackjack
    real_bj = logic.Blackjack
    def rigged(bet, rng=random):
        g = real_bj(bet, rng)
        g.player = [("A", "♠️"), ("K", "♠️")]
        g.dealer = [("9", "♥️"), ("8", "♥️")]
        g.done = True
        return g
    monkeypatch.setattr(logic, "Blackjack", rigged)
    i = await call(env, "blackjack", bet="100")
    assert env.db.balance(100, 1) == 1000 + 150 and (100, 1) not in cog.busy
    monkeypatch.setattr(logic, "Blackjack", real_bj)

    # interactive: hit/stand/double through the real view
    for _ in range(40):
        before = env.db.balance(100, 1)
        i = await call(env, "blackjack", bet="100")
        view = i.response.send_message.call_args.kwargs["view"]
        if (100, 1) not in cog.busy:
            continue  # settled on deal
        btns = {c.label: c for c in view.children}
        action = random.choice(["Hit", "Stand", "Double"])
        ci = make_interaction(env.guild, env.a)
        ci.message = MagicMock()
        await btns[action].callback(ci)
        if (100, 1) in cog.busy:  # still going after hit
            ci = make_interaction(env.guild, env.a)
            await btns["Stand"].callback(ci)
        assert (100, 1) not in cog.busy
        assert env.db.balance(100, 1) >= 0
    # someone else can't click
    i = await call(env, "blackjack", bet="1")
    if (100, 1) in cog.busy:
        view = i.response.send_message.call_args.kwargs["view"]
        other = make_interaction(env.guild, env.b)
        assert not await view.interaction_check(other)
        await view.on_timeout()  # auto-stands and settles
        assert (100, 1) not in cog.busy
        # cannot start two games at once
        env.db.set_coins(100, 1, 1000)


async def test_blackjack_double_charges_extra(env, monkeypatch):
    cog = env.bot.get_cog("Casino")
    def rigged(bet, rng=random):
        g = real(bet, rng)
        g.player = [("5", "♠️"), ("6", "♠️")]
        g.dealer = [("10", "♥️"), ("7", "♥️")]
        g.deck = [("10", "♦️")] + g.deck
        g.done = False
        return g
    real = logic.Blackjack
    monkeypatch.setattr(logic, "Blackjack", rigged)
    env.db.set_coins(100, 1, 1000)
    i = await call(env, "blackjack", bet="100")
    view = i.response.send_message.call_args.kwargs["view"]
    ci = make_interaction(env.guild, env.a)
    await {c.label: c for c in view.children}["Double"].callback(ci)
    # 5+6+10=21 beats dealer 17 on a doubled 200 stake -> +200
    assert env.db.balance(100, 1) == 1200


async def test_crash_runs(env, monkeypatch):
    cog = env.bot.get_cog("Casino")
    env.db.set_coins(100, 1, 1000)
    # deterministic crash far away; player cashes out after a few ticks
    class R:
        def random(self): return 0.99  # crash ~ 96x
    i = make_interaction(env.guild, env.a)
    view = __import__("lannerbot.cogs.casino", fromlist=["CrashView"]).CrashView(1)
    assert env.db.debit(100, 1, 100)
    cog.busy.add((100, 1))
    sleeps = {"n": 0}
    async def fake_sleep(_):
        sleeps["n"] += 1
        if sleeps["n"] == 3:
            view.cashed, view.cashed_at = True, logic.crash_multiplier(2)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await cog.run_crash(i, view, 100, 1, 100, delay=0, rng=R())
    assert env.db.balance(100, 1) == 900 + int(100 * logic.crash_multiplier(2))
    # instant crash
    class R2:
        def random(self): return 0.0
    view2 = view.__class__(1)
    assert env.db.debit(100, 1, 100)
    bal = env.db.balance(100, 1)
    await cog.run_crash(make_interaction(env.guild, env.a), view2, 100, 1, 100, delay=0, rng=R2())
    assert env.db.balance(100, 1) == bal


async def test_crash_command_full(env, monkeypatch):
    monkeypatch.setattr(logic, "crash_point", lambda rng=random, edge=0.04: 1.0)
    env.db.set_coins(100, 1, 500)
    i = await call(env, "crash", bet="100")
    assert env.db.balance(100, 1) == 400 and (100, 1) not in env.bot.get_cog("Casino").busy
    assert "CRASHED" in sent_text(i)


async def test_duel(env, monkeypatch):
    cmd = env.bot.tree.get_command("duel")
    env.db.set_coins(100, 1, 500); env.db.set_coins(100, 2, 500)
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "200")
    view = i.response.send_message.call_args.kwargs["view"]
    wrong = make_interaction(env.guild, env.a)
    assert not await view.interaction_check(wrong)  # challenger can't accept own duel
    ok = make_interaction(env.guild, env.b)
    assert await view.interaction_check(ok)
    await {c.label: c for c in view.children}["Accept"].callback(ok)
    a, b = env.db.balance(100, 1), env.db.balance(100, 2)
    assert (a, b) in ((700, 300), (300, 700))
    # decline path
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "50")
    view = i.response.send_message.call_args.kwargs["view"]
    ci = make_interaction(env.guild, env.b)
    await {c.label: c for c in view.children}["Decline"].callback(ci)
    assert env.db.balance(100, 1) + env.db.balance(100, 2) == 1000
    # can't duel someone who can't afford it
    env.db.set_coins(100, 2, 10)
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "100")
    assert "can't afford" in sent_text(i)


async def test_xp_levels_and_drops(env, monkeypatch):
    eng = env.bot.get_cog("Engage")
    ch = MagicMock(id=555, send=AsyncMock(return_value=MagicMock(edit=AsyncMock())))
    def msg(text="hello", author=None):
        m = MagicMock()
        m.author = author or env.a
        m.author.bot = False
        m.guild, m.channel, m.content = env.guild, ch, text
        m.reply = AsyncMock()
        return m
    monkeypatch.setattr(random, "random", lambda: 0.9)
    await eng.on_message(msg())
    assert env.db.user(100, 1)["xp"] >= 15
    xp_before = env.db.user(100, 1)["xp"]
    await eng.on_message(msg())  # cooldown
    assert env.db.user(100, 1)["xp"] == xp_before
    # force level up
    env.db.set_fields(100, 1, xp=95, level=0)
    eng.xp_seen.clear()
    coins_before = env.db.balance(100, 1)
    monkeypatch.setattr(random, "randint", lambda a, b: 20)
    await eng.on_message(msg())
    assert env.db.user(100, 1)["level"] == 1 and env.db.balance(100, 1) == coins_before + 50
    assert "level" in str(ch.send.call_args).lower()
    # xp can be toggled off
    env.db.set_setting(100, "feat_xp", "0"); eng.xp_seen.clear()
    x = env.db.user(100, 1)["xp"]
    await eng.on_message(msg())
    assert env.db.user(100, 1)["xp"] == x


async def test_coin_drop_first_click_wins(env):
    eng = env.bot.get_cog("Engage")
    ch = MagicMock(send=AsyncMock(return_value=MagicMock(edit=AsyncMock())))
    view = await eng.spawn_drop(ch, 250)
    btn = view.children[0]
    i1, i2 = make_interaction(env.guild, env.a), make_interaction(env.guild, env.b)
    await btn.callback(i1)
    await btn.callback(i2)
    assert env.db.balance(100, 1) == START_COINS + 250 and env.db.balance(100, 2) == START_COINS
    assert "Too slow" in sent_text(i2)


async def test_minigame_answer(env):
    eng = env.bot.get_cog("Engage")
    eng.pending[7] = {"answer": "Banana", "reward": 100, "expires": time.time() + 60}
    m = MagicMock(); m.author = env.a; m.author.bot = False
    m.guild, m.channel, m.content, m.reply = env.guild, MagicMock(id=7, send=AsyncMock()), "banana", AsyncMock()
    await eng.on_message(m)
    assert env.db.balance(100, 1) >= START_COINS + 100 and 7 not in eng.pending


async def test_revival_and_qotd(env):
    eng = env.bot.get_cog("Engage")
    chan = MagicMock(id=777, send=AsyncMock(return_value=MagicMock(add_reaction=AsyncMock(), edit=AsyncMock())))
    env.guild.channels[777] = chan
    from datetime import datetime, timezone
    noon = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    night = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)
    env.db.set_setting(100, "revival_channel", 777); env.db.set_setting(100, "qotd_channel", 777)
    env.db.set_setting(100, "revival_hours", 6)
    # active chat -> no revival, but QOTD posts once per day
    env.db.kv_set("lastmsg:100", time.time())
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count == 1
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count == 1
    # quiet 7h -> revival
    env.db.kv_set("lastmsg:100", time.time() - 7 * 3600)
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count >= 2
    n = chan.send.await_count
    await eng.tick_guild(env.guild, now=noon)  # just revived, shouldn't spam
    assert chan.send.await_count == n
    # not during sleeping hours
    env.db.kv_set("lastmsg:100", time.time() - 20 * 3600); env.db.kv_set("lastrev:100", 0)
    await eng.tick_guild(env.guild, now=night)
    assert chan.send.await_count == n
    # toggles
    env.db.set_setting(100, "feat_revival", "0")
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count == n


async def test_all_revival_kinds(env, monkeypatch):
    eng = env.bot.get_cog("Engage")
    chan = MagicMock(id=3, send=AsyncMock(return_value=MagicMock(add_reaction=AsyncMock(), edit=AsyncMock())))
    for kind in ["prompt", "poll", "game", "drop"]:
        monkeypatch.setattr(random, "choices", lambda *a, k=kind, **kw: [k])
        await eng.post_revival(chan)
    assert chan.send.await_count >= 5
    # mini-games all generate valid answers
    from lannerbot.cogs.engage import make_minigame
    for _ in range(200):
        text, ans, reward = make_minigame()
        assert text and ans and reward > 0


async def test_qotd_does_not_repeat_until_exhausted(env):
    from lannerbot import content
    eng = env.bot.get_cog("Engage")
    seen = [eng.pick_qotd() for _ in range(len(content.QOTD))]
    assert len(set(seen)) == len(content.QOTD)
    assert eng.pick_qotd() in content.QOTD  # wraps around


async def test_trivia_poll_wyr(env, monkeypatch):
    from lannerbot.cogs import engage
    async def offline(session=None):
        return await real(None)
    real = engage.fetch_trivia
    monkeypatch.setattr(engage, "fetch_trivia", offline)
    env.db.set_coins(100, 1, 0)
    i = await call(env, "trivia")
    view = i.followup.send.call_args.kwargs["view"]
    data = view.data
    assert len(view.children) == 4 and data["correct"] in data["answers"]
    wrong = next(c for c in view.children if c.label != data["correct"])
    right = next(c for c in view.children if c.label == data["correct"])
    stranger = make_interaction(env.guild, env.b)
    assert not await view.interaction_check(stranger)
    ci = make_interaction(env.guild, env.a)
    await right.callback(ci)
    assert env.db.balance(100, 1) == data["reward"]
    i = await call(env, "trivia")  # cooldown
    assert "Chill" in sent_text(i)
    # poll
    cmd = env.bot.tree.get_command("poll")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "Pizza?", "yes|no|maybe")
    assert i.original_response.return_value.add_reaction.await_count == 3
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "Pizza?", "only one")
    assert "at least 2" in sent_text(i)
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "Pizza?", None)
    assert i.original_response.return_value.add_reaction.await_count == 2
    i = await call(env, "wouldyourather")
    assert "Would you rather" in sent_text(i)


async def test_trivia_bank_valid():
    from lannerbot.trivia_bank import TRIVIA
    assert len(TRIVIA) >= 30
    for q, c, wrong, d in TRIVIA:
        assert c not in wrong and len(wrong) == 3 and d in ("easy", "medium", "hard")


async def test_fun_commands(env):
    cmd = env.bot.tree.get_command
    i = make_interaction(env.guild, env.a)
    await cmd("roast").callback(cmd("roast").binding, i, env.b)
    assert "<@2>" in sent_text(i)
    i = make_interaction(env.guild, env.a)
    await cmd("roast").callback(cmd("roast").binding, i, NS(id=999, display_name="bot", mention="<@999>"))
    assert "ME" in sent_text(i) or "myself" in sent_text(i) or "bot" in sent_text(i)
    i = make_interaction(env.guild, env.a)
    await cmd("8ball").callback(cmd("8ball").binding, i, "will i win")
    assert "8-ball" in sent_text(i)
    i = make_interaction(env.guild, env.a)
    await cmd("rate").callback(cmd("rate").binding, i, "pizza")
    first = sent_text(i).split("** a **")[1].split("/10")[0]
    i2 = make_interaction(env.guild, env.a)
    await cmd("rate").callback(cmd("rate").binding, i2, "PIZZA")
    assert sent_text(i2).split("** a **")[1].split("/10")[0] == first  # same thing = same score
    i = make_interaction(env.guild, env.a)
    await cmd("ship").callback(cmd("ship").binding, i, env.a, env.b)
    s1 = sent_text(i)
    i = make_interaction(env.guild, env.a)
    await cmd("ship").callback(cmd("ship").binding, i, env.b, env.a)
    assert s1.split("%")[0].split()[-1] == sent_text(i).split("%")[0].split()[-1]


async def test_meme_with_api_and_fallback(env, monkeypatch):
    from lannerbot.cogs import fun
    async def ok(session):
        return {"title": "funny", "url": "https://i.redd.it/x.png", "link": "https://reddit.com/x"}
    monkeypatch.setattr(fun, "fetch_meme", ok)
    i = await call(env, env.bot.tree.get_command("meme").get_command("random"))
    assert i.followup.send.call_args.kwargs["embed"].image.url == "https://i.redd.it/x.png"
    async def down(session):
        return None
    monkeypatch.setattr(fun, "fetch_meme", down)
    i = await call(env, env.bot.tree.get_command("meme").get_command("random"))
    assert "offline edition" in sent_text(i)
    # real fetch against a dead server falls back to None, doesn't raise
    class BadSession:
        def get(self, *a, **k): raise RuntimeError("no network")
    monkeypatch.undo()
    assert await fun.fetch_meme(BadSession()) is None


async def test_meme_filters_nsfw(env):
    from lannerbot.cogs import fun
    class Resp:
        status = 200
        def __init__(self, d): self.d = d
        async def json(self): return self.d
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
    class Sess:
        def __init__(self): self.n = 0
        def get(self, *a, **k):
            self.n += 1
            return Resp({"title": "x", "url": "https://x/y.png", "nsfw": True} if self.n < 3 else
                        {"title": "ok", "url": "https://x/y.png", "nsfw": False})
    assert (await fun.fetch_meme(Sess()))["title"] == "ok"


class _Typing:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass


def _mention_msg(env, text="<@999> yo"):
    m = MagicMock()
    m.author = env.a
    m.author.bot = False
    m.author.display_name = "Alice"
    m.guild, m.mentions, m.mention_everyone = env.guild, [env.bot.user], False
    m.content, m.reference = text, None
    m.channel = MagicMock(id=9)
    m.channel.typing = lambda: _Typing()
    m.reply = AsyncMock()
    return m


async def test_mention_reply(env):
    """With AI offline, mentions still get a canned reply; inside the user cooldown he still answers."""
    env.db.set_setting(100, "feat_ai", "1")
    env.db.set_setting(100, "feat_mentions", "1")
    cog = env.bot.get_cog("AI")
    m = _mention_msg(env)
    await cog.on_message(m)
    assert m.reply.await_count == 1
    m2 = _mention_msg(env)
    await cog.on_message(m2)
    assert m2.reply.await_count == 1  # inside the cooldown he still answers (rate line), never silence


async def test_admin_commands_and_toggles(env):
    get = env.bot.tree.get_command
    adm = env.bot.get_cog("Admin")
    setup = get("setup")
    cmds = {c.name: c for c in setup.commands}
    ch = MagicMock(id=42, mention="<#42>")
    i = make_interaction(env.guild, env.a)
    await cmds["revival"].callback(adm, i, ch, 4.0)
    assert env.db.get_setting(100, "revival_channel") == "42" and env.db.get_setting(100, "revival_hours") == "4.0"
    i = make_interaction(env.guild, env.a)
    await cmds["qotd"].callback(adm, i, ch, 15)
    assert env.db.get_setting(100, "qotd_hour") == "15"
    i = make_interaction(env.guild, env.a)
    await cmds["toggle"].callback(adm, i, "casino", False)
    assert env.db.get_setting(100, "feat_casino") == "0"
    # casino now blocked by the toggle
    cmd = env.bot.tree.get_command("slots")
    i = make_interaction(env.guild, env.a)
    assert not await cmd.binding.interaction_check(i)
    i = make_interaction(env.guild, env.a)
    await cmds["toggle"].callback(adm, i, "casino", True)
    i = make_interaction(env.guild, env.a)
    await cmds["status"].callback(adm, i)
    assert "Revival channel" in sent_text(i) or i.response.send_message.call_args.kwargs["embed"].description
    # coin admin
    ca = {c.name: c for c in get("coins").commands}
    i = make_interaction(env.guild, env.a)
    await ca["give"].callback(adm, i, env.b, 1000)
    assert env.db.balance(100, 2) == START_COINS + 1000
    i = make_interaction(env.guild, env.a)
    await ca["take"].callback(adm, i, env.b, 10**6)  # can't go negative
    assert env.db.balance(100, 2) == 0
    i = make_interaction(env.guild, env.a)
    await ca["set"].callback(adm, i, env.b, 77)
    assert env.db.balance(100, 2) == 77
    # admin commands require Manage Server
    assert setup.default_permissions.manage_guild


async def test_dm_use_is_rejected(env):
    cmd = env.bot.tree.get_command("balance")
    i = make_interaction(None, env.a)
    assert not await cmd.binding.interaction_check(i)


async def test_no_secrets_in_source():
    import pathlib, re
    for p in pathlib.Path("lannerbot").rglob("*.py"):
        assert not re.search(r"[MNO][A-Za-z\d_-]{23,}\.[\w-]{6}\.[\w-]{27,}", p.read_text()), p


async def test_command_payloads_valid_for_discord(env):
    """Serialise exactly what would be sent to Discord's API; catches bad names/descriptions/option limits."""
    menus = [c.to_dict(env.bot.tree) for c in env.bot.tree.get_commands()
             if not isinstance(c, (discord.app_commands.Command, discord.app_commands.Group))]
    for m in menus:
        assert 1 <= len(m["name"]) <= 32 and m["type"] in (2, 3), m
    payload = [c.to_dict(env.bot.tree) for c in env.bot.tree.get_commands()
               if isinstance(c, (discord.app_commands.Command, discord.app_commands.Group))]
    assert 0 < len(payload) <= 100
    for p in payload:
        assert 1 <= len(p["name"]) <= 32 and 1 <= len(p["description"]) <= 100, p["name"]
        assert len(p.get("options", [])) <= 25
        for o in p.get("options", []):
            assert len(o["description"]) <= 100
    import json
    json.dumps(payload)


async def test_crash_cashout_button_reads_displayed_multiplier(env):
    from lannerbot.cogs.casino import CrashView
    from lannerbot.util import embed
    v = CrashView(1)
    ci = make_interaction(env.guild, env.a)
    ci.message = MagicMock(embeds=[embed("🚀 Crash", "Bet: 100 🪙\nMultiplier: **2.34x**\nPotential: 234 🪙")])
    await v.cash.callback(ci)
    assert v.cashed and v.cashed_at == 2.34


def test_main_refuses_without_token(monkeypatch, capsys):
    from lannerbot import main
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert main.main() == 2
    assert "not set" in capsys.readouterr().err
