"""Stage features: court, gazette, characters (webhooks), voicemail, stickers/emoji, mystery, events, right-click actions."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import characters as chars
from lannerbot import stagegfx
from lannerbot.cogs import stage as st
from lannerbot.cogs.stage import Stage
from tests.test_alwaysreply import make_cog, make_msg
from tests.test_chatctx import hist, hm
from tests.test_newfeatures import fake_png


@pytest.fixture(autouse=True)
def no_ai_network(monkeypatch):
    from lannerbot import ai as _ai
    monkeypatch.setattr(_ai, "complete_json", AsyncMock(return_value=None))
    monkeypatch.setattr(_ai, "describe_image", AsyncMock(return_value=None))


def perms(**kw):
    base = dict(administrator=False, manage_guild=False, manage_expressions=False, manage_events=False, manage_webhooks=False, create_events=False)
    base.update(kw)
    return NS(**base)


def make_stage(db=None):
    base = make_cog()
    cog = Stage.__new__(Stage)
    cog.bot, cog.db = base.bot, db or base.db
    cog.gate = st.RateGate(user_cd=0)
    cog.session = None
    cog.bg, cog.trials, cog.mysteries = set(), set(), set()
    cog._webhooks, cog._no_webhook, cog._told_fallback = {}, set(), set()
    cog.ctx_menus = []
    cog.avatar_png = AsyncMock(return_value=fake_png(128))
    return cog


def member(uid, name, **p):
    return NS(id=uid, display_name=name, name=name.lower(), bot=False, mention=f"<@{uid}>", guild_permissions=perms(**p),
              display_avatar=NS(replace=lambda **k: NS(read=AsyncMock(return_value=fake_png(128)))))


def make_channel(webhooks_ok=False, thread=False):
    ch = MagicMock()
    ch.id = 500
    ch.send = AsyncMock(return_value=MagicMock())
    guild = NS(id=100, me=NS(guild_permissions=perms(manage_webhooks=webhooks_ok)), owner_id=1)
    ch.guild = guild
    ch.permissions_for = lambda me: me.guild_permissions
    wh = MagicMock()
    wh.send = AsyncMock()
    ch.webhooks = AsyncMock(return_value=[])
    ch.create_webhook = AsyncMock(return_value=wh)
    ch.wh = wh
    return ch


# ---------------------------------------------------------------- characters
def test_every_character_has_a_drawn_avatar_and_a_safe_prompt():
    for key in chars.ORDER:
        im = chars.avatar_image(key)
        assert im.size == (256, 256) and len(chars.avatar_png(key)) < 100_000
        p = chars.system_prompt(key)
        assert "no real threats" in p and "slurs" in p and "@everyone" in p
    assert "BIG TERRY" in chars.system_prompt("terry") and "FREAK METER 4" in chars.system_prompt("terry")
    assert chars.find_character("have big terry talk") == "terry" and chars.find_character("what time is it") is None


async def test_post_as_uses_a_webhook_when_allowed_and_falls_back_with_a_note_when_not():
    cog = make_stage()
    ch = make_channel(webhooks_ok=True)
    assert await cog.post_as(ch, "terry", "SIT DOWN pancake") == "webhook"
    ch.create_webhook.assert_awaited_once()
    assert ch.create_webhook.call_args.kwargs["name"] == "Big Terry" and ch.create_webhook.call_args.kwargs["avatar"][:4] == b"\x89PNG"
    assert ch.wh.send.call_args.args[0] == "SIT DOWN pancake" and ch.wh.send.call_args.kwargs["allowed_mentions"].everyone is False
    await cog.post_as(ch, "terry", "again")
    ch.create_webhook.assert_awaited_once()                          # cached
    ch2 = make_channel(webhooks_ok=False)
    assert await cog.post_as(ch2, "ryuk", "hm. apples.") == "fallback"
    first = ch2.send.call_args.args[0]
    assert first.startswith("**Ryuk:** hm. apples.") and "Manage Webhooks" in first
    await cog.post_as(ch2, "ryuk", "more")
    assert "Manage Webhooks" not in ch2.send.call_args.args[0]
    ch2.create_webhook.assert_not_awaited()


async def test_webhook_forbidden_falls_back():
    cog = make_stage()
    ch = make_channel(webhooks_ok=True)
    ch.webhooks = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
    assert await cog.post_as(ch, "judge", "Order!") == "fallback"


# ---------------------------------------------------------------- court
class PresetView(st.TrialView):
    preset = {}

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.votes = dict(self.preset)

    async def wait(self, *a, **k):
        return True


@pytest.mark.parametrize("votes,effect", [({1: "guilty", 2: "guilty", 3: "innocent"}, "lockup"), ({1: "innocent"}, "coronation"),
                                           ({1: "terry", 2: "terry"}, "banish"), ({}, "coronation")])
async def test_trial_verdict_picks_the_gif_and_never_punishes(monkeypatch, votes, effect):
    cog = make_stage()
    PresetView.preset = votes
    monkeypatch.setattr(st, "TrialView", PresetView)
    cog.ai_text = AsyncMock(return_value="stealing the last slice and lying about it")
    cog.post_as = AsyncMock(return_value="webhook")
    im = MagicMock()
    im.make_effect = AsyncMock(return_value=(b"GIF89a....", "degen_x.gif", ""))
    cog.imager = lambda: im
    ch = make_channel()
    guild = ch.guild
    guild.ban, guild.kick, guild.timeout = AsyncMock(), AsyncMock(), AsyncMock()
    mike = member(2, "Mike")
    mike.timeout, mike.kick, mike.ban = AsyncMock(), AsyncMock(), AsyncMock()
    sent = []
    async def send(**kw):
        sent.append(kw)
        return MagicMock(edit=AsyncMock())
    await cog.start_trial(ch, member(1, "Al"), mike, send)
    assert sent and sent[0]["file"].filename == "degen_court.png" and "nobody is actually punished" in sent[0]["content"]
    assert im.make_effect.call_args.args[3] == effect
    texts = " ".join(c.args[2] for c in cog.post_as.call_args_list)
    assert "Order" in texts and "Mike" in texts
    for fn in (guild.ban, guild.kick, guild.timeout, mike.timeout, mike.kick, mike.ban):
        fn.assert_not_called()
    assert 500 not in cog.trials


async def test_trial_blocks_a_second_case_and_uno_reverses_on_degen(monkeypatch):
    cog = make_stage()
    monkeypatch.setattr(st, "TrialView", PresetView)
    PresetView.preset = {}
    cog.ai_text = AsyncMock(return_value=None)
    cog.post_as = AsyncMock()
    cog.imager = lambda: None
    ch = make_channel()
    cog.trials.add(500)
    sent = []
    async def send(**kw):
        sent.append(kw)
    await cog.start_trial(ch, member(1, "Al"), member(2, "Mike"), send)
    assert "already in session" in sent[0]["content"]
    cog.trials.clear()
    sent.clear()
    await cog.start_trial(ch, member(1, "Al"), NS(id=cog.bot.user.id, display_name="Degen"), send)
    assert "uno reverse" in sent[0]["content"] and "Al" in cog.post_as.call_args_list[0].args[2]


# ---------------------------------------------------------------- gazette
def test_gazette_text_is_whitelisted_and_private_stuff_is_dropped():
    top = ["Mike", "Bea", "Jake"]
    bad = {"headline": "Mike called 555-123-4567 again", "subhead": "see me@evil.example", "stories": [
        {"title": "Fine title", "body": "Mike lives at 12 Oak Street and likes jett"}, {"title": "Ok", "body": "Bea likes chess"}],
        "wanted": {"name": "NotInChat", "reason": "email me at a@b.co"}, "freak": {"name": "Bea", "reason": "plays chess at 3am"},
        "weather": "sunny, go kill yourself", "ad": "buy now"}
    d = Stage.clean_gazette(bad, top, "Jake", [])
    blob = " ".join([d["headline"], d["subhead"], d["weather"], d["wanted"]["reason"]] + [s["title"] + s["body"] for s in d["stories"]])
    assert "555" not in blob and "evil.example" not in blob and "Oak Street" not in blob and "a@b.co" not in blob and "kill yourself" not in blob
    assert d["wanted"]["name"] == "Jake" and d["freak"] == {"name": "Bea", "reason": "plays chess at 3am"}
    assert [s["title"] for s in d["stories"]] == ["Ok"]
    empty = Stage.clean_gazette(None, top, "Mike", ["Jake"])
    assert empty["headline"] and empty["stories"] and empty["freak"]["name"] == "Jake"


async def test_make_gazette_renders_a_png_from_the_chat(monkeypatch):
    cog = make_stage()
    mike, bea = member(2, "Mike"), member(3, "Bea")
    msgs = [NS(id=i, content="line %d about jett and pizza" % i, author=(mike, bea)[i % 2], mentions=[], attachments=[], stickers=[]) for i in range(1, 20)]
    ch = make_channel()
    ch.history = hist(msgs)
    cog.db.balance = lambda g, u: 100 if u == 2 else 5
    cog.db.bounty_total = lambda g, u: 0
    cog.db.mem_list = lambda g, u: [{"fact": "main is Jett", "source": "auto"}, {"fact": "call me 555-123-4567", "source": "auto"}] if u == 2 else []
    seen = {}
    async def fake_json(session, messages, **kw):
        seen["prompt"] = messages[0]["content"]
        return {"headline": "Pizza Vote Ends In Chaos", "subhead": "Jett mains rejoice", "stories": [{"title": "Jett Rises", "body": "Mike mains Jett."}],
                "wanted": {"name": "Mike", "reason": "stole the last slice"}, "freak": {"name": "Bea", "reason": "talks to toasters"}}
    from lannerbot import ai as ai_mod
    monkeypatch.setattr(ai_mod, "complete_json", fake_json)
    png, headline = await cog.make_gazette(ch)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and headline == "Pizza Vote Ends In Chaos" and len(png) < 3_000_000
    assert "main is Jett" in seen["prompt"] and "555" not in seen["prompt"]
    ch2 = make_channel()
    ch2.history = hist(msgs[:2])
    png2, why = await cog.make_gazette(ch2)
    assert png2 is None and "Not enough chat" in why


def test_gazette_and_court_images_render():
    av = fake_png(300)
    assert stagegfx.render_court(av, "Mike" * 20, "x" * 300).size == (800, 560)
    d = Stage.clean_gazette(None, ["Mike", "Bea"], "Mike", [])
    g = stagegfx.render_gazette(d, {"Mike": av, "Bea": None})
    assert g.size == (900, 1250)
    assert stagegfx.render_suspects(["A", "B", "C", "D", "E", "F"]).size == (900, 380) and stagegfx.render_clue(1, "x" * 400).size == (760, 420)
    assert stagegfx.render_sticker(av, "Mike").size == (320, 320) and stagegfx.render_emoji(None, "x").size == (128, 128)


# ---------------------------------------------------------------- voicemail
async def test_voicemail_posts_mp3_or_a_transcript_and_only_pings_the_target():
    cog = make_stage()
    cog.ai_text = AsyncMock(return_value="hey mike it's degen, call me back")
    cog.tts_mp3 = AsyncMock(return_value=b"ID3" + b"x" * 2000)
    ch = make_channel()
    mike = member(2, "Mike")
    await cog.voicemail(ch, member(1, "Al"), mike, "you owe me a pizza @everyone")
    kw = ch.send.call_args.kwargs
    assert kw["file"].filename == "voicemail.mp3" and kw["allowed_mentions"].everyone is False and mike in kw["allowed_mentions"].users
    assert "pizza" in cog.tts_mp3.call_args.args[0] and "@everyone" not in cog.tts_mp3.call_args.args[0]
    cog.tts_mp3 = AsyncMock(return_value=None)
    await cog.voicemail(ch, member(1, "Al"), mike, "")
    assert "transcript" in ch.send.call_args.kwargs["content"] and "file" not in ch.send.call_args.kwargs
    cog.tts_mp3 = AsyncMock(return_value=b"x" * 2000)
    await cog.voicemail(ch, member(1, "Al"), mike, "call me at 555-123-4567")     # private info is replaced, not spoken
    assert "555" not in cog.tts_mp3.call_args.args[0]


# ---------------------------------------------------------------- stickers / emoji
async def test_expression_permissions_slots_and_success():
    cog = make_stage()
    mike = member(2, "Mike")
    guild = NS(id=100, owner_id=1, me=NS(guild_permissions=perms(manage_expressions=True)))
    guild.create_sticker = AsyncMock(return_value=NS(name="Mike"))
    guild.create_custom_emoji = AsyncMock(return_value=NS(name="Mike", __str__=lambda s: ":Mike:"))
    assert "Manage Expressions" in await cog.make_expression(guild, member(5, "Al"), mike, "sticker")
    guild.create_sticker.assert_not_awaited()
    admin = member(5, "Al", manage_expressions=True)
    assert "Sticker added" in await cog.make_expression(guild, admin, mike, "sticker")
    f = guild.create_sticker.call_args.kwargs
    assert f["emoji"] and 2 <= len(f["name"]) <= 30 and f["file"].filename == "sticker.png"
    assert "Emoji added" in await cog.make_expression(guild, admin, mike, "emoji")
    guild.me = NS(guild_permissions=perms())
    assert "Create Expressions" in await cog.make_expression(guild, admin, mike, "sticker")
    guild.me = NS(guild_permissions=perms(manage_expressions=True))
    full = discord.HTTPException(MagicMock(status=400, reason="x"), {"code": 30039, "message": "Maximum number of stickers reached (5)"})
    guild.create_sticker = AsyncMock(side_effect=full)
    assert "slots are full" in await cog.make_expression(guild, admin, mike, "sticker")
    guild.create_custom_emoji = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
    assert "Create Expressions" in await cog.make_expression(guild, admin, mike, "emoji")


# ---------------------------------------------------------------- events
async def test_event_permissions_and_creation():
    cog = make_stage()
    guild = NS(id=100, owner_id=1, me=NS(guild_permissions=perms(manage_events=True)))
    ev = NS(url="https://discord.com/events/100/1")
    guild.create_scheduled_event = AsyncMock(return_value=ev)
    e, msg = await cog.create_event(guild, member(5, "Al"), "movie night")
    assert e is None and "Manage Events" in msg
    e, msg = await cog.create_event(guild, member(5, "Al", manage_events=True), "movie night", 3, 2)
    kw = guild.create_scheduled_event.call_args.kwargs
    assert e is ev and "RSVP" in msg and kw["entity_type"] == discord.EntityType.external and kw["end_time"] > kw["start_time"]
    assert kw["start_time"].tzinfo is not None and kw["name"] == "Degen Movie Night"
    guild.me = NS(guild_permissions=perms())
    assert "Create Events" in (await cog.create_event(guild, member(5, "Al", manage_events=True), "game night"))[1]
    guild.me = NS(guild_permissions=perms(manage_events=True))
    guild.create_scheduled_event = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
    assert "Create Events" in (await cog.create_event(guild, member(5, "Al", manage_events=True), "game night"))[1]


# ---------------------------------------------------------------- mystery
def test_mystery_story_is_sanitised_with_fallbacks():
    names = ["Mike", "Bea", "Jake", "Cora"]
    s = Stage.clean_mystery({"title": "The Potato Heist", "crime": "email x@x.example", "clues": ["a", "call 555-123-4567", "c"], "reveal": "r"}, names, 2)
    assert s["title"] == "The Potato Heist" and "x@x" not in s["crime"] and s["crime"]
    assert len(s["clues"]) == 3 and all(s["clues"]) and "555" not in " ".join(s["clues"]) and s["reveal"] == "r"
    assert Stage.clean_mystery(None, names, 1)["clues"][2].endswith("B.")


class PresetAccuse(st.AccuseView):
    async def wait(self, *a, **k):
        self.votes = {7: 1, 8: 0}
        return True


async def test_mystery_runs_through_thread_fallback_and_reveals(monkeypatch):
    cog = make_stage()
    monkeypatch.setattr(st, "AccuseView", PresetAccuse)
    monkeypatch.setattr(st, "CLUE_GAP", 0)
    cog.ai_text = AsyncMock(return_value=None)
    cog.post_as = AsyncMock(return_value="fallback")
    from lannerbot import ai as ai_mod
    async def no_json(*a, **k):
        return None
    monkeypatch.setattr(ai_mod, "complete_json", no_json)
    mike, bea = member(2, "Mike"), member(3, "Bea")
    ch = make_channel()
    ch.history = hist([NS(id=1, content="hi", author=mike, mentions=[], attachments=[], stickers=[]),
                       NS(id=2, content="yo", author=bea, mentions=[], attachments=[], stickers=[])])
    starter = MagicMock(edit=AsyncMock())
    starter.create_thread = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
    ch.send = AsyncMock(return_value=starter)
    import random
    monkeypatch.setattr(random, "randrange", lambda n: 1)
    out = await cog.start_mystery(ch, member(1, "Al"))
    assert "Create Public Threads" in out and ch.guild.id not in cog.mysteries
    sent_files = [c.kwargs["file"].filename for c in ch.send.call_args_list if "file" in c.kwargs]
    assert "suspects.png" in sent_files and {"clue1.png", "clue2.png", "clue3.png"} <= set(sent_files)
    reveal = " ".join(c.args[2] for c in cog.post_as.call_args_list)
    assert "culprit was" in reveal
    last = ch.send.call_args_list[-1].kwargs
    assert "Good detectives" in last["content"] and "<@7>" in last["content"] and "<@8>" not in last["content"]


# ---------------------------------------------------------------- routing + right-click
def stage_msg(text, mentions=()):
    m = make_msg("<@999> " + text, author_id=1)
    m.mentions = [NS(id=999, bot=True)] + list(mentions)
    m.guild = NS(id=100, members=[])
    return m


async def test_plain_english_routing_and_it_leaves_other_chat_alone():
    cog = make_stage()
    cog.db.get_setting = lambda g, k, d=None: d
    mike = member(2, "Mike")
    started = []
    cog.start_trial = lambda *a, **k: started.append(("trial", a[2].display_name)) or asyncio.sleep(0)
    cog.publish_gazette = lambda ch: started.append(("gazette",)) or asyncio.sleep(0)
    from lannerbot.cogs.imagemaker import ImageMaker
    im = ImageMaker.__new__(ImageMaker)
    im.bot = cog.bot
    cog.imager = lambda: im
    m = stage_msg("put <@2> on trial", [mike])
    assert await Stage.handle_message(cog, m, "put <@2> on trial") is True
    assert await Stage.handle_message(cog, stage_msg("make the gazette"), "make the gazette") is True
    await asyncio.sleep(0.01)
    assert ("trial", "Mike") in started and ("gazette",) in started
    for text in ("ban mike", "what is a gazette", "timeout mike 10 min", "put it on trial", "how are you", "make a channel called trial"):
        assert await Stage.handle_message(cog, stage_msg(text), text) is False
    cog.post_as = AsyncMock(return_value="webhook")
    cog.ai_text = AsyncMock(return_value="SIT DOWN, pancake")
    assert await Stage.handle_message(cog, stage_msg("have big terry talk"), "have big terry talk") is True
    assert cog.post_as.call_args.args[1] == "terry"


async def test_feature_toggle_turns_stage_off():
    cog = make_stage()
    cog.db.get_setting = lambda g, k, d=None: "0" if k == "feat_images" else d
    assert await Stage.handle_message(cog, stage_msg("make the gazette"), "make the gazette") is False


async def test_context_menus_register_and_clean_up():
    from discord import app_commands
    cog = make_stage()
    cog.bot = NS(tree=app_commands.CommandTree(discord.Client(intents=discord.Intents.none())), user=cog.bot.user)
    cog.gazette_loop = MagicMock()
    await Stage.cog_load(cog)
    names = {m.name for m in cog.ctx_menus}
    assert names == {"Degen: Banish", "Degen: Death Note", "Degen: Goth", "Degen: Crown", "Degen: Put on trial"}
    assert all(len(n) <= 32 for n in names)
    registered = {c.name for c in cog.bot.tree.get_commands(type=discord.AppCommandType.user)}
    assert names <= registered
    await Stage.cog_unload(cog)
    assert not ({c.name for c in cog.bot.tree.get_commands(type=discord.AppCommandType.user)} & names)


async def test_context_action_runs_the_effect_only():
    cog = make_stage()
    cog.db.get_setting = lambda g, k, d=None: d
    im = MagicMock()
    im._slash_effect = AsyncMock()
    cog.imager = lambda: im
    i = MagicMock()
    i.guild = NS(id=100)
    i.user = member(1, "Al")
    mike = member(2, "Mike")
    await Stage.context_action(cog, i, mike, "banish")
    im._slash_effect.assert_awaited_once_with(i, "banish", mike)


async def test_stage_cog_really_loads_and_stays_under_discords_command_limits(monkeypatch):
    """Stage is an optional extension, so a load error would be swallowed in production: make sure it loads."""
    from discord.ext import tasks
    from lannerbot.main import LannerBot
    monkeypatch.setattr(tasks.Loop, "start", lambda self, *a, **k: None)
    bot = LannerBot(":memory:")
    bot._connection.user = NS(id=999, mention="<@999>", bot=True)
    await bot.load_cogs()
    try:
        assert bot.get_cog("Stage") is not None and bot.get_cog("ImageMaker") is not None
        slash = bot.tree.get_commands(type=discord.AppCommandType.chat_input)
        users = bot.tree.get_commands(type=discord.AppCommandType.user)
        msgs = bot.tree.get_commands(type=discord.AppCommandType.message)
        assert len(slash) <= 100 and len(users) <= 5 and len(msgs) <= 5
        names = {c.name for c in slash}
        assert {"trial", "gazette", "stage", "fx", "recap", "freak", "memory"} <= names
        sub = {c.name for c in bot.tree.get_command("stage").commands}
        assert sub == {"speak", "voicemail", "sticker", "emoji", "mystery", "event"}
        assert len(bot.tree.get_command("fx").parameters[0].choices) == 11
    finally:
        for name in list(bot.cogs):
            await bot.remove_cog(name)
