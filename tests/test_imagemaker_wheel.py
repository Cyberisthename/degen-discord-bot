"""Image maker (Pillow templates + NL routing) and the rarity wheel (odds, coins, roles, GIF)."""
import io
import random
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from lannerbot import ai as ai_client
from lannerbot import imagegen, imgspec, wheel as wh, wheelgfx
from lannerbot.db import DB, START_COINS
from tests.test_cogs import env, make_interaction, member, sent_text  # noqa: F401  (env is a fixture)


def avatar_png(color=(200, 60, 60), size=256):
    im = Image.new("RGB", (size, size), color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ------------------------------------------------------------------ templates
@pytest.mark.parametrize("tpl", imagegen.TEMPLATES)
def test_every_template_renders_with_and_without_avatar(tpl):
    spec = imagegen.Spec(tpl, "Mike", "Big Title", "a caption that is a little bit long to wrap around", ["one", "two"],
                         {"bounty": 1234})
    for av in (avatar_png(), None, b"not an image"):
        im = imagegen.render(spec, av)
        assert im.size[0] > 300 and im.size[1] > 300 and im.width * im.height < 1_500_000
        png = imagegen.to_png(im)
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) < 3_000_000


def test_templates_survive_nasty_text():
    nasty = "😀" * 40 + " " + "W" * 200 + " \u202e\u200b\n\t"
    for tpl in imagegen.TEMPLATES:
        spec = imagegen.Spec(tpl, nasty, nasty, nasty, [nasty] * 6, {"bounty": 10 ** 15, "rarity": "bogus", "stats": "x"})
        assert imagegen.render(spec, avatar_png()).size[0] > 100
    assert imagegen.render(imagegen.Spec("nope", "x"), None).size == (800, 800)   # unknown template -> generic


def test_fonts_are_bundled():
    import os
    for f in imagegen.FONT_FILES.values():
        assert os.path.getsize(os.path.join(imagegen.FONT_DIR, f)) > 10_000


def test_clean_strips_emoji_and_clips():
    assert imagegen.clean("hi 😀 there\u200b  you", 50) == "hi there you"
    assert len(imagegen.clean("x" * 500, 20)) == 20


def test_wanted_shows_real_bounty_and_card_rarity_from_extras():
    s = imagegen.Spec("card", "Mike", extras={"rarity": "mythic", "stats": {"attack": 99, "rizz": 5}})
    assert dict(imagegen.card_stats(s))["ATTACK"] == 99 and dict(imagegen.card_stats(s))["RIZZ"] == 5
    assert imagegen.render(s, None).size == (700, 1000)


# ------------------------------------------------------------------ request parsing
@pytest.mark.parametrize("text", [
    "make @Mike a wanted poster", "mugshot of me", "magazine cover of @x", "trading card for me", "breaking news: chat is dead",
    "certificate for @x best napper", "movie poster about my life", "make a drake meme", "generate an image of a cat",
    "yo make this user a wanted poster", "create a picture of me as a king"])
def test_looks_image_positive(text):
    assert imgspec.looks_image(text)


@pytest.mark.parametrize("text", ["hello", "whats up", "make a channel called memes", "lol that was a good meme", "give Mike the mod role",
                                  "how much is a spin", "tell me a joke", "i need a card for my birthday"])
def test_looks_image_negative(text):
    assert not imgspec.looks_image(text)


def test_keyword_template_and_fallback_spec_without_llm():
    assert imgspec.keyword_template("make mike a wanted poster")[0] == "wanted"
    assert imgspec.keyword_template("mug shot of me")[0] == "mugshot"
    s = imgspec.build_spec(None, "make @Mike a wanted poster for stealing snacks", name="Mike")
    assert s.template == "wanted" and "stealing snacks" in s.caption and s.name == "Mike"
    s = imgspec.build_spec(None, "drake meme: studying vs sleeping")
    assert s.template == "drake" and s.lines == ["studying", "sleeping"]
    s = imgspec.build_spec(None, "make an image that says hello world")
    assert s.template == "generic" and s.caption


def test_build_spec_uses_llm_but_explicit_keyword_wins_and_junk_is_sanitised():
    data = {"template": "movie", "title": "T" * 200, "caption": "cap", "lines": ["a", 5, None, "b"], "bounty": 77, "rarity": "EPIC"}
    s = imgspec.build_spec(data, "make a movie poster of me")
    assert s.template == "movie" and len(s.title) <= 60 and s.lines[:2] == ["a", "5"] and s.extras["bounty"] == 77
    assert s.extras["rarity"] == "epic"
    s = imgspec.build_spec({"template": "news"}, "make a wanted poster")   # user said wanted
    assert s.template == "wanted"
    s = imgspec.build_spec({"template": "banana"}, "make me something cool")
    assert s.template == "generic"
    s = imgspec.build_spec({"template": "wanted", "bounty": True}, "x", template_hint="card")
    assert s.template == "card" and "bounty" not in s.extras


def test_blocklist_catches_slurs_only():
    assert imgspec.BLOCKED.search("nigga") and not imgspec.BLOCKED.search("snigger of the night? no. classic nightmare")


# ------------------------------------------------------------------ the wheel: odds and spins
def test_odds_sum_to_100_and_rarity_order():
    tbl = wh.odds_table()
    assert abs(sum(p for _, p in tbl) - 100) < 1e-9
    assert [r.key for r in wh.RARITIES] == ["common", "uncommon", "rare", "epic", "legendary", "mythic"]
    assert all(tbl[i][1] > tbl[i + 1][1] for i in range(5))


def test_pick_rarity_follows_weights():
    rng = random.Random(7)
    n = 20000
    got = {}
    for _ in range(n):
        k = wh.pick_rarity(rng).key
        got[k] = got.get(k, 0) + 1
    assert abs(got["common"] / n - 0.50) < 0.02 and abs(got["uncommon"] / n - 0.25) < 0.02
    assert 0 < got.get("mythic", 0) / n < 0.01


def test_visible_slices_cover_every_rarity_and_segment_matches():
    assert set(wh.SEGMENT_ORDER) == set(wh.KEYS) and len(wh.SEGMENT_ORDER) == 18
    for r in wh.RARITIES:
        for _ in range(20):
            assert wh.SEGMENT_ORDER[wh.segment_for(r)] == r.key


def test_spin_charges_atomically_and_refuses_when_broke():
    db = DB(":memory:")
    g, u = 1, 2
    db.set_coins(g, u, 100)
    res = wh.spin(db, g, u)
    assert not res.ok and res.reason == "broke" and db.balance(g, u) == 100
    assert db.wheel_collection(g, u) == [] and db.cd_remaining(g, u, "wheel", 20) == 0   # nothing recorded, no cooldown
    db.set_coins(g, u, 1000)
    res = wh.spin(db, g, u, random.Random(1))
    assert res.ok and res.cost == wh.DEFAULT_COST == 250 and db.balance(g, u) == 1000 - 250 + res.refund
    assert db.stat_get(g, u, "wheel_spins") == 1
    rows = db.wheel_collection(g, u)
    assert len(rows) == 1 and rows[0]["rarity"] == res.rarity.key and rows[0]["count"] == 1


def test_spin_cooldown_and_toggle_and_custom_cost():
    db = DB(":memory:")
    g, u = 1, 2
    db.set_coins(g, u, 10000)
    wh_res = wh.spin(db, g, u)
    assert wh_res.ok
    again = wh.spin(db, g, u)
    assert not again.ok and again.reason == "cooldown" and 0 < again.wait <= 20
    db.set_setting(g, "wheel_cd", 0)
    db.set_setting(g, "wheel_cost", 1000)
    before = db.balance(g, u)
    r = wh.spin(db, g, u, random.Random(2))
    assert r.ok and r.cost == 1000 and db.balance(g, u) == before - 1000 + r.refund
    db.set_setting(g, "wheel_on", "0")
    assert wh.spin(db, g, u).reason == "off"
    db.set_setting(g, "wheel_cost", "garbage")
    assert wh.cost(db, g) == wh.DEFAULT_COST


def test_duplicate_rarity_refunds_and_new_flag():
    db = DB(":memory:")
    g, u = 1, 2
    db.set_coins(g, u, 100000)
    db.set_setting(g, "wheel_cd", 0)
    class Fixed(random.Random):
        def random(self):
            return 0.0        # always common
    a = wh.spin(db, g, u, Fixed())
    b = wh.spin(db, g, u, Fixed())
    assert a.is_new and a.refund == 0 and not b.is_new and b.refund == int(250 * wh.rarity("common").refund) == 25
    assert db.wheel_count_rarity(g, u, "common") == 2 and db.balance(g, u) == 100000 - 500 + 25


def test_role_problem_rules():
    def role(pos, managed=False, default=False):
        r = MagicMock()
        r.managed, r.mention = managed, "<@&5>"
        r.is_default.return_value = default
        r.__ge__ = lambda self, other: pos >= other.pos
        return r
    me = NS(guild_permissions=discord.Permissions(manage_roles=True), top_role=NS(pos=10))
    g = NS(me=me)
    assert wh.role_problem(g, None)
    assert wh.role_problem(g, role(5)) is None
    assert "above" in wh.role_problem(g, role(10))
    assert "managed" in wh.role_problem(g, role(1, managed=True))
    assert "@everyone" in wh.role_problem(g, role(1, default=True))
    g2 = NS(me=NS(guild_permissions=discord.Permissions.none(), top_role=NS(pos=10)))
    assert "Manage Roles" in wh.role_problem(g2, role(1))


# ------------------------------------------------------------------ the animation
def _gif_for(key, seed=1):
    r = wh.BY_KEY[key]
    res = wh.SpinResult(True, cost=250, rarity=r, title=r.titles[0], segment=wh.segment_for(r))
    return res, wheelgfx.render_gif(res, "Mike", 250, seed=seed)


def test_gif_spins_slows_down_and_lands_on_the_winner():
    for key in ("common", "epic", "mythic"):
        res, (gif, secs) = _gif_for(key)
        im = Image.open(io.BytesIO(gif))
        assert im.format == "GIF" and im.n_frames >= 30 and len(gif) < 1_500_000 and 3.5 < secs < 6
        durs = []
        for i in range(im.n_frames):
            im.seek(i)
            durs.append(im.info["duration"])
        assert durs[0] < durs[-2] and durs[-1] >= 3000          # slows down, then holds the result
        im.seek(im.n_frames - 1)
        last = im.convert("RGB")
        px = last.getpixel((wheelgfx.CX, wheelgfx.CY - 70))   # slice right under the pointer (inside the letters)
        want = wh.BY_KEY[key].color
        assert max(abs(a - b) for a, b in zip(px, want)) < 40, (key, px, want)
        im.seek(3)
        assert im.convert("RGB").tobytes() != last.tobytes()


def test_rotation_math_lands_inside_the_slice():
    rng = random.Random(0)
    step = 360 / len(wh.SEGMENT_ORDER)
    for seg in range(len(wh.SEGMENT_ORDER)):
        th = wheelgfx.theta_final(seg, rng)
        centre_after = ((seg + 0.5) * step + th) % 360
        assert min(centre_after, 360 - centre_after) <= 0.33 * step + 1e-6


def test_still_png():
    res, _ = _gif_for("legendary")
    png = wheelgfx.render_still(res, "Mike", 250)
    assert png[:4] == b"\x89PNG"


# ------------------------------------------------------------------ Discord glue
class FakeRole:
    def __init__(self, rid, pos):
        self.id, self.pos, self.managed, self.mention = rid, pos, False, f"<@&{rid}>"

    def is_default(self):
        return False

    def __ge__(self, other):
        return self.pos >= other.pos

    def __eq__(self, o):
        return self is o

    def __hash__(self):
        return id(self)


def role_guild(guild, roles, manage=True, top=100):
    guild.roles_by_id = {r.id: r for r in roles}
    guild.get_role = lambda i: guild.roles_by_id.get(i)
    guild.me = NS(guild_permissions=discord.Permissions(manage_roles=manage), top_role=FakeRole(0, top))
    return guild


def wheel_cmd(env, name):
    return env.bot.tree.get_command("wheel").get_command(name)


async def run_wheel(env, name, user=None, **kw):
    cmd = wheel_cmd(env, name)
    i = make_interaction(env.guild, user or env.a)
    cog = cmd.binding
    assert await cog.interaction_check(i)
    await cmd.callback(cog, i, **kw)
    return i


def embed_text(i):
    out = []
    for call in list(i.followup.send.call_args_list) + list(i.response.send_message.call_args_list):
        e = call.kwargs.get("embed")
        if e is not None:
            out.append(f"{e.title}\n{e.description}\n" + " ".join(f"{f.name} {f.value}" for f in e.fields))
    msg = i.followup.send.return_value
    for call in msg.edit.call_args_list:
        e = call.kwargs.get("embed")
        if e is not None:
            out.append(f"{e.title}\n{e.description}\n{e.footer.text}")
    return "\n".join(out)


async def test_wheel_commands_are_registered_and_total_stays_under_100(env):
    names = {c.qualified_name for c in env.bot.tree.walk_commands()}
    assert {"wheel spin", "wheel odds", "wheel info", "wheel collection", "wheel setup", "make", "wanted"} <= names
    # Discord caps each command type separately: 100 slash, 5 user menus, 5 message menus
    import discord as _d
    assert 0 < len(env.bot.tree.get_commands(type=_d.AppCommandType.chat_input)) <= 100
    assert len(env.bot.tree.get_commands(type=_d.AppCommandType.user)) <= 5
    assert len(env.bot.tree.get_commands(type=_d.AppCommandType.message)) <= 5
    print("top-level commands:", len(env.bot.tree.get_commands()))


async def test_wheel_spin_end_to_end_with_role(env):
    env.db.set_setting(100, "wheel_cd", 0)
    env.db.set_coins(100, 1, 5000)
    roles = [FakeRole(10 + i, 5) for i in range(6)]
    role_guild(env.guild, roles)
    for r, ro in zip(wh.RARITIES, roles):
        wh.set_role(env.db, 100, r.key, ro.id)
    env.a.roles = []
    env.a.add_roles = AsyncMock()
    i = await run_wheel(env, "spin", user=env.a)
    assert env.db.stat_get(100, 1, "wheel_spins") == 1
    sent = i.followup.send.call_args_list[0]
    assert sent.kwargs["file"].filename == "wheel.gif"
    env.a.add_roles.assert_awaited_once()
    assert "spun the wheel" in embed_text(i) and "role" in embed_text(i)
    assert env.db.balance(100, 1) <= 5000 - 250 + 250


async def test_wheel_spin_without_mapping_gives_title_and_says_how_to_map(env):
    env.db.set_coins(100, 1, 5000)
    role_guild(env.guild, [])
    i = await run_wheel(env, "spin")
    text = embed_text(i)
    assert "title" in text and "/wheel setup" in text
    assert len(env.db.wheel_collection(100, 1)) == 1


async def test_wheel_spin_role_above_bot_still_records_win(env):
    env.db.set_coins(100, 1, 5000)
    big = FakeRole(77, 500)
    role_guild(env.guild, [big], top=100)
    for r in wh.RARITIES:
        wh.set_role(env.db, 100, r.key, 77)
    env.a.roles, env.a.add_roles = [], AsyncMock()
    i = await run_wheel(env, "spin")
    env.a.add_roles.assert_not_awaited()
    assert "above my highest role" in embed_text(i) and len(env.db.wheel_collection(100, 1)) == 1


async def test_wheel_spin_missing_manage_roles_message(env):
    env.db.set_coins(100, 1, 5000)
    role_guild(env.guild, [FakeRole(77, 5)], manage=False)
    for r in wh.RARITIES:
        wh.set_role(env.db, 100, r.key, 77)
    env.a.roles, env.a.add_roles = [], AsyncMock()
    i = await run_wheel(env, "spin")
    assert "Manage Roles" in embed_text(i) and len(env.db.wheel_collection(100, 1)) == 1


async def test_wheel_spin_broke_cooldown_and_off(env):
    role_guild(env.guild, [])
    env.db.set_coins(100, 1, 10)
    i = await run_wheel(env, "spin")
    assert "only have" in sent_text(i) and env.db.balance(100, 1) == 10 and not i.response.defer.called
    env.db.set_coins(100, 1, 5000)
    await run_wheel(env, "spin")
    i = await run_wheel(env, "spin")
    assert "cooling down" in sent_text(i)
    env.db.set_setting(100, "wheel_on", "0")
    env.db.set_setting(100, "wheel_cd", 0)
    i = await run_wheel(env, "spin")
    assert "turned off" in sent_text(i)


async def test_wheel_survives_a_render_failure_and_still_reports(env, monkeypatch):
    env.db.set_coins(100, 1, 5000)
    role_guild(env.guild, [])
    monkeypatch.setattr(wheelgfx, "render_gif", MagicMock(side_effect=RuntimeError("boom")))
    i = await run_wheel(env, "spin")
    assert "spun the wheel" in embed_text(i) and env.db.balance(100, 1) < 5000


async def test_wheel_odds_info_collection(env):
    role_guild(env.guild, [])
    i = await run_wheel(env, "odds")
    t = embed_text(i)
    assert "Mythic" in t and "0.5%" in t and "250" in t
    i = await run_wheel(env, "info")
    assert "Cost" in embed_text(i) and "0/6" in embed_text(i)
    i = await run_wheel(env, "collection")
    assert "hasn't won anything" in sent_text(i)
    env.db.wheel_record(100, 1, "epic", "High Roller")
    i = await run_wheel(env, "collection")
    assert "High Roller" in embed_text(i)


async def test_wheel_setup_admin(env):
    role_guild(env.guild, [])
    role = FakeRole(55, 5)
    i = await run_wheel(env, "setup", cost=500, cooldown=5, enabled=True, rarity="epic", role=role)
    assert wh.cost(env.db, 100) == 500 and wh.cooldown(env.db, 100) == 5 and wh.role_id(env.db, 100, "epic") == 55
    i = await run_wheel(env, "setup", rarity="epic", clear_role=True)
    assert wh.role_id(env.db, 100, "epic") is None
    i = await run_wheel(env, "setup", role=role)
    assert "Pick a **rarity**" in sent_text(i)
    i = await run_wheel(env, "setup", enabled=False)
    assert not wh.enabled(env.db, 100)
    i = await run_wheel(env, "setup")
    assert "OFF" in sent_text(i) and "/wheel setup rarity" in sent_text(i)
    cmd = wheel_cmd(env, "setup")
    assert any("manage_guild" in repr(c) or "has_permissions" in repr(c) for c in cmd.checks)


async def test_profile_mentions_wheel(env):
    env.db.stat_add(100, 1, "wheel_spins", 3)
    env.db.wheel_record(100, 1, "rare", "Card Shark")
    cmd = env.bot.tree.get_command("profile")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.a)
    e = i.response.send_message.call_args.kwargs["embed"]
    assert any(f.name.endswith("Wheel") and "Rare" in f.value for f in e.fields)


# ------------------------------------------------------------------ image maker cog + routing
def imaker(env, monkeypatch, data=None):
    cog = env.bot.get_cog("ImageMaker")
    monkeypatch.setattr(ai_client, "complete_json", AsyncMock(return_value=data))
    monkeypatch.setattr(cog, "avatar_bytes", AsyncMock(return_value=avatar_png()))
    return cog


def fake_message(env, content, mentions=()):
    m = MagicMock()
    m.author, m.guild, m.content = env.a, env.guild, content
    m.mentions, m.mention_everyone, m.reference = list(mentions), False, None
    m.reply = AsyncMock()
    m.channel.send = AsyncMock()
    m.channel.typing = MagicMock(side_effect=RuntimeError("no typing in tests"))
    return m


async def test_mention_wanted_poster_uses_target_avatar_and_real_balance(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "wanted", "target": "Bob", "caption": "stealing snacks"})
    env.db.set_coins(100, 2, 4321)
    ai = env.bot.get_cog("AI")
    m = fake_message(env, "<@999> make <@2> a wanted poster", mentions=[NS(id=999, display_name="Degen", bot=True), env.b])
    await ai.on_message(m)
    m.reply.assert_awaited_once()
    f = m.reply.call_args.kwargs["file"]
    assert f.filename == "degen_wanted.png"
    img = Image.open(f.fp)
    assert img.size[0] == 800
    cog.avatar_bytes.assert_awaited_once_with(env.b)          # Bob's avatar, not the author's
    assert imgspec.mentions_to_names("<@2>", [env.b]) == "@Bob"


async def test_mugshot_of_me_and_works_when_ai_is_down(env, monkeypatch):
    cog = imaker(env, monkeypatch, None)       # LLM failed -> keyword fallback still draws it
    ai = env.bot.get_cog("AI")
    m = fake_message(env, "<@999> mugshot of me", mentions=[NS(id=999, display_name="Degen", bot=True)])
    await ai.on_message(m)
    assert m.reply.call_args.kwargs["file"].filename == "degen_mugshot.png"
    cog.avatar_bytes.assert_awaited_once_with(env.a)


async def test_unknown_request_falls_back_to_generic_with_their_text(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "spaceship hologram", "title": "", "caption": "cats in space"})
    m = fake_message(env, "<@999> generate an image of cats in space", mentions=[NS(id=999, display_name="Degen", bot=True)])
    assert await cog.handle_message(m, "generate an image of cats in space")
    assert m.reply.call_args.kwargs["file"].filename == "degen_generic.png"
    cog.avatar_bytes.assert_not_awaited()                     # nobody named: no random face


async def test_blocked_text_is_refused(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "generic", "caption": "nigga"})
    m = fake_message(env, "make a meme", [])
    assert await cog.handle_message(m, "make a meme")
    assert "not making that" in m.reply.call_args.kwargs["content"]


async def test_normal_chat_and_admin_requests_do_not_hit_the_image_maker(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "wanted"})
    spy = AsyncMock(return_value=True)
    monkeypatch.setattr(cog, "handle_message", spy)
    ai = env.bot.get_cog("AI")
    monkeypatch.setattr(ai, "complete", AsyncMock(return_value="sup"))
    for text in ("hello there", "make a channel called memes", "give Bob the mod role"):
        m = fake_message(env, f"<@999> {text}", mentions=[NS(id=999, display_name="Degen", bot=True)])
        await ai.on_message(m)
    spy.assert_not_awaited()


async def test_admin_looking_image_request_goes_to_jarvis_first_then_image(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "wanted", "caption": "x"})
    jarvis = env.bot.get_cog("Jarvis")
    order = []
    monkeypatch.setattr(jarvis, "handle_message", AsyncMock(side_effect=lambda *a: order.append("jarvis") or False))
    real = cog.handle_message
    async def spy(m, t):
        order.append("image")
        return await real(m, t)
    monkeypatch.setattr(cog, "handle_message", spy)
    ai = env.bot.get_cog("AI")
    m = fake_message(env, "<@999> make a wanted poster and name it channel", mentions=[NS(id=999, display_name="Degen", bot=True)])
    await ai.on_message(m)
    assert order == ["jarvis", "image"] and m.reply.call_args.kwargs["file"].filename == "degen_wanted.png"


async def test_images_feature_can_be_turned_off(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "wanted"})
    env.db.set_setting(100, "feat_images", "0")
    ai = env.bot.get_cog("AI")
    monkeypatch.setattr(ai, "complete", AsyncMock(return_value="no"))
    m = fake_message(env, "<@999> make me a wanted poster", mentions=[NS(id=999, display_name="Degen", bot=True)])
    await ai.on_message(m)
    cog.avatar_bytes.assert_not_awaited()


async def test_image_rate_limit_is_per_user(env, monkeypatch):
    cog = imaker(env, monkeypatch, None)
    m = fake_message(env, "mugshot of me", [])
    assert await cog.handle_message(m, "mugshot of me")
    m2 = fake_message(env, "mugshot of me", [])
    assert not await cog.handle_message(m2, "mugshot of me")      # 8s cooldown: falls through to normal chat


async def test_make_and_wanted_slash_commands(env, monkeypatch):
    cog = imaker(env, monkeypatch, {"template": "certificate", "title": "Certified Goober", "caption": "for being a goober"})
    cmd = env.bot.tree.get_command("make")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, "certificate for being a goober", env.b, None)
    f = i.followup.send.call_args.kwargs["file"]
    assert f.filename == "degen_certificate.png" and Image.open(f.fp).size == (1100, 800)
    env.db.set_coins(100, 2, 999)
    cog.gate.user_last.clear()
    cmd = env.bot.tree.get_command("wanted")
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "stealing snacks")
    assert i.followup.send.call_args.kwargs["file"].filename == "degen_wanted.png"
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, env.b, "again")
    assert "dry" in sent_text(i)                                # rate limited


async def test_bot_still_starts_if_pillow_is_missing(monkeypatch):
    """If the host can't install Pillow, only the picture cogs are skipped (the rest of Degen still boots)."""
    from lannerbot.main import LannerBot
    from discord.ext import tasks
    monkeypatch.setattr(tasks.Loop, "start", lambda self, *a, **k: None)
    bot = LannerBot(":memory:")
    real = bot.load_extension

    async def flaky(name, **kw):
        if name in ("lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel"):
            raise ModuleNotFoundError("No module named 'PIL'")
        return await real(name, **kw)
    monkeypatch.setattr(bot, "load_extension", flaky)
    await bot.load_cogs()
    assert bot.get_cog("Economy") is not None and bot.get_cog("Jarvis") is not None
    assert bot.get_cog("ImageMaker") is None and bot.get_cog("Wheel") is None
    # and a core cog failing is still loud
    async def broken(name, **kw):
        raise RuntimeError("core cog broke")
    monkeypatch.setattr(bot, "load_extension", broken)
    with pytest.raises(RuntimeError):
        await bot.load_cogs()
    monkeypatch.setattr(bot, "load_extension", real)
    for n in list(bot.cogs):
        await bot.remove_cog(n)


def test_degen_persona_is_blunt_not_corny_and_keeps_hard_lines():
    from lannerbot import content
    chat = ai_client.SYSTEM_CHAT
    assert "fuck you" in chat and "raccoon or gambling puns" in chat and "slurs" in chat and "self-harm" in chat
    assert "Degen" in chat and "You are L" not in chat
    assert "SAVAGE" in ai_client.SYSTEM_ROAST and "slurs" in ai_client.SYSTEM_ROAST
    assert "slurs" in ai_client.SYSTEM_FUN and "self-harm" in ai_client.SYSTEM_FUN
    assert "You are L" in ai_client.system_for("chat", "l")           # L persona untouched
    lines = content.MENTION_REPLIES + content.PROMPTS + content.ROAST_BOT + content.DROP_FLAVOR + content.LEVEL_UP
    assert all(len(x) < 140 for x in lines)
    blob = " ".join(lines).lower()
    for corny in ("circuits", "wendy", "touch grass? never", "cloud", "ratio +", "🤓", "🫡"):
        assert corny not in blob
    assert any("fuck" in x for x in content.MENTION_REPLIES)            # keeps the rude edge
    assert len(content.QOTD) >= 40 and len(content.PROMPTS) >= 15


def test_degen_may_make_absurd_threats_but_not_sexual_ones():
    chat = ai_client.SYSTEM_CHAT
    assert "ima take ur butt" in chat and "meme-level" in chat
    assert "explicit sexual content" in chat and "sexual content involving minors" in chat
    assert "fuck you" in chat                       # the rude edge is still there


def test_degen_fun_allows_crude_freaky_banter_and_L_untouched():
    fun = ai_client.SYSTEM_FUN
    assert "ima take ur butt" in fun and "not constantly" in fun
    assert "sexual content involving minors" in fun and "real threats" in fun and "slurs" in fun
    from lannerbot import ai as a
    assert a.HARD_LINES.startswith("Hard lines: no slurs, no sexual content, no real instructions")
    l_text = " ".join(v for k, v in a._L.items())
    assert "ima take ur butt" not in l_text and "DEGEN_HARD" not in l_text
