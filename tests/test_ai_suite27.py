"""27-command /ai suite: Discord limits, every command end-to-end with mocked Groq, live games, safety + opt-out,
plus the no-AFK-spam fixes (one revival per quiet stretch, AFK notice cooldown, gazette skip) and the Big Terry cadence."""
import io
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from lannerbot import aisuite as S, ailive as AL, ai as ai_client, featuredb as fdb, personality as P, recall, vibe as V, customcmd as cc
from tests.test_cogs import env, make_interaction, sent_text, member  # noqa: F401

G = 100
SOLO = ["expose", "beef", "aura", "obituary", "npc", "wanted", "allegations", "downfall", "glaze", "hater", "lore", "ranking", "excuse",
        "defense", "prophecy", "translation", "delusion", "villain", "documentary", "courtroom", "tierlist", "canon", "crashout", "vibe"]
LIVE = ["faceoff", "interrogation", "hotseat", "reunion", "roastbattle", "awards"]
NEW27 = [n for n in SOLO if n != "vibe"] + ["faceoff", "interrogation", "hotseat", "reunion"]

PAYLOAD = {"title": "Case File", "body": "the bit body", "fields": [{"name": "Exhibit A", "value": "they said it"}], "verdict": "cooked",
           "score": 42, "crime": "stealing chips", "bounty": 1234, "alias": "Chip Bandit", "tiers": {"Alice": "S", "Bob": "F"},
           "reasons": {"Alice": "goat"}, "canon": True, "question": "Why the chips?", "reaction": "suspicious...", "sentence": "nap duty",
           "winner": 1, "why": "funniest", "roast": "lol", "narration": "the studio gasps", "target": "Bob", "commentator": "VOTE",
           "stats": {"luck": {"a": 90, "b": 10}}, "notes": {"luck": "blessed"}}


def ai_cmd(bot, name):
    grp = bot.tree.get_command("ai")
    return grp.get_command(name) or grp.get_command("live").get_command(name)


def agen(msgs):
    async def gen(*a, **k):
        for m in msgs:
            yield m
    return lambda *a, **k: gen()


def mk(env, who, history=None):
    i = make_interaction(env.guild, who)
    i.channel_id = 55
    i.response.send_modal = AsyncMock()
    if history is not None:
        i.channel.history = agen(history)
    return i


def msg(author, content):
    return NS(author=author, content=content)


@pytest.fixture
def suite(env, monkeypatch):
    prompts = []

    async def fake_json(bot, system, prompt, max_tokens=450, temperature=0.8, timeout=22):
        prompts.append((system, prompt))
        return dict(PAYLOAD)
    monkeypatch.setattr(P, "gen_json", fake_json)
    gate = env.bot.get_cog("AI").gate
    monkeypatch.setattr(gate, "allow", lambda g, u, now=None: (True, 0, None))
    env.c = member(3, "Cara")
    env.guild.members[3] = env.c
    env.prompts = prompts
    return env


async def run(env, name, who=None, history=None, **kw):
    cmd = ai_cmd(env.bot, name)
    i = mk(env, who or env.a, history)
    assert await cmd.binding.interaction_check(i)
    await cmd.callback(cmd.binding, i, **kw)
    return i


def last_kw(i):
    return i.followup.send.call_args.kwargs


# ---------------------------------------------------------------- Discord limits + registration
def _check_group(g, path):
    assert len(g.commands) <= 25, (path, len(g.commands))
    for c in g.commands:
        assert len(c.description) <= 100 and 1 <= len(c.name) <= 32
        if isinstance(c, discord.app_commands.Group):
            _check_group(c, path + " " + c.name)
        else:
            assert len(c.parameters) <= 25
            for p in c.parameters:
                assert len(p.description) <= 100


async def test_discord_limits_every_group(env):
    tree = env.bot.tree
    slash = tree.get_commands(type=discord.AppCommandType.chat_input)
    assert len(slash) <= 100
    assert len(tree.get_commands(type=discord.AppCommandType.user)) <= 5
    assert len(tree.get_commands(type=discord.AppCommandType.message)) <= 5
    for c in slash:
        if isinstance(c, discord.app_commands.Group):
            _check_group(c, c.name)
        c.to_dict(tree)
    ai = tree.get_command("ai")
    assert len(ai.commands) == 25 and len(ai.get_command("live").commands) == 6


async def test_all_27_new_commands_registered(env):
    ai = env.bot.tree.get_command("ai")
    assert {c.name for c in ai.commands} == set(SOLO) | {"live"}
    assert {c.name for c in ai.get_command("live").commands} == set(LIVE)
    assert len(NEW27) == 27 and all(ai_cmd(env.bot, n) is not None for n in NEW27)


# ---------------------------------------------------------------- every solo command end-to-end
def kwargs_for(env, name):
    return {
        "expose": {"user": env.b}, "beef": {"user1": env.a, "user2": env.b}, "aura": {"user": env.b},
        "obituary": {"user": None, "moment": ""}, "npc": {"user": env.b}, "wanted": {"user": env.b, "crime": ""},
        "allegations": {"user": env.b, "messages": "i never lose at slots"}, "downfall": {"user": env.b, "event": "lost 10k on slots"},
        "glaze": {"user": env.b}, "hater": {"user": env.b}, "lore": {"user": env.b},
        "ranking": {"category": "most cooked", "user1": env.a, "user2": env.b, "user3": env.c},
        "excuse": {"situation": "missed the raid"}, "defense": {"opinion": "pineapple belongs on everything"},
        "prophecy": {"user": env.b}, "translation": {"style": "medieval", "message": "bro im so done"},
        "delusion": {"take": "i'm the best slots player alive", "user": env.b}, "villain": {"user": env.b}, "documentary": {"user": env.b},
        "courtroom": {"message": ""}, "tierlist": {"category": "zombie survival", "user1": env.a, "user2": env.b},
        "canon": {"event": "Bob lost the server bet to a raccoon"}, "crashout": {"meltdown": "", "user": None},
    }[name]


@pytest.mark.parametrize("name", [n for n in SOLO if n != "vibe"])
async def test_solo_command_end_to_end(suite, name):
    hist = [msg(suite.b, "WHY DID I BET IT ALL BRO!!!"), msg(suite.a, "lmao cooked"), msg(suite.b, "slots owe me money")]
    i = await run(suite, name, history=hist, **kwargs_for(suite, name))
    kw = last_kw(i)
    e = kw["embed"]
    emoji, label = S.SPECS[name][0], S.SPECS[name][1]
    assert e.title.startswith(f"{emoji} {label}") and e.description == "the bit body"
    assert any(f.name == "🏁 Verdict" for f in e.fields) and f"/ai {name}" in e.footer.text
    assert kw["allowed_mentions"].users is False
    system, prompt = suite.prompts[-1]
    assert P.SAFETY in system and f"Command: /ai {name}" in prompt


async def test_evidence_live_and_archive_skips_pii_bots_and_optout(suite):
    botm = NS(id=77, display_name="OtherBot", bot=True)
    recall.ensure(suite.db.conn)
    recall.record_message(suite.db, G, 55, 2, "Bob", "archived take: cereal is soup")
    fdb.set_opt_out(suite.db, G, 3, True)
    hist = [msg(suite.b, "i swear i'm a genius"), msg(suite.b, "call me at 407-555-1234"), msg(botm, "bot spam"), msg(suite.c, "cara secret")]
    await run(suite, "expose", history=hist, user=suite.b)
    prompt = suite.prompts[-1][1]
    assert "i swear i'm a genius" in prompt and "cereal is soup" in prompt
    assert "407-555" not in prompt and "bot spam" not in prompt and "cara secret" not in prompt


async def test_aura_and_delusion_meters(suite):
    i = await run(suite, "aura", user=suite.b)
    f0 = last_kw(i)["embed"].fields[0]
    assert f0.name == "✨ Aura score" and "+42" in f0.value and "█" in f0.value
    i = await run(suite, "delusion", take="i never miss", user=None)
    f0 = last_kw(i)["embed"].fields[0]
    assert f0.name == "🤡 Delusion level" and "42%" in f0.value


async def test_wanted_renders_pillow_poster(suite):
    i = await run(suite, "wanted", user=suite.b, crime="chip theft")
    kw = last_kw(i)
    assert kw["embed"].image.url == "attachment://degen_wanted.png"
    assert "1,234 coins" in kw["embed"].fields[0].value and "Chip Bandit" in kw["embed"].fields[0].value
    img = Image.open(io.BytesIO(kw["file"].fp.read()))
    assert img.size == (800, 1230)


async def test_tierlist_card_and_tiers(suite):
    i = await run(suite, "tierlist", category="zombie survival", user1=suite.a, user2=suite.b, user3=suite.c)
    kw = last_kw(i)
    names = {f.name: f.value for f in kw["embed"].fields}
    assert "Alice" in names["S tier"] and "Bob" in names["F tier"] and any("Cara" in v for v in names.values())
    assert kw["embed"].image.url == "attachment://degen_tierlist.png"
    assert Image.open(io.BytesIO(kw["file"].fp.read())).size[0] == 1000


async def test_canon_button_mods_only_and_storable(suite):
    i = await run(suite, "canon", event="Bob lost the server bet to a raccoon")
    kw = last_kw(i)
    view = kw["view"]
    assert kw["embed"].fields[0].value == "✅ **CANON**" and isinstance(view, discord.ui.View)
    pleb = mk(suite, NS(id=5, display_name="Pleb", bot=False, mention="<@5>", guild_permissions=NS(manage_guild=False)))
    await view.save_btn.callback(pleb)
    assert "Only mods" in pleb.response.send_message.call_args.args[0]
    mod = mk(suite, NS(id=6, display_name="Mod", bot=False, mention="<@6>", guild_permissions=NS(manage_guild=True)))
    await view.save_btn.callback(mod)
    assert any("raccoon" in x["text"] for x in fdb.lore_list(suite.db, G))
    # PII event: ruled canon but never offered for storage
    i = await run(suite, "canon", event="Bob's number is 407-555-1234")
    assert "hard lines" in sent_text(i)


async def test_obituary_dead_chat_mode_and_courtroom_pick(suite):
    await run(suite, "obituary", history=[msg(suite.a, "anyone here?")], user=None, moment="")
    assert "DEAD CONVERSATION" in suite.prompts[-1][1] and "anyone here?" in suite.prompts[-1][1]
    await run(suite, "courtroom", history=[msg(suite.b, "cereal is soup")], message="")
    assert "cereal is soup" in suite.prompts[-1][1] and "said by Bob" in suite.prompts[-1][1]
    await run(suite, "crashout", history=[msg(suite.a, "ok"), msg(suite.b, "I AM SO DONE WITH THIS GAME!!!")], meltdown="", user=None)
    assert "I AM SO DONE" in suite.prompts[-1][1]
    i = await run(suite, "courtroom", history=[], message="")
    assert "Nothing in recent chat" in sent_text(i)


async def test_safety_optout_bots_and_lag(suite, monkeypatch):
    fdb.set_opt_out(suite.db, G, 2, True)
    for name, kw in (("expose", {"user": suite.b}), ("beef", {"user1": suite.a, "user2": suite.b}),
                     ("faceoff", {"user1": suite.a, "user2": suite.b}), ("hotseat", {"user": suite.b, "topic": ""})):
        i = await run(suite, name, **kw)
        assert "opted out" in sent_text(i)
    i = await run(suite, "glaze", user=NS(id=9, display_name="Botty", bot=True, mention="<@9>"))
    assert "bots" in sent_text(i)
    i = await run(suite, "excuse", situation="text me at someone@example.com")
    assert "hard lines" in sent_text(i)
    i = await run(suite, "ranking", category="x", user1=suite.a, user2=suite.a)
    assert "different people" in sent_text(i)
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value={"body": "email me at real@person.com"}))
    i = await run(suite, "excuse", situation="late")
    assert "lagged out" in sent_text(i)
    assert S.parse_solo({"body": "ok", "fields": [{"name": "x", "value": "call 407-555-1234"}]})["fields"] == []


async def test_rate_gate_respected(suite, monkeypatch):
    gate = suite.bot.get_cog("AI").gate
    monkeypatch.setattr(gate, "allow", lambda g, u, now=None: (False, 3, "user"))
    i = await run(suite, "npc", user=suite.b)
    assert "give me" in sent_text(i) and not suite.prompts


# ---------------------------------------------------------------- live games
async def test_faceoff_votes_and_finish(suite):
    i = await run(suite, "faceoff", user1=suite.a, user2=suite.b)
    view = last_kw(i)["view"]
    assert isinstance(view, AL.FaceoffView) and ("luck", 90, 10, "blessed") in view.rows and len(view.rows) == 6
    c = mk(suite, suite.a)
    await view.vote_a.callback(c)
    assert "don't vote" in c.response.send_message.call_args.args[0]
    for uid, side in ((3, "a"), (4, "a"), (5, "b")):
        v = mk(suite, member(uid, f"V{uid}"))
        await (view.vote_a if side == "a" else view.vote_b).callback(v)
    assert await view.finish() is suite.a and "WINS THE FACEOFF" in view.make_embed(final=True).fields[-1].value


async def test_interrogation_modal_flow_to_verdict(suite):
    i = await run(suite, "interrogation", user=suite.b, case="the missing chips")
    view = last_kw(i)["view"]
    assert view.current == "Why the chips?"
    other = mk(suite, suite.a)
    await view.answer_btn.callback(other)
    assert "in the chair" in other.response.send_message.call_args.args[0]
    tgt = mk(suite, suite.b)
    await view.answer_btn.callback(tgt)
    modal = tgt.response.send_modal.call_args.args[0]
    assert isinstance(modal, AL.AnswerModal)
    bad = mk(suite, suite.b)
    await view.on_answer(bad, "my number is 407-555-1234")
    assert "hard lines" in bad.response.send_message.call_args.args[0] and view.qa == []
    for n in range(3):
        await view.on_answer(mk(suite, suite.b), f"answer {n}")
    assert view.finished and len(view.qa) == 3 and view.verdict == "cooked" and view.sentence == "nap duty"
    assert "VERDICT" in " ".join(f.name for f in view.make_embed().fields)


async def test_interrogation_end_early(suite):
    i = await run(suite, "interrogation", user=suite.b, case="")
    view = last_kw(i)["view"]
    await view.end_btn.callback(mk(suite, suite.a))       # starter may close
    assert view.finished and all(item.disabled for item in view.children)


async def test_hotseat_questions_answers_and_pick(suite):
    i = await run(suite, "hotseat", user=suite.b, topic="chips")
    view = i.response.send_message.call_args.kwargs["view"]
    seat = mk(suite, suite.b)
    await view.ask_btn.callback(seat)
    assert "IN the hot seat" in seat.response.send_message.call_args.args[0]
    asker = mk(suite, suite.a)
    await view.ask_btn.callback(asker)
    assert isinstance(asker.response.send_modal.call_args.args[0], AL.TextModal)
    await view.on_question(mk(suite, suite.a), "favorite chip?")
    await view.on_question(mk(suite, suite.c), "worst bet?")
    p = mk(suite, suite.a)
    await view.pick_btn.callback(p)
    assert "Nothing's been answered" in p.response.send_message.call_args.args[0]
    await view.on_answer(mk(suite, suite.b), "salt and vinegar obviously")
    assert view.questions[0]["a"] and view.questions[1]["a"] is None
    await view.pick_btn.callback(mk(suite, suite.c))
    assert view.finished and view.result[0] == 1 and "Degen's pick" in " ".join(f.name for f in view.make_embed().fields)


async def test_reunion_beats_and_drama(suite):
    i = await run(suite, "reunion", user1=suite.a, user2=suite.b, user3=suite.c, drama="the chip incident")
    view = last_kw(i)["view"]
    assert view.beats[0] == ("the studio gasps", "Bob", "Why the chips?")
    await view.on_drama(mk(suite, suite.a), "Bob left Cara on read")
    bad = mk(suite, suite.a)
    await view.on_drama(bad, "her address is 123 Main Street, Orlando, FL 32801")
    assert view.drama == ["Bob left Cara on read"]
    await view.next_btn.callback(mk(suite, suite.c))
    assert len(view.beats) == 2 and "Bob left Cara on read" in suite.prompts[-1][1]
    nope = mk(suite, suite.b)
    await view.end_btn.callback(nope)
    assert "Only the host" in nope.response.send_message.call_args.args[0]
    await view.end_btn.callback(mk(suite, suite.a))
    assert view.finished


async def test_moved_roastbattle_and_awards_live(suite):
    assert ai_cmd(suite.bot, "roastbattle").qualified_name == "ai live roastbattle"
    assert ai_cmd(suite.bot, "awards").qualified_name == "ai live awards"


def test_pure_helpers():
    t = S.parse_tiers({"tiers": {"alice": "s", "Bob": "Z"}}, ["Alice", "Bob"], "x")
    assert t["Alice"][0] == "S" and t["Bob"][0] in S.TIERS
    title, rows, host = S.parse_faceoff(None, "A", "B")
    assert len(rows) == 6 and all(1 <= r[1] <= 100 for r in rows) and title == "A vs B"
    assert S.chaos_score("WHY BRO!!!") > S.chaos_score("ok cool")
    assert S.meter(50).count("█") == 7 and S.clamp_int("x", 0, 5, 3) == 3
    for k in S.SPECS:
        assert "JSON" in S.role_for(k) and "never include" in S.role_for(k).lower()


# ---------------------------------------------------------------- no AFK-chat spam
async def test_revival_only_once_until_a_human_talks(env):
    eng = env.bot.get_cog("Engage")
    chan = MagicMock(id=777, send=AsyncMock(return_value=MagicMock(add_reaction=AsyncMock(), edit=AsyncMock())))
    env.guild.channels[777] = chan
    from datetime import datetime, timezone
    noon = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    env.db.set_setting(G, "revival_channel", 777)
    env.db.set_setting(G, "revival_hours", 6)
    env.db.kv_set(f"lastmsg:{G}", time.time() - 7 * 3600)
    await eng.tick_guild(env.guild, now=noon)
    n = chan.send.await_count
    assert n >= 1
    # hours of further silence (even past the threshold again, or after a restart): no second revival
    env.db.kv_set(f"lastrev:{G}", time.time() - 13 * 3600)
    env.db.kv_set(f"lastmsg:{G}", time.time() - 20 * 3600)
    for _ in range(5):
        await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count == n
    # a real human talks, then the chat goes quiet again -> exactly one more revival
    m = MagicMock(author=NS(id=1, bot=False, mention="<@1>"), guild=env.guild, channel=chan, content="yo")
    m.reply = AsyncMock()
    await eng.on_message(m)
    env.db.kv_set(f"lastmsg:{G}", time.time() - 7 * 3600 + 60)    # spoke after the last revival, then 7h quiet
    env.db.kv_set(f"lastrev:{G}", time.time() - 8 * 3600)
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count > n
    k = chan.send.await_count
    await eng.tick_guild(env.guild, now=noon)
    assert chan.send.await_count == k


async def test_bot_messages_never_reset_the_quiet_clock(env):
    eng = env.bot.get_cog("Engage")
    env.db.set_setting(G, "revival_channel", 777)
    before = env.db.kv_get(f"lastmsg:{G}")
    m = MagicMock(author=NS(id=999, bot=True), guild=env.guild, channel=MagicMock(id=777), content="me talking to myself")
    await eng.on_message(m)
    assert env.db.kv_get(f"lastmsg:{G}") == before


async def test_afk_notice_cooldown(env):
    party = env.bot.get_cog("Party")
    env.db.afk_set(G, 2, "napping")
    ch = MagicMock(id=55, send=AsyncMock())

    def ping():
        m = MagicMock(author=env.a, guild=env.guild, channel=ch, content="<@2>", mentions=[env.b])
        m.reply = AsyncMock()
        return m
    first, second = ping(), ping()
    await party.on_message(first)
    await party.on_message(second)
    assert first.reply.await_count == 1 and second.reply.await_count == 0
    party.afk_notices = {k: v - 999 for k, v in party.afk_notices.items()}
    third = ping()
    await party.on_message(third)
    assert third.reply.await_count == 1


def test_gazette_skips_empty_room(env):
    from lannerbot.cogs.stage import gazette_due
    from lannerbot.cogs.engage import mark_human
    assert gazette_due(env.db, G, 55)                       # never published -> due
    env.db.set_setting(G, "gazette_last_ts", time.time())
    assert not gazette_due(env.db, G, 55)                   # nobody spoke since -> skip
    mark_human(env.db, G, 55, time.time() + 5)
    assert gazette_due(env.db, G, 55)


# ---------------------------------------------------------------- Big Terry cadence
def test_big_terry_cadence_and_hard_lines():
    b4 = ai_client.freak_block(4)
    for must in ("third-person", "THIS AIN'T A FAMILY REUNION", "Sugar Curl", "wordplay", "no explicit porn/graphic sexual content"):
        assert must in b4
    assert "Sugar Curl" in ai_client.freak_energy(4) and "no explicit porn" in ai_client.freak_energy(4)
    for must in ("explicit sexual", "minors", "slurs", "real threats"):
        assert must in b4
    v = V.VIBES["bigterry"][2]
    assert "third" in v and "no explicit porn" in v and "minors" in v and "Never sexual" not in v
    terry = [x for x in cc.STARTER_PACK if x[0] == "terry"][0][3]
    assert "third person" in terry and "no explicit or graphic content" in terry and "Never sexual" not in terry and cc.body_problem(terry) is None
    for txt in (b4, ai_client.freak_energy(4), v, terry):
        low = txt.lower()
        assert "no corny" in low
        for corny in ("fake yard rules", "yard tax,", "don't do refunds", "demoted to"):
            assert corny not in low


def test_big_terry_prompts_allow_crude_meme_banter():
    for txt in (ai_client.freak_block(4), V.VIBES["bigterry"][2]):
        assert "ima take ur butt' are totally fine" in txt and "swear" in txt.lower()


# ---------------------------------------------------------------- fake coin rewards in AI replies
def test_ai_replies_never_carry_fake_coin_rewards():
    assert ai_client.sanitize("yo, what's the update? 🪙+50") == "yo, what's the update?"
    for raw in ("sup 🪙 +50", "gg +50 🪙", "here you go (+50 coins)", "enjoy (🪙+50)", "nice, +25 coins", "bet 🪙-10"):
        out = ai_client.sanitize(raw) or ""
        assert "🪙" not in out and "coin" not in out, (raw, out)
    assert ai_client.sanitize("🪙+50") is None
    assert ai_client.sanitize("take 100 coins if you want") == "take 100 coins if you want"
    assert ai_client.sanitize("score was 3-1") == "score was 3-1"
    for sysp in (ai_client.SYSTEM_CHAT, ai_client.SYSTEM_L_CHAT):
        assert "NEVER pretend to give, award" in sysp


# ---------------------------------------------------------------- /update changelog
async def test_update_command_tabs_and_slash_count(env):
    from lannerbot import changelog
    tree = env.bot.tree
    slash = tree.get_commands(type=discord.AppCommandType.chat_input)
    assert len(slash) <= 100 and tree.get_command("update") is not None
    cmd = tree.get_command("update")
    i = make_interaction(env.guild, env.a)
    assert await cmd.binding.interaction_check(i)
    await cmd.callback(cmd.binding, i)
    kw = i.response.send_message.call_args.kwargs
    view = kw["view"]
    assert "Degen v3: Unchained" in kw["embed"].title and "Overview" in kw["embed"].title and len(view.children) == 4
    text = ""
    for key, btn in zip(changelog.ORDER, view.children):
        c = make_interaction(env.guild, env.b)
        await btn.callback(c)
        e = c.response.edit_message.call_args.kwargs["embed"]
        assert view.current == key and btn.style == discord.ButtonStyle.primary
        assert all(len(f.value) <= 1024 for f in e.fields) and len(e) <= 6000
        text += " ".join(f.name + f.value for f in e.fields)
    for n in NEW27 + ["vibe", "roastbattle", "awards", "Roast This", "Freaky Rewrite", "/cmd", "starterpack", "/crew", "/freak",
                      "3,000", "/memory search", "FLUX.1-schnell", "Reroll", "/jarvis investigate", "once"]:
        assert n.replace("3,000", "100,000") in text, n
