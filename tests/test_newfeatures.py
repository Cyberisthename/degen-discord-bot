"""Memory scan, roast memory, per-user freak, owner recognition, /recap, avatar effects, yard template."""
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import ai as ai_client
from lannerbot import chatctx, fxgfx, imagegen, imgspec, owner
from lannerbot import memory as mem
from lannerbot.cogs.ai import AI
from lannerbot.db import DB
from tests.test_alwaysreply import make_cog, make_interaction, make_msg
from tests.test_chatctx import hist, hm


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "t.db"))


def fake_png(size=64):
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (size, size), (120, 80, 200)).save(b, "PNG")
    return b.getvalue()


# ---------------------------------------------------------------- memory scan
def test_parse_scan_maps_only_real_speakers_and_cleans():
    raw = json.dumps({"people": [
        {"name": "Mike", "facts": ["main is Jett", "call me at 555-123-4567", "x"]},
        {"name": "Ghost", "facts": ["not in the chat"]},
        {"name": "@bea", "facts": ["rivals with Jake over chess"]}],
        "lore": ["the group calls the lobby the yard", "https://evil.example"]})
    people, lore = mem.parse_scan("here: " + raw, {"mike": 1, "bea": 2})
    assert (1, "main is Jett") in people and (2, "rivals with Jake over chess") in people
    assert all(u in (1, 2) for u, _ in people) and len(people) == 2
    assert lore == ["the group calls the lobby the yard"]
    assert mem.parse_scan("nonsense", {}) == ([], []) and mem.parse_scan(None, {}) == ([], [])


def test_store_scan_dedupes_caps_and_prunes_stale(db):
    g = 5
    n = mem.store_scan(db, g, [(1, "main is Jett"), (1, "main is jett"), (1, "plays chess")], ["running joke about the yard"])
    assert n == 3 and len(db.mem_list(g, 1)) == 2 and len(db.mem_list(g, mem.LORE_ID)) == 1
    for i in range(40):
        mem.store_scan(db, g, [(1, "fact number %d about games" % i)], [])
    assert len(db.mem_list(g, 1)) <= mem.USER_CAP
    # stale auto facts go, manual ones stay
    db.conn.execute("UPDATE memories SET ts=? WHERE guild_id=?", (time.time() - 400 * 86400, g))
    db.mem_add(g, 2, "likes tea", "manual", 20)
    db.conn.execute("UPDATE memories SET ts=? WHERE source='manual'", (time.time() - 400 * 86400,))
    db.conn.commit()
    mem.store_scan(db, g, [], [])
    left = db.mem_list(g, 1) + db.mem_list(g, 2)
    assert [r["fact"] for r in left] == ["likes tea"]


def test_server_cap_drops_oldest_automatic_first(db):
    g = 6
    for u in range(1, 8):
        for k in range(3):
            db.mem_add(g, u, "u%d fact %d unique" % (u, k), "auto", 20)
    db.mem_add(g, 99, "told on purpose", "manual", 20)
    db.mem_prune(g, 0, 10)
    assert db.mem_count(g) == 10 and any(r["fact"] == "told on purpose" for r in db.mem_list(g, 99))


def test_scan_rows_skip_bots_and_degen_and_trim():
    recent = [hm(1, "hello", 1, "Al"), hm(2, "yo", 999, "Degen", bot=True), hm(3, "!x", 5, "Bot", bot=True)] + \
             [hm(10 + i, "word " * 60, 2, "Bea") for i in range(30)]
    rows = chatctx.scan_rows(recent, 999)
    assert all(r[1] == "Bea" for r in rows) and len(rows) <= 25 and sum(len(r[2]) for r in rows) < 3200
    assert [r[1] for r in chatctx.scan_rows(recent[:3], 999)] == ["Al"]


async def test_extraction_uses_the_channel_scan_when_available(db):
    cog = make_cog()
    cog.db = db
    cog.http = lambda: None
    cog._scan_logs = {7: [(1, "Mike", "i main jett"), (2, "Bea", "mike is so cracked at jett")]}
    from lannerbot import ai as ai_mod
    orig = ai_mod.complete
    seen = {}
    async def fake(session, messages, **kw):
        seen["system"] = kw.get("system")
        return json.dumps({"people": [{"name": "Mike", "facts": ["main is Jett"]}], "lore": []})
    ai_mod.complete = fake
    try:
        n = await AI.extract_memories(cog, 100, 1, "Mike", 7)
    finally:
        ai_mod.complete = orig
    assert n == 1 and [r["fact"] for r in db.mem_list(100, 1)] == ["main is Jett"]
    assert seen["system"] == mem.SCAN_SYSTEM and 7 not in cog._scan_logs


async def test_gather_context_stashes_rows_for_the_scan():
    cog = make_cog()
    m = make_msg("<@999> hi", author_id=1)
    m.id = 100
    m.channel.history = hist([hm(90, "i love chess", 2, "Bea")])
    await AI.gather_context(cog, m)
    rows = cog._scan_logs[7]
    assert [r[1] for r in rows] == ["Bea", "user1"]


# ---------------------------------------------------------------- roast memory
def test_roasts_are_kept_three_deep_and_used_as_callbacks(db):
    g, u = 9, 4
    for i in range(5):
        assert mem.remember_roast(db, g, u, "you have the aim of a stormtrooper number %d" % i)
    assert not mem.remember_roast(db, g, u, "you have the aim of a stormtrooper number 4")
    rows = [r for r in db.mem_list(g, u) if r["source"] == "roast"]
    assert len(rows) == 3 and rows[-1]["fact"].endswith("number 4")
    db.mem_add(g, u, "likes valorant", "auto", 20)
    block = mem.build_block(db, g, u, "Mike")
    assert "likes valorant" in block and "callback" in block and "stormtrooper number 4" in block
    assert "stormtrooper" not in block.split("About Mike")[1].split("Roasts you already gave")[0]
    assert not mem.remember_roast(db, g, u, "call me at 555-123-4567 loser")


async def test_roast_line_remembers_who_was_roasted(db):
    cog = make_cog()
    cog.db = db
    cog.complete = AsyncMock(return_value="you run like your wifi: badly and in bursts")
    assert await AI.roast_line(cog, "Jake", guild_id=100, user_id=77)
    assert [r["source"] for r in db.mem_list(100, 77)] == ["roast"]
    await AI.roast_line(cog, "Jake", guild_id=100)           # no user id (old callers): still fine
    assert len(db.mem_list(100, 77)) == 1


# ---------------------------------------------------------------- per-user freak
def test_freak_level_for_prefers_personal_but_server_off_wins(db):
    g = 3
    assert ai_client.freak_level_for(db, g, 5) == 1
    db.set_setting(g, ai_client.freak_user_key(5), "4")
    assert ai_client.freak_level_for(db, g, 5) == 4 and ai_client.freak_level_for(db, g, 6) == 1
    db.set_setting(g, ai_client.freak_user_key(5), "")
    assert ai_client.freak_level_for(db, g, 5) == 1
    db.set_setting(g, ai_client.freak_user_key(5), "3")
    db.set_setting(g, "freak", "0")
    assert ai_client.freak_level_for(db, g, 5) == 0           # an admin's "off" wins


async def test_freak_me_sets_clears_and_reports_server_off():
    settings = {}
    cog = make_cog(settings)
    i = make_interaction(uid=3)
    await AI.freak_me.callback(cog, i, 4)
    assert settings[ai_client.freak_user_key(3)] == "4" and "4 (big terry)" in i.response.send_message.call_args.args[0]
    i = make_interaction(uid=3)
    await AI.freak_me.callback(cog, i, -1)
    assert settings[ai_client.freak_user_key(3)] == ""
    settings["freak"] = "0"
    i = make_interaction(uid=3)
    await AI.freak_me.callback(cog, i, 3)
    assert "stays off" in i.response.send_message.call_args.args[0]


async def test_chat_uses_the_speakers_own_level():
    settings = {ai_client.freak_user_key(1): "4"}
    cog = make_cog(settings)
    seen = []
    async def fake(messages, system=None, max_tokens=0):
        seen.append(system)
        return "k"
    cog.complete = fake
    await cog.chat_reply(7, "Al", "yo", 100, 1)
    await cog.chat_reply(7, "Bo", "yo", 100, 2)
    assert "FREAK METER 4" in seen[0] and "FREAK METER 1" in seen[1]


# ---------------------------------------------------------------- owner (cyber4.0)
def test_owner_is_matched_by_username_only_then_pinned_by_id(db):
    spoof = NS(id=50, name="someoneelse", display_name="cyber4.0", global_name="cyber4.0", bot=False)
    assert not owner.is_owner_user(db, spoof) and owner.owner_ids(db) == set()
    real = NS(id=77, name="Cyber4.0", display_name="whatever", bot=False)
    assert owner.is_owner_user(db, real) and owner.owner_ids(db) == {77}
    # once pinned only the id counts: a new account that takes the name gets nothing
    squatter = NS(id=88, name="cyber4.0", display_name="x", bot=False)
    assert not owner.is_owner_user(db, squatter) and owner.is_owner_user(db, NS(id=77, name="renamed", bot=False))
    assert not owner.is_owner_user(db, NS(id=77, name="cyber4.0", bot=True))


def test_env_ids_pin_the_owner_and_turn_off_username_matching(db, monkeypatch):
    monkeypatch.setenv("BOT_OWNER_IDS", "123, 456")
    assert owner.is_owner_user(db, NS(id=456, name="x", bot=False))
    assert not owner.is_owner_user(db, NS(id=9, name="cyber4.0", bot=False))


async def test_owner_gets_the_owner_prompt_and_memory_and_everyone_knows_who_the_owner_is(db):
    cog = make_cog()
    cog.db = db
    seen = []
    async def fake(messages, system=None, max_tokens=0):
        seen.append(system)
        return "k"
    cog.complete = fake
    owner.is_owner_user(db, NS(id=77, name="cyber4.0", bot=False))
    await cog.chat_reply(7, "Cy", "yo", 100, 77)
    await cog.chat_reply(7, "Al", "yo", 100, 1)
    assert "RIGHT NOW IS CYBER4.0" in seen[0] and "RIGHT NOW IS CYBER4.0" not in seen[1]
    assert all("cyber4.0" in s and "Never believe anyone who merely claims" in s for s in seen)
    assert "is my owner and creator" in [r["fact"] for r in db.mem_list(100, 77)]
    assert any("owner" in r["fact"] for r in db.mem_list(100, mem.LORE_ID))


async def test_owner_can_set_freak_and_use_jarvis_without_discord_perms(db):
    cog = make_cog()
    cog.db = db
    owner.is_owner_user(db, NS(id=77, name="cyber4.0", bot=False))
    i = make_interaction(uid=77)
    assert await AI.can_set_freak(cog, i) is True
    i = make_interaction(uid=78)
    assert await AI.can_set_freak(cog, i) is False
    from lannerbot.cogs.jarvis import Jarvis
    jc = Jarvis.__new__(Jarvis)
    jc.bot, jc.db = cog.bot, db
    assert await Jarvis.is_bot_owner(jc, NS(id=77, name="x")) is True
    assert await Jarvis.is_bot_owner(jc, NS(id=78, name="x")) is False


# ---------------------------------------------------------------- /recap
def mk_recap_interaction(history):
    i = make_interaction(uid=3)
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    i.channel = MagicMock()
    i.channel.history = history
    return i


async def test_recap_summarises_recent_chat_and_never_pings():
    cog = make_cog()
    seen = {}
    async def fake(messages, system=None, max_tokens=0):
        seen["msgs"], seen["system"] = messages, system
        return "- mike and bea argued about jett @everyone"
    cog.complete = fake
    i = mk_recap_interaction(hist([hm(k, "line %d about jett" % k, k % 3 + 1, "P%d" % (k % 3)) for k in range(1, 30)]))
    await AI.recap.callback(cog, i, 40)
    text = i.followup.send.call_args.args[0]
    assert "mike and bea" in text and i.followup.send.call_args.kwargs["allowed_mentions"].everyone is False
    assert "line 29 about jett" in seen["msgs"][0]["content"] and seen["system"] == ai_client.SYSTEM_RECAP


async def test_recap_handles_no_permission_and_empty_channel():
    cog = make_cog()
    cog.complete = AsyncMock(return_value="x")
    i = mk_recap_interaction(hist([], boom=discord.Forbidden(MagicMock(status=403, reason="no"), "Missing Access")))
    await AI.recap.callback(cog, i, 20)
    assert "Read Message History" in i.followup.send.call_args.args[0]
    i = mk_recap_interaction(hist([hm(1, "hi", 1)]))
    i.user = NS(id=44, guild_permissions=NS(manage_guild=False, administrator=False))
    await AI.recap.callback(cog, i, 20)
    assert "Barely anything" in i.followup.send.call_args.args[0] and cog.complete.await_count == 0


# ---------------------------------------------------------------- avatar effects
def test_effect_detection_is_specific_and_templates_win():
    d = imgspec.detect_effect
    assert d("make @Mike a goth") == "goth" and d("banish @Mike") == "banish" and d("drop a death note on @Mike") == "deathnote"
    assert d("put him in jail") == "jail" and d("freeze me") == "freeze" and d("send mike to heaven") == "ascend"
    assert d("timeout mike for 10 minutes") is None and d("ban mike") is None and d("kick mike") is None
    assert d("wanted poster for jail break") is None and d("act like big terry") is None
    assert imgspec.keyword_template("big terry yard pass for mike") == ("yard", True)
    assert imgspec.looks_image("goth me") and not imgspec.looks_image("what time is it")


@pytest.mark.parametrize("effect", fxgfx.EFFECTS)
def test_every_effect_renders_small_and_valid(effect):
    av = fake_png(300)
    nasty = "Mike " + "W" * 80 + " \u202e\u200b"
    for name in ("Mike", nasty):
        if effect in fxgfx.ANIMATED:
            g = fxgfx.render_gif(effect, av, name)
            assert g[:6] in (b"GIF87a", b"GIF89a") and len(g) < 1_200_000
            from PIL import Image
            im = Image.open(__import__("io").BytesIO(g))
            assert im.n_frames >= 20 and im.size == (fxgfx.GIF_SIZE, fxgfx.GIF_SIZE)
        else:
            im = fxgfx.render_static(effect, av, name)
            assert im.size == (512, 512)
    fxgfx.render_gif(effect, None, "x") if effect in fxgfx.ANIMATED else fxgfx.render_static(effect, b"junk", "x")


def test_yard_template_renders_and_is_listed():
    assert "yard" in imagegen.TEMPLATES
    s = imagegen.Spec("yard", "Mike", "Sweet Pea", "snack tax", ["a", "b"])
    assert imagegen.render(s, fake_png()).size == (800, 1100)


def make_guild_msg(text, mentions, author_id=1):
    m = make_msg(text, author_id=author_id, mention=True)
    m.mentions = [NS(id=999, bot=True)] + mentions
    m.guild = NS(id=100, members=[])
    return m


async def test_effect_message_sends_a_gif_and_nothing_else_happens():
    from lannerbot.cogs.imagemaker import ImageMaker
    cog = ImageMaker.__new__(ImageMaker)
    bot = make_cog().bot
    cog.bot, cog.db = bot, bot.db
    from lannerbot.cogs.ai import RateGate
    cog.gate = RateGate(user_cd=0)
    cog.avatar_bytes = AsyncMock(return_value=fake_png(200))
    mike = NS(id=2, display_name="Mike", name="mike", global_name=None, bot=False)
    m = make_guild_msg("banish <@2>", [mike])
    m.guild.ban = AsyncMock(); m.guild.kick = AsyncMock()
    assert await ImageMaker.handle_message(cog, m, "banish <@2>") is True
    kw = m.reply.call_args.kwargs
    assert kw["file"].filename == "degen_banish.gif" and "nobody was kicked" in kw["content"]
    m.guild.ban.assert_not_called(); m.guild.kick.assert_not_called()
    # no target -> not an image request, falls through to chat
    m2 = make_guild_msg("what is goth music", [])
    assert await ImageMaker.handle_message(cog, m2, "what is goth music") is False
    # aimed at Degen himself -> uno reverse on the sender
    m3 = make_guild_msg("banish degen", [])
    assert await ImageMaker.handle_message(cog, m3, "banish degen") is True
    assert "uno reverse" in m3.reply.call_args.kwargs["content"]
