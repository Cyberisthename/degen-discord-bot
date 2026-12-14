"""Jarvis: natural-language admin actions (mock Discord objects + mocked LLM; nothing touches the network)."""
import asyncio
import logging
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

from lannerbot import ai as ai_client
from lannerbot import jarvis as jv
from tests.test_cogs import env, make_interaction, sent_text  # noqa: F401  (env is a fixture)

P = discord.Permissions
_real_sleep = asyncio.sleep  # the env fixture mocks asyncio.sleep
ADMIN = P(administrator=True)
MOD = P(manage_channels=True, manage_roles=True, manage_messages=True, moderate_members=True, kick_members=True,
        ban_members=True, move_members=True, manage_nicknames=True, send_messages=True, read_message_history=True,
        view_channel=True)


def mk_role(rid, name, pos, perms=None, managed=False, default=False):
    r = MagicMock(spec=discord.Role)
    r.id, r.name, r.position, r.managed = rid, name, pos, managed
    r.permissions = perms or P.none()
    r.is_default = MagicMock(return_value=default)
    r.mention = f"<@&{rid}>"
    r.delete, r.edit = AsyncMock(), AsyncMock()
    return r


def mk_member(uid, name, top, perms=None, roles=(), bot=False, voice=None):
    m = MagicMock(spec=discord.Member)
    m.id, m.display_name, m.name, m.global_name, m.nick, m.bot = uid, name, name.lower(), None, None, bot
    m.top_role = top
    m.roles = [top, *roles]
    m.guild_permissions = perms or P.none()
    m.voice = voice
    m.mention = f"<@{uid}>"
    for fn in ("add_roles", "remove_roles", "kick", "timeout", "edit", "move_to"):
        setattr(m, fn, AsyncMock())
    m.__str__ = lambda self: name
    return m


def mk_text(cid, name):
    c = MagicMock(spec=discord.TextChannel)
    c.id, c.name, c.mention = cid, name, f"<#{cid}>"
    c.permissions_for = MagicMock(side_effect=lambda mem: mem.guild_permissions)
    c.edit, c.delete, c.set_permissions, c.send = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    c.purge = AsyncMock(return_value=[1, 2, 3])
    return c


def mk_voice(cid, name):
    c = MagicMock(spec=discord.VoiceChannel)
    c.id, c.name = cid, name
    c.permissions_for = MagicMock(side_effect=lambda mem: mem.guild_permissions)
    return c


def mk_cat(cid, name):
    c = MagicMock(spec=discord.CategoryChannel)
    c.id, c.name = cid, name
    return c


@pytest.fixture
def world(env, monkeypatch):
    """A little server: owner, a mod, a nobody, a bot member, roles and channels."""
    monkeypatch.setattr(asyncio, "sleep", _real_sleep)  # discord.ui.View timeouts need a real sleep
    everyone = mk_role(100, "@everyone", 0, default=True)
    r_bot = mk_role(1, "Degen", 10, MOD)
    r_admin = mk_role(2, "Admin", 8, ADMIN)
    r_mod = mk_role(3, "Mod", 6, P(manage_roles=True, kick_members=True))
    r_vip = mk_role(4, "VIP", 3)
    r_low = mk_role(5, "Peasant", 1)
    r_high = mk_role(6, "Overlord", 12)
    owner = mk_member(10, "Owner", r_admin, ADMIN)
    mod = mk_member(11, "Mod", r_mod, MOD)
    mike = mk_member(12, "Mike", r_low)
    jake = mk_member(13, "Jake", r_low)
    boss = mk_member(14, "Boss", r_high)
    me = mk_member(999, "Degen", r_bot, MOD, bot=True)
    general, memes = mk_text(50, "general"), mk_text(51, "memes")
    voice_a, voice_b = mk_voice(60, "Gaming"), mk_voice(61, "Chill")
    cat = mk_cat(70, "Fun")
    g = MagicMock(spec=discord.Guild)
    g.id, g.owner_id, g.me, g.default_role = 100, 10, me, everyone
    g.members = [owner, mod, mike, jake, boss, me]
    g.roles = [everyone, r_bot, r_admin, r_mod, r_vip, r_low, r_high]
    g.text_channels = [general, memes]
    g.channels = [general, memes, voice_a, voice_b, cat]
    g.categories = [cat]
    g.rules_channel = None
    g.public_updates_channel = None
    g.get_member = lambda i: next((m for m in g.members if m.id == i), None)
    g.get_role = lambda i: next((r for r in g.roles if r.id == i), None)
    g.get_channel = lambda i: next((c for c in g.channels if c.id == i), None)
    for fn in ("create_text_channel", "create_voice_channel", "create_category", "create_role", "ban", "unban"):
        setattr(g, fn, AsyncMock())
    g.create_text_channel.return_value = mk_text(80, "new")
    g.create_role.return_value = r_vip
    cog = env.bot.get_cog("Jarvis")
    env.bot.is_owner = AsyncMock(return_value=False)
    cog.gate.user_cd, cog.gate.guild_max = 0, 10_000  # rate limiting has its own test
    return NS(g=g, cog=cog, env=env, owner=owner, mod=mod, mike=mike, jake=jake, boss=boss, me=me, general=general,
              memes=memes, voice_a=voice_a, voice_b=voice_b, cat=cat, roles=NS(admin=r_admin, mod=r_mod, vip=r_vip,
                                                                               low=r_low, high=r_high, bot=r_bot))


def msg(w, author, text, ref=None):
    m = MagicMock(spec=discord.Message)
    m.id = 5000
    m.author, m.guild, m.channel, m.content, m.reference = author, w.g, w.general, text, ref
    sent = MagicMock(edit=AsyncMock(), channel=w.general)
    m.reply = AsyncMock(return_value=sent)
    return m


def llm(monkeypatch, *actions):
    mock = AsyncMock(return_value={"actions": [{"action": a, "args": args} for a, args in actions]})
    monkeypatch.setattr(ai_client, "complete_json", mock)
    return mock


def said(m):
    a, k = m.reply.call_args
    return a[0]


# ------------------------------------------------------------------ pure helpers
def test_looks_admin():
    for t in ["make a new channel called memes", "create a voice channel Gaming", "make a role called VIP in red",
              "give Mike the mod role", "rename <#5> to lobby", "timeout Jake for 10 minutes", "pin this",
              "slowmode 5s", "lock this channel", "purge 20 messages", "move X to voice Y", "ban jake", "kick him"]:
        assert jv.looks_admin(t), t
    for t in ["whats up", "tell me a joke", "give me coins", "make me laugh", "roast jake", "how are you", "hello"]:
        assert not jv.looks_admin(t), t


def test_parse_plan_whitelist():
    assert jv.parse_plan({"actions": []}) == []
    assert jv.parse_plan(None) == []
    assert jv.parse_plan("nope") == []
    p = jv.parse_plan({"action": "set_slowmode", "args": {"seconds": 5}})
    assert [s.name for s, _ in p] == ["set_slowmode"]
    # one unknown / dangerous action voids the whole plan
    assert jv.parse_plan({"actions": [{"action": "create_role", "args": {}}, {"action": "eval", "args": {"code": "x"}}]}) == []
    assert jv.parse_plan({"actions": [{"action": "grant_admin", "args": {}}]}) == []
    many = {"actions": [{"action": "set_slowmode", "args": {}}] * 9}
    assert len(jv.parse_plan(many)) == jv.MAX_ACTIONS


def test_system_prompt_lists_every_action():
    sp = jv.system_prompt()
    for name in jv.SPECS:
        assert name in sp


def test_invite_permissions():
    old = P(67193920)
    new = P(1099998260310)
    need = ["manage_channels", "manage_roles", "manage_messages", "moderate_members", "kick_members", "ban_members",
            "move_members", "manage_nicknames"]
    assert not any(getattr(old, n) for n in need)
    assert all(getattr(new, n) for n in need)
    assert not new.administrator
    for n in jv.BOT_INVITE_PERMS:
        assert getattr(new, n), n


# ------------------------------------------------------------------ happy paths (owner)
async def test_create_channels_and_roles(world, monkeypatch):
    llm(monkeypatch, ("create_text_channel", {"name": "Meme Zone", "topic": "lol"}))
    m = msg(world, world.owner, "<@999> make a new channel called Meme Zone")
    assert await world.cog.handle_message(m, "make a new channel called Meme Zone") is True
    args, kw = world.g.create_text_channel.call_args
    assert args == ("meme-zone",) and kw["topic"] == "lol" and "category" not in kw
    assert "Jarvis: requested by Owner" in kw["reason"]
    assert "made" in said(m)

    world.cog.gate.user_last.clear()
    llm(monkeypatch, ("create_voice_channel", {"name": "Gaming 2", "category": "fun"}))
    m = msg(world, world.owner, "create a voice channel Gaming 2 in fun")
    assert await world.cog.handle_message(m, m.content)
    args, kw = world.g.create_voice_channel.call_args
    assert args == ("Gaming 2",) and kw["category"] is world.cat

    world.cog.gate.user_last.clear()
    llm(monkeypatch, ("create_role", {"name": "VIP2", "color": "red"}))
    m = msg(world, world.owner, "make a role called VIP2 in red")
    assert await world.cog.handle_message(m, m.content)
    kw = world.g.create_role.call_args.kwargs
    assert kw["name"] == "VIP2" and kw["colour"].value == 0xE74C3C and kw["permissions"].value == 0  # never grants perms


async def test_give_role_rename_slowmode_lock_timeout_nick(world, monkeypatch):
    w = world
    steps = [
        (("give_role", {"member": "Mike", "role": "vip"}), "gave"),
        (("rename_channel", {"channel": "<#51>", "name": "Lobby Chat"}), "renamed"),
        (("set_slowmode", {"channel": "current", "seconds": 5}), "slowmode"),
        (("lock_channel", {}), "locked"),
        (("unlock_channel", {"channel": "memes"}), "unlocked"),
        (("timeout_member", {"member": "Jake", "minutes": 10}), "timed out"),
        (("set_nickname", {"member": "Mike", "nickname": "Big Mike"}), "nickname"),
        (("set_topic", {"topic": "hi"}), "topic"),
        (("set_role_color", {"role": "VIP", "color": "#00ff00"}), "recolored"),
        (("move_channel", {"channel": "memes", "category": "Fun"}), "moved"),
        (("send_message", {"channel": "general", "text": "hello @everyone"}), "said"),
    ]
    for (name, args), word in steps:
        w.cog.gate.user_last.clear()
        llm(monkeypatch, (name, args))
        m = msg(w, w.owner, "make it happen role channel")
        assert await w.cog.handle_message(m, m.content)
        assert word in said(m), (name, said(m))
    w.mike.add_roles.assert_awaited_once()
    w.memes.edit.assert_any_await(name="lobby-chat", reason=w.memes.edit.await_args_list[0].kwargs["reason"])
    w.general.edit.assert_any_await(slowmode_delay=5, reason=w.general.edit.await_args_list[0].kwargs["reason"])
    w.general.set_permissions.assert_awaited_once()
    assert w.general.set_permissions.call_args.kwargs["send_messages"] is False
    assert w.memes.set_permissions.call_args.kwargs["send_messages"] is None
    assert w.jake.timeout.call_args.args[0].total_seconds() == 600
    assert w.mike.edit.call_args.kwargs["nick"] == "Big Mike"
    assert w.general.send.call_args.kwargs["allowed_mentions"].everyone is False


async def test_timeout_and_slowmode_clamped(world, monkeypatch):
    llm(monkeypatch, ("timeout_member", {"member": "Jake", "minutes": 999999}))
    m = msg(world, world.owner, "timeout jake forever")
    await world.cog.handle_message(m, m.content)
    assert world.jake.timeout.call_args.args[0].total_seconds() == 40320 * 60
    world.cog.gate.user_last.clear()
    llm(monkeypatch, ("set_slowmode", {"seconds": 99999}))
    m = msg(world, world.owner, "slowmode forever")
    await world.cog.handle_message(m, m.content)
    assert world.general.edit.call_args.kwargs["slowmode_delay"] == 21600


async def test_multi_step_plan_stops_on_failure(world, monkeypatch):
    world.g.create_text_channel.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    llm(monkeypatch, ("create_text_channel", {"name": "a"}), ("create_role", {"name": "B"}))
    m = msg(world, world.owner, "make a channel a and a role B")
    await world.cog.handle_message(m, m.content)
    world.g.create_role.assert_not_awaited()
    assert "couldn't" in said(m) and "blocked" in said(m)


async def test_pin_uses_replied_message_or_previous_one(world, monkeypatch):
    target = MagicMock(spec=discord.Message)
    target.pin = AsyncMock()
    ref = NS(resolved=target)
    llm(monkeypatch, ("pin_message", {}))
    m = msg(world, world.owner, "pin this", ref=ref)
    await world.cog.handle_message(m, m.content)
    target.pin.assert_awaited_once()
    world.cog.gate.user_last.clear()
    above = MagicMock(spec=discord.Message)
    above.pin = AsyncMock()

    async def hist(limit, before=None):
        yield above
    world.general.history = hist
    m = msg(world, world.owner, "pin this")
    await world.cog.handle_message(m, m.content)
    above.pin.assert_awaited_once()


# ------------------------------------------------------------------ who may use it
async def test_unauthorized_gets_refusal_and_nothing_runs(world, monkeypatch):
    mock = llm(monkeypatch, ("create_text_channel", {"name": "x"}))
    m = msg(world, world.mike, "make a channel called x")
    assert await world.cog.handle_message(m, m.content) is True
    world.g.create_text_channel.assert_not_awaited()
    assert "only the server owner" in said(m)


async def test_unauthorized_non_admin_message_falls_back_to_chat(world, monkeypatch):
    llm(monkeypatch)  # empty plan
    m = msg(world, world.mike, "make me a sandwich channel jokes")
    assert await world.cog.handle_message(m, m.content) is False
    mock = llm(monkeypatch)
    m = msg(world, world.mike, "how are you")
    assert await world.cog.handle_message(m, m.content) is False
    mock.assert_not_awaited()  # normal chat never costs an extra LLM call


async def test_allow_list_user_role_and_bot_owner(world, monkeypatch):
    w = world
    llm(monkeypatch, ("give_role", {"member": "Jake", "role": "VIP"}))
    # mod isn't on the list yet
    m = msg(w, w.mod, "give jake the vip role")
    await w.cog.handle_message(m, m.content)
    w.jake.add_roles.assert_not_awaited()
    jv.allow_user(w.env.db, 100, w.mod.id)
    w.cog.gate.user_last.clear()
    m = msg(w, w.mod, "give jake the vip role")
    await w.cog.handle_message(m, m.content)
    w.jake.add_roles.assert_awaited_once()
    # by role
    jv.allow_user(w.env.db, 100, w.mod.id, False)
    jv.allow_role(w.env.db, 100, w.roles.mod.id)
    w.cog.gate.user_last.clear()
    w.jake.add_roles.reset_mock()
    m = msg(w, w.mod, "give jake the vip role")
    await w.cog.handle_message(m, m.content)
    w.jake.add_roles.assert_awaited_once()
    # bot owner passes the allow-list gate but still needs real permissions
    jv.allow_role(w.env.db, 100, w.roles.mod.id, False)
    w.env.bot.is_owner = AsyncMock(return_value=True)
    w.cog.gate.user_last.clear()
    w.jake.add_roles.reset_mock()
    m = msg(w, w.mike, "give jake the vip role")
    await w.cog.handle_message(m, m.content)
    w.jake.add_roles.assert_not_awaited()
    assert "Manage Roles" in said(m)


async def test_disabled_switch(world, monkeypatch):
    jv.set_enabled(world.env.db, 100, False)
    mock = llm(monkeypatch, ("create_text_channel", {"name": "x"}))
    m = msg(world, world.owner, "make a channel x")
    assert await world.cog.handle_message(m, m.content) is False
    mock.assert_not_awaited()


async def test_llm_down(world, monkeypatch):
    monkeypatch.setattr(ai_client, "complete_json", AsyncMock(return_value=None))
    m = msg(world, world.owner, "make a channel x")
    assert await world.cog.handle_message(m, m.content) is True
    assert "rate limited" in said(m)
    world.cog.gate.user_last.clear()
    m = msg(world, world.mike, "make a channel x")
    assert await world.cog.handle_message(m, m.content) is False


async def test_non_whitelisted_action_is_not_run(world, monkeypatch):
    monkeypatch.setattr(ai_client, "complete_json", AsyncMock(return_value={"actions": [
        {"action": "__import__('os').system", "args": {"cmd": "rm -rf /"}}]}))
    m = msg(world, world.owner, "make a channel x")
    assert await world.cog.handle_message(m, m.content) is True      # authorized: Jarvis says it didn't understand
    assert "couldn't tell what you want" in said(m)
    world.g.create_text_channel.assert_not_awaited()


# ------------------------------------------------------------------ permission + escalation guards
async def test_requester_missing_discord_permission(world, monkeypatch):
    jv.allow_user(world.env.db, 100, world.mike.id)
    llm(monkeypatch, ("create_text_channel", {"name": "x"}))
    m = msg(world, world.mike, "make a channel x")
    await world.cog.handle_message(m, m.content)
    world.g.create_text_channel.assert_not_awaited()
    assert "You need **Manage Channels**" in said(m)


async def test_bot_missing_permission(world, monkeypatch):
    world.me.guild_permissions = P(send_messages=True)
    llm(monkeypatch, ("create_text_channel", {"name": "x"}))
    m = msg(world, world.owner, "make a channel x")
    await world.cog.handle_message(m, m.content)
    world.g.create_text_channel.assert_not_awaited()
    assert "I'm missing **Manage Channels**" in said(m)


async def test_no_privilege_escalation(world, monkeypatch):
    w = world
    jv.allow_user(w.env.db, 100, w.mod.id)
    # mod (manage_roles, below Admin) must not hand out the Admin role: above their top role AND carries Administrator
    llm(monkeypatch, ("give_role", {"member": "Mike", "role": "Admin"}))
    m = msg(w, w.mod, "give mike the admin role")
    await w.cog.handle_message(m, m.content)
    w.mike.add_roles.assert_not_awaited()
    assert "above" in said(m)
    # role below the requester but carrying a perm the requester lacks -> refused
    power = mk_role(20, "Power", 2, P(ban_members=True, manage_guild=True))
    w.g.roles.append(power)
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("give_role", {"member": "Mike", "role": "Power"}))
    m = msg(w, w.mod, "give mike the power role")
    await w.cog.handle_message(m, m.content)
    w.mike.add_roles.assert_not_awaited()
    assert "powers you don't have" in said(m)
    # role above the bot's top role is refused even for the server owner
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("give_role", {"member": "Mike", "role": "Overlord"}))
    m = msg(w, w.owner, "give mike the overlord role")
    await w.cog.handle_message(m, m.content)
    w.mike.add_roles.assert_not_awaited()
    assert "above (or equal to) my top role" in said(m)
    # @everyone and managed roles
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("give_role", {"member": "Mike", "role": "@everyone"}))
    m = msg(w, w.owner, "give mike the everyone role")
    await w.cog.handle_message(m, m.content)
    assert "@everyone" in said(m)
    # create_role can never carry permissions even if the model tries to smuggle them in
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("create_role", {"name": "Sneaky", "permissions": 8, "administrator": True}))
    m = msg(w, w.owner, "make a role Sneaky with admin")
    await w.cog.handle_message(m, m.content)
    assert w.g.create_role.call_args.kwargs["permissions"].value == 0


async def test_member_targets_hierarchy(world, monkeypatch):
    w = world
    jv.allow_user(w.env.db, 100, w.mod.id)
    cases = [
        (w.mod, "Boss", "at or above mine"),        # above the bot
        (w.mod, "Owner", "server owner"),
        (w.mod, "Mod", "yourself"),
        (w.owner, "Degen", "myself"),
    ]
    for who, target, expect in cases:
        w.cog.gate.user_last.clear()
        llm(monkeypatch, ("timeout_member", {"member": target, "minutes": 5}))
        m = msg(w, who, "timeout someone")
        await w.cog.handle_message(m, m.content)
        assert expect in said(m), (target, said(m))
    for mem in (w.boss, w.owner, w.mod, w.me):
        mem.timeout.assert_not_awaited()
    # requester can't act on someone at/above their own role (owner of bot but lower role)
    w.me.top_role = mk_role(30, "BotHigh", 20, MOD)
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("timeout_member", {"member": "Boss", "minutes": 5}))
    m = msg(w, w.mod, "timeout boss")
    await w.cog.handle_message(m, m.content)
    assert "at or above yours" in said(m)


async def test_unknown_and_ambiguous_names(world, monkeypatch):
    w = world
    llm(monkeypatch, ("give_role", {"member": "Nobody", "role": "VIP"}))
    m = msg(w, w.owner, "give nobody the vip role")
    await w.cog.handle_message(m, m.content)
    assert "can't find a member" in said(m)
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("rename_channel", {"channel": "nonexistent", "name": "x"}))
    m = msg(w, w.owner, "rename channel nonexistent to x")
    await w.cog.handle_message(m, m.content)
    assert "can't find a channel" in said(m)
    w.g.members.append(mk_member(40, "Jakob", w.roles.low))
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("timeout_member", {"member": "jak", "minutes": 5}))
    m = msg(w, w.owner, "timeout jak")
    await w.cog.handle_message(m, m.content)
    assert "More than one member" in said(m)
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("give_role", {"member": "Mike"}))
    m = msg(w, w.owner, "give mike the role")
    await w.cog.handle_message(m, m.content)
    assert "need the **role**" in said(m)


# ------------------------------------------------------------------ destructive actions need a confirm click
async def run_with_click(w, m, who, press):
    """Start handle_message, wait for the confirm prompt, press a button as `who`, return the task result."""
    task = asyncio.ensure_future(w.cog.handle_message(m, m.content))
    for _ in range(500):
        await _real_sleep(0)
        if m.reply.await_count:
            break
    if task.done():
        task.result()  # surface a crash / early return inside the handler
    view = m.reply.call_args.kwargs["view"]
    inter = make_interaction(w.g, who)
    inter.user = who
    if press is not None:
        ok = await view.interaction_check(inter)
        if ok:
            await getattr(view, press).callback(inter)
    return task, view, inter


async def test_delete_channel_needs_confirm(world, monkeypatch):
    w = world
    llm(monkeypatch, ("delete_channel", {"channel": "memes"}))
    m = msg(w, w.owner, "delete the memes channel")
    task, view, _ = await run_with_click(w, m, w.owner, "confirm")
    assert await task is True
    w.memes.delete.assert_awaited_once()
    sent = m.reply.return_value
    assert "you sure" in m.reply.call_args.args[0] and "DELETE" in m.reply.call_args.args[0]
    assert "deleted" in sent.edit.call_args.kwargs["content"]


async def test_nothing_runs_before_confirm_and_cancel(world, monkeypatch):
    w = world
    llm(monkeypatch, ("ban_member", {"member": "Jake", "reason": "spam"}))
    m = msg(w, w.owner, "ban jake for spam")
    task, view, _ = await run_with_click(w, m, w.owner, None)
    w.g.ban.assert_not_awaited()  # prompt shown, nothing done yet
    inter = make_interaction(w.g, w.owner)
    await view.cancel.callback(inter)
    assert await task is True
    w.g.ban.assert_not_awaited()
    assert "cancelled" in inter.response.edit_message.call_args.kwargs["content"]


async def test_wrong_user_cannot_confirm(world, monkeypatch):
    w = world
    llm(monkeypatch, ("kick_member", {"member": "Jake"}))
    m = msg(w, w.owner, "kick jake")
    task, view, _ = await run_with_click(w, m, w.mike, "confirm")  # Mike presses -> rejected by interaction_check
    assert view.result is None
    w.jake.kick.assert_not_awaited()
    await view.cancel.callback(make_interaction(w.g, w.owner))
    await task


async def test_confirm_timeout_cancels(world, monkeypatch):
    w = world
    monkeypatch.setattr(sys.modules[type(w.cog).__module__], "CONFIRM_TIMEOUT", 0.05)  # load_extension re-imports the module
    llm(monkeypatch, ("kick_member", {"member": "Jake"}))
    m = msg(w, w.owner, "kick jake")
    sent = m.reply.return_value

    async def reply(text, **kw):  # real discord.py registers the view (starting its timeout) when it is sent
        kw["view"]._start_listening_from_store(MagicMock())
        return sent
    m.reply = AsyncMock(side_effect=reply)
    assert await asyncio.wait_for(w.cog.handle_message(m, m.content), 5) is True
    w.jake.kick.assert_not_awaited()
    await _real_sleep(0.05)  # on_timeout runs in its own task
    assert "cancelled" in sent.edit.call_args.kwargs["content"]
    assert (100, w.owner.id) not in w.cog.pending


async def test_ban_kick_purge_run_after_confirm(world, monkeypatch):
    w = world
    for name, args, attr in [("ban_member", {"member": "Jake", "reason": "spam"}, w.g.ban),
                             ("kick_member", {"member": "Mike"}, w.mike.kick),
                             ("purge_messages", {"count": 500, "member": "Jake"}, w.general.purge)]:
        w.cog.gate.user_last.clear()
        llm(monkeypatch, (name, args))
        m = msg(w, w.owner, "ban or kick or purge a member")
        task, view, _ = await run_with_click(w, m, w.owner, "confirm")
        await task
        assert attr.await_count == 1, (name, [c.args for c in m.reply.call_args_list])
    assert w.g.ban.call_args.kwargs["reason"].startswith("spam | Jarvis")
    kw = w.general.purge.call_args.kwargs
    assert kw["limit"] == 100 and kw["before"].id == 5000 and kw["check"] is not None  # capped, scoped to before the command


async def test_destructive_rechecked_after_confirm(world, monkeypatch):
    w = world
    llm(monkeypatch, ("kick_member", {"member": "Jake"}))
    m = msg(w, w.owner, "kick jake")
    task, view, _ = await run_with_click(w, m, w.owner, None)
    w.me.guild_permissions = P(send_messages=True)  # bot loses Kick Members while the prompt is open
    await view.confirm.callback(make_interaction(w.g, w.owner))
    await task
    w.jake.kick.assert_not_awaited()
    assert "called it off" in m.reply.return_value.edit.call_args.kwargs["content"]


async def test_mass_role_confirm_and_cap(world, monkeypatch):
    w = world
    llm(monkeypatch, ("mass_role", {"role": "VIP", "mode": "add", "scope": "humans"}))
    m = msg(w, w.owner, "give everyone the vip role")
    task, view, _ = await run_with_click(w, m, w.owner, "confirm")
    await task
    assert "5 humans" in m.reply.call_args.args[0]
    awaited = [mem for mem in w.g.members if mem.add_roles.await_count]
    assert w.me not in awaited and len(awaited) == 5  # humans only (bot member skipped)
    # cap
    w.cog.gate.user_last.clear()
    w.g.members = [mk_member(1000 + i, f"U{i}", w.roles.low) for i in range(150)] + w.g.members
    llm(monkeypatch, ("mass_role", {"role": "VIP", "mode": "add", "scope": "everyone"}))
    m = msg(w, w.owner, "give everyone the vip role")
    await w.cog.handle_message(m, m.content)
    assert "cap" in said(m)


async def test_one_pending_confirmation_per_user(world, monkeypatch):
    w = world
    llm(monkeypatch, ("kick_member", {"member": "Jake"}))
    m = msg(w, w.owner, "kick jake")
    task, view, _ = await run_with_click(w, m, w.owner, None)
    w.cog.gate.user_last.clear()
    m2 = msg(w, w.owner, "kick mike")
    assert await w.cog.handle_message(m2, m2.content) is True
    assert "finish the last confirmation" in said(m2)
    await view.cancel.callback(make_interaction(w.g, w.owner))
    await task


async def test_persona_l_flavor(world, monkeypatch):
    world.env.db.set_setting(100, "persona", "l")
    llm(monkeypatch, ("create_category", {"name": "Fun 2"}))
    m = msg(world, world.owner, "make a category Fun 2")
    await world.cog.handle_message(m, m.content)
    assert said(m).startswith("It is done.")
    m = msg(world, world.mike, "make a category Z")
    world.cog.gate.user_last.clear()
    await world.cog.handle_message(m, m.content)
    assert "approved" in said(m)


async def test_voice_moves(world, monkeypatch):
    w = world
    w.mike.voice = NS(channel=w.voice_a)
    llm(monkeypatch, ("move_member", {"member": "Mike", "channel": "chill"}))
    m = msg(w, w.owner, "move mike to voice chill")
    await w.cog.handle_message(m, m.content)
    w.mike.move_to.assert_awaited_once()
    assert w.mike.move_to.call_args.args[0] is w.voice_b
    w.cog.gate.user_last.clear()
    llm(monkeypatch, ("move_member", {"member": "Jake", "channel": "chill"}))
    m = msg(w, w.owner, "move jake to voice chill")
    await w.cog.handle_message(m, m.content)
    assert "isn't in a voice channel" in said(m)


# ------------------------------------------------------------------ wiring: /setup jarvis, AI cog hook, prefix errors
async def _setup_cmd(w, who, **kw):
    adm = w.env.bot.get_cog("Admin")
    cmd = {c.name: c for c in w.env.bot.tree.get_command("setup").commands}["jarvis"]
    i = make_interaction(w.g, who)
    i.guild = w.g
    await cmd.callback(adm, i, **kw)
    return i


async def test_setup_jarvis_command(world):
    w = world
    i = await _setup_cmd(w, w.mod, action="allow", user=w.mike)  # mod isn't owner
    assert "Only the server owner" in sent_text(i) and not jv.jarvis_users(w.env.db, 100)
    i = await _setup_cmd(w, w.owner, action="allow", user=w.mike)
    assert jv.jarvis_users(w.env.db, 100) == {w.mike.id}
    i = await _setup_cmd(w, w.owner, action="allow", role=w.roles.mod)
    assert jv.jarvis_roles(w.env.db, 100) == {w.roles.mod.id}
    i = await _setup_cmd(w, w.owner, action="allow")
    assert "exactly one" in sent_text(i)
    i = await _setup_cmd(w, w.owner, action="allow", role=w.g.default_role)
    assert "@everyone" in sent_text(i)
    i = await _setup_cmd(w, w.mod, action="list")  # anyone with Manage Server may look
    t = sent_text(i)
    assert "ON" in t and "<@12>" in t and "<@&3>" in t
    await _setup_cmd(w, w.owner, action="deny", user=w.mike)
    assert jv.jarvis_users(w.env.db, 100) == set()
    i = await _setup_cmd(w, w.owner, action="disable")
    assert not jv.jarvis_enabled(w.env.db, 100) and "OFF" in sent_text(i)
    await _setup_cmd(w, w.owner, action="enable")
    assert jv.jarvis_enabled(w.env.db, 100)
    # bot owner may manage too
    w.env.bot.is_owner = AsyncMock(return_value=True)
    await _setup_cmd(w, w.mike, action="allow", user=w.jake)
    assert jv.jarvis_users(w.env.db, 100) == {w.jake.id}
    assert "jarvis" in {c.name for c in w.env.bot.tree.get_command("setup").commands}


def _mention_msg(w, author, text):
    m = msg(w, author, text)
    m.mentions, m.mention_everyone = [w.env.bot.user], False
    m.channel = MagicMock(id=9)
    m.channel.typing = lambda: NS(__aenter__=AsyncMock(), __aexit__=AsyncMock())

    class T:
        async def __aenter__(self): pass
        async def __aexit__(self, *a): pass
    m.channel.typing = lambda: T()
    return m


async def test_ai_cog_routes_admin_requests_to_jarvis(world, monkeypatch):
    w = world
    ai_cog = w.env.bot.get_cog("AI")
    chat = AsyncMock(return_value="chat reply")
    monkeypatch.setattr(ai_cog, "chat_reply", chat)
    llm(monkeypatch, ("create_category", {"name": "Zed"}))
    m = _mention_msg(w, w.owner, "<@999> make a category Zed")
    await ai_cog.on_message(m)
    w.g.create_category.assert_awaited_once()
    chat.assert_not_awaited()
    # not an admin request -> normal chat reply
    llm(monkeypatch)
    w.cog.gate.user_last.clear()
    ai_cog.gate.user_last.clear()
    m = _mention_msg(w, w.owner, "<@999> make me a sandwich channel pun")
    await ai_cog.on_message(m)
    chat.assert_not_awaited()                                         # authorized + admin-looking: no bare chat "no"
    assert "couldn't tell what you want" in said(m)
    # plain chat never touches jarvis
    ai_cog.gate.user_last.clear()
    m = _mention_msg(w, w.owner, "<@999> whats up")
    await ai_cog.on_message(m)
    assert chat.await_count == 1


async def test_jarvis_crash_does_not_break_chat(world, monkeypatch):
    w = world
    ai_cog = w.env.bot.get_cog("AI")
    monkeypatch.setattr(w.cog, "handle_message", AsyncMock(side_effect=RuntimeError("boom")))
    chat = AsyncMock(return_value="still alive")
    monkeypatch.setattr(ai_cog, "chat_reply", chat)
    m = _mention_msg(w, w.owner, "<@999> make a role X")
    await ai_cog.on_message(m)
    chat.assert_awaited_once()


async def test_unknown_prefix_command_is_silent(env, caplog):
    bot = env.bot
    with caplog.at_level(logging.DEBUG):
        await bot.on_command_error(MagicMock(), commands.CommandNotFound('Command "hello" is not found'))
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    with caplog.at_level(logging.DEBUG):
        await bot.on_command_error(MagicMock(), commands.CommandError("real problem"))
    assert [r for r in caplog.records if r.levelno >= logging.ERROR]


# ------------------------------------------------------------------ complete_json (HTTP mocked)
def test_parse_json_object():
    assert ai_client.parse_json_object('{"a": 1}') == {"a": 1}
    assert ai_client.parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert ai_client.parse_json_object('sure! {"actions": []} hope that helps') == {"actions": []}
    assert ai_client.parse_json_object("not json") is None
    assert ai_client.parse_json_object("[1,2]") is None
    assert ai_client.parse_json_object(None) is None


class _Resp:
    def __init__(self, status, data):
        self.status, self._d = status, data

    async def __aenter__(self): return self

    async def __aexit__(self, *a): pass

    async def json(self, content_type=None): return self._d


class _Sess:
    def __init__(self, *resps):
        self.resps, self.bodies = list(resps), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.bodies.append(json)
        return self.resps.pop(0)


async def test_complete_json_ok_and_fallback(monkeypatch):
    monkeypatch.setenv("AI_MODEL", "openai/gpt-oss-120b")
    ok = {"choices": [{"message": {"content": '{"actions": []}'}}]}
    s = _Sess(_Resp(200, ok))
    assert await ai_client.complete_json(s, [{"role": "user", "content": "x"}], system="s") == {"actions": []}
    assert s.bodies[0]["response_format"] == {"type": "json_object"} and s.bodies[0]["reasoning_effort"] == "low"
    s = _Sess(_Resp(400, {}), _Resp(200, ok))  # provider rejects JSON mode -> retry without it
    assert await ai_client.complete_json(s, [], system="s") == {"actions": []}
    assert "response_format" not in s.bodies[1]
    assert await ai_client.complete_json(_Sess(_Resp(500, {})), []) is None
    assert await ai_client.complete_json(_Sess(_Resp(200, {"weird": 1})), []) is None


async def test_rate_limit_falls_back_to_chat(world, monkeypatch):
    w = world
    w.cog.gate.user_cd, w.cog.gate.guild_max = 3, 8
    mock = llm(monkeypatch, ("create_category", {"name": "A"}))
    m = msg(w, w.owner, "make a category A")
    assert await w.cog.handle_message(m, m.content) is True
    m2 = msg(w, w.owner, "make a category B")  # inside the 3s per-user cooldown
    assert await w.cog.handle_message(m2, m2.content) is False
    assert mock.await_count == 1


# ------------------------------------------------------------------ wheel-role setup via Jarvis
def _real_roles_guild(w):
    """Make g.create_role add real-ish mock roles so get_role/g.roles behave."""
    created = []

    async def create_role(**kw):
        r = mk_role(900 + len(created), kw["name"], 2)
        r.mention = f"<@&{r.id}>"
        r.colour = kw.get("colour")
        created.append(r)
        w.g.roles = [*w.g.roles, r]
        return r
    w.g.create_role = AsyncMock(side_effect=create_role)
    return created


@pytest.mark.parametrize("text", ["make the roles for the wheel spin", "make the wheel roles",
                                  "create roles for each wheel rarity", "set up wheel roles"])
async def test_wheel_role_phrasings_create_and_link_all_six(world, monkeypatch, text):
    from lannerbot import wheel as wh
    w = world
    created = _real_roles_guild(w)
    spy = AsyncMock(return_value={"actions": []})
    monkeypatch.setattr(ai_client, "complete_json", spy)
    m = msg(w, w.owner, text)
    assert await w.cog.handle_message(m, text) is True
    spy.assert_not_awaited()                                   # deterministic shortcut: no LLM round-trip
    assert [r.name for r in created] == ["Common", "Uncommon", "Rare", "Epic", "Legendary", "Mythic"]
    assert all(kw["permissions"].value == 0 for _a, kw in w.g.create_role.call_args_list)
    for r, role in zip(wh.RARITIES, created):
        assert wh.role_id(w.env.db, 100, r.key) == role.id
        assert (role.colour.value >> 16, (role.colour.value >> 8) & 255, role.colour.value & 255) == r.color
    out = said(m)
    assert "wheel rarity roles" in out and "made" in out and "linked" in out


async def test_wheel_roles_reuse_existing_and_are_idempotent(world, monkeypatch):
    from lannerbot import wheel as wh
    w = world
    created = _real_roles_guild(w)
    existing = mk_role(700, "epic", 2)
    existing.mention = "<@&700>"
    w.g.roles = [*w.g.roles, existing]
    m = msg(w, w.owner, "make the wheel roles")
    assert await w.cog.handle_message(m, m.content)
    assert [r.name for r in created] == ["Common", "Uncommon", "Rare", "Legendary", "Mythic"]   # epic reused
    assert wh.role_id(w.env.db, 100, "epic") == 700 and "used existing" in said(m)
    # run again: nothing new is created
    w.cog.gate.user_last.clear()
    m2 = msg(w, w.owner, "make the wheel roles")
    assert await w.cog.handle_message(m2, m2.content)
    assert len(created) == 5 and "already set up" in said(m2)


async def test_wheel_roles_custom_names_and_permissions(world, monkeypatch):
    from lannerbot import wheel as wh
    w = world
    created = _real_roles_guild(w)
    llm(monkeypatch, ("setup_wheel_roles", {"mythic": "Degen God", "common": "Lint"}))
    # go through the LLM path by using a phrase the shortcut doesn't catch
    m = msg(w, w.owner, "set up the rarity roles")
    await w.cog.handle_message(m, m.content)
    names = [r.name for r in created]
    assert "Degen God" in names and "Lint" in names


async def test_wheel_roles_bot_lacks_manage_roles(world, monkeypatch):
    w = world
    created = _real_roles_guild(w)
    w.me.guild_permissions = P(send_messages=True)
    m = msg(w, w.owner, "make the wheel roles")
    assert await w.cog.handle_message(m, m.content)
    assert "Manage Roles" in said(m) and not created


async def test_wheel_roles_requester_without_manage_roles_and_unauthorized(world, monkeypatch):
    w = world
    created = _real_roles_guild(w)
    m = msg(w, w.mike, "make the wheel roles")                 # mike: not authorized for Jarvis
    assert await w.cog.handle_message(m, m.content)
    assert not created and ("owner" in said(m))
    from lannerbot import jarvis as jv
    jv.allow_user(w.env.db, 100, w.mike.id, True)                # allowed, but lacks Manage Roles himself
    w.cog.gate.user_last.clear()
    m = msg(w, w.mike, "make the wheel roles")
    assert await w.cog.handle_message(m, m.content)
    assert not created and "Manage Roles" in said(m)


async def test_authorized_admin_looking_but_unknown_gets_help_not_chat_no(world, monkeypatch):
    w = world
    monkeypatch.setattr(ai_client, "complete_json", AsyncMock(return_value={"actions": []}))
    m = msg(w, w.owner, "make the stuff for the thing role")
    assert await w.cog.handle_message(m, m.content) is True
    assert "couldn't tell what you want" in said(m) and "make the wheel roles" in said(m)
    # questions still go to chat
    m = msg(w, w.owner, "what roles do you like to make?")
    assert await w.cog.handle_message(m, m.content) is False
    # unauthorized users still fall through (no help text leaking who can do what)
    m = msg(w, w.mike, "make the stuff for the thing role")
    assert await w.cog.handle_message(m, m.content) is False
