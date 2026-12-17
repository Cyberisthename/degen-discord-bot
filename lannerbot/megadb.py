"""Storage for the Degen Mega Update: Custom Commands 2.0, Crews, Weekly Crew Wars and daily quests.

Every table here is NEW and created with CREATE TABLE IF NOT EXISTS from DB.__init__, so a live database only gains tables:
nothing existing is altered, dropped or overwritten. Helpers take the DB object and run under its lock.
"""
from __future__ import annotations

import random
import re
import time
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS custom_commands(
    guild_id INTEGER, name TEXT, kind TEXT, body TEXT, description TEXT, creator_id INTEGER,
    uses INTEGER NOT NULL DEFAULT 0, cooldown INTEGER NOT NULL DEFAULT 0, created_at REAL, updated_at REAL,
    PRIMARY KEY(guild_id, name));
CREATE TABLE IF NOT EXISTS crews(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT, name_key TEXT, emoji TEXT, color INTEGER,
    owner_id INTEGER, motto TEXT, created_at REAL);
CREATE UNIQUE INDEX IF NOT EXISTS idx_crews_name ON crews(guild_id, name_key);
CREATE TABLE IF NOT EXISTS crew_members(
    guild_id INTEGER, user_id INTEGER, crew_id INTEGER, joined_at REAL, PRIMARY KEY(guild_id, user_id));
CREATE INDEX IF NOT EXISTS idx_crew_members_crew ON crew_members(guild_id, crew_id);
CREATE TABLE IF NOT EXISTS crew_points(
    guild_id INTEGER, crew_id INTEGER, week TEXT, user_id INTEGER, points INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(guild_id, crew_id, week, user_id));
CREATE TABLE IF NOT EXISTS daily_quests(
    guild_id INTEGER, user_id INTEGER, day TEXT, quest TEXT, progress INTEGER NOT NULL DEFAULT 0, goal INTEGER NOT NULL DEFAULT 1,
    done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(guild_id, user_id, day, quest));
"""

CC_GUILD_CAP = 150
CC_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
CREW_GUILD_CAP = 30
CREW_MAX_MEMBERS = 50
QUEST_COINS = 75
QUEST_POINTS = 25
ALL_DONE_BONUS = 100
ACTIVITY_DAILY_CAP = 40      # crew war points a member can earn per day just from playing / using AI


def ensure(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def _lock(db):
    return object.__getattribute__(db, "_lock")


def _q(db, sql, params=(), one=False):
    with _lock(db):
        cur = db.conn.execute(sql, params)
        return cur.fetchone() if one else cur.fetchall()


def _w(db, sql, params=()):
    with _lock(db):
        cur = db.conn.execute(sql, params)
        db.conn.commit()
        return cur


def _tz():
    try:
        from .util import TZ
        return TZ
    except Exception:  # pragma: no cover
        return None


def day_key(now=None):
    dt = datetime.fromtimestamp(now if now is not None else time.time(), _tz())
    return dt.strftime("%Y-%m-%d")


def week_key(now=None):
    dt = datetime.fromtimestamp(now if now is not None else time.time(), _tz())
    y, w, _d = dt.isocalendar()
    return f"{y}-W{w:02d}"


# ---------------------------------------------------------------- custom commands
def cc_valid_name(name):
    return bool(CC_NAME_RE.match(str(name or "")))


def cc_get(db, g, name):
    r = _q(db, "SELECT * FROM custom_commands WHERE guild_id=? AND name=?", (g, str(name).lower()), one=True)
    return dict(r) if r else None


def cc_count(db, g):
    return _q(db, "SELECT COUNT(*) FROM custom_commands WHERE guild_id=?", (g,), one=True)[0]


def cc_create(db, g, name, kind, body, description, creator_id, cooldown=0, now=None):
    """False when the name is taken or the server is at its cap."""
    now = now or time.time()
    if cc_get(db, g, name) is not None or cc_count(db, g) >= CC_GUILD_CAP:
        return False
    _w(db, "INSERT INTO custom_commands(guild_id,name,kind,body,description,creator_id,uses,cooldown,created_at,updated_at) "
           "VALUES(?,?,?,?,?,?,0,?,?,?)", (g, str(name).lower(), kind, body, description or "", creator_id, int(cooldown or 0), now, now))
    return True


def cc_update(db, g, name, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("body", "description", "cooldown", "kind") and v is not None}
    if not allowed:
        return False
    sets = ", ".join(f"{k}=?" for k in allowed) + ", updated_at=?"
    cur = _w(db, f"UPDATE custom_commands SET {sets} WHERE guild_id=? AND name=?",
             (*allowed.values(), time.time(), g, str(name).lower()))
    return cur.rowcount > 0


def cc_delete(db, g, name):
    return _w(db, "DELETE FROM custom_commands WHERE guild_id=? AND name=?", (g, str(name).lower())).rowcount > 0


def cc_list(db, g, limit=200):
    return [dict(r) for r in _q(db, "SELECT * FROM custom_commands WHERE guild_id=? ORDER BY name LIMIT ?", (g, limit))]


def cc_top(db, g, limit=10):
    return [dict(r) for r in _q(db, "SELECT * FROM custom_commands WHERE guild_id=? ORDER BY uses DESC, name LIMIT ?", (g, limit))]


def cc_use(db, g, name):
    _w(db, "UPDATE custom_commands SET uses=uses+1 WHERE guild_id=? AND name=?", (g, str(name).lower()))
    r = _q(db, "SELECT uses FROM custom_commands WHERE guild_id=? AND name=?", (g, str(name).lower()), one=True)
    return r[0] if r else 0


# ---------------------------------------------------------------- crews
def name_key(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


def crew_create(db, g, name, emoji, color, owner_id, now=None):
    """Returns the new crew id, or None if the name is taken / server is full / owner already in a crew."""
    if crew_of(db, g, owner_id) is not None:
        return None
    if _q(db, "SELECT COUNT(*) FROM crews WHERE guild_id=?", (g,), one=True)[0] >= CREW_GUILD_CAP:
        return None
    if crew_by_name(db, g, name) is not None:
        return None
    now = now or time.time()
    cur = _w(db, "INSERT INTO crews(guild_id,name,name_key,emoji,color,owner_id,motto,created_at) VALUES(?,?,?,?,?,?,?,?)",
             (g, name, name_key(name), emoji, int(color), owner_id, "", now))
    cid = cur.lastrowid
    _w(db, "INSERT OR REPLACE INTO crew_members VALUES(?,?,?,?)", (g, owner_id, cid, now))
    return cid


def crew_get(db, g, cid):
    r = _q(db, "SELECT * FROM crews WHERE guild_id=? AND id=?", (g, cid), one=True)
    return dict(r) if r else None


def crew_by_name(db, g, name):
    r = _q(db, "SELECT * FROM crews WHERE guild_id=? AND name_key=?", (g, name_key(name)), one=True)
    return dict(r) if r else None


def crew_list(db, g):
    return [dict(r) for r in _q(db, "SELECT * FROM crews WHERE guild_id=? ORDER BY id", (g,))]


def crew_of(db, g, u):
    r = _q(db, "SELECT c.* FROM crew_members m JOIN crews c ON c.id=m.crew_id WHERE m.guild_id=? AND m.user_id=?", (g, u), one=True)
    return dict(r) if r else None


def crew_members(db, g, cid):
    return [r[0] for r in _q(db, "SELECT user_id FROM crew_members WHERE guild_id=? AND crew_id=? ORDER BY joined_at", (g, cid))]


def crew_join(db, g, u, cid, now=None):
    """'ok', 'already' (in a crew), 'full' or 'missing'."""
    if crew_get(db, g, cid) is None:
        return "missing"
    if crew_of(db, g, u) is not None:
        return "already"
    if len(crew_members(db, g, cid)) >= CREW_MAX_MEMBERS:
        return "full"
    _w(db, "INSERT OR REPLACE INTO crew_members VALUES(?,?,?,?)", (g, u, cid, now or time.time()))
    return "ok"


def crew_leave(db, g, u):
    """Leave your crew. Returns (crew, outcome) with outcome 'left', 'passed' (ownership moved on) or 'disbanded'; (None, None) if not in one."""
    crew = crew_of(db, g, u)
    if crew is None:
        return None, None
    _w(db, "DELETE FROM crew_members WHERE guild_id=? AND user_id=?", (g, u))
    rest = crew_members(db, g, crew["id"])
    if not rest:
        _w(db, "DELETE FROM crews WHERE guild_id=? AND id=?", (g, crew["id"]))
        return crew, "disbanded"
    if crew["owner_id"] == u:
        _w(db, "UPDATE crews SET owner_id=? WHERE guild_id=? AND id=?", (rest[0], g, crew["id"]))
        return crew, "passed"
    return crew, "left"


def crew_add_points(db, g, u, points, now=None):
    """Credit war points to the user's crew for this week. Returns the crew id, or None if they're crewless."""
    crew = crew_of(db, g, u)
    if crew is None or not points:
        return None
    wk = week_key(now)
    _w(db, "INSERT INTO crew_points VALUES(?,?,?,?,?) ON CONFLICT(guild_id,crew_id,week,user_id) DO UPDATE SET points=points+excluded.points",
       (g, crew["id"], wk, u, int(points)))
    return crew["id"]


def crew_week_points(db, g, cid, week=None):
    r = _q(db, "SELECT COALESCE(SUM(points),0) FROM crew_points WHERE guild_id=? AND crew_id=? AND week=?", (g, cid, week or week_key()), one=True)
    return int(r[0])


def crew_total_points(db, g, cid):
    return int(_q(db, "SELECT COALESCE(SUM(points),0) FROM crew_points WHERE guild_id=? AND crew_id=?", (g, cid), one=True)[0])


def war_standings(db, g, week=None):
    """[(crew dict, points)] sorted best first, crews with 0 points included."""
    wk = week or week_key()
    pts = {r[0]: int(r[1]) for r in _q(db, "SELECT crew_id, SUM(points) FROM crew_points WHERE guild_id=? AND week=? GROUP BY crew_id", (g, wk))}
    rows = [(c, pts.get(c["id"], 0)) for c in crew_list(db, g)]
    rows.sort(key=lambda x: (-x[1], x[0]["id"]))
    return rows


def crew_mvps(db, g, cid, week=None, limit=3):
    return [(r[0], int(r[1])) for r in _q(db, "SELECT user_id, points FROM crew_points WHERE guild_id=? AND crew_id=? AND week=? "
                                             "ORDER BY points DESC LIMIT ?", (g, cid, week or week_key(), limit))]


def crew_rank(db, g, cid, week=None):
    for i, (c, _p) in enumerate(war_standings(db, g, week), 1):
        if c["id"] == cid:
            return i
    return None


# ---------------------------------------------------------------- daily quests
# key: (label, goal, emoji)
QUESTS = {
    "custom": ("Run custom commands", 2, "🛠️"),
    "ai": ("Use Degen's AI commands", 2, "🧠"),
    "game": ("Play games / duels", 3, "🎮"),
    "vote": ("Vote in a roast battle", 1, "🗳️"),
    "money": ("Grind coins (/work, /daily, /crime, /beg)", 2, "💸"),
    "social": ("Stir up drama (court, trial, ship, rate, confess)", 1, "🍿"),
}
ACTIVITY_KEY = "_activity"


def quests_for(db, g, u, day=None):
    """The user's 3 quests today (created on first look). [dict(quest, label, emoji, progress, goal, done)]"""
    day = day or day_key()
    rows = _q(db, "SELECT quest, progress, goal, done FROM daily_quests WHERE guild_id=? AND user_id=? AND day=? AND quest!=?",
              (g, u, day, ACTIVITY_KEY))
    if not rows:
        rng = random.Random(f"{g}:{u}:{day}")
        picks = rng.sample(sorted(QUESTS), 3)
        for q in picks:
            _w(db, "INSERT OR IGNORE INTO daily_quests VALUES(?,?,?,?,0,?,0)", (g, u, day, q, QUESTS[q][1]))
        rows = _q(db, "SELECT quest, progress, goal, done FROM daily_quests WHERE guild_id=? AND user_id=? AND day=? AND quest!=?",
                  (g, u, day, ACTIVITY_KEY))
    out = []
    for r in rows:
        label, _goal, emoji = QUESTS.get(r[0], (r[0], r[2], "⭐"))
        out.append({"quest": r[0], "label": label, "emoji": emoji, "progress": int(r[1]), "goal": int(r[2]), "done": bool(r[3])})
    return out


def quest_progress(db, g, u, kind, n=1, now=None):
    """Advance a quest kind for the user. Pays coins + crew war points for each quest it completes.
    Returns a list of finished quest dicts (plus {'quest': 'all'} when the 3rd one completes)."""
    if kind not in QUESTS:
        return []
    day = day_key(now)
    quests = quests_for(db, g, u, day)
    done = []
    for q in quests:
        if q["quest"] != kind or q["done"]:
            continue
        prog = min(q["goal"], q["progress"] + n)
        fin = prog >= q["goal"]
        _w(db, "UPDATE daily_quests SET progress=?, done=? WHERE guild_id=? AND user_id=? AND day=? AND quest=?",
           (prog, 1 if fin else 0, g, u, day, kind))
        if fin:
            db.credit(g, u, QUEST_COINS)
            crew_add_points(db, g, u, QUEST_POINTS, now)
            done.append(dict(q, progress=prog, done=True))
    if done and all(x["done"] for x in quests_for(db, g, u, day)):
        db.credit(g, u, ALL_DONE_BONUS)
        crew_add_points(db, g, u, QUEST_POINTS, now)
        done.append({"quest": "all", "label": "All 3 quests", "emoji": "🏆", "progress": 3, "goal": 3, "done": True})
    return done


def activity_points(db, g, u, n=1, now=None):
    """Small crew war points for normal play, capped per user per day. Returns points actually credited."""
    if crew_of(db, g, u) is None:
        return 0
    day = day_key(now)
    r = _q(db, "SELECT progress FROM daily_quests WHERE guild_id=? AND user_id=? AND day=? AND quest=?", (g, u, day, ACTIVITY_KEY), one=True)
    used = int(r[0]) if r else 0
    give = max(0, min(n, ACTIVITY_DAILY_CAP - used))
    if give <= 0:
        return 0
    _w(db, "INSERT INTO daily_quests VALUES(?,?,?,?,?,?,0) ON CONFLICT(guild_id,user_id,day,quest) DO UPDATE SET progress=progress+?",
       (g, u, day, ACTIVITY_KEY, give, ACTIVITY_DAILY_CAP, give))
    crew_add_points(db, g, u, give, now)
    return give
