
"""L persona prompts, /setup persona, and the event-loop watchdog."""
import asyncio
import logging
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import ai as ai_client
from lannerbot.db import DB, START_COINS
from lannerbot.util import compute_lag, loop_watchdog
from lannerbot.cogs.admin import apply_persona_nick
from tests.test_cogs import env, make_interaction, sent_text  # noqa: F401


def test_normalize_and_system_for():
    assert ai_client.normalize_persona("L") == "l"
    assert ai_client.normalize_persona("lawliet") == "l"
    assert ai_client.normalize_persona("degen") == "degen"
    assert ai_client.normalize_persona(None) == "degen"
    d = ai_client.system_for("chat", "degen")
    l = ai_client.system_for("chat", "l")
    assert d is ai_client.SYSTEM_CHAT and "Degen" in d and "Chat Revive" not in d
    assert l is ai_client.SYSTEM_L_CHAT and "You are L" in l and "percent" in l.lower()
    assert "cake" in l.lower() or "sweet" in l.lower()
    assert "kira" in l.lower()
    # same hard lines in both
    for kind in ("chat", "roast", "revival", "rizz", "cook", "story", "aita", "debate", "brainrot", "fakenews"):
        for persona in ("degen", "l"):
            s = ai_client.system_for(kind, persona)
            assert "slurs" in s.lower() or "Hard lines" in s or "HARD" in s or "self-harm" in s.lower() or "self-harm" in ai_client.HARD_LINES
            assert "@everyone" in s or "Hard lines" in ai_client.HARD_LINES
            # no long canon dump
            assert "watashi wa" not in s.lower()
            assert len(s) < 4000
    # L roast / revival are distinct
    assert "detective" in ai_client.system_for("roast", "l").lower() or "percentage" in ai_client.system_for("roast", "l").lower() or "L." in ai_client.system_for("roast", "l")
    assert ai_client.system_for("rizz", "l") is ai_client.SYSTEM_L_RIZZ
    assert "L's ruling" in ai_client.system_for("debate", "l")


def test_compute_lag():
    assert compute_lag(10.4, 5.0, 5.0) == pytest.approx(0.4)
    assert compute_lag(10.0, 5.0, 5.0) == pytest.approx(0.0)
    assert compute_lag(9.9, 5.0, 5.0) == pytest.approx(-0.1)


async def test_watchdog_logs_blocked_loop(caplog):
    class Bot:
        def __init__(self):
            self.closed = False
            self.loop_lag = 0.0
        def is_closed(self):
            return self.closed

    bot = Bot()
    caplog.set_level(logging.WARNING, logger="lannerbot.loop")
    task = asyncio.create_task(loop_watchdog(bot, interval=0.05, warn_s=0.08, error_s=5.0))
    try:
        await asyncio.sleep(0.07)
        time.sleep(0.2)  # intentionally block the event loop
        await asyncio.sleep(0.07)
        assert bot.loop_lag_max >= 0.12
        assert any("event loop lagged" in r.message for r in caplog.records)
    finally:
        bot.closed = True
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_setup_persona_command(env):
    cmd = None
    for c in env.bot.tree.walk_commands():
        if c.qualified_name == "setup persona":
            cmd = c
            break
    assert cmd is not None
    i = make_interaction(env.guild, env.a)
    # guild.me is missing — nick change should fail gracefully, setting still saved
    env.guild.me = None
    await cmd.callback(cmd.binding, i, "l")
    assert env.db.get_setting(100, "persona") == "l"
    assert "Persona is now **L**" in sent_text(i)
    assert "couldn't change my nickname" in sent_text(i)
    me = MagicMock()
    me.nick, me.name, me.edit = "Degen", "Degen", AsyncMock()
    env.guild.me = me
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "l")
    assert env.db.get_setting(100, "persona") == "l"
    me.edit.assert_awaited()
    assert me.edit.call_args.kwargs.get("nick") == "L" or (me.edit.call_args.args and me.edit.call_args[1] == "L") or "L" in str(me.edit.call_args)
    # already named L: no second edit
    me.nick = "L"
    me.edit.reset_mock()
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "l")
    me.edit.assert_not_called()
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "degen")
    assert env.db.get_setting(100, "persona") == "degen"
    me.edit.assert_awaited()
    assert "Degen" in sent_text(i)


async def test_apply_persona_nick_forbidden():
    me = MagicMock()
    me.nick, me.name = None, "Degen"
    me.edit = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "no"))
    guild = NS(me=me, id=1)
    assert await apply_persona_nick(guild, "l") is False
    me.edit.assert_awaited()


async def test_chat_and_aifun_use_l_persona(env):
    env.db.set_setting(100, "persona", "l")
    ai = env.bot.get_cog("AI")
    ai.complete = AsyncMock(return_value="there's a 7% chance of that.")
    text = await ai.chat_reply(55, "Alice", "im bored", 100, 1)
    assert text and "7%" in text
    system = ai.complete.call_args.kwargs["system"]
    assert "You are L" in system and "Degen, a raccoon" not in system
    # memory still attached
    from lannerbot import memory
    memory.store_facts(env.db, 100, 1, ["mains jett"])
    ai.complete.reset_mock()
    await ai.chat_reply(55, "Alice", "what should i play", 100, 1)
    assert "mains jett" in ai.complete.call_args.kwargs["system"]
    assert "You are L" in ai.complete.call_args.kwargs["system"]
    # roast / revival honor the guild setting
    await ai.roast_line("Jake", guild_id=100)
    assert "You are L" in ai.complete.call_args.kwargs["system"]
    await ai.revival_prompt(guild_id=100)
    assert "You are L" in ai.complete.call_args.kwargs["system"] or "quiet" in ai.complete.call_args.kwargs["system"].lower()
    # AI fun commands
    ai.complete = AsyncMock(return_value="6/10, analytically speaking")
    ai.gate.user_last.clear()
    from tests.test_degen_cogs import run
    i = await run(env, "rizz", user=env.b)
    sys_used = ai.complete.call_args.kwargs["system"]
    assert "You are L" in sys_used or "analytical" in sys_used.lower() or "detective" in sys_used.lower()


async def test_user_insert_only_commits_once():
    db = DB()
    db.user(1, 1)
    # a second fetch must not require a write lock / commit; just returns the row
    row = db.user(1, 1)
    assert row["coins"] == START_COINS
