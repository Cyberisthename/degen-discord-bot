"""Content guard: only the narrow hard lines are blocked (slurs, sexual content involving minors, real PII, credible threats /
self-harm encouragement). Discord mentions / snowflake ids, cursing and freaky jokes pass. Plus the investigate evidence search."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

from lannerbot import chatctx, memory as mem, personality as P
from tests.test_cogs import env  # noqa: F401

SNOW = "835960452206166087"

PASSES = [
    "you absolute fucking donkey, that's a shit take, go touch grass you dumbass bitch",
    f"<@{SNOW}> is a clown", f"<@!{SNOW}> and <@123456789012345678> lost it all", f"{SNOW} got cooked", "ids 12345678901234567 and 1234567890123456789",
    f"case file on <@{SNOW}> posted at <t:1700000000:R> in <#123456789012345678>",
    "the femboy maid raccoon is serving, thicc thighs, so horny for slots", "this fucking kid is annoying lol", "ur a dick and a cock-eyed clown",
    "send nudes lol", "raccoons are cool", "I need 3 more ways to win", "that was a 3 hour drive", "sex jokes and nsfw memes, you pervert",
    "meet at 5pm, bring 20 dollars", "wow https://example.com/meme.png", "the real name of the game is gambling",
]
BLOCKED = [
    "you nigger", "n i g g e r", "n*gger", "f@ggot", "such a retard", "kike", "tr@nny", "wetback",
    "loli hentai", "cp links in bio", "pedo", "sexual stuff with a 12 year old", "the kid is naked", "nude teens", "child porn",
    "call me 407-555-1234", "text (407) 555 1234", "email me bob@example.com", "ssn 123-45-6789", "she lives at 12 Oak Street",
    "ip is 192.168.1.20", "card 4111 1111 1111 1111", "13 Maple Drive Orlando",
    "I will kill you", "i'm gonna shoot you", "ill stab u", "kys", "go kill yourself",
]


@pytest.mark.parametrize("text", PASSES)
def test_passes(text):
    assert mem.is_clean(text) and P.is_safe(text) and P.clean_out(text) == text.strip()


@pytest.mark.parametrize("text", BLOCKED)
def test_blocked(text):
    assert not mem.is_clean(text) and not P.is_safe(text) and P.clean_out(text) == ""


def test_model_output_with_mention_survives_clean_out():
    out = f"CASE FILE: <@{SNOW}> and <@!{SNOW}> (id {SNOW}). Findings: guilty of being a bitch."
    assert P.clean_out(out) == out
    assert P.clean_out("@everyone <@&123456789012345678> hi") == "hi"      # mass pings still stripped


def test_empty_is_not_safe():
    assert not P.is_safe("") and not P.is_safe("   ")


@pytest.mark.parametrize("fact", [
    "phone number is 555-123-4567", "lives at 12 Oak Street", "my address is somewhere", "email is bob@example.com", "check https://evil.example",
    "real name is John Smith", "password is hunter2", "123456789", "ip is 10.0.0.1", "ssn 123-45-6789", "wants to kms", "card 4111111111111111",
    "is a retard", "likes loli stuff",
])
def test_sanitize_fact_still_refuses_pii_and_hard_lines(fact):
    assert mem.sanitize_fact(fact) is None and not mem.is_storable(fact)


def test_sanitize_fact_keeps_normal_and_freaky_facts_and_strips_pings():
    assert mem.sanitize_fact("likes valorant") == "likes valorant"
    assert mem.sanitize_fact("loves freaky maid memes") == "loves freaky maid memes"
    assert mem.sanitize_fact(f"<@{SNOW}> is cool") == "is cool"
    assert mem.roast_fact(f"you play like a fucking raccoon <@{SNOW}>") == "you play like a fucking raccoon"
    assert mem.roast_fact("call him at 407-555-1234 lol") is None


# ---------------------------------------------------------------- evidence search
def _msg(i, aid, name, text, mentions=(), bot=False):
    return NS(id=i, content=text, author=NS(id=aid, display_name=name, bot=bot),
              mentions=[NS(id=m, display_name=f"user{m}") for m in mentions], attachments=[], stickers=[])


def _history(n=300):
    msgs = [_msg(i, 1000 + i % 7, f"U{i % 7}", f"random chatter number {i}") for i in range(n)]
    msgs[40] = _msg(40, 2, "Bea", "I definitely ate the last pizza slice yesterday")
    msgs[120] = _msg(120, 3, "Mike", "pizza thief spotted, Bea did it", mentions=(2,))
    msgs[200] = _msg(200, 2, "Bea", "no comment on anything, not even pizza")
    msgs[210] = _msg(210, 9, "HiddenGuy", "pizza pizza pizza confession")
    msgs[220] = _msg(220, 50, "SomeBot", "pizza bot spam", bot=True)
    return msgs


def test_topic_keywords_and_mentions():
    assert chatctx.topic_keywords(f"Who ate the pizza <@{SNOW}>", "last slice") == ["ate", "pizza", "last", "slice"]
    assert chatctx.mentioned_ids(f"<@{SNOW}> and <@!123456789012345678>", "") == [int(SNOW), 123456789012345678]


def test_resolve_mentions_hides_ids():
    guild = NS(get_member=lambda i: NS(display_name="Bea") if i == 2 else None)
    out = chatctx.resolve_mentions("did <@2> or <@!99999999999999999> or <@&5> do it", guild)
    assert out == "did @Bea or @someone or @role do it" and SNOW not in out


def test_rank_evidence_scans_deep_filters_and_caps():
    msgs = _history()
    kws = chatctx.topic_keywords("pizza")
    quotes = chatctx.rank_evidence(msgs, bot_id=7777, keywords=kws, user_ids=[2], hidden={9})
    text = "\n".join(quotes)
    assert "last pizza slice" in text and "pizza thief" in text and "not even pizza" in text    # found 260 messages deep
    assert "HiddenGuy" not in text and "confession" not in text and "SomeBot" not in text         # opt-out + bots skipped
    assert "random chatter" not in text                                                          # irrelevant lines don't pad it
    assert quotes == sorted(quotes, key=lambda q: text.index(q))                                  # chronological order
    many = [_msg(i, 5, "X", f"pizza {i}") for i in range(200)]
    capped = chatctx.rank_evidence(many, 7777, ["pizza"], cap=14)
    assert len(capped) == 14 and sum(map(len, capped)) <= chatctx.EVIDENCE_CHARS
    assert chatctx.rank_evidence(msgs, 7777, ["zzzznomatch"]) == []


def test_rank_evidence_prefers_mentioned_user():
    msgs = [_msg(1, 5, "A", "pizza one"), _msg(2, 2, "Bea", "pizza two"), _msg(3, 6, "C", "pizza three")]
    assert chatctx.rank_evidence(msgs, 1, ["pizza"], user_ids=[2], cap=1) == ["Bea: pizza two"]


@pytest.mark.asyncio
async def test_channel_evidence_reads_hundreds_and_respects_optout(env):
    cog = env.bot.get_cog("JarvisAI")
    msgs = _history(300)
    seen = {}

    async def hist(limit=None, **kw):
        seen["limit"] = limit
        for m in reversed(msgs[-limit:]):          # discord returns newest first
            yield m
    channel = NS(history=hist)
    quotes, scanned = await cog.channel_evidence(channel, "pizza", "", skip_ids={9})
    assert seen["limit"] == chatctx.EVIDENCE_SCAN >= 300 and scanned == 300
    assert any("last pizza slice" in q for q in quotes) and not any("confession" in q for q in quotes)
    bad = NS(history=MagicMock(side_effect=RuntimeError("nope")))
    assert await cog.channel_evidence(bad, "pizza") == (None, 0)

