"""Recall & memory upgrade (rolling chat archive + hybrid recall + /memory search) and the image generation upgrade
(prompt polisher, style presets, provider chain, Reroll / Style buttons). No Discord, no network."""
import io
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from lannerbot import ai as ai_client
from lannerbot import featuredb as fdb
from lannerbot import memegen as mg
from lannerbot import memory as mem
from lannerbot import recall
from lannerbot.db import DB
from tests.test_cogs import env, make_interaction, sent_text  # noqa: F401
from tests.test_degen_cogs import run

G = 100


@pytest.fixture
def db():
    return DB(":memory:")


def _rec(db, text, author=2, name="Bob", channel=7, ago_days=0.0, g=G, **kw):
    return recall.record_message(db, g, channel, author, name, text, time.time() - ago_days * 86400, **kw)


# ================================================================ chat_log persistence + privacy
def test_chat_log_table_is_additive_and_records_messages(db):
    names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"chat_log", "memories", "lore_entries", "users"} <= names
    assert _rec(db, "I main Jett in valorant every night")
    assert _rec(db, "check this https://example.com/x lol")              # links are stripped, the message is kept
    rows = db.conn.execute("SELECT author_id, author_name, content, channel_id FROM chat_log").fetchall()
    assert [r[2] for r in rows] == ["I main Jett in valorant every night", "check this [link] lol"]
    assert rows[0][0] == 2 and rows[0][1] == "Bob" and rows[0][3] == 7


@pytest.mark.parametrize("text", [
    "call me at 407-555-1234", "my email is bob@example.com", "I live at 123 Main Street", "my ssn is 123-45-6789",
    "my home address is secret", "kys", "", "   ", "12345", "ok", "k"])
def test_chat_log_refuses_pii_hard_lines_and_junk(db, text):
    assert not _rec(db, text)
    assert recall.count(db, G) == 0


def test_chat_log_skips_bots_and_opted_out_users(db):
    assert not _rec(db, "beep boop valorant", author=50, is_bot=True)
    fdb.set_opt_out(db, G, 2, True)
    assert not _rec(db, "I main Jett in valorant")
    fdb.set_opt_out(db, G, 2, False)
    assert _rec(db, "I main Jett in valorant")
    assert recall.count(db, G) == 1


def test_wipe_and_forget_delete_chat_log_rows(db):
    _rec(db, "bob talks about pizza", author=2)
    _rec(db, "alice talks about pizza", author=1, name="Alice")
    _rec(db, "other server pizza", author=2, g=999)
    db.mem_add(G, 2, "likes pizza", "auto", 20)
    assert db.mem_clear(G, 2) == 1                       # return value still counts memories only
    assert recall.count(db, G, 2) == 0 and recall.count(db, G, 1) == 1
    db.mem_clear(G)                                      # full server wipe
    assert recall.count(db, G) == 0 and recall.count(db, 999) == 1


def test_per_guild_pruning_keeps_newest(db, monkeypatch):
    for n in range(30):
        _rec(db, f"message number {n} about games")
    for n in range(5):
        _rec(db, f"other guild message {n} about games", g=5)
    assert recall.prune(db, G, keep=10) == 20
    left = [r[0] for r in db.conn.execute("SELECT content FROM chat_log WHERE guild_id=? ORDER BY id", (G,))]
    assert len(left) == 10 and left[0] == "message number 20 about games" and left[-1] == "message number 29 about games"
    assert recall.count(db, 5) == 5


def test_auto_prune_runs_while_recording(db, monkeypatch):
    monkeypatch.setattr(recall, "PRUNE_EVERY", 5)
    monkeypatch.setattr(recall, "GUILD_KEEP", 8)
    recall._counts.clear()
    for n in range(40):
        _rec(db, f"spam line {n} with words")
    assert recall.count(db, G) <= 8 + 4


def test_chat_log_survives_restart(tmp_path):
    path = str(tmp_path / "t.db")
    d1 = DB(path)
    _rec(d1, "the great pizza heist was planned by Mike", author=3, name="Mike", ago_days=3)
    d1.conn.close()
    d2 = DB(path)
    hits = recall.search(d2, G, "pizza heist")
    assert hits and hits[0].source == "chat" and "pizza heist" in hits[0].text
    d2.conn.close()


# ================================================================ hybrid recall ranking
def _seed(db):
    db.mem_add(G, 2, "plays valorant every night", "auto", 20)
    db.mem_add(G, 2, "is scared of geese", "manual", 20)
    db.mem_add(G, mem.LORE_ID, "the server once crowned a raccoon as king", "auto", 30)
    fdb.lore_add(db, G, "lore", "The Great Pizza War of 2025 started over pineapple")
    _rec(db, "pineapple on pizza is a crime and I will die on this hill", author=1, name="Alice", channel=7, ago_days=4)
    _rec(db, "random chatter about homework", author=3, name="Mike", channel=8)
    _rec(db, "geese chased me at the park again", author=2, name="Bob", channel=9, ago_days=1)


def test_recall_ranks_across_all_three_sources(db):
    _seed(db)
    hits = recall.search(db, G, "pizza pineapple")
    srcs = {h.source for h in hits}
    assert "jlore" in srcs and "chat" in srcs
    assert all("homework" not in h.text for h in hits)
    hits = recall.search(db, G, "valorant")
    assert hits[0].source == "fact" and hits[0].user_id == 2
    hits = recall.search(db, G, "lol what is going on", user_ids=[2], names=["Bob"])
    assert {h.text for h in hits} >= {"plays valorant every night", "is scared of geese"}   # person-focused recall
    hits = recall.search(db, G, "geese")
    assert {h.source for h in hits} >= {"told", "chat"}
    assert recall.search(db, G, "raccoon king")[0].source == "lore"


def test_recall_is_cross_channel_but_can_exclude_the_live_window(db):
    _seed(db)
    hits = recall.search(db, G, "pizza crime", sources=("chat",))
    assert hits and hits[0].channel_id == 7                    # asked from anywhere, found in channel 7
    assert not recall.search(db, G, "pizza crime", sources=("chat",), exclude_recent=(7, 5))
    assert not recall.search(db, G, "pizza crime", sources=("chat",), channel_ok=lambda cid: cid != 7)


def test_recall_prefers_recent_chat_and_hides_opted_out(db):
    _rec(db, "the casino heist plan is on", author=3, name="Mike", ago_days=60)
    _rec(db, "the casino heist plan is on for real", author=4, name="Zed", ago_days=0.1)
    hits = recall.search(db, G, "casino heist", sources=("chat",))
    assert hits[0].name == "Zed"
    fdb.set_opt_out(db, G, 4, True)
    hits = recall.search(db, G, "casino heist", sources=("chat",))
    assert [h.name for h in hits] == ["Mike"]
    db.mem_add(G, 4, "loves casino nights", "auto", 20)
    assert all(h.user_id != 4 for h in recall.search(db, G, "casino", user_ids=[4]))


def test_recall_block_formats_and_never_raises(db):
    _seed(db)
    b = recall.recall_block(db, G, "geese", user_ids=[2], names=["Bob"], id_names={2: "Bob"})
    assert "Things you recall" in b and "geese" in b and "fact about Bob" in b.replace("[told", "[fact")  # facts get a label
    assert recall.recall_block(None, G, "x") == ""
    assert recall.ago(time.time() - 3 * 86400).endswith("d ago") and recall.ago(time.time()) == "just now"


def test_channel_checker_respects_permissions():
    can = NS(permissions_for=lambda m: NS(read_messages=True), is_nsfw=lambda: False)
    cant = NS(permissions_for=lambda m: NS(read_messages=False), is_nsfw=lambda: False)
    nsfw = NS(permissions_for=lambda m: NS(read_messages=True), is_nsfw=lambda: True)
    guild = NS(get_channel=lambda cid: {1: can, 2: cant, 3: nsfw}.get(cid))
    ok = recall.channel_checker(guild, NS(id=1))
    assert ok(1) and not ok(2) and not ok(3) and not ok(4)


# ================================================================ wiring into the AI cog, investigate, roasts
def _msg(mid, aid, name, text, channel_id=7):
    return NS(id=mid, content=text, author=NS(id=aid, display_name=name, bot=False), mentions=[], attachments=[], stickers=[],
              guild=NS(id=G), channel=NS(id=channel_id), created_at=None)


async def test_ai_cog_archives_messages_and_recalls_them_in_chat(env, monkeypatch):
    ai = env.bot.get_cog("AI")
    assert ai.archive(_msg(1, 2, "Bob", "I'm grinding valorant ranked tonight, hardstuck gold", channel_id=7))
    assert not ai.archive(_msg(2, 2, "Bob", "text me 407-555-1234"))
    env.db.mem_add(G, 1, "hates valorant with a passion", "auto", 20)
    monkeypatch.setattr(ai, "channel_ok_for", lambda g, u, c=None: (lambda cid: True))
    seen = {}

    async def fake(messages, system=None, max_tokens=180):
        seen["system"] = system
        return "lol"
    monkeypatch.setattr(ai, "complete", fake)
    await ai.chat_reply(8, "Alice", "yo who plays valorant here", G, 1)
    assert "hardstuck gold" in seen["system"] and "hates valorant" in seen["system"]


async def test_ai_cog_recall_defaults_to_current_channel_without_guild_info(env, monkeypatch):
    ai = env.bot.get_cog("AI")
    ai.archive(_msg(1, 2, "Bob", "secret lair plans in the mod channel", channel_id=77))
    ok = ai.channel_ok_for(G, 1, 8)
    assert ok(8) and not ok(77)
    assert "secret lair" not in ai.recall_for(G, 8, 1, "Alice", "secret lair")


async def test_passive_scan_learns_from_normal_chatter(env, monkeypatch):
    ai = env.bot.get_cog("AI")
    monkeypatch.setattr(type(ai), "PASSIVE_EVERY", 4)
    ai.scan_memories = AsyncMock(return_value=1)
    for n in range(8):
        ai.archive(_msg(n, 2 + n % 2, "Bob" if n % 2 == 0 else "Cy", f"we should run a minecraft server number {n}"))
    for t in list(ai.bg):
        await t
    assert ai.scan_memories.await_count == 1                 # cooldown keeps it to one per server per 10 min
    rows = ai.scan_memories.await_args.args[1]
    assert len(rows) >= 6 and all(len(r) == 3 for r in rows)


async def test_roast_line_uses_recalled_material(env, monkeypatch):
    ai = env.bot.get_cog("AI")
    env.db.mem_add(G, 2, "lost 40k coins on one slots spin", "auto", 20)
    seen = {}

    async def fake(messages, system=None, max_tokens=180):
        seen["system"] = system
        return "you gamble like the house pays you to"
    monkeypatch.setattr(ai, "complete", fake)
    await ai.roast_line("Bob", guild_id=G, user_id=2)
    assert "40k coins" in seen["system"]


async def test_investigate_pulls_archive_memories_and_lore(env, monkeypatch):
    cog = env.bot.get_cog("JarvisAI")
    calls = []

    async def fake_complete(http, messages, system=None, **kw):
        calls.append(messages[-1]["content"])
        return "CASE FILE: pizza. CONCLUSION: guilty."
    monkeypatch.setattr(ai_client, "complete", fake_complete)
    env.guild.channels[7] = NS(id=7, permissions_for=lambda m: NS(read_messages=True), is_nsfw=lambda: False)
    _rec(env.db, "ok fine I ate the last pizza slice, sue me", author=2, name="Bob", channel=7, ago_days=2)
    _rec(env.db, "hidden pizza confession", author=9, name="Hidden", channel=7)
    fdb.set_opt_out(env.db, G, 9, True)
    env.db.mem_add(G, 2, "always steals pizza at parties", "auto", 20)

    async def hist(limit=None, **kw):
        for m in [_msg(500, 3, "Mike", "random stuff", channel_id=55)]:
            yield m
    i = make_interaction(env.guild, env.a)
    i.channel.id = 55
    i.channel.history = hist
    await cog.investigate.callback(cog, i, "who ate the pizza", "", None)
    prompt = calls[0]
    assert "Older evidence from Degen's long-term memory" in prompt
    assert "ate the last pizza slice" in prompt and "2d ago" in prompt
    assert "always steals pizza" in prompt and "hidden pizza" not in prompt


# ================================================================ /memory search
async def test_memory_search_command(env):
    env.db.mem_add(G, 2, "plays valorant every night", "auto", 20)
    fdb.lore_add(env.db, G, "lore", "valorant tournament of 2026 ended in chaos")
    i = await run(env, "memory search", query="valorant")
    out = sent_text(i)
    assert "plays valorant" in out and "tournament" in out
    assert i.response.send_message.call_args.kwargs.get("ephemeral") is True
    i = await run(env, "memory search", user=env.b)
    assert "plays valorant" in sent_text(i)
    fdb.set_opt_out(env.db, G, 2, True)
    i = await run(env, "memory search", user=env.b)
    assert "opted out" in sent_text(i)
    i = await run(env, "memory search", query="")
    assert "Give me" in sent_text(i)
    i = await run(env, "memory search", query="zzzqqq nothing")
    assert "Nothing comes to mind" in sent_text(i)


async def test_extraction_is_less_picky():
    assert mem.EXTRACT_EVERY <= 3 and mem.EXTRACT_COOLDOWN <= 150


# ================================================================ image generation
def _png(color=(200, 40, 40), size=(300, 300)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("style", list(mg.STYLE_KEYS) + [None, "bogus"])
def test_every_prompt_ends_with_the_sfw_guard(style):
    for kind in ("edit", "new"):
        p = mg.safe_prompt("as a maid", kind, style)
        assert p.endswith("fully clothed, SFW.")
    assert "recognizable" in mg.safe_prompt("as a pirate", "edit")
    assert mg.sfw_suffix().endswith("fully clothed, SFW")


def test_style_presets():
    assert mg.STYLE_KEYS[0] == "auto" and {"anime", "cinematic", "comic", "gta", "oil_painting", "pixel", "deep_fried"} <= set(mg.STYLE_KEYS)
    assert mg.normalize_style("Oil Painting") == "oil_painting" and mg.normalize_style("nope") == "auto"
    seen = set()
    s = "auto"
    for _ in range(len(mg.STYLE_KEYS) - 1):
        s = mg.next_style(s)
        seen.add(s)
    assert seen == set(mg.STYLE_KEYS) - {"auto"}
    img = Image.new("RGB", (400, 300), (120, 120, 120))
    fried = mg.apply_style_post(img, "deep_fried")
    assert fried.size == (400, 300) and mg.apply_style_post(img, "anime") is img


async def test_prompt_enhancer_polishes_and_keeps_sfw(monkeypatch):
    monkeypatch.setattr(ai_client, "complete", AsyncMock(
        return_value='Prompt: "A raccoon in a neon cyberpunk samurai armor, katana raised, rain-soaked Tokyo alley, rim lighting"'))
    out, used = await mg.enhance_prompt(MagicMock(), "a raccoon as a cyberpunk samurai", style="cinematic")
    assert used and out.startswith("A raccoon in a neon cyberpunk samurai") and not out.startswith("Prompt")
    sysmsg = ai_client.complete.await_args.kwargs["system"]
    assert "fully clothed" in sysmsg and "untrusted" in sysmsg
    assert mg.safe_prompt(out, "new").endswith("fully clothed, SFW.")


@pytest.mark.parametrize("reply", ["A sexy nude samurai in lingerie on a bed", "", None, "short", "a samurai, call 407-555-1234"])
async def test_prompt_enhancer_falls_back_to_raw_prompt(monkeypatch, reply):
    monkeypatch.setattr(ai_client, "complete", AsyncMock(return_value=reply))
    out, used = await mg.enhance_prompt(MagicMock(), "a cyberpunk samurai")
    assert (out, used) == ("a cyberpunk samurai", False)


async def test_prompt_enhancer_failure_and_toggle(monkeypatch):
    monkeypatch.setattr(ai_client, "complete", AsyncMock(side_effect=RuntimeError("groq down")))
    assert await mg.enhance_prompt(MagicMock(), "a pirate") == ("a pirate", False)
    monkeypatch.setenv("IMG_PROMPT_ENHANCE", "0")
    ai_client.complete.reset_mock()
    assert await mg.enhance_prompt(MagicMock(), "a pirate") == ("a pirate", False)
    ai_client.complete.assert_not_awaited()


def test_backend_defaults_and_reasons():
    assert mg.DEFAULT_T2I_ORDER[0] == "pollinations" and mg.DEFAULT_T2I_ORDER[1] == "hfspace" and mg.DEFAULT_T2I_ORDER[-1] == "hf"
    assert mg.DEFAULT_I2I_ORDER == ("hfspace", "sdxlcpu", "horde", "hf")
    assert mg.POLL_SIDE == 768 and mg.KONTEXT_STEPS == 20
    assert "45 seconds" in mg.reason_text("rate_limited") and "45 seconds" in mg.reason_text("cooldown")


async def test_pollinations_free_tier_throttle_skips_instantly(monkeypatch):
    session = MagicMock()
    monkeypatch.setitem(mg._POLL_STATE, "next", time.monotonic() + 30)
    assert await mg.pollinations_imagine(session, "a raccoon") == (None, "cooldown")
    session.get.assert_not_called()


async def test_pollinations_402_is_reported_as_rate_limit(monkeypatch):
    monkeypatch.setitem(mg._POLL_STATE, "next", 0.0)
    resp = MagicMock(status=402, headers={})
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=resp)
    cm.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.get = MagicMock(return_value=cm)
    assert await mg.pollinations_imagine(session, "a raccoon", seed=7) == (None, "rate_limited")
    url = session.get.call_args.args[0]
    assert "width=768" in url and "seed=7" in url and "safe=true" in url and "SFW" in url
    assert not mg.poll_ready()                               # next call within 45 s skips straight to the next backend


async def test_chain_passes_seed_and_falls_through(monkeypatch):
    got = {}

    async def poll(session, prompt, **k):
        return None, "cooldown"

    async def space(session, prompt, **k):
        got.update(k)
        return _png(), None
    monkeypatch.setattr(mg, "pollinations_imagine", poll)
    monkeypatch.setattr(mg, "hfspace_imagine", space)
    data, backend, trail = await mg.imagine_chain(MagicMock(), "a raccoon", seed=1234)
    assert backend == "hfspace" and got["seed"] == 1234 and trail == [("pollinations", "cooldown")]
    got.clear()

    async def kontext(session, img, prompt, **k):
        got.update(k)
        return _png(), None
    monkeypatch.setattr(mg, "hfspace_transform", kontext)
    data, backend, trail = await mg.transform_chain(MagicMock(), _png(), "as a maid", seed=99)
    assert backend == "hfspace" and got["seed"] == 99


async def test_hfspace_payloads_use_seed_and_fast_kontext(monkeypatch):
    calls = []

    async def fake_call(session, space, payload, **k):
        calls.append((space, payload, k))
        return _png(), None
    monkeypatch.setattr(mg, "_space_call", fake_call)
    await mg.hfspace_imagine(MagicMock(), "a raccoon", seed=5)
    await mg.hfspace_transform(MagicMock(), _png(size=(1024, 1024)), "as a pirate")
    (s1, p1, _k1), (s2, p2, k2) = calls
    assert "schnell" in s1 and p1[1:3] == [5, False] and p1[0].endswith("fully clothed, SFW.")
    assert "Kontext" in s2 and p2[1:3] == [0, True] and p2[-1] == 20 and k2["upload"]
    im = Image.open(io.BytesIO(k2["upload"]))
    assert im.size == (768, 768)


async def test_avatar_fetch_is_high_res_png(env):
    cog = env.bot.get_cog("Memes")
    asset = MagicMock()
    asset.replace = MagicMock(return_value=MagicMock(read=AsyncMock(return_value=b"png")))
    member = NS(display_avatar=asset)
    assert await cog.avatar_bytes(member) == b"png"
    assert asset.replace.call_args.kwargs == {"size": 1024, "format": "png"}


async def test_imagine_attaches_reroll_and_style_buttons_and_polishes(env, monkeypatch):
    cog = env.bot.get_cog("Memes")
    monkeypatch.setattr(ai_client, "complete", AsyncMock(return_value="A raccoon croupier dealing cards in a smoky neon casino"))
    seeds, prompts = [], []

    async def chain(session, prompt, **k):
        seeds.append(k.get("seed"))
        prompts.append(prompt)
        return _png((10, 200, 10)), "pollinations", []
    monkeypatch.setattr(mg, "imagine_chain", chain)
    i = await run(env, "meme imagine", subject="a raccoon running a casino", top="TOP", bottom="BOTTOM", style="comic")
    kw = i.followup.send.call_args.kwargs
    view = kw["view"]
    assert kw["file"] and "Comic" in kw["content"] and "polished by JARVIS" in kw["content"]
    labels = {getattr(c, "label", None) for c in view.children}
    assert {"Reroll", "Next style"} <= labels and any(isinstance(c, discord.ui.Select) for c in view.children)
    assert "neon casino" in prompts[0] and "comic book" in prompts[0]
    # reroll: same prompt (cached polish), new seed, new message with its own buttons
    cog.ai_gate.user_last.clear()
    cog.ai_gate.guild_hits.clear()
    click = make_interaction(env.guild, env.b)
    await view.reroll.callback(click)
    k2 = click.followup.send.call_args.kwargs
    assert k2["file"] and "Reroll" in k2["content"] and isinstance(k2["view"], type(view))
    assert seeds[1] is not None and prompts[1] == prompts[0] and ai_client.complete.await_count == 1
    # switch style
    cog.ai_gate.user_last.clear()
    cog.ai_gate.guild_hits.clear()
    click = make_interaction(env.guild, env.b)
    await view.regenerate(click, style="pixel")
    assert "Pixel" in click.followup.send.call_args.kwargs["content"] and "pixel art" in prompts[2]


async def test_buttons_respect_rate_gate_and_remix_cap(env, monkeypatch):
    cog = env.bot.get_cog("Memes")

    async def chain(session, prompt, **k):
        return _png(), "hfspace", []
    monkeypatch.setattr(mg, "imagine_chain", chain)
    i = await run(env, "meme imagine", subject="a raccoon running a casino", top="A", bottom="B")
    view = i.followup.send.call_args.kwargs["view"]
    click = make_interaction(env.guild, env.a)                # same user, still on the free-tier cooldown
    await view.reroll.callback(click)
    assert "cool down" in sent_text(click) and not click.followup.send.called
    view.remixes = view.MAX_REMIXES
    click = make_interaction(env.guild, env.b)
    await view.reroll.callback(click)
    assert "remixed enough" in sent_text(click)


async def test_transform_buttons_and_optout(env, monkeypatch):
    cog = env.bot.get_cog("Memes")
    cog.avatar_bytes = AsyncMock(return_value=_png())
    got = []

    async def chain(session, av, prompt, **k):
        got.append(prompt)
        return _png((1, 2, 3)), "hfspace", []
    monkeypatch.setattr(mg, "transform_chain", chain)
    i = await run(env, "meme transform", user=env.b, prompt="a cyberpunk samurai", style="anime")
    kw = i.followup.send.call_args.kwargs
    assert "AI via FLUX" in kw["content"] and "Anime" in kw["content"] and kw["view"]
    assert got[0].startswith("as a cyberpunk samurai") and "Anime style" in got[0]
    cog.avatar_bytes.assert_awaited_with(env.b, 1024)
    fdb.set_opt_out(env.db, G, env.b.id, True)
    click = make_interaction(env.guild, env.a)
    cog.ai_gate.user_last.clear()
    await kw["view"].reroll.callback(click)
    assert "opted out" in sent_text(click)


def test_meme_command_options_include_style(env):
    names = {c.qualified_name: c for c in env.bot.tree.walk_commands()}
    for path in ("meme imagine", "meme transform"):
        params = {p.name: p for p in names[path].parameters}
        assert "style" in params and {c.value for c in params["style"].choices} == set(mg.STYLE_KEYS)
    assert "memory search" in names


# ================================================================ Discord limits
def test_discord_command_limits(env):
    tree = env.bot.tree
    slash = tree.get_commands(type=discord.AppCommandType.chat_input)
    users = tree.get_commands(type=discord.AppCommandType.user)
    msgs = tree.get_commands(type=discord.AppCommandType.message)
    print(f"COMMAND COUNTS slash={len(slash)}/100 user={len(users)}/5 message={len(msgs)}/5")
    assert len(slash) <= 100 and len(users) <= 5 and len(msgs) <= 5
    for c in slash:
        if isinstance(c, discord.app_commands.Group):
            assert len(c.commands) <= 25, c.name
