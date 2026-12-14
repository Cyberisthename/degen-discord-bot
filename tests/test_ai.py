"""AI client + cog: offline mocks, plus one live call to the free provider."""
from collections import defaultdict
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from lannerbot import ai as ai_client
from lannerbot import content
from lannerbot.cogs.ai import AI, Memory, RateGate, is_reply_to, strip_mention, SAFE_MENTIONS
from lannerbot.util import FEATURES


class Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass


def test_sanitize_strips_pings_and_caps():
    assert ai_client.sanitize("@everyone hi") == "@\u200beveryone hi"
    assert "@here" not in ai_client.sanitize("ping @here please")
    assert "<@" not in ai_client.sanitize("hey <@123> and <@!456> and <@&789>")
    assert ai_client.sanitize("  ") is None
    assert ai_client.sanitize(None) is None
    long = ai_client.sanitize("word " * 400, limit=80)
    assert long.endswith("…") and len(long) <= 80


def test_endpoint_and_env(monkeypatch):
    assert ai_client.endpoint("https://text.pollinations.ai/openai") == \
        "https://text.pollinations.ai/openai/chat/completions"
    assert ai_client.endpoint("https://api.groq.com/openai/v1") == \
        "https://api.groq.com/openai/v1/chat/completions"
    assert ai_client.endpoint("https://x/v1/chat/completions") == "https://x/v1/chat/completions"
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    base, key, model = ai_client.settings_from_env()
    assert base == ai_client.DEFAULT_BASE and key == "" and model == ai_client.DEFAULT_MODEL
    monkeypatch.setenv("AI_BASE_URL", "https://api.groq.com/openai/v1/")
    monkeypatch.setenv("AI_API_KEY", "secret-should-not-appear")
    monkeypatch.setenv("AI_MODEL", "llama-3.1-8b-instant")
    base, key, model = ai_client.settings_from_env()
    assert base == "https://api.groq.com/openai/v1" and key == "secret-should-not-appear"
    assert model == "llama-3.1-8b-instant"


def test_headers_only_add_bearer_when_key():
    assert "Authorization" not in ai_client._headers("")
    assert ai_client._headers("abc")["Authorization"] == "Bearer abc"


def test_rate_gate():
    g = RateGate(user_cd=5, guild_max=2, window=60)
    assert g.allow(1, 10)[0]
    g.hit(1, 10, now=1000)
    ok, wait, reason = g.allow(1, 10, now=1002)
    assert not ok and reason == "user" and 2 < wait <= 5
    assert g.allow(1, 11, now=1002)[0]
    g.hit(1, 11, now=1002)
    ok, _, reason = g.allow(1, 12, now=1002)
    assert not ok and reason == "guild"
    # after window, guild slot frees
    assert g.allow(1, 12, now=1000 + 61)[0]


def test_memory_keeps_last_ten():
    mem = Memory(size=10)
    for i in range(15):
        mem.add(5, "user", f"u{i}")
        mem.add(5, "assistant", f"a{i}")
    hist = mem.history(5)
    assert len(hist) == 10
    assert hist[0] == {"role": "user", "content": "u10"}
    assert hist[-1]["content"] == "a14"
    mem.add(5, "user", "   ")
    assert len(mem.history(5)) == 10
    mem.clear(5)
    assert mem.history(5) == []


def test_strip_and_reply_helpers():
    assert strip_mention("<@999> hello  there", 999) == "hello there"
    assert strip_mention("<@!999>", 999) == ""
    m = NS(reference=NS(resolved=NS(author=NS(id=999))))
    assert is_reply_to(m, 999) and not is_reply_to(m, 1)
    assert not is_reply_to(NS(reference=None), 999)
    assert "ai" in FEATURES


async def test_complete_parses_openai_payload(monkeypatch):
    class Resp:
        status = 200
        async def json(self, content_type=None):
            return {"choices": [{"message": {"content": "  hey <@99> pal  "}}]}
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    class Sess:
        def post(self, url, json=None, headers=None, timeout=None):
            assert url.endswith("/chat/completions")
            assert "Authorization" not in headers
            return Resp()

    text = await ai_client.complete(Sess(), [{"role": "user", "content": "hi"}], system="sys")
    assert text == "hey pal"


async def test_complete_returns_none_on_http_error():
    class Resp:
        status = 500
        async def json(self, content_type=None): return {}
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    class Sess:
        def post(self, *a, **k): return Resp()

    assert await ai_client.complete(Sess(), [{"role": "user", "content": "hi"}]) is None


async def test_complete_returns_none_on_network_error():
    class Sess:
        def post(self, *a, **k):
            raise aiohttp.ClientError("nope")

    assert await ai_client.complete(Sess(), [{"role": "user", "content": "hi"}]) is None


def _cog():
    bot = MagicMock()
    bot.user = NS(id=999, mention="<@999>", bot=True)
    bot.db = MagicMock()
    # feature_on uses db.get_setting; default on
    bot.db.get_setting = lambda g, k, default=None: default
    cog = AI.__new__(AI)
    Base = cog
    Base.bot = bot
    Base.db = bot.db
    Base.session = None
    Base.gate = RateGate()
    Base.memory = Memory()
    Base.channel_busy = set()
    Base.chat_counts = defaultdict(int)
    Base.last_extract = {}
    Base.bg = set()
    return cog


def _msg(author_id=1, name="Alice", content="<@999> what's up", replied=False, channel_id=7):
    m = MagicMock()
    m.author = NS(id=author_id, display_name=name, mention=f"<@{author_id}>", bot=False)
    m.guild = NS(id=100)
    m.mentions = [NS(id=999)]
    m.mention_everyone = False
    m.content = content
    m.channel = MagicMock(id=channel_id)
    m.channel.typing = lambda: Typing()
    m.reply = AsyncMock()
    if replied:
        m.reference = NS(resolved=NS(author=NS(id=999, bot=True)))
        m.mentions = []
    else:
        m.reference = None
    return m


async def test_mention_uses_ai_and_remembers():
    cog = _cog()
    cog.complete = AsyncMock(return_value="yo, go /daily already")
    m = _msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited()
    assert "yo, go /daily already" in m.reply.call_args.args[0]
    assert m.reply.call_args.kwargs["allowed_mentions"] == SAFE_MENTIONS
    assert m.reply.call_args.kwargs["mention_author"] is False
    hist = cog.memory.history(7)
    assert hist[0]["role"] == "user" and "what's up" in hist[0]["content"]
    assert hist[1] == {"role": "assistant", "content": "yo, go /daily already"}


async def test_reply_to_bot_gets_ai():
    cog = _cog()
    cog.complete = AsyncMock(return_value="bet. /slots is right there.")
    m = _msg(content="do it", replied=True)
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert cog.complete.await_count == 1


async def test_ai_failure_falls_back_to_canned():
    cog = _cog()
    cog.complete = AsyncMock(return_value=None)
    m = _msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    text = m.reply.call_args.args[0]
    assert "yo, go /daily already" not in text
    assert isinstance(text, str) and text


async def test_user_cooldown_still_replies_without_calling_ai():
    cog = _cog()
    cog.complete = AsyncMock(return_value="first")
    await AI.on_message(cog, _msg())
    m2 = _msg(content="<@999> again")
    await AI.on_message(cog, m2)
    m2.reply.assert_awaited_once()          # never silence
    assert m2.reply.call_args.args[0] in content.RATE_LINES
    assert cog.complete.await_count == 1    # but the AI isn't hit again inside the cooldown


async def test_ai_off_uses_canned_mentions_only():
    cog = _cog()
    cog.complete = AsyncMock(return_value="should not fire")
    cog.db.get_setting = lambda g, k, default=None: "0" if k == "feat_ai" else default
    m = _msg()
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert m.reply.call_args.args[0] != "should not fire"
    assert cog.complete.await_count == 0
    # a reply to the bot still gets the canned line when AI is off (mentions feature on)
    r = _msg(content="hey", replied=True)
    r.reply = AsyncMock()
    await AI.on_message(cog, r)
    assert r.reply.await_count == 1 and cog.complete.await_count == 0


async def test_ignores_bots_and_plain_chat():
    cog = _cog()
    cog.complete = AsyncMock(return_value="nope")
    m = _msg()
    m.author = NS(id=2, display_name="bot", mention="<@2>", bot=True)
    await AI.on_message(cog, m)
    m = _msg(content="hello everyone")
    m.mentions = []
    m.reply = AsyncMock()
    await AI.on_message(cog, m)
    assert m.reply.await_count == 0 and cog.complete.await_count == 0


async def test_ask_command_and_cooldown():
    cog = _cog()
    cog.complete = AsyncMock(return_value="touch grass, then /work")
    i = MagicMock()
    i.guild = NS(id=100)
    i.user = NS(id=1, display_name="Alice")
    i.channel_id = 22
    i.response.send_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    assert await AI.interaction_check(cog, i)
    await AI.ask.callback(cog, i, "what should I do")
    i.response.defer.assert_awaited()
    i.followup.send.assert_awaited()
    assert "touch grass" in i.followup.send.call_args.args[0]
    # second immediate /ask is rate limited
    i2 = MagicMock()
    i2.guild, i2.user, i2.channel_id = i.guild, i.user, 22
    i2.response.send_message = AsyncMock()
    i2.response.defer = AsyncMock()
    await AI.ask.callback(cog, i2, "again")
    i2.response.send_message.assert_awaited()
    assert "ephemeral" in i2.response.send_message.call_args.kwargs
    assert not i2.response.defer.await_count


async def test_ask_falls_back_when_provider_fails():
    cog = _cog()
    cog.complete = AsyncMock(return_value=None)
    i = MagicMock()
    i.guild = NS(id=100)
    i.user = NS(id=1, display_name="Alice")
    i.channel_id = 22
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await AI.ask.callback(cog, i, "hi")
    text = i.followup.send.call_args.args[0]
    assert "AI is down" in text


@pytest.mark.asyncio
async def test_live_pollinations_provider():
    """One real call to the free Pollinations OpenAI-compatible API (no key)."""
    async with aiohttp.ClientSession() as session:
        text = await ai_client.complete(
            session,
            [{"role": "user", "content": "Reply with exactly the five characters: ALIVE"}],
            system="You are a test bot. Follow the user's instruction exactly. No extra words.",
            max_tokens=20, timeout=20, temperature=0,
        )
    assert text is not None, "live Pollinations call failed"
    assert "ALIVE" in text.upper()


async def test_reasoning_models_get_low_effort_and_headroom(monkeypatch):
    monkeypatch.setenv("AI_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("AI_BASE_URL", "https://example.test/v1")
    seen = {}

    class Resp:
        status = 200
        async def json(self, content_type=None):
            return {"choices": [{"message": {"content": "hi"}}]}
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    class Sess:
        def post(self, url, json=None, **k):
            seen.update(json)
            return Resp()

    assert await ai_client.complete(Sess(), [{"role": "user", "content": "x"}], max_tokens=100) == "hi"
    assert seen["reasoning_effort"] == "low" and seen["include_reasoning"] is False and seen["max_tokens"] == 220
    monkeypatch.setenv("AI_MODEL", "llama-3.3-70b-versatile")
    seen.clear()
    await ai_client.complete(Sess(), [{"role": "user", "content": "x"}], max_tokens=100)
    assert "reasoning_effort" not in seen and seen["max_tokens"] == 100
