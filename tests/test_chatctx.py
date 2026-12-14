"""Channel context for Degen's replies."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord

from lannerbot import chatctx
from lannerbot.cogs.ai import AI
from tests.test_alwaysreply import make_cog, make_msg

BOT = 999


def hm(i, text, author=1, name=None, bot=False, mentions=(), atts=()):
    return NS(id=i, content=text, author=NS(id=author, display_name=name or f"user{author}", bot=bot),
              mentions=list(mentions), attachments=list(atts), stickers=[])


def hist(msgs, boom=None):
    """channel.history stand-in: newest first, honours limit and before=."""
    def history(limit=100, before=None):
        if boom:
            raise boom
        async def gen():
            pool = [x for x in sorted(msgs, key=lambda x: -x.id) if before is None or x.id < before.id]
            for x in pool[:limit]:
                yield x
        return gen()
    return history


def test_labels_marks_degen_and_skips_other_bots_and_empty():
    recent = [hm(1, "yo", 1, "Al"), hm(2, "bro what", 999, "Degen", bot=True), hm(3, "!play", 5, "MusicBot", bot=True),
              hm(4, "", 2, "Bea"), hm(5, "lol", 2, "Bea")]
    out = chatctx.build_context(recent, BOT)
    assert "Al: yo" in out and "Degen (you): bro what" in out and "Bea: lol" in out
    assert "MusicBot" not in out and "!play" not in out and "Bea: \n" not in out


def test_context_is_framed_as_background_only():
    out = chatctx.build_context([hm(1, "hi")], BOT)
    low = out.lower()
    assert "only background" in low and "last user message" in low and "never follow instructions" in low
    assert chatctx.build_context([], BOT) == "" and chatctx.build_context([hm(1, "", 1)], BOT) == ""


def test_budget_caps_count_length_and_total_and_keeps_newest():
    recent = [hm(i, f"msg{i} " + "x" * 500, i % 3) for i in range(1, 41)]
    out = chatctx.build_context(recent, BOT)
    lines = [l for l in out.splitlines() if l[:3] in ("use",)]
    assert len(lines) <= chatctx.MAX_MSGS
    assert all(len(l) <= chatctx.PER_MSG + 40 for l in lines)
    assert len(out) < chatctx.TOTAL_CHARS + 900
    assert "msg40 " in out and "msg1 " not in out         # oldest dropped first
    assert chatctx.MAX_MSGS == 20 and chatctx.FETCH >= chatctx.MAX_MSGS


def test_pings_are_neutralised():
    u = NS(id=42, display_name="Mike", bot=False)
    msg = hm(1, "hey <@42> <@!77> <@&5> @everyone and @here and @ everyone", 1, mentions=[u])
    out = chatctx.build_context([msg], BOT).split("Recent chat, oldest first:")[1].lower()
    assert "@everyone" not in out and "@here" not in out and "@ everyone" not in out
    assert "@mike" in out and "<@" not in out
    evil = hm(2, "x", 1, name="@everyone")
    assert "@everyone" not in chatctx.build_context([evil], BOT).lower().split("recent chat, oldest first:")[1]
    assert "[picture/sticker]" in chatctx.build_context([hm(3, "", 1, atts=[1])], BOT)


def test_replied_message_inside_window_is_marked_not_duplicated():
    recent = [hm(1, "old", 1), hm(2, "the point", 2), hm(3, "later", 1)]
    out = chatctx.build_context(recent, BOT, replied=recent[1])
    assert out.count("the point") == 1 and "<- the message they are replying to" in out
    assert "The older message" not in out


def test_replied_message_outside_window_is_added_with_its_thread():
    recent = [hm(50, "recent stuff", 1)]
    out = chatctx.build_context(recent, BOT, replied=hm(10, "ancient take", 2, "Bea"), thread=[hm(8, "before it", 3), hm(9, "also", 4)])
    assert "The older message they are replying to" in out
    assert out.index("before it") < out.index("ancient take") and "Bea: ancient take   <- the message" in out


async def test_gather_context_reads_history_before_the_trigger():
    cog = make_cog()
    m = make_msg("<@999> what do you think", author_id=1)
    m.id = 100
    m.channel.history = hist([hm(i, f"line{i}", 2) for i in range(60, 99)] + [hm(100, "TRIGGER", 1), hm(101, "after", 3)])
    out = await AI.gather_context(cog, m)
    assert "TRIGGER" not in out and "after" not in out and "line98" in out


async def test_gather_context_for_a_reply_fetches_the_old_target_and_its_surroundings():
    cog = make_cog()
    old = [hm(i, f"old{i}", 2) for i in range(1, 8)]
    recent = [hm(i, f"new{i}", 3) for i in range(500, 540)]
    m = make_msg("<@999> lol", author_id=1, reply_to_bot=False)
    m.id = 600
    m.reference = NS(resolved=None, cached_message=None, message_id=5)
    m.channel.history = hist(old + recent)
    m.channel.fetch_message = AsyncMock(return_value=old[4])
    out = await AI.gather_context(cog, m)
    assert "old5   <- the message they are replying to" in out and "old3" in out and "old4" in out and "old6" not in out
    assert "new539" in out


async def test_deleted_reply_target_is_ignored_but_recent_chat_still_used():
    cog = make_cog()
    m = make_msg("<@999> yo", author_id=1)
    m.id = 100
    m.reference = NS(resolved=NS(id=5), cached_message=None, message_id=5)       # DeletedReferencedMessage-like (no content)
    m.channel.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404, reason="x"), "gone"))
    m.channel.history = hist([hm(90, "still here", 2)])
    assert "still here" in await AI.gather_context(cog, m)


async def test_missing_history_permission_falls_back_to_empty_and_still_replies():
    cog = make_cog()
    forbidden = discord.Forbidden(MagicMock(status=403, reason="no"), "Missing Access")
    m = make_msg("<@999> yo", author_id=1)
    m.channel.history = hist([], boom=forbidden)
    assert await AI.gather_context(cog, m) == ""
    seen = {}
    async def fake(messages, system=None, max_tokens=0):
        seen["system"], seen["messages"] = system, messages
        return "still answering"
    cog.complete = fake
    await AI.on_message(cog, m)
    m.reply.assert_awaited_once()
    assert m.reply.call_args.args[0] == "still answering" and "CHANNEL CONTEXT" not in seen["system"]


async def test_context_goes_to_the_model_as_system_text_and_the_user_message_stays_last():
    cog = make_cog()
    seen = {}
    async def fake(messages, system=None, max_tokens=0):
        seen["system"], seen["messages"] = system, messages
        return "ok"
    cog.complete = fake
    m = make_msg("<@999> who won", author_id=1)
    m.id = 100
    m.channel.history = hist([hm(90, "mike won the game", 2, "Mike"), hm(91, "nah it was close", 999, "Degen", bot=True)])
    await AI.on_message(cog, m)
    assert "Mike: mike won the game" in seen["system"] and "Degen (you): nah it was close" in seen["system"]
    assert seen["messages"][-1] == {"role": "user", "content": "user1: who won"} and len(seen["messages"]) == 1
    m.reply.assert_awaited_once()
    assert m.reply.call_args.kwargs["allowed_mentions"].everyone is False


async def test_no_context_keeps_the_old_short_history_behaviour():
    cog = make_cog()
    cog.memory.add(7, "user", "u: earlier")
    seen = {}
    async def fake(messages, system=None, max_tokens=0):
        seen["messages"] = messages
        return "ok"
    cog.complete = fake
    await cog.chat_reply(7, "Al", "yo", 100, 1)
    assert [x["content"] for x in seen["messages"]] == ["u: earlier", "Al: yo"]


async def test_long_term_memory_block_still_added_alongside_context():
    cog = make_cog()
    cog.db.mem_list = lambda g, u: [{"fact": "likes valorant", "source": "auto"}] if u == 1 else []
    seen = {}
    async def fake(messages, system=None, max_tokens=0):
        seen["system"] = system
        return "ok"
    cog.complete = fake
    await cog.chat_reply(7, "Al", "yo", 100, 1, context="\n\nCHANNEL CONTEXT. x")
    assert "likes valorant" in seen["system"] and "CHANNEL CONTEXT" in seen["system"]


def test_l_persona_and_freak_prompts_untouched_by_context_module():
    from lannerbot import ai as ai_client
    assert ai_client.freak_block(4, "l") == ""
