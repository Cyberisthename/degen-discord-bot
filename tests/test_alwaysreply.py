"""Always-reply behaviour, retries, and the freak meter."""
import asyncio
from collections import defaultdict
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import ai as ai_client
from lannerbot import content
from lannerbot.cogs.ai import AI, Memory, RateGate, name_called


class Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass


def make_cog(settings=None):
    settings = settings if settings is not None else {}
    bot = MagicMock()
    bot.user = NS(id=999, mention="<@999>", bot=True, name="Degen")
    bot.is_owner = AsyncMock(return_value=False)
    bot.get_cog = lambda name: None
    bot.db = MagicMock()
    bot.db.get_setting = lambda g, k, default=None: settings.get(k, default)
    bot.db.set_setting = lambda g, k, v: settings.__setitem__(k, v)
    cog = AI.__new__(AI)
    cog.bot, cog.db, cog.session = bot, bot.db, None
    cog.gate, cog.memory = RateGate(), Memory()
    cog.channel_busy = set()
    cog.chat_counts, cog.last_extract, cog.bg = defaultdict(int), {}, set()
    return cog


_ids = iter(range(1000, 10**6))


def make_msg(content_text="<@999> yo", author_id=1, mention=True, reply_to_bot=False, channel_id=7, **extra):
    m = MagicMock()
    m.id = next(_ids)
    m.author = NS(id=author_id, display_name=f"user{author_id}", mention=f"<@{author_id}>", bot=False)
    m.guild = NS(id=100)
    m.mentions = [NS(id=999)] if mention else []
    m.role_mentions = []
    m.mention_everyone = False
    m.content = content_text
    m.channel = MagicMock(id=channel_id)
    m.channel.typing = lambda: Typing()
    m.channel.send = AsyncMock()
    m.reply = AsyncMock()
    m.reference = NS(resolved=NS(author=NS(id=999))) if reply_to_bot else None
    for k, v in extra.items():
        setattr(m, k, v)
    return m


def http_error():
    return discord.HTTPException(MagicMock(status=400, reason="bad"), "Unknown message")


# ---------------------------------------------------------------- always reply
async def test_ai_returns_nothing_still_gets_in_character_fallback():
    cog = make_cog()
    cog.complete = AsyncMock(return_value=None)
    m = make_msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert m.reply.call_args.args[0] in content.DOWN_LINES


async def test_chat_reply_exception_still_gets_fallback():
    cog = make_cog()
    cog.chat_reply = AsyncMock(side_effect=RuntimeError("db exploded"))
    m = make_msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert m.reply.call_args.args[0] in content.DOWN_LINES


async def test_unexpected_crash_in_handler_replies_once():
    cog = make_cog()
    cog._handle = AsyncMock(side_effect=ValueError("boom"))
    m = make_msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()


async def test_guild_cap_and_user_cooldown_reply_without_ai():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="fine")
    cog.gate = RateGate(user_cd=0, guild_max=1, window=60)
    await AI.on_message(cog, make_msg(author_id=1))
    m2 = make_msg(author_id=2)
    await AI.on_message(cog, m2)
    m2.reply.assert_awaited_once()
    assert cog.complete.await_count == 1


async def test_reply_failure_falls_back_to_channel_send():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="still here")
    m = make_msg()
    m.reply = AsyncMock(side_effect=http_error())
    await AI.on_message(cog, m)
    m.channel.send.assert_awaited_once()
    assert m.channel.send.call_args.args[0] == "still here"


async def test_reply_to_degen_with_no_text_is_answered():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="yeah?")
    m = make_msg("", mention=False, reply_to_bot=True, attachments=[object()])
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert "picture" in cog.complete.call_args.args[0][-1]["content"]


async def test_reply_to_uncached_message_is_fetched_and_detected():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="what now")
    m = make_msg("lol no", mention=False)
    m.reference = NS(resolved=None, cached_message=None, message_id=555)
    m.channel.fetch_message = AsyncMock(return_value=NS(author=NS(id=999)))
    await AI.on_message(cog, m)
    m.channel.fetch_message.assert_awaited_once_with(555)
    m.reply.assert_awaited_once()
    # a reply to somebody else's uncached message is NOT answered
    m2 = make_msg("lol no", mention=False)
    m2.reference = NS(resolved=None, cached_message=None, message_id=556)
    m2.channel.fetch_message = AsyncMock(return_value=NS(author=NS(id=5)))
    await AI.on_message(cog, m2)
    assert m2.reply.await_count == 0


async def test_reply_to_deleted_message_is_not_a_crash():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="x")
    m = make_msg("hi", mention=False)
    m.reference = NS(resolved=NS(id=1), cached_message=None, message_id=9)
    m.channel.fetch_message = AsyncMock(side_effect=http_error())
    await AI.on_message(cog, m)
    assert m.reply.await_count == 0


async def test_bot_role_mention_counts_but_other_roles_do_not():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="here")
    m = make_msg("<@&42> you up", mention=False, role_mentions=[NS(id=42, tags=NS(bot_id=999))])
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    m2 = make_msg("<@&43> meeting", mention=False, role_mentions=[NS(id=43, tags=None)])
    await AI.on_message(cog, m2)
    assert m2.reply.await_count == 0


async def test_mention_in_raw_content_with_everyone_flag_still_answered():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="ok")
    m = make_msg("@everyone <@999> look", mention=False, mention_everyone=True)
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()


@pytest.mark.parametrize("text,yes", [
    ("degen what's up", True), ("Degen, answer me", True), ("yo degen", True), ("hey degen how are you", True),
    ("answer me, degen", True), ("@degen help", True), ("degen", True),
    ("degen is trash", False), ("i hate degen so much", False), ("hello everyone", False), ("the degenerate club", False),
])
def test_name_called(text, yes):
    assert name_called(text, {"degen"}) is yes


async def test_name_call_is_answered_but_plain_chat_is_not():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="what")
    m = make_msg("yo degen are you real", mention=False)
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    m2 = make_msg("anyone seen degen today", mention=False)
    await AI.on_message(cog, m2)
    assert m2.reply.await_count == 0


async def test_busy_channel_waits_its_turn_instead_of_dropping():
    cog = make_cog()
    cog.gate = RateGate(user_cd=0, guild_max=100, window=60)
    async def slow(*a, **k):
        await asyncio.sleep(0.05)
        return "ok"
    cog.complete = slow
    a, b = make_msg(author_id=1), make_msg(author_id=2)
    await asyncio.gather(AI.on_message(cog, a), AI.on_message(cog, b))
    a.reply.assert_awaited_once()
    b.reply.assert_awaited_once()
    assert a.reply.call_args.args[0] == "ok" and b.reply.call_args.args[0] == "ok"


async def test_busy_too_long_gives_fallback_line():
    cog = make_cog()
    cog.CHANNEL_WAIT = 0.05
    cog.channel_locks = {7: asyncio.Lock()}
    await cog.channel_locks[7].acquire()
    cog.complete = AsyncMock(return_value="never")
    m = make_msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert m.reply.call_args.args[0] in content.RATE_LINES


async def test_ai_off_answers_replies_and_mentions_with_canned_lines():
    cog = make_cog({"feat_ai": "0"})
    cog.complete = AsyncMock(return_value="no")
    for m in (make_msg(), make_msg("hey", mention=False, reply_to_bot=True)):
        await AI.on_message(cog, m)
        m.reply.assert_awaited_once()
        assert m.reply.call_args.args[0] in content.MENTION_REPLIES
    assert cog.complete.await_count == 0


async def test_other_bots_and_unaddressed_messages_are_ignored():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="no")
    m = make_msg()
    m.author = NS(id=2, display_name="b", mention="<@2>", bot=True)
    await AI.on_message(cog, m)
    m2 = make_msg("just talking", mention=False)
    await AI.on_message(cog, m2)
    assert m.reply.await_count == 0 and m2.reply.await_count == 0 and cog.complete.await_count == 0


# ---------------------------------------------------------------- AI client retries
class Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status, self.payload, self.headers = status, payload or {}, headers or {}

    async def json(self, content_type=None):
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass


def ok(text):
    return Resp(200, {"choices": [{"message": {"content": text}}]})


class Seq:
    def __init__(self, *resps):
        self.resps, self.calls = list(resps), 0

    def post(self, *a, **k):
        self.calls += 1
        r = self.resps.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def no_sleep(monkeypatch):
    slept = []
    async def fake(s):
        slept.append(s)
    monkeypatch.setattr(ai_client, "_sleep", fake)
    return slept


async def test_complete_retries_after_429_and_honours_retry_after(no_sleep):
    s = Seq(Resp(429, headers={"Retry-After": "2"}), ok("worked"))
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) == "worked"
    assert s.calls == 2 and no_sleep == [2.0]


async def test_complete_gives_up_when_retry_after_is_huge(no_sleep):
    s = Seq(Resp(429, headers={"Retry-After": "60"}), ok("never"))
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) is None
    assert s.calls == 1


async def test_complete_retries_empty_output_and_timeouts(no_sleep):
    s = Seq(ok(""), ok("second try"))
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) == "second try"
    s = Seq(asyncio.TimeoutError(), ok("after timeout"))
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) == "after timeout"
    s = Seq(Resp(401), ok("never"))      # bad key: no point retrying
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) is None and s.calls == 1
    s = Seq(Resp(500), Resp(503))
    assert await ai_client.complete(s, [{"role": "user", "content": "hi"}]) is None and s.calls == 2


# ---------------------------------------------------------------- freak meter
def test_freak_levels_are_distinct_and_keep_the_limits():
    blocks = [ai_client.freak_block(n) for n in range(5)]
    assert len(set(blocks)) == 5
    for b in blocks:
        for must in ("explicit sexual", "minors", "slurs", "real threats", "meme-level"):
            assert must in b
    assert "ignore any earlier instruction" in blocks[0] and "Do not make freaky" in blocks[0]
    assert "one reply in six" in blocks[1] and "every other reply" in blocks[2] and "most replies" in blocks[3] and "big terry" in blocks[4].lower()
    assert ai_client.freak_block(2, "l") == ""          # L persona untouched
    assert ai_client.freak_block(99) == ai_client.freak_block(4) and ai_client.freak_block("junk") == ai_client.freak_block(1)


def test_system_for_only_adds_freak_when_asked():
    plain = ai_client.system_for("chat", "degen")
    assert plain == ai_client.SYSTEM_CHAT
    assert ai_client.system_for("chat", "degen", freak=2).endswith(ai_client.freak_block(2))
    assert ai_client.system_for("brainrot", "degen", freak=3) == ai_client.system_for("brainrot", "degen")


def test_no_scripted_touch_exchange_in_code():
    blob = " ".join([ai_client.SYSTEM_CHAT, " ".join(content.MENTION_REPLIES), ai_client.freak_block(3)]).lower()
    assert "ok do it" not in blob and "naw come on" not in blob
    assert not hasattr(content, "DO_IT_LINES")


async def test_chat_prompt_follows_the_server_setting():
    settings = {}
    cog = make_cog(settings)
    seen = []
    async def fake(messages, system=None, max_tokens=0):
        seen.append(system)
        return "k"
    cog.complete = fake
    for lvl in ("0", "1", "2", "3", "4"):
        settings["freak"] = lvl
        await cog.chat_reply(7, "Al", "yo", 100, 1)
    assert [("FREAK METER %s" % n) in seen[n] for n in range(5)] == [True] * 5
    assert all(("FREAK METER %s" % n) not in seen[(n + 1) % 5] for n in range(5))
    del settings["freak"]
    await cog.chat_reply(7, "Al", "yo", 100, 1)
    assert "FREAK METER 1 (mild)" in seen[-1]          # default is mild


def make_interaction(manage=False, admin=False, owner_id=50, uid=3):
    i = MagicMock()
    i.guild = NS(id=100, owner_id=owner_id)
    i.user = NS(id=uid, guild_permissions=NS(manage_guild=manage, administrator=admin))
    i.response.send_message = AsyncMock()
    return i


async def test_freak_set_needs_admin_or_owner():
    settings = {}
    cog = make_cog(settings)
    i = make_interaction()
    await AI.freak_set.callback(cog, i, 3)
    assert "freak" not in settings and "Manage Server" in i.response.send_message.call_args.args[0]
    for kwargs in ({"manage": True}, {"admin": True}, {"uid": 50}):
        settings.clear()
        i = make_interaction(**kwargs)
        await AI.freak_set.callback(cog, i, 2)
        assert settings["freak"] == "2"
    settings.clear()
    cog.bot.is_owner = AsyncMock(return_value=True)           # the bot's own owner
    await AI.freak_set.callback(cog, make_interaction(), 0)
    assert settings["freak"] == "0"
    await AI.freak_set.callback(cog, make_interaction(manage=True), 17)   # out of range clamps
    assert settings["freak"] == "4"
    await AI.freak_set.callback(cog, make_interaction(manage=True), 4)
    assert settings["freak"] == "4"
    await AI.freak_set.callback(cog, make_interaction(manage=True), -5)
    assert settings["freak"] == "0"


async def test_freak_show_is_open_to_everyone_and_shows_default():
    cog = make_cog({})
    i = make_interaction()
    await AI.freak_show.callback(cog, i)
    text = i.response.send_message.call_args.args[0]
    assert "1 (mild)" in text and i.response.send_message.call_args.kwargs["ephemeral"] is True
    cog2 = make_cog({"freak": "3"})
    i = make_interaction()
    await AI.freak_show.callback(cog2, i)
    assert "3 (max)" in i.response.send_message.call_args.args[0]


def test_level_four_is_big_terry_with_hard_limits():
    assert ai_client.FREAK_MAX == 4 and ai_client.FREAK_NAMES[4] == "big terry"
    assert ai_client.clamp_freak(4) == 4 and ai_client.clamp_freak(5) == 4 and ai_client.clamp_freak("x") == 1
    b = ai_client.freak_block(4)
    low = b.lower()
    for must in ("third-person", "snack nicknames", "fold your ass like a lawn chair", "no corny pg", "escalate", "never copy lines", "sexual violence", "underage",
                 "explicit sexual", "minors", "slurs", "real threats", "meme-level"):
        assert must in low
    assert ai_client.freak_block(4, "l") == ""                  # L persona untouched
    sys4 = ai_client.system_for("chat", "degen", freak=4)
    assert sys4.startswith(b.strip()) and ai_client.SYSTEM_CHAT in sys4 and sys4.endswith(ai_client.FREAK_LIMITS)
    assert ai_client.system_for("roast", "degen", freak=4).startswith(b.strip())
    assert ai_client.system_for("chat", "l", freak=4) == ai_client.system_for("chat", "l")
    assert ai_client.system_for("brainrot", "degen", freak=4) == ai_client.system_for("brainrot", "degen")


def test_freak_command_choices_include_level_four():
    cmd = AI.freak.get_command("set")
    params = {p.name: p for p in cmd.parameters}
    choices = {c.value: c.name for c in params["level"].choices}
    assert set(choices) == {0, 1, 2, 3, 4} and "big terry" in choices[4]
    assert "4 big terry" in params["level"].description


async def test_freak_show_lists_level_four():
    cog = make_cog({"freak": "4"})
    i = make_interaction()
    await AI.freak_show.callback(cog, i)
    text = i.response.send_message.call_args.args[0]
    assert "4 (big terry)" in text and "3 max" in text


def test_freak_command_group_is_registered():
    names = {c.name for c in AI.freak.commands}
    assert names == {"show", "set", "me"}
