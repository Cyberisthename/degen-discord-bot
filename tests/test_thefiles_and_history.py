"""Full-server chat history scanner + /thefiles: schema migration, dedupe, backfill resume, privacy filters, verbatim quotes."""
import sqlite3
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from lannerbot import recall, featuredb as fdb, personality as P
from lannerbot.db import DB


@pytest.fixture
def db():
    d = DB(":memory:")
    yield d
    d.conn.close()
from lannerbot.cogs import thefiles as TF
from tests.test_cogs import env, make_interaction, sent_text, member  # noqa: F401

G = 100


def _rec(db, text, author=2, name="Bob", ch=7, g=G, mid=None, ts=None, cname="general"):
    return recall.record_message(db, g, ch, author, name, text, ts if ts is not None else time.time(), message_id=mid,
                                 channel_name=cname)


class Hist:
    """Fake channel.history(**kw) honouring before/after/limit/oldest_first over a newest-first message list."""
    def __init__(self, msgs, calls):
        self.msgs, self.calls = msgs, calls

    def __call__(self, limit=None, before=None, after=None, oldest_first=False, **kw):
        self.calls.append({"limit": limit, "before": getattr(before, "id", None), "after": getattr(after, "id", None)})
        ms = list(self.msgs)
        if before is not None:
            ms = [m for m in ms if m.id < before.id]
        if after is not None:
            ms = [m for m in ms if m.id > after.id]
        ms.sort(key=lambda m: m.id, reverse=not oldest_first)
        if limit is not None:
            ms = ms[:limit]

        async def gen():
            for m in ms:
                yield m
        return gen()


def hmsg(mid, author, content, ts=None):
    return NS(id=mid, author=author, content=content, mentions=[], attachments=[], stickers=[], webhook_id=None,
              created_at=datetime.fromtimestamp(ts or (1_700_000_000 + mid), tz=timezone.utc))


def chan(cid, guild, msgs, calls=None, name=None, view=True, hist=True):
    c = NS(id=cid, guild=guild, name=name or f"chan{cid}")
    c.history = Hist(msgs, calls if calls is not None else [])
    c.is_nsfw = lambda: False
    c.permissions_for = lambda m: NS(view_channel=view, read_messages=view, read_message_history=hist)
    return c


def guild_for(channels, gid=G):
    g = NS(id=gid, text_channels=channels, threads=[], channels=list(channels), me=None, members={})
    g.get_channel = lambda i: next((c for c in channels if c.id == i), None)
    g.get_member = lambda i: g.members.get(i)
    return g


# ---------------------------------------------------------------- limits
def _check_group(g, path):
    assert len(g.commands) <= 25, (path, len(g.commands))
    for c in g.commands:
        if isinstance(c, discord.app_commands.Group):
            _check_group(c, path + " " + c.name)


async def test_command_tree_limits(env):
    tree = env.bot.tree
    slash = tree.get_commands(type=discord.AppCommandType.chat_input)
    assert len(slash) == 94 and len(slash) <= 100
    assert tree.get_command("thefiles") is not None
    ai = tree.get_command("ai")
    assert len(ai.commands) == 25
    memg = tree.get_command("memory")
    assert memg.get_command("backfill") is not None and len(memg.commands) <= 25
    for c in slash:
        if isinstance(c, discord.app_commands.Group):
            _check_group(c, c.name)
        d = c.to_dict(tree)
        assert len(d.get("description", "x")) <= 100


# ---------------------------------------------------------------- schema
def test_additive_migration_on_old_db(tmp_path):
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE chat_log(id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER,
        author_id INTEGER, author_name TEXT, content TEXT, created_at REAL);
        INSERT INTO chat_log(guild_id,channel_id,author_id,author_name,content,created_at) VALUES(100,7,2,'Bob','old pizza message',1);""")
    con.commit()
    con.close()
    db = DB(path)
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(chat_log)")}
    assert {"message_id", "channel_name"} <= cols
    assert db.conn.execute("SELECT COUNT(*) FROM chat_log").fetchone()[0] == 1          # nothing dropped
    tabs = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "chat_backfill_state" in tabs
    idx = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_chat_log_msgid", "idx_chat_log_user_ts"} <= idx
    recall.ensure(db.conn)                                                            # idempotent
    db.conn.close()


def test_dedupe_by_message_id_and_legacy_rows(db):
    assert _rec(db, "legacy line about pizza", mid=None, ts=1000.0)
    assert not _rec(db, "legacy line about pizza", mid=555, ts=1001.0)                  # matched to legacy copy
    assert db.conn.execute("SELECT message_id FROM chat_log").fetchone()[0] == 555
    assert not _rec(db, "legacy line about pizza", mid=555, ts=1001.0)                  # exact duplicate ignored
    assert _rec(db, "another fresh line here", mid=556)
    assert recall.count(db, G) == 2


def test_high_archive_cap_default_and_time_based_prune(db, monkeypatch):
    assert recall.GUILD_KEEP == 100000
    now = time.time()
    _rec(db, "newest live message here", ts=now, mid=900)
    for n in range(5):                                                                # backfill inserts OLD messages later
        _rec(db, f"ancient history line {n}", ts=now - 86400 * 300 + n, mid=10 + n)
    assert recall.prune(db, G, keep=3) == 3
    left = [r[0] for r in db.conn.execute("SELECT content FROM chat_log ORDER BY created_at")]
    assert "newest live message here" in left and len(left) == 3


# ---------------------------------------------------------------- backfill
async def test_backfill_channel_resume_and_filters(db):
    bob, alice, botu = member(2, "Bob"), member(3, "Alice"), NS(id=50, display_name="Bot", bot=True)
    fdb.set_opt_out(db, G, 3, True)
    msgs = [hmsg(10, bob, "the oldest bob message about pizza"),
            hmsg(11, alice, "alice opted out so skip me please"),
            hmsg(12, botu, "bot says hello everyone"),
            hmsg(13, bob, "call me at 555-123-4567 tonight ok"),
            hmsg(14, bob, "my email is bob@example.com for real"),
            hmsg(15, bob, "middle bob message about games lol"),
            hmsg(16, bob, "newest bob message right here")]
    guild = guild_for([])
    calls = []
    ch = chan(7, guild, msgs, calls)
    guild.text_channels = [ch]
    r1 = await recall.backfill_channel(db, ch, max_messages=3, pause_every=0)
    assert not r1["completed"] and r1["seen"] == 3
    st = recall.get_state(db, G, 7)
    assert st["oldest_msg_id"] == 14 and st["newest_msg_id"] == 16 and not st["completed"]
    r2 = await recall.backfill_channel(db, ch, pause_every=0)
    assert r2["completed"] and calls[-1]["before"] == 14                                 # resumed from oldest
    assert recall.get_state(db, G, 7)["completed"]
    rows = [r[0] for r in db.conn.execute("SELECT content FROM chat_log ORDER BY message_id")]
    assert rows == ["the oldest bob message about pizza", "middle bob message about games lol", "newest bob message right here"]
    assert db.conn.execute("SELECT COUNT(*) FROM chat_log WHERE message_id IS NULL").fetchone()[0] == 0
    # completed: catch-up only fetches newer than newest
    msgs.insert(0, hmsg(20, bob, "a brand new message after downtime"))
    r3 = await recall.backfill_channel(db, ch, pause_every=0)
    assert calls[-1]["after"] == 16 and r3["stored"] == 1
    assert recall.count(db, G) == 4


async def test_backfill_guild_lock_and_forbidden(db):
    bob = member(2, "Bob")
    guild = guild_for([])
    a = chan(7, guild, [hmsg(1, bob, "hello from channel seven")])
    b = chan(8, guild, [hmsg(2, bob, "hello from channel eight")])

    def boom(**kw):
        raise discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "nope")
    b.history = boom
    guild.text_channels = [a, b]
    res = await recall.backfill_guild(db, guild, channel_pause=0)
    assert res["channels"] == 2 and res["stored"] == 1
    done, total, n = recall.guild_progress(db, guild)
    assert done == 2 and total == 2 and n == 1


# ---------------------------------------------------------------- permissions
def test_channel_permission_filtering():
    ok_ch = NS(id=1, permissions_for=lambda m: NS(view_channel=True, read_message_history=True), is_nsfw=lambda: False)
    no_view = NS(id=2, permissions_for=lambda m: NS(view_channel=False, read_message_history=True), is_nsfw=lambda: False)
    no_hist = NS(id=3, permissions_for=lambda m: NS(view_channel=True, read_message_history=False), is_nsfw=lambda: False)
    guild = NS(channels=[ok_ch, no_view, no_hist], threads=[])
    assert recall.readable_channel_ids(guild, NS(id=1)) == {1}


def test_full_history_only_allowed_channels_and_mix(db):
    now = time.time()
    _rec(db, "recent boring line from bob", ch=7, mid=1, ts=now)
    _rec(db, "I SWEAR I'M GOING TO FIGHT THE WHOLE SCHOOL!!! this is crazy", ch=8, mid=2, ts=now - 86400 * 90)
    _rec(db, "secret private channel confession about my crush bruh", ch=99, mid=3, ts=now - 100)
    h = recall.get_user_full_history(db, G, 2, allowed_channel_ids={7, 8})
    texts = [r["content"] for r in h["mix"]]
    assert h["total"] == 2 and h["channels"] == 2
    assert any("FIGHT THE WHOLE SCHOOL" in t for t in texts) and not any("private channel" in t for t in texts)
    assert h["wildest"][0]["message_id"] == 2
    fdb.set_opt_out(db, G, 2, True)
    assert recall.get_user_full_history(db, G, 2, allowed_channel_ids={7, 8})["total"] == 0


def test_chaos_score_filters():
    assert recall.chaos_score("ok") == 0 and recall.chaos_score("lol") == 0 and recall.chaos_score("[link]") == 0
    assert recall.chaos_score("I SWEAR I'M GOING TO FIGHT THE PRINCIPAL!!! why") > recall.chaos_score("the weather is nice today friends")


# ---------------------------------------------------------------- /thefiles
WILD = ["I SWEAR I'M GOING TO FIGHT THE PRINCIPAL!!! why would he confiscate my sandwich",
        "i literally confessed my crush to the whole class and got rejected bruh",
        "I ATE AN ENTIRE JAR OF PICKLES AT 3AM AND REGRET NOTHING!!!",
        "my mom found my search history and now I'm legally a ghost",
        "who decided homework exists?? I want to fight whoever invented math",
        "I got banned from the cafeteria for starting a food fight lmao",
        "I accidentally called my teacher mom and then said I love you",
        "I'M NEVER PLAYING VALORANT WITH YOU AGAIN YOU ABSOLUTE MENACE!!",
        "I hid inside the vending machine and the janitor found me sleeping"]


def seed(db, author=2, ch=7, base=1000):
    now = time.time()
    for n, t in enumerate(WILD):
        _rec(db, t, author=author, ch=ch, mid=base + n, ts=now - 86400 * (100 - n))
    _rec(db, "ok", author=author, ch=ch, mid=base + 50)
    _rec(db, "lol", author=author, ch=ch, mid=base + 51)


def setup_guild(env, view_private=False):
    g = env.guild
    pub = chan(7, g, [])
    priv = chan(99, g, [], view=view_private)
    g.channels = [pub, priv]
    g.text_channels = [pub, priv]
    g.threads = []
    g.me = None
    g.owner_id = 1
    return g


def embed_of(i):
    for call in i.followup.send.call_args_list:
        e = call.kwargs.get("embed")
        if e is not None:
            return e, call.kwargs
    return None, {}


async def run_files(env, who, target, topic=""):
    cmd = env.bot.tree.get_command("thefiles")
    i = make_interaction(env.guild, who)
    i.channel_id = 7
    assert await cmd.binding.interaction_check(i)
    await cmd.callback(cmd.binding, i, target=target, topic=topic)
    return i


async def test_thefiles_verbatim_with_jump_links(env, monkeypatch):
    setup_guild(env)
    seed(env.db)
    _rec(env.db, "SECRET STAFF CHANNEL I STOLE THE PRINCIPAL'S KEYS AND HID THEM!!!", ch=99, mid=5000)
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value={"picks": [
        {"i": 2, "comment": "Certified menace behavior."}, {"i": 1, "comment": "The sandwich was innocent."},
        {"i": 99, "comment": "bad index"}, {"i": 2, "comment": "dup"}]}))
    i = await run_files(env, env.a, env.b)
    i.response.defer.assert_awaited()
    e, kw = embed_of(i)
    assert e is not None and "THE FILES" in e.title and "Bob" in e.title
    stored = {r[0] for r in env.db.conn.execute("SELECT content FROM chat_log WHERE author_id=2")}
    quoted = [line[3:-1] for line in e.description.split("\n") if line.startswith('> "')]
    quoted = [q.replace("\\", "") for q in quoted]
    assert len(quoted) >= 5
    for q in quoted:
        assert any(q == discord.utils.escape_markdown(s) or q == s for s in stored), q      # verbatim only
    assert "SECRET STAFF" not in e.description                                            # private channel hidden from runner
    assert "https://discord.com/channels/100/7/" in e.description and "general" in e.description
    assert "Certified menace behavior." in e.description
    assert "Scanned" in e.footer.text and "across" in e.footer.text and "Archive:" in e.footer.text
    assert "view" in kw and type(kw["view"]).__name__ == "FilesView"


async def test_thefiles_ai_down_falls_back_and_dig_deeper(env, monkeypatch):
    setup_guild(env)
    seed(env.db)
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value=None))
    i = await run_files(env, env.a, env.b)
    e, kw = embed_of(i)
    view = kw["view"]
    first = set(view.shown)
    assert len(first) == TF.PAGE
    click = make_interaction(env.guild, env.b)          # anyone can click
    click.response.defer = AsyncMock()
    click.edit_original_response = AsyncMock()
    await view.deeper.callback(click)
    e2 = click.edit_original_response.call_args.kwargs["embed"]
    second = set(view.shown) - first
    assert second and not (second & first) and "page 2" in e2.title
    assert len(view.shown) == len(WILD)
    click2 = make_interaction(env.guild, env.a)
    click2.response.defer = AsyncMock()
    click2.edit_original_response = AsyncMock()
    await view.deeper.callback(click2)
    assert "bottom of" in sent_text(click2) and view.deeper.disabled


async def test_thefiles_guards_and_empty(env, monkeypatch):
    setup_guild(env)
    monkeypatch.setattr(P, "gen_json", AsyncMock(return_value=None))
    bot_member = NS(id=77, display_name="OtherBot", bot=True)
    i = await run_files(env, env.a, bot_member)
    assert "Bots" in sent_text(i)
    fdb.set_opt_out(env.db, G, 2, True)
    i = await run_files(env, env.a, env.b)
    assert "opted out" in sent_text(i)
    fdb.set_opt_out(env.db, G, 2, False)
    i = await run_files(env, env.a, env.b)
    e, _ = embed_of(i)
    assert "No quotable chaos" in e.description


async def test_ai_suite_uses_old_archived_history(env, monkeypatch):
    setup_guild(env)
    old = "I SWEAR I ATE THE WHOLE WEDDING CAKE AND BLAMED THE DOG!!!"
    _rec(env.db, old, ch=7, mid=4242, ts=time.time() - 86400 * 200)
    for n in range(40):
        _rec(env.db, f"ordinary recent bob message number {n}", ch=7, mid=6000 + n, ts=time.time() - n)
    prompts = []

    async def fake_json(bot, system, prompt, max_tokens=450, temperature=0.8, timeout=22):
        prompts.append(prompt)
        return {"title": "x", "body": "y", "fields": [], "verdict": "z"}
    monkeypatch.setattr(P, "gen_json", fake_json)
    monkeypatch.setattr(env.bot.get_cog("AI").gate, "allow", lambda g, u, now=None: (True, 0, None))
    cmd = env.bot.tree.get_command("ai").get_command("expose")
    i = make_interaction(env.guild, env.a)
    i.channel_id = 7

    async def empty(*a, **k):
        if False:
            yield None
    i.channel.history = empty
    await cmd.callback(cmd.binding, i, user=env.b)
    assert prompts and old in prompts[-1]


async def test_memory_backfill_permissions(env):
    setup_guild(env)
    cmd = env.bot.tree.get_command("memory").get_command("backfill")
    env.b.guild_permissions = NS(manage_guild=False, administrator=False)
    i = make_interaction(env.guild, env.b)
    await cmd.callback(cmd.binding, i, action=None)
    assert "Only mods" in sent_text(i)
    env.a.guild_permissions = NS(manage_guild=True, administrator=False)
    i = make_interaction(env.guild, env.a)
    await cmd.callback(cmd.binding, i, action=None)
    assert "Channels fully scanned" in sent_text(i)
