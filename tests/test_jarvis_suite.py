"""JARVIS personality suite: unit tests that never touch Discord or the network."""
import asyncio
import io
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from lannerbot import featuredb as F, memegen, memory, personality as P
from lannerbot.db import DB
from lannerbot.main import EXTENSIONS, OPTIONAL_EXTENSIONS
from lannerbot.cogs.court import Court, jury_outcome, clamp_fine, is_cosmetic, normalize_verdict, FINE_MAX
from lannerbot.cogs.jarvis_ai import ReactGate, parse_lore
from tests.test_cogs import env, make_interaction, sent_text  # noqa: F401

G = 100


@pytest.fixture
def db():
    return DB(":memory:")


# ---------------------------------------------------------------- wiring
def test_new_extensions_wired_and_optional():
    for ext in ("jarvis_ai", "lore", "court", "scenarios", "news", "memegen"):
        assert f"lannerbot.cogs.{ext}" in EXTENSIONS and f"lannerbot.cogs.{ext}" in OPTIONAL_EXTENSIONS


def test_command_limits(env):
    top = env.bot.tree.get_commands(type=discord.AppCommandType.chat_input)
    assert len(top) <= 100
    for t in (discord.AppCommandType.user, discord.AppCommandType.message):
        assert len(env.bot.tree.get_commands(type=t)) <= 5
    names = {c.qualified_name for c in env.bot.tree.walk_commands()}
    for n in ("jarvis persona", "jarvis roast", "jarvis recap", "jarvis explain", "jarvis investigate", "jarvis privacy",
              "court file", "court random", "court appeal", "court objection", "court jury", "chaos event", "whatif",
              "npc summon", "memory export", "plot_twist", "fake_news", "lore search", "debate me", "wildcard",
              "news broadcast", "meme transform", "meme make", "meme random", "scenario start"):
        assert n in names, n
    for c in env.bot.tree.get_commands():
        c.to_dict(env.bot.tree)


# ---------------------------------------------------------------- tables are additive
def test_tables_created_and_idempotent(db):
    F.ensure(db.conn)          # running twice must be harmless
    tabs = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"privacy_optout", "react_channels", "lore_entries", "court_cases", "court_titles", "court_roles",
            "judge_profile", "news_items", "story_sessions", "npc_log"} <= tabs
    assert "DROP " not in F.SCHEMA.upper() and "ALTER " not in F.SCHEMA.upper()


# ---------------------------------------------------------------- privacy
def test_privacy_optout_blocks_memory(db):
    assert memory.store_facts(db, G, 7, ["likes pizza"]) == 1
    F.set_opt_out(db, G, 7, True)
    assert F.is_opted_out(db, G, 7) and 7 in F.opted_out_ids(db, G)
    assert memory.store_facts(db, G, 7, ["likes tacos"]) == 0
    F.set_opt_out(db, G, 7, False)
    assert memory.store_facts(db, G, 7, ["likes tacos"]) == 1


def test_lore_learning_toggle(db):
    assert F.lore_learning_on(db, G)
    F.set_lore_learning(db, G, False)
    assert memory.store_facts(db, G, memory.LORE_ID, ["the great pizza war"], source="auto") == 0
    assert memory.store_facts(db, G, memory.LORE_ID, ["the great pizza war"], source="manual") == 1


def test_lore_entries_crud(db):
    i = F.lore_add(db, G, "event", "Bob lost 5k coins on one slots spin", author_id=2)
    assert i and F.lore_add(db, G, "event", "Bob lost 5k coins on one slots spin") in (None, 0, False, i)
    assert F.lore_search(db, G, "slots")
    assert F.lore_get(db, G, i)
    F.lore_delete(db, G, i)
    assert not F.lore_search(db, G, "slots")
    F.lore_add(db, G, "joke", "the toaster incident")
    F.lore_wipe(db, G)
    assert not F.lore_list(db, G)


def test_export_user(db):
    memory.store_facts(db, G, 5, ["plays bass"])
    cid = F.case_open(db, G, 1, (4, "Al"), (5, "Bo"), "stealing memes")
    F.case_close(db, G, cid, verdict="guilty", sentence="write an apology haiku", fine=10, title="Meme Thief")
    out = F.export_user(db, G, 5)
    assert out["memories"] and out["court_cases"][0]["charge"] == "stealing memes"


# ---------------------------------------------------------------- personality
def test_modes(db):
    assert P.get_mode(db, G) == "classic" and P.mode_block(db, G) == ""
    assert P.set_mode(db, G, "brutal") == "brutally_honest"
    assert "PERSONALITY MODE" in P.mode_block(db, G)
    assert P.normalize_mode("nonsense") == "classic"
    for m in P.MODES:
        assert P.mode_label(m)


def test_safety_guard():
    assert P.is_safe("you play slots like a raccoon who found a casino")
    assert P.is_safe("send nudes lol")                       # freaky/crude jokes are allowed now (not about minors, not a slur)
    assert not P.is_safe("send nudes kid, you're 14 years old")


# ---------------------------------------------------------------- reactions gate
def test_react_gate():
    g = ReactGate(min_gap=100, min_msgs=3, chance=0.5, guild_per_hour=2)
    assert not g.ready(1, 10, now=1000, roll=0)          # not enough chatter
    for _ in range(3):
        g.note(10)
    assert g.ready(1, 10, now=1000, roll=0.1)
    assert not g.ready(1, 10, now=1000, roll=0.9)        # dice said no
    g.fire(1, 10, now=1000)
    for _ in range(3):
        g.note(10)
    assert not g.ready(1, 10, now=1050, roll=0)          # too soon
    assert g.ready(1, 10, now=1200, roll=0)
    g.fire(1, 10, now=1200)
    for _ in range(3):
        g.note(11)
    assert not g.ready(1, 11, now=1300, roll=0)          # guild hourly cap (2)
    assert g.ready(1, 11, now=1000 + 3700, roll=0)


def test_parse_lore():
    items = parse_lore({"lore": [{"kind": "event", "text": "Al won 10k on crash"}, {"kind": "x", "text": "call him at 407-555-1234"}, "bad", {}]})
    texts = [t for _k, t in items] if items and isinstance(items[0], tuple) else [x.get("text") for x in items]
    assert any("crash" in t for t in texts) and not any("407" in (t or "") for t in texts)
    assert parse_lore(None) == [] and parse_lore("junk") == []


# ---------------------------------------------------------------- court logic
def test_jury_outcome():
    assert jury_outcome({})[0] == "bench"
    assert jury_outcome({1: ("guilty", ""), 2: ("guilty", ""), 3: ("not_guilty", "")})[0] == "guilty"
    assert jury_outcome({1: ("guilty", ""), 2: ("not_guilty", "")})[0] == "hung"
    out, _c, txt = jury_outcome({1: ("custom", "sentenced to touch grass"), 2: ("custom", "sentenced to touch grass"), 3: ("mistrial", "")})
    assert out == "custom" and txt == "sentenced to touch grass"
    assert normalize_verdict("Not Guilty") == "not_guilty" and normalize_verdict("innocent") == "not_guilty"


def test_fines_are_fake_and_capped():
    assert clamp_fine(10_000, 100_000) == FINE_MAX
    assert clamp_fine(500, 100) == 25          # never more than a quarter of the wallet
    assert clamp_fine(-5, 100) == 0 and clamp_fine("lol", 100) == 0 and clamp_fine(50, -10) == 0


def test_only_cosmetic_roles():
    class R:
        def __init__(self, p):
            self.permissions = p
    safe = R(discord.Permissions.none())
    assert is_cosmetic(safe, NS(channels=[NS(overwrites={})]))
    assert not is_cosmetic(R(discord.Permissions(send_messages=True)), NS(channels=[]))
    assert not is_cosmetic(safe, NS(channels=[NS(overwrites={safe: object()})]))   # used to restrict a channel
    assert not is_cosmetic(None)


def test_appeal_rules():
    now = time.time()
    row = {"status": "closed", "verdict": "guilty", "appealed": 0, "kind": "trial", "closed_ts": now - 60, "defendant_id": 5}
    me = NS(id=5, guild_permissions=NS(manage_guild=False))
    other = NS(id=6, guild_permissions=NS(manage_guild=False))
    admin = NS(id=7, guild_permissions=NS(manage_guild=True))
    assert Court.appeal_error(row, me, now) is None and Court.appeal_error(row, admin, now) is None
    assert Court.appeal_error(row, other, now)
    assert Court.appeal_error(None, me, now)
    assert Court.appeal_error({**row, "verdict": "not_guilty"}, me, now)
    assert Court.appeal_error({**row, "appealed": 1}, me, now)
    assert Court.appeal_error({**row, "kind": "appeal"}, me, now)
    assert Court.appeal_error({**row, "closed_ts": now - 30 * 86400}, me, now)


def test_judge_memory_and_repeat_offenders(db):
    assert F.history_text(db, G, 5) == ""
    for _ in range(3):
        cid = F.case_open(db, G, 1, (4, "Al"), (5, "Bo"), "crimes against vibes")
        F.case_close(db, G, cid, verdict="guilty", sentence="community service", fine=5, title="Vibe Criminal")
        F.judge_record(db, G, "guilty")
    assert F.offender_label(F.priors(db, G, 5))[0] == "career criminal"
    assert "career criminal" in F.history_text(db, G, 5)
    assert "hanging judge" in F.reputation_for(F.judge_get(db, G))


def test_court_never_punishes_for_real():
    import inspect
    from lannerbot.cogs import court, jarvis_ai, scenarios, news, lore, memegen as mg
    for mod in (court, jarvis_ai, scenarios, news, lore, mg):
        src = inspect.getsource(mod)
        for bad in (".kick(", ".ban(", ".timeout(", "timed_out_until", "mute=True", "edit(mute", "edit(deafen", "communication_disabled"):
            assert bad not in src, (mod.__name__, bad)


# ---------------------------------------------------------------- meme engine
def test_meme_guards():
    assert memegen.transform_refusal("a maid") is None
    assert memegen.transform_refusal("a femboy in a hoodie") is None
    assert memegen.transform_refusal("wearing a button-up shirt") is None
    assert memegen.transform_refusal("naked") and memegen.transform_refusal("sexy bikini")
    assert memegen.transform_refusal("a schoolgirl in lingerie")
    assert "fully clothed, SFW" in memegen.safe_prompt("a maid")
    assert memegen.caption_ok("when the wifi dies") and not memegen.caption_ok("send nudes")


def test_safe_url():
    assert memegen.safe_url("https://i.imgflip.com/30b1gx.jpg")
    for u in ("http://example.com/a.png", "https://localhost/a.png", "https://127.0.0.1/x", "https://10.0.0.1/x", "file:///etc/passwd", ""):
        assert not memegen.safe_url(u), u


def test_render_meme_all_placements():
    img = memegen.builtin_template("blank-fire")
    for pl in ("top_bottom", "top", "bottom", "center", "caption_bar"):
        out = memegen.render_meme(img.copy(), "when the code compiles", "on the first try", pl)
        data = memegen.to_bytes(out)
        data = data.getvalue() if hasattr(data, "getvalue") else data
        assert Image.open(io.BytesIO(data)).size[0] > 100


async def test_hf_transform_without_token_falls_back():
    res = await memegen.hf_transform(MagicMock(), b"not-an-image", "a maid", token="")
    ok = res[0] if isinstance(res, tuple) else res
    assert not ok


# ---------------------------------------------------------------- commands with fake interactions
async def test_privacy_command_roundtrip(env):
    from tests.test_degen_cogs import run
    memory.store_facts(env.db, G, env.a.id, ["likes pizza"])
    await run(env, "jarvis privacy", action="optout", wipe=True)
    assert F.is_opted_out(env.db, G, env.a.id)
    assert not env.db.mem_list(G, env.a.id)
    assert memory.store_facts(env.db, G, env.a.id, ["likes tacos"]) == 0
    await run(env, "jarvis privacy", action="optin")
    assert not F.is_opted_out(env.db, G, env.a.id)


async def test_reactions_default_off_and_admin_only(env):
    from tests.test_degen_cogs import run
    assert not F.react_channels(env.db, G)
    i = await run(env, "jarvis reactions", action="on")
    on = F.react_channels(env.db, G)
    perms = getattr(env.a, "guild_permissions", None)
    if getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False):
        assert on
    else:
        assert not on


async def test_court_case_end_to_end_is_fictional(env, monkeypatch):
    """Full Court 2.0 case with the AI mocked and all timers shrunk: verdict, fake fine, title, judge memory, news."""
    import sys
    C = sys.modules[type(env.bot.get_cog("Court")).__module__]   # the module object the loaded cog really uses
    monkeypatch.setattr(C, "EVIDENCE_SECONDS", 0)
    monkeypatch.setattr(C, "QUESTION_SECONDS", 0)
    monkeypatch.setattr(C, "REVEAL_PAUSE", 0)
    monkeypatch.setattr(C, "JURY_SECONDS", -4.9)       # wait_for(JURY_SECONDS + 5) -> 0.1s
    replies = {"verdict": "guilty", "comment": "Guilty of crimes against vibes.", "audience": "the gallery gasps",
               "sentence": {"type": "fine", "title": "Vibe Criminal", "fine": 9999, "detail": "compliment 3 people"},
               "judge": "Order!", "prosecution": "They did it.", "defense": "They did not.", "questions": [{"to": "Bob", "q": "why?"}]}
    monkeypatch.setattr(C.P, "gen_json", AsyncMock(return_value=replies))
    monkeypatch.setattr(C.P, "gate_or_reply", AsyncMock(return_value=True))
    cog = env.bot.get_cog("Court")
    ch = MagicMock(send=AsyncMock(return_value=MagicMock(edit=AsyncMock(), add_reaction=AsyncMock(), id=1)), id=77, guild=env.guild)
    async def _hist(**kw):
        if False:
            yield None
    ch.history = _hist
    env.db.credit(G, env.b.id, 1000) if env.db.balance(G, env.b.id) < 1000 else None
    before = env.db.balance(G, env.b.id)
    s, err = await cog.open_case(None, ch, env.a, env.b, "being too based")
    assert err is None
    done, pend = await asyncio.wait(list(cog.bg), timeout=5)
    for t in pend:
        t.print_stack()
    assert not pend, s.phase
    row = F.case_get(env.db, G, s.case_id)
    assert row["status"] == "closed" and row["verdict"] == "guilty"   # bench trial: the judge decides
    assert 0 <= before - env.db.balance(G, env.b.id) <= FINE_MAX                       # fake coins only, capped
    assert F.judge_get(env.db, G)["cases_heard"] == 1
    assert F.news_recent(env.db, G)
    assert row["verdict"] == "guilty" and row["title"]
    assert F.title_get(env.db, G, env.b.id)
    assert any(c.kwargs.get("embed") is not None and "GUILTY" in (c.kwargs["embed"].description or "") for c in ch.send.call_args_list)


# ---------------------------------------------------------------- free image backends (fallback chain; no network)
def _png(color=(200, 40, 40), size=(300, 300)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_backend_order_defaults_and_env(monkeypatch):
    assert memegen.DEFAULT_T2I_ORDER == ("pollinations", "hfspace", "horde", "hf")
    assert memegen.DEFAULT_I2I_ORDER == ("hfspace", "sdxlcpu", "horde", "hf")
    monkeypatch.setenv("IMG_I2I_ORDER", "horde, bogus ,HF")
    assert memegen._env_order("IMG_I2I_ORDER", memegen.DEFAULT_I2I_ORDER) == ("horde", "hf")
    monkeypatch.setenv("IMG_I2I_ORDER", "nonsense")
    assert memegen._env_order("IMG_I2I_ORDER", memegen.DEFAULT_I2I_ORDER) == memegen.DEFAULT_I2I_ORDER
    assert memegen._space_host("black-forest-labs/FLUX.1-Kontext-Dev") == "https://black-forest-labs-flux-1-kontext-dev.hf.space"
    assert memegen.HORDE_ANON_KEY == "0000000000"


async def test_transform_chain_falls_through_in_order_and_reports_trail(monkeypatch):
    calls = []
    async def space(*a, **k): calls.append("hfspace"); return None, "quota"
    async def cpu(*a, **k): calls.append("sdxlcpu"); return None, "timeout"
    async def horde(*a, **k): calls.append("horde"); return None, "queue_long"
    async def hf(*a, **k): calls.append("hf"); return _png(), None
    monkeypatch.setattr(memegen, "hfspace_transform", space)
    monkeypatch.setattr(memegen, "sdxlcpu_transform", cpu)
    monkeypatch.setattr(memegen, "horde_generate", horde)
    monkeypatch.setattr(memegen, "hf_transform", hf)
    data, backend, trail = await memegen.transform_chain(MagicMock(), _png(), "as a maid")
    assert calls == ["hfspace", "sdxlcpu", "horde", "hf"] and backend == "hf" and data
    assert trail == [("hfspace", "quota"), ("sdxlcpu", "timeout"), ("horde", "queue_long")]
    text = memegen.trail_text(trail)
    assert "FLUX" in text and "AI Horde" in text


async def test_chain_stops_at_first_success_and_rejects_garbage(monkeypatch):
    async def poll(*a, **k): return b"<html>not an image</html>", None      # decodes to nothing: counts as a failure
    async def space(*a, **k): return _png(), None
    async def horde(*a, **k): raise AssertionError("must not be reached")
    monkeypatch.setattr(memegen, "pollinations_imagine", poll)
    monkeypatch.setattr(memegen, "hfspace_imagine", space)
    monkeypatch.setattr(memegen, "horde_generate", horde)
    data, backend, trail = await memegen.imagine_chain(MagicMock(), "a raccoon")
    assert backend == "hfspace" and trail == [("pollinations", "bad_image")]


async def test_chain_all_fail_returns_none_and_never_raises(monkeypatch):
    async def boom(*a, **k): raise RuntimeError("down")
    async def hang(*a, **k): await asyncio.sleep(60)
    monkeypatch.setattr(memegen, "pollinations_imagine", boom)
    monkeypatch.setattr(memegen, "hfspace_imagine", boom)
    monkeypatch.setattr(memegen, "horde_generate", boom)
    monkeypatch.setattr(memegen, "hf_imagine", hang)
    monkeypatch.setenv("IMG_TOTAL_TIMEOUT", "20")
    monkeypatch.setattr(memegen, "total_timeout", lambda: 9.0)
    data, backend, trail = await memegen.imagine_chain(MagicMock(), "a raccoon")
    assert data is None and backend is None and [n for n, _ in trail][:3] == ["pollinations", "hfspace", "horde"]
    assert all(r for _n, r in trail)


def test_pollinations_watermark_strip_is_cropped():
    out = memegen._crop_watermark(_png(size=(1000, 1000)))
    assert out.size[1] < out.size[0] and out.size[1] >= 0.9 * out.size[0] * 0.93


async def test_meme_commands_report_which_backend_or_the_fallback(env, monkeypatch):
    from tests.test_degen_cogs import run, sent_text
    cog = env.bot.get_cog("Memes")
    cog.avatar_bytes = AsyncMock(return_value=_png())
    async def ok(session, av, prompt, **k): return _png((10, 200, 10)), "hfspace", [("horde", "queue_long")]
    async def down(session, av, prompt, **k): return None, None, [("hfspace", "quota"), ("horde", "queue_long")]
    monkeypatch.setattr(memegen, "transform_chain", ok)
    i = await run(env, "meme transform", user=env.b, prompt="a pirate captain")
    msg = sent_text(i)
    assert "AI via FLUX on Hugging Face Spaces" in msg and "AI Horde" in msg
    assert i.followup.send.call_args.kwargs["file"]
    cog.ai_gate.user_last.clear()
    cog.ai_gate.guild_hits.clear()
    monkeypatch.setattr(memegen, "transform_chain", down)
    i = await run(env, "meme transform", user=env.b, prompt="a pirate captain")
    msg = sent_text(i)
    assert "AI transform unavailable" in msg and "classic meme" in msg and i.followup.send.call_args.kwargs["file"]
    cog.ai_gate.user_last.clear()
    cog.ai_gate.guild_hits.clear()
    async def img_down(session, prompt, **k): return None, None, [("pollinations", "timeout")]
    monkeypatch.setattr(memegen, "imagine_chain", img_down)
    i = await run(env, "meme imagine", subject="a raccoon running a casino")
    assert "template" in sent_text(i) and i.followup.send.call_args.kwargs["file"]
