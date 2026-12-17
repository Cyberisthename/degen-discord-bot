"""Degen Mega Update: Custom Commands 2.0, the /freak Deadpool/Big Terry rewrite, /ai upgrades + right-click actions, Crews & Crew Wars.
No Discord or network: fake interactions, in-memory SQLite, AI calls mocked."""
import random
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image
import io

from lannerbot import ai as ai_client, customcmd as cc, megadb as mdb, megagfx, personality as P, vibe as V, featuredb as fdb
from lannerbot.db import DB
from lannerbot.main import EXTENSIONS, OPTIONAL_EXTENSIONS
from tests.test_cogs import env, make_interaction, sent_text, member  # noqa: F401

G = 100


@pytest.fixture
def db():
    return DB(":memory:")


def sub(bot, group, name):
    return bot.tree.get_command(group).get_command(name)


def live(bot, name):
    return bot.tree.get_command("ai").get_command("live").get_command(name)


async def run(env, cmd, who=None, **kw):
    i = make_interaction(env.guild, who or env.a)
    i.channel_id = 55
    i.response.send_modal = AsyncMock()
    assert await cmd.binding.interaction_check(i), sent_text(i)
    await cmd.callback(cmd.binding, i, **kw)
    return i


def embeds_of(i):
    out = []
    for call in list(i.response.send_message.call_args_list) + list(i.followup.send.call_args_list):
        e = call.kwargs.get("embed")
        if e is not None:
            out.append(e)
    return out


def all_text(i):
    parts = [sent_text(i)]
    for e in embeds_of(i):
        parts += [f.name + " " + str(f.value) for f in e.fields]
        if e.footer and e.footer.text:
            parts.append(e.footer.text)
    return "\n".join(parts)


# ---------------------------------------------------------------- wiring + Discord limits
def test_new_cogs_wired_and_optional():
    for ext in ("customcmds", "ai_upgrade", "crews"):
        assert f"lannerbot.cogs.{ext}" in EXTENSIONS and f"lannerbot.cogs.{ext}" in OPTIONAL_EXTENSIONS


async def test_discord_command_limits_and_new_groups(env):
    tree = env.bot.tree
    slash = tree.get_commands(type=discord.AppCommandType.chat_input)
    users = tree.get_commands(type=discord.AppCommandType.user)
    msgs = tree.get_commands(type=discord.AppCommandType.message)
    assert len(slash) <= 100, len(slash)
    assert len(users) <= 5 and len(msgs) <= 5
    names = {c.name for c in slash}
    assert {"cmd", "ai", "crew"} <= names
    assert {c.name for c in tree.get_command("cmd").commands} == {"create", "create_ai", "run", "edit", "delete", "list", "info", "top", "starterpack"}
    ai_names = {c.name for c in tree.get_command("ai").commands}
    assert {"vibe", "live", "expose", "wanted"} <= ai_names and "roastbattle" not in ai_names
    assert {c.name for c in tree.get_command("ai").get_command("live").commands} == {"faceoff", "interrogation", "hotseat", "reunion", "roastbattle", "awards"}
    assert {c.name for c in tree.get_command("crew").commands} == {"create", "join", "invite", "leave", "info", "war", "quests"}
    assert {"Roast This", "Freaky Rewrite", "Take to Degen Court"} == {c.name for c in msgs}
    for g in ("cmd", "ai", "crew"):
        assert len(tree.get_command(g).commands) <= 25
    for c in tree.get_commands():
        c.to_dict(tree)    # every payload serialises (choices, descriptions, lengths)


# ---------------------------------------------------------------- /freak rewrite
def test_freak_levels_have_deadpool_big_terry_energy_not_random_weirdness():
    for lvl in (2, 3, 4):
        b = ai_client.freak_block(lvl).lower()
        assert "deadpool" in b and "big terry" in b and "fourth wall" in b
        assert "not 'lol so random' weirdness" in b or "never random" in b
        for must in ("explicit sexual", "minors", "slurs", "real threats", "meme-level"):
            assert must in b
    assert "big terry" in ai_client.freak_block(4).lower() and "deadpool's mouth" in ai_client.freak_block(4).lower()
    assert "add one weird specific detail" not in ai_client.freak_block(2)
    assert "weirder than the first" not in ai_client.freak_block(3)
    assert "Do not make freaky" in ai_client.freak_block(0)


def test_freak_energy_short_lines_and_base_system(db):
    assert ai_client.freak_energy(4).startswith("Freak meter 4: BIG TERRY")
    assert "Deadpool" in ai_client.freak_energy(3) and ai_client.freak_energy(3, "l") == ""
    assert ai_client.freak_energy(99) == ai_client.freak_energy(4)
    db.set_setting(G, "freak", "3")
    s = P.base_system(db, G, "Do the bit.", "fun", 5)
    assert "full Deadpool" in s and ai_client.FREAK_LIMITS in s and P.SAFETY in s
    db.set_setting(G, "freak_user_5", "4")
    assert "BIG TERRY" in P.base_system(db, G, "Do the bit.", "fun", 5)
    db.set_setting(G, "persona", "l")
    assert "Freak meter" not in P.base_system(db, G, "Do the bit.", "fun", 5)


async def test_freak_set_has_flavor_and_choices(env):
    from lannerbot.cogs.ai import AI
    cmd = AI.freak.get_command("set")
    names = {c.value: c.name for c in cmd.parameters[0].choices}
    assert "Deadpool" in names[3] and "big terry" in names[4]
    i = make_interaction(env.guild, env.a)
    i.user.guild_permissions = NS(manage_guild=True, administrator=False)
    await cmd.callback(env.bot.get_cog("AI"), i, 4)
    assert "BIG TERRY" in i.response.send_message.call_args.args[0]


# ---------------------------------------------------------------- vibe
def test_vibe_presets_and_layering(db):
    assert V.get_vibe(db, G) == "default" and V.vibe_block(db, G) == "" and P.mode_block(db, G) == ""
    assert V.set_vibe(db, G, "Big Terry") == "bigterry"
    assert "AI VIBE: BIG TERRY" in P.mode_block(db, G)
    assert V.normalize_vibe("nonsense") == "default" and V.normalize_vibe("lawyer") == "unhinged_lawyer"
    assert V.set_vibe(db, G, "custom", "talk like a pirate DJ") == "custom" and "pirate DJ" in V.vibe_block(db, G)
    assert V.set_vibe(db, G, "custom", "call me at 407-555-1234") == "default"       # PII never stored
    P.set_mode(db, G, "detective")
    V.set_vibe(db, G, "deadpool")
    blk = P.mode_block(db, G)
    assert "PERSONALITY MODE" in blk and "AI VIBE: DEADPOOL" in blk


async def test_ai_vibe_needs_admin_and_saves(env):
    cmd = sub(env.bot, "ai", "vibe")
    i = await run(env, cmd, preset="deadpool")
    assert "Manage Server" in sent_text(i) and V.get_vibe(env.db, G) == "default"
    i = await run(env, cmd)
    assert "Default" in all_text(i)
    boss = member(9, "Boss")
    boss.guild_permissions = NS(manage_guild=True, administrator=False)
    i = await run(env, cmd, boss, preset="bigterry")
    assert V.get_vibe(env.db, G) == "bigterry" and "BIG TERRY" in all_text(i)


# ---------------------------------------------------------------- custom command logic
def test_template_render_all_vars():
    rng = random.Random(1)
    out = cc.render("{user} hits {target} for {random:5-5} | {choice:x} | {args} | {username} | {channel} | #{count} {nope}",
                    user="<@1>", username="Al", target="<@2>", args="hard", channel="<#9>", count=3, rng=rng)
    assert out == "<@1> hits <@2> for 5 | x | hard | Al | <#9> | #3 {nope}"
    assert cc.render("{random:10-1}", rng=random.Random(0)).isdigit()
    assert cc.render("{target}", username="Al") == "Al"                  # target falls back to the runner
    assert "@\u200beveryone" in cc.render("@everyone {args}", args="hi") and "<@&5>" not in cc.render("<@&5> yo")


def test_split_args_and_trigger_parse():
    assert cc.split_args("<@123456789012345678> is cooked fr") == ("<@123456789012345678>", "is cooked fr")
    assert cc.split_args("bob is cooked") == ("bob", "is cooked")
    assert cc.split_args("") == ("", "")
    assert cc.parse_trigger("!Terry <@1> hi") == ("terry", "<@1> hi")
    assert cc.parse_trigger("!!") == (None, None) and cc.parse_trigger("hello") == (None, None)


def test_name_and_body_rules():
    assert cc.name_problem("terry") is None and cc.name_problem("big terry")
    assert cc.name_problem("help") and cc.name_problem("x" * 40)
    assert cc.normalize_name("!Big Terry") == "big-terry"
    assert cc.body_problem("{user} slaps {target}") is None
    assert cc.body_problem("") and cc.body_problem("@everyone look") and cc.body_problem("x" * 2000)
    assert cc.body_problem("call 407-555-1234 now")         # real PII blocked
    assert cc.body_problem("you're a retard")              # slur blocked
    assert cc.body_problem("ima take ur butt, freaky") is None     # crude banter allowed


def test_custom_command_storage(db):
    assert mdb.cc_create(db, G, "hype", "text", "yo {target}", "d", 1, 5)
    assert not mdb.cc_create(db, G, "hype", "text", "dup", "", 1)
    assert mdb.cc_use(db, G, "hype") == 1 and mdb.cc_use(db, G, "hype") == 2
    mdb.cc_create(db, G, "terry", "ai", "be terry", "", 2)
    mdb.cc_use(db, G, "terry")
    assert [r["name"] for r in mdb.cc_top(db, G)] == ["hype", "terry"]
    assert mdb.cc_update(db, G, "hype", body="new", cooldown=9) and mdb.cc_get(db, G, "hype")["body"] == "new"
    assert mdb.cc_delete(db, G, "hype") and mdb.cc_get(db, G, "hype") is None
    assert mdb.cc_get(db, 999, "terry") is None             # per server


def test_starter_pack_is_clean_and_valid():
    names = [n for n, *_ in cc.STARTER_PACK]
    assert {"terry", "deadpool", "hype", "cooked"} <= set(names)
    for n, kind, desc, body in cc.STARTER_PACK:
        assert cc.name_problem(n) is None and kind in cc.KINDS and cc.body_problem(body) is None


# ---------------------------------------------------------------- /cmd cog
def fake_msg(env, content, author=None):
    ch = MagicMock()
    ch.id = 55
    ch.send = AsyncMock()
    m = MagicMock()
    m.author = author or env.a
    m.guild = env.guild
    m.channel = ch
    m.content = content
    m.reply = AsyncMock()
    m.add_reaction = AsyncMock()
    return m


async def test_cmd_create_run_and_bang_trigger(env):
    i = await run(env, sub(env.bot, "cmd", "create"), name="Slap", response="{user} slaps {target} for {random:7-7} dmg", cooldown=0)
    assert "!slap is LIVE" in all_text(i)
    assert isinstance(i.response.send_message.call_args.kwargs["view"], discord.ui.View)
    cog = env.bot.get_cog("CustomCommands")
    m = fake_msg(env, "!slap <@2> extra")
    await cog.on_message(m)
    assert m.channel.send.call_args.args[0] == "<@1> slaps <@2> for 7 dmg"
    i = await run(env, sub(env.bot, "cmd", "run"), name="slap", args="<@2>")
    assert "slaps <@2>" in all_text(i)
    assert mdb.cc_get(env.db, G, "slap")["uses"] == 2
    # bots and unknown names are ignored
    bot_m = fake_msg(env, "!slap", NS(id=5, bot=True, display_name="b", mention="<@5>"))
    await cog.on_message(bot_m)
    bot_m.channel.send.assert_not_called()
    nope = fake_msg(env, "!doesnotexist")
    await cog.on_message(nope)
    nope.channel.send.assert_not_called() and nope.reply.assert_not_called()


async def test_cmd_cooldown_and_modal(env):
    await run(env, sub(env.bot, "cmd", "create"), name="cd", response="hi", cooldown=60)
    cog = env.bot.get_cog("CustomCommands")
    m1 = fake_msg(env, "!cd")
    await cog.on_message(m1)
    m2 = fake_msg(env, "!cd")
    await cog.on_message(m2)
    m1.channel.send.assert_awaited_once()
    m2.channel.send.assert_not_called()
    m2.add_reaction.assert_awaited_with("⏳")
    i = await run(env, sub(env.bot, "cmd", "create"), name="popup")
    i.response.send_modal.assert_called_once()
    i = await run(env, sub(env.bot, "cmd", "create"), name="cd", response="dup")
    assert "already exists" in sent_text(i)
    i = await run(env, sub(env.bot, "cmd", "create"), name="bad", response="my ssn is 123-45-6789")
    assert "hard lines" in sent_text(i) and mdb.cc_get(env.db, G, "bad") is None


async def test_cmd_edit_delete_permissions(env):
    await run(env, sub(env.bot, "cmd", "create"), name="mine", response="hi")
    i = await run(env, sub(env.bot, "cmd", "delete"), env.b, name="mine")
    assert "Only its creator" in sent_text(i) and mdb.cc_get(env.db, G, "mine")
    i = await run(env, sub(env.bot, "cmd", "edit"), name="mine", response="new hi")
    assert mdb.cc_get(env.db, G, "mine")["body"] == "new hi"
    admin = member(7, "Admin")
    admin.guild_permissions = NS(manage_guild=True, administrator=False)
    await run(env, sub(env.bot, "cmd", "delete"), admin, name="mine")
    assert mdb.cc_get(env.db, G, "mine") is None


async def test_cmd_list_info_top_and_starterpack(env):
    i = await run(env, sub(env.bot, "cmd", "list"))
    assert "starterpack" in all_text(i)
    i = await run(env, sub(env.bot, "cmd", "starterpack"))
    assert "STARTER PACK INSTALLED" in all_text(i) and mdb.cc_get(env.db, G, "terry")["kind"] == "ai"
    i = await run(env, sub(env.bot, "cmd", "starterpack"))
    assert "already installed" in sent_text(i)
    i = await run(env, sub(env.bot, "cmd", "list"))
    assert "!terry" in all_text(i) and "!hype" in all_text(i)
    i = await run(env, sub(env.bot, "cmd", "info"), name="hype")
    assert "Uses" in all_text(i)
    mdb.cc_use(env.db, G, "cooked")
    i = await run(env, sub(env.bot, "cmd", "top"))
    assert "🥇 `!cooked`" in all_text(i)


async def test_ai_custom_command_uses_freak_and_vibe(env, monkeypatch):
    seen = {}

    async def fake_gen(bot, system, prompt, max_tokens=300, temperature=0.9):
        seen["system"], seen["prompt"] = system, prompt
        return "SIT DOWN, cupcake. yard tax is due."
    monkeypatch.setattr(P, "gen_text", fake_gen)
    env.db.set_setting(G, "freak", "4")
    V.set_vibe(env.db, G, "deadpool")
    await run(env, sub(env.bot, "cmd", "create_ai"), name="terry", prompt="Big Terry judges {target}", cooldown=0)
    cog = env.bot.get_cog("CustomCommands")
    m = fake_msg(env, "!terry <@2> stole my chips")
    await cog.on_message(m)
    emb = m.reply.call_args.kwargs["embed"]
    assert "yard tax" in emb.description and emb.description.startswith("<@2>")
    assert "BIG TERRY" in seen["system"] and "AI VIBE: DEADPOOL" in seen["system"] and "Big Terry judges <@2>" in seen["system"]
    assert "Target: Bob" in seen["prompt"] and "stole my chips" in seen["prompt"]
    fdb.set_opt_out(env.db, G, 2, True)
    m2 = fake_msg(env, "!terry <@2>")
    env.bot.get_cog("AI").gate = MagicMock(allow=MagicMock(return_value=(True, 0, None)), hit=MagicMock())
    await cog.on_message(m2)
    assert "opted out" in m2.reply.call_args.args[0]


# ---------------------------------------------------------------- crews storage + quests
def test_crew_lifecycle(db):
    cid = mdb.crew_create(db, G, "Iron Crocs", "🐊", 0x2ECC71, 1)
    assert cid and mdb.crew_of(db, G, 1)["name"] == "Iron Crocs"
    assert mdb.crew_create(db, G, "iron crocs", "🐊", 1, 2) is None          # name taken (case-insensitive)
    assert mdb.crew_create(db, G, "Other", "🔥", 1, 1) is None               # already in a crew
    assert mdb.crew_join(db, G, 2, cid) == "ok" and mdb.crew_join(db, G, 2, cid) == "already"
    assert mdb.crew_join(db, G, 3, 999) == "missing"
    crew, how = mdb.crew_leave(db, G, 1)
    assert how == "passed" and mdb.crew_get(db, G, cid)["owner_id"] == 2
    crew, how = mdb.crew_leave(db, G, 2)
    assert how == "disbanded" and mdb.crew_get(db, G, cid) is None
    assert mdb.crew_leave(db, G, 2) == (None, None)


def test_war_points_and_standings(db):
    a = mdb.crew_create(db, G, "A Team", "🅰", 1, 1)
    b = mdb.crew_create(db, G, "B Team", "🅱", 2, 2)
    mdb.crew_add_points(db, G, 1, 50)
    mdb.crew_add_points(db, G, 2, 80)
    mdb.crew_add_points(db, G, 2, 5)
    assert mdb.crew_add_points(db, G, 77, 10) is None                       # crewless
    rows = mdb.war_standings(db, G)
    assert [(c["id"], p) for c, p in rows] == [(b, 85), (a, 50)]
    assert mdb.crew_rank(db, G, a) == 2 and mdb.crew_mvps(db, G, b) == [(2, 85)]
    assert mdb.war_standings(db, G, week="1999-W01")[0][1] == 0
    assert mdb.week_key(0) != mdb.week_key(14 * 86400)


def test_daily_quests_pay_coins_points_and_bonus(db):
    mdb.crew_create(db, G, "Q Crew", "⭐", 1, 1)
    qs = mdb.quests_for(db, G, 1, "2026-12-17")
    assert len(qs) == 3 and qs == mdb.quests_for(db, G, 1, "2026-12-17")       # stable for the day
    start = db.balance(G, 1)
    now = 1797000000.0
    day = mdb.day_key(now)
    finished = []
    for q in mdb.quests_for(db, G, 1, day):
        for _ in range(q["goal"]):
            finished += mdb.quest_progress(db, G, 1, q["quest"], now=now)
    kinds = [f["quest"] for f in finished]
    assert kinds.count("all") == 1 and len(kinds) == 4
    assert db.balance(G, 1) == start + 3 * mdb.QUEST_COINS + mdb.ALL_DONE_BONUS
    assert mdb.crew_week_points(db, G, mdb.crew_of(db, G, 1)["id"], mdb.week_key(now)) == 4 * mdb.QUEST_POINTS
    assert mdb.quest_progress(db, G, 1, finished[0]["quest"], now=now) == []           # no double pay
    assert mdb.quest_progress(db, G, 1, "not-a-quest") == []


def test_activity_points_are_capped(db):
    assert mdb.activity_points(db, G, 1, 5) == 0                        # crewless: nothing
    mdb.crew_create(db, G, "Grind", "💪", 1, 1)
    got = sum(mdb.activity_points(db, G, 1, 7) for _ in range(20))
    assert got == mdb.ACTIVITY_DAILY_CAP
    assert len(mdb.quests_for(db, G, 1)) == 3                           # activity row never shows up as a quest


def test_quest_kind_mapping():
    from lannerbot.cogs.crews import quest_kind_for, parse_color, valid_emoji, clean_crew_name
    assert quest_kind_for("slots") == "game" and quest_kind_for("ai roastbattle") == "ai" and quest_kind_for("ai live faceoff") == "ai" and quest_kind_for("Roast This") == "ai"
    assert quest_kind_for("jarvis investigate") == "ai" and quest_kind_for("work") == "money" and quest_kind_for("court file") == "social"
    assert quest_kind_for("cmd run") == "custom" and quest_kind_for("balance") is None
    assert parse_color("gold") == 0xF1C40F and parse_color("#ff4500") == 0xFF4500 and parse_color("nah") is None
    assert valid_emoji("🐊") and valid_emoji("<:croc:123456789012345678>") and not valid_emoji("hello")
    assert clean_crew_name("  Iron   Crocs ") == "Iron Crocs" and clean_crew_name("x") is None and clean_crew_name("@everyone") is not None


# ---------------------------------------------------------------- /crew cog
async def test_crew_commands_flow(env):
    i = await run(env, sub(env.bot, "crew", "create"), name="Iron Crocs", emoji="🐊", color="green", motto="we cook daily")
    kw = i.followup.send.call_args.kwargs
    assert "file" in kw and kw["embed"].image.url == "attachment://crew_banner.png"
    img = Image.open(io.BytesIO(kw["file"].fp.read()))
    assert img.size == (1000, 420)
    i = await run(env, sub(env.bot, "crew", "join"), env.b, name="iron crocs")
    assert "Welcome to Iron Crocs" in all_text(i)
    i = await run(env, sub(env.bot, "crew", "create"), env.b, name="Second", emoji="🔥")
    assert "already in a crew" in sent_text(i)
    i = await run(env, sub(env.bot, "crew", "war"))
    assert "Iron Crocs" in all_text(i) and "file" in i.followup.send.call_args.kwargs
    i = await run(env, sub(env.bot, "crew", "quests"))
    assert "Daily Quests" in all_text(i) and "/3" in all_text(i)
    i = await run(env, sub(env.bot, "crew", "leave"), env.b)
    view = i.response.send_message.call_args.kwargs["view"]
    click = make_interaction(env.guild, env.b)
    await view.yes.callback(click)
    assert "You left" in click.response.edit_message.call_args.kwargs["content"]
    i = await run(env, sub(env.bot, "crew", "create"), name="Bad", emoji="not an emoji")
    assert "emoji" in sent_text(i)


async def test_crew_invite_button_only_for_invitee(env):
    await run(env, sub(env.bot, "crew", "create"), name="Invite Crew", emoji="🤝")
    i = await run(env, sub(env.bot, "crew", "invite"), user=env.b)
    view = i.response.send_message.call_args.kwargs["view"]
    stranger = make_interaction(env.guild, member(3, "Cy"))
    await view.accept.callback(stranger)
    assert "isn't yours" in stranger.response.send_message.call_args.args[0]
    ok = make_interaction(env.guild, env.b)
    await view.accept.callback(ok)
    assert mdb.crew_of(env.db, G, 2)["name"] == "Invite Crew"


async def test_quest_hook_on_command_completion(env):
    cog = env.bot.get_cog("Crews")
    mdb.crew_create(env.db, G, "Hook", "🪝", 1, 1)
    i = make_interaction(env.guild, env.a)
    await cog.on_app_command_completion(i, NS(qualified_name="slots", name="slots"))
    assert mdb.crew_week_points(env.db, G, mdb.crew_of(env.db, G, 1)["id"]) >= 2
    await cog.on_app_command_completion(i, NS(qualified_name="balance", name="balance"))   # no-op
    i.guild = None
    await cog.on_app_command_completion(i, NS(qualified_name="slots"))                      # never raises


# ---------------------------------------------------------------- /ai roastbattle, awards, right-click actions
def test_parse_battle_guarded_and_fallback():
    data = {"title": "Clash", "host": "vote!", "rounds": [{"a": "bar one", "b": "comeback"}, {"a": "bar two", "b": "closer"}]}
    from lannerbot.cogs.ai_upgrade import parse_battle, tally, bar
    title, rounds, host = parse_battle(data, "Al", "Bo")
    assert title == "Clash" and rounds == [("bar one", "comeback"), ("bar two", "closer")] and host == "vote!"
    t, r, h = parse_battle(None, "Al", "Bo")
    assert len(r) == 2 and "Bo" in r[0][0] and t == "Al vs Bo"
    t, r, h = parse_battle({"rounds": [{"a": "call me 407-555-1234", "b": "ok"}]}, "Al", "Bo")
    assert all("407" not in x for pair in r for x in pair)              # PII bar dropped -> fallback
    assert tally({1: "a", 2: "b", 3: "a"}) == (2, 1) and bar(0, 0) == "░" * 12


async def test_roastbattle_votes_and_finish(env, monkeypatch):
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value={
        "title": "Yard Clash", "host": "VOTE", "rounds": [{"a": "a1", "b": "b1"}, {"a": "a2", "b": "b2"}]}))
    mdb.crew_create(env.db, G, "Winners", "🏆", 1, 1)
    i = await run(env, live(env.bot, "roastbattle"), user1=env.a, user2=env.b, topic="chips")
    kw = i.followup.send.call_args.kwargs
    view = kw["view"]
    assert "ROAST BATTLE" in kw["embed"].title and view.vote_a.label == "Alice"
    fighter = make_interaction(env.guild, env.a)
    await view.vote_a.callback(fighter)
    assert "Fighters don't vote" in fighter.response.send_message.call_args.args[0]
    for uid, side in ((3, "a"), (4, "a"), (5, "b")):
        v = make_interaction(env.guild, member(uid, f"V{uid}"))
        await (view.vote_a if side == "a" else view.vote_b).callback(v)
    assert v.response.edit_message.await_count == 1
    winner = await view.finish()
    assert winner is env.a and mdb.crew_week_points(env.db, G, mdb.crew_of(env.db, G, 1)["id"]) == 30
    assert "WINS" in view.make_embed(final=True).fields[-1].value
    assert await view.finish() is None                                   # only once
    i = await run(env, live(env.bot, "roastbattle"), user1=env.a, user2=env.a)
    assert "two different people" in sent_text(i)
    fdb.set_opt_out(env.db, G, 2, True)
    i = await run(env, live(env.bot, "roastbattle"), user1=env.a, user2=env.b)
    assert "opted out" in sent_text(i)


async def test_awards_from_real_stats(env, monkeypatch):
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value={"captions": {"richest": "stacking"}, "opener": "lets go"}))
    env.db.credit(G, 1, 5000)
    env.db.record_result(G, 2, -100)
    i = await run(env, live(env.bot, "awards"))
    kw = i.followup.send.call_args.kwargs
    text = " ".join(f.name + str(f.value) for f in kw["embed"].fields)
    assert "Richest Grinder" in text and "stacking" in text and "Most Cooked" in text
    assert kw["embed"].image.url == "attachment://degen_awards.png"
    cog = env.bot.get_cog("AIUpgrade")
    fdb.set_opt_out(env.db, G, 1, True)
    assert all(uid != 1 for _k, _t, uid, _v in cog.award_stats(env.guild))


async def test_right_click_roast_and_rewrite(env, monkeypatch):
    seen = []

    async def fake_gen(bot, system, prompt, max_tokens=300, temperature=0.9):
        seen.append(system)
        return "you typed that with your whole chest and zero brain cells"
    monkeypatch.setattr(P, "gen_text", fake_gen)
    env.bot.get_cog("AI").gate = MagicMock(allow=MagicMock(return_value=(True, 0, None)), hit=MagicMock())
    cog = env.bot.get_cog("AIUpgrade")
    msg = NS(author=env.b, content="pineapple belongs on pizza", jump_url="https://discord.com/channels/1/2/3")
    i = make_interaction(env.guild, env.a)
    out = await cog._menu_roast(i, msg)
    assert "zero brain cells" in out and "ROASTED" in i.followup.send.call_args.kwargs["embed"].title
    i = make_interaction(env.guild, env.a)
    await cog._menu_rewrite(i, msg)
    assert "FREAKY REWRITE" in i.followup.send.call_args.kwargs["embed"].title and "Deadpool" in seen[-1]
    bot_msg = NS(author=NS(id=9, bot=True, display_name="b"), content="hi")
    i = make_interaction(env.guild, env.a)
    await cog._menu_roast(i, bot_msg)
    assert "bots" in i.response.send_message.call_args.args[0]
    fdb.set_opt_out(env.db, G, 2, True)
    i = make_interaction(env.guild, env.a)
    await cog._menu_rewrite(i, msg)
    assert "opted out" in i.response.send_message.call_args.args[0]


# ---------------------------------------------------------------- visuals
def test_pillow_visuals_render_small_pngs():
    for png, size in ((megagfx.crew_banner("Crocs 🐊", 0x2ECC71, 3, 120, 1, "motto"), (1000, 420)),
                      (megagfx.war_board([("A", 1, 5), ("B", 2, 0)], "2026-W51"), None),
                      (megagfx.awards_card("Srv", [("T", "W", "1", "cap")]), None),
                      (megagfx.war_board([], "2026-W51"), None), (megagfx.awards_card("Srv", []), None)):
        img = Image.open(io.BytesIO(png))
        assert img.format == "PNG" and img.size[0] == 1000 and (size is None or img.size == size)
    assert megagfx.txt("🐊🐊") == "?" and megagfx.txt("Iron 🐊 Crocs") == "Iron Crocs"


def test_mega_tables_are_additive_only():
    import inspect
    src = inspect.getsource(mdb)
    assert "DROP TABLE" not in src.upper() and "ALTER TABLE" not in src.upper()
    assert mdb.SCHEMA.count("CREATE TABLE IF NOT EXISTS") == 5
