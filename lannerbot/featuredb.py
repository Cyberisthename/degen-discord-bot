"""Storage for the JARVIS personality suite: privacy opt-outs, reaction channels, server lore, Degen Court 2.0 case history,
the judge's reputation, Degen News Network items, scenario sessions and NPC lines.

Every table here is NEW and created with CREATE TABLE IF NOT EXISTS from DB.__init__, so a live database only gains tables:
nothing existing is altered, dropped or overwritten. Helpers take the DB object and run under its lock.
"""
from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS privacy_optout(
    guild_id INTEGER, user_id INTEGER, ts REAL, PRIMARY KEY(guild_id, user_id));
CREATE TABLE IF NOT EXISTS react_channels(
    guild_id INTEGER, channel_id INTEGER, enabled_by INTEGER, ts REAL, PRIMARY KEY(guild_id, channel_id));
CREATE TABLE IF NOT EXISTS lore_entries(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, kind TEXT, text TEXT, source TEXT,
    author_id INTEGER, ts REAL);
CREATE INDEX IF NOT EXISTS idx_lore_entries_guild ON lore_entries(guild_id, ts);
CREATE TABLE IF NOT EXISTS court_cases(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER,
    plaintiff_id INTEGER, plaintiff_name TEXT, defendant_id INTEGER, defendant_name TEXT,
    charge TEXT, kind TEXT, evidence TEXT NOT NULL DEFAULT '[]', verdict TEXT, custom_verdict TEXT,
    sentence TEXT, fine INTEGER NOT NULL DEFAULT 0, title TEXT, judge_comment TEXT, votes TEXT,
    status TEXT, appeal_of INTEGER, appealed INTEGER NOT NULL DEFAULT 0, opened_ts REAL, closed_ts REAL);
CREATE INDEX IF NOT EXISTS idx_court_cases_def ON court_cases(guild_id, defendant_id);
CREATE TABLE IF NOT EXISTS court_titles(
    guild_id INTEGER, user_id INTEGER, title TEXT, case_id INTEGER, expires_ts REAL, PRIMARY KEY(guild_id, user_id));
CREATE TABLE IF NOT EXISTS court_roles(
    guild_id INTEGER, user_id INTEGER, role_id INTEGER, case_id INTEGER, expires_ts REAL,
    PRIMARY KEY(guild_id, user_id, role_id));
CREATE TABLE IF NOT EXISTS judge_profile(
    guild_id INTEGER PRIMARY KEY, cases_heard INTEGER NOT NULL DEFAULT 0, guilty INTEGER NOT NULL DEFAULT 0,
    not_guilty INTEGER NOT NULL DEFAULT 0, mistrials INTEGER NOT NULL DEFAULT 0, custom INTEGER NOT NULL DEFAULT 0,
    overturned INTEGER NOT NULL DEFAULT 0, reputation TEXT, updated_ts REAL);
CREATE TABLE IF NOT EXISTS news_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, kind TEXT, text TEXT, user_id INTEGER, ts REAL);
CREATE INDEX IF NOT EXISTS idx_news_items_guild ON news_items(guild_id, ts);
CREATE TABLE IF NOT EXISTS story_sessions(
    guild_id INTEGER, channel_id INTEGER, kind TEXT, premise TEXT, log TEXT NOT NULL DEFAULT '[]',
    started_by INTEGER, active INTEGER NOT NULL DEFAULT 1, ts REAL, PRIMARY KEY(guild_id, channel_id));
CREATE TABLE IF NOT EXISTS npc_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, npc TEXT, line TEXT, ts REAL);
"""

LORE_GUILD_CAP = 300      # lore entries kept per server (oldest automatic ones are dropped first)
NEWS_GUILD_CAP = 200
NPC_KEEP = 12             # lines remembered per NPC per server
STORY_LOG_KEEP = 14       # scenario turns kept


def ensure(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def _lock(db):
    return object.__getattribute__(db, "_lock")


def _q(db, sql, params=(), commit=False, one=False):
    with _lock(db):
        cur = db.conn.execute(sql, params)
        rows = cur.fetchone() if one else cur.fetchall()
        if commit:
            db.conn.commit()
        return rows if not commit else (rows, cur)


def _w(db, sql, params=()):
    with _lock(db):
        cur = db.conn.execute(sql, params)
        db.conn.commit()
        return cur


# ---------------------------------------------------------------- privacy
def is_opted_out(db, g, u):
    try:
        return _q(db, "SELECT 1 FROM privacy_optout WHERE guild_id=? AND user_id=?", (g, u), one=True) is not None
    except Exception:
        return False


def set_opt_out(db, g, u, out=True):
    if out:
        _w(db, "INSERT OR REPLACE INTO privacy_optout VALUES(?,?,?)", (g, u, time.time()))
    else:
        _w(db, "DELETE FROM privacy_optout WHERE guild_id=? AND user_id=?", (g, u))


def opted_out_ids(db, g):
    try:
        return {r[0] for r in _q(db, "SELECT user_id FROM privacy_optout WHERE guild_id=?", (g,))}
    except Exception:
        return set()


def lore_learning_on(db, g):
    try:
        return db.get_setting(g, "lore_learning", "1") == "1"
    except Exception:
        return True


def set_lore_learning(db, g, on):
    db.set_setting(g, "lore_learning", "1" if on else "0")


# ---------------------------------------------------------------- AI reactions (opt-in per channel, default off)
def react_channels(db, g):
    try:
        return {r[0] for r in _q(db, "SELECT channel_id FROM react_channels WHERE guild_id=?", (g,))}
    except Exception:
        return set()


def set_react(db, g, channel_id, on, by=None):
    if on:
        _w(db, "INSERT OR REPLACE INTO react_channels VALUES(?,?,?,?)", (g, channel_id, by, time.time()))
    else:
        _w(db, "DELETE FROM react_channels WHERE guild_id=? AND channel_id=?", (g, channel_id))


# ---------------------------------------------------------------- lore
def lore_add(db, g, kind, text, source="auto", author_id=None, now=None):
    """Store one lore entry (deduped, case-insensitive). Returns the new id or None."""
    text = " ".join((text or "").split())
    if not text:
        return None
    if _q(db, "SELECT 1 FROM lore_entries WHERE guild_id=? AND lower(text)=lower(?)", (g, text), one=True):
        return None
    cur = _w(db, "INSERT INTO lore_entries(guild_id,kind,text,source,author_id,ts) VALUES(?,?,?,?,?,?)",
             (g, (kind or "lore")[:20], text, source, author_id, time.time() if now is None else now))
    over = _q(db, "SELECT COUNT(*) FROM lore_entries WHERE guild_id=?", (g,), one=True)[0] - LORE_GUILD_CAP
    if over > 0:
        _w(db, "DELETE FROM lore_entries WHERE id IN (SELECT id FROM lore_entries WHERE guild_id=? "
               "ORDER BY (source='manual'), ts, id LIMIT ?)", (g, over))
    return cur.lastrowid


def lore_list(db, g, limit=50, offset=0):
    return [dict(r) for r in _q(db, "SELECT * FROM lore_entries WHERE guild_id=? ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                                (g, limit, offset))]


def lore_search(db, g, query, limit=15):
    words = [w for w in (query or "").lower().split() if len(w) > 1][:6]
    if not words:
        return lore_list(db, g, limit)
    cond = " AND ".join("lower(text) LIKE ?" for _ in words)
    return [dict(r) for r in _q(db, f"SELECT * FROM lore_entries WHERE guild_id=? AND {cond} ORDER BY ts DESC LIMIT ?",
                                (g, *[f"%{w}%" for w in words], limit))]


def lore_delete(db, g, lore_id):
    return _w(db, "DELETE FROM lore_entries WHERE guild_id=? AND id=?", (g, lore_id)).rowcount > 0


def lore_get(db, g, lore_id):
    r = _q(db, "SELECT * FROM lore_entries WHERE guild_id=? AND id=?", (g, lore_id), one=True)
    return dict(r) if r else None


def lore_wipe(db, g):
    return _w(db, "DELETE FROM lore_entries WHERE guild_id=?", (g,)).rowcount


def lore_by_author(db, g, u):
    return [dict(r) for r in _q(db, "SELECT * FROM lore_entries WHERE guild_id=? AND author_id=? ORDER BY ts", (g, u))]


# ---------------------------------------------------------------- court cases
def case_open(db, g, channel_id, plaintiff, defendant, charge, kind="trial", appeal_of=None):
    cur = _w(db, "INSERT INTO court_cases(guild_id,channel_id,plaintiff_id,plaintiff_name,defendant_id,defendant_name,charge,kind,"
                 "status,appeal_of,opened_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
             (g, channel_id, plaintiff[0], plaintiff[1], defendant[0], defendant[1], charge, kind, "open", appeal_of, time.time()))
    return cur.lastrowid


def case_get(db, g, case_id):
    r = _q(db, "SELECT * FROM court_cases WHERE guild_id=? AND id=?", (g, case_id), one=True)
    return dict(r) if r else None


def case_add_evidence(db, g, case_id, item):
    with _lock(db):
        row = db.conn.execute("SELECT evidence FROM court_cases WHERE guild_id=? AND id=?", (g, case_id)).fetchone()
        if row is None:
            return False
        try:
            ev = json.loads(row[0] or "[]")
        except ValueError:
            ev = []
        ev.append(item)
        db.conn.execute("UPDATE court_cases SET evidence=? WHERE guild_id=? AND id=?", (json.dumps(ev[-40:]), g, case_id))
        db.conn.commit()
        return True


def case_close(db, g, case_id, *, verdict, custom_verdict="", sentence="", fine=0, title="", comment="", votes=None, status="closed"):
    _w(db, "UPDATE court_cases SET verdict=?,custom_verdict=?,sentence=?,fine=?,title=?,judge_comment=?,votes=?,status=?,closed_ts=? "
           "WHERE guild_id=? AND id=?",
       (verdict, custom_verdict, sentence, int(fine or 0), title, comment, json.dumps(votes or {}), status, time.time(), g, case_id))


def case_mark_appealed(db, g, case_id):
    return _w(db, "UPDATE court_cases SET appealed=1 WHERE guild_id=? AND id=? AND appealed=0", (g, case_id)).rowcount > 0


def cases_for(db, g, user_id, limit=10):
    return [dict(r) for r in _q(db, "SELECT * FROM court_cases WHERE guild_id=? AND (defendant_id=? OR plaintiff_id=?) AND status='closed' "
                                    "ORDER BY id DESC LIMIT ?", (g, user_id, user_id, limit))]


def priors(db, g, defendant_id, exclude_case=None):
    """Closed cases where this person was the defendant (newest first)."""
    rows = _q(db, "SELECT * FROM court_cases WHERE guild_id=? AND defendant_id=? AND status='closed' ORDER BY id DESC LIMIT 25",
              (g, defendant_id))
    return [dict(r) for r in rows if r["id"] != exclude_case]


def recent_cases(db, g, limit=10):
    return [dict(r) for r in _q(db, "SELECT * FROM court_cases WHERE guild_id=? AND status='closed' ORDER BY id DESC LIMIT ?", (g, limit))]


def offender_label(prior_rows):
    """'first offense' / 'repeat offender' / 'career criminal' from closed prior cases."""
    convictions = sum(1 for r in prior_rows if r.get("verdict") in ("guilty", "custom"))
    if convictions == 0:
        return "first offense" if not prior_rows else "known to the court, never convicted", convictions
    if convictions < 3:
        return "repeat offender", convictions
    return "career criminal", convictions


def history_text(db, g, defendant_id, exclude_case=None, limit=4):
    """Short prompt block about the defendant's record and the judge's past rulings, '' if none."""
    rows = priors(db, g, defendant_id, exclude_case)
    if not rows:
        return ""
    label, n = offender_label(rows)
    lines = [f"Defendant record: {label} ({n} conviction{'s' if n != 1 else ''} in {len(rows)} prior case{'s' if len(rows) != 1 else ''})."]
    for r in rows[:limit]:
        v = r.get("custom_verdict") or (r.get("verdict") or "?").replace("_", " ")
        lines.append(f"- Case #{r['id']}: charged with '{r.get('charge')}', verdict {v}" + (f", sentence: {r['sentence']}" if r.get("sentence") else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- titles and cosmetic roles
def title_set(db, g, u, title, case_id, days=7):
    _w(db, "INSERT OR REPLACE INTO court_titles VALUES(?,?,?,?,?)", (g, u, title, case_id, time.time() + days * 86400))


def title_get(db, g, u, now=None):
    r = _q(db, "SELECT * FROM court_titles WHERE guild_id=? AND user_id=? AND expires_ts>?", (g, u, time.time() if now is None else now), one=True)
    return dict(r) if r else None


def title_clear(db, g, u=None, case_id=None):
    if case_id is not None:
        return _w(db, "DELETE FROM court_titles WHERE guild_id=? AND case_id=?", (g, case_id)).rowcount
    if u is not None:
        return _w(db, "DELETE FROM court_titles WHERE guild_id=? AND user_id=?", (g, u)).rowcount
    return _w(db, "DELETE FROM court_titles WHERE guild_id=?", (g,)).rowcount


def role_record(db, g, u, role_id, case_id, hours=24):
    _w(db, "INSERT OR REPLACE INTO court_roles VALUES(?,?,?,?,?)", (g, u, role_id, case_id, time.time() + hours * 3600))


def roles_due(db, now=None, g=None):
    now = time.time() if now is None else now
    if g is None:
        return [dict(r) for r in _q(db, "SELECT * FROM court_roles WHERE expires_ts<=?", (now,))]
    return [dict(r) for r in _q(db, "SELECT * FROM court_roles WHERE guild_id=?", (g,))]


def role_forget(db, g, u, role_id):
    _w(db, "DELETE FROM court_roles WHERE guild_id=? AND user_id=? AND role_id=?", (g, u, role_id))


# ---------------------------------------------------------------- the judge's persistent personality
def judge_get(db, g):
    r = _q(db, "SELECT * FROM judge_profile WHERE guild_id=?", (g,), one=True)
    if r:
        return dict(r)
    return {"guild_id": g, "cases_heard": 0, "guilty": 0, "not_guilty": 0, "mistrials": 0, "custom": 0, "overturned": 0,
            "reputation": "", "updated_ts": None}


def reputation_for(p):
    n = p["cases_heard"]
    if n < 3:
        return "the new judge in town, still building a reputation"
    harsh = (p["guilty"] + p["custom"]) / max(1, n)
    bits = []
    if harsh >= 0.7:
        bits.append("a notorious hanging judge who convicts almost everyone")
    elif harsh <= 0.3:
        bits.append("a famously soft judge who lets nearly everyone walk")
    else:
        bits.append("an unpredictable judge nobody can read")
    if p["mistrials"] >= 3:
        bits.append("with a habit of declaring mistrials")
    if p["overturned"] >= 2:
        bits.append(f"still salty about {p['overturned']} verdicts overturned on appeal")
    return ", ".join(bits)


def judge_record(db, g, verdict, overturned=False):
    p = judge_get(db, g)
    p["cases_heard"] += 1
    key = {"guilty": "guilty", "not_guilty": "not_guilty", "mistrial": "mistrials", "custom": "custom"}.get(verdict)
    if key:
        p[key] += 1
    if overturned:
        p["overturned"] += 1
    p["reputation"] = reputation_for(p)
    _w(db, "INSERT OR REPLACE INTO judge_profile VALUES(?,?,?,?,?,?,?,?,?)",
       (g, p["cases_heard"], p["guilty"], p["not_guilty"], p["mistrials"], p["custom"], p["overturned"], p["reputation"], time.time()))
    return p


def judge_block(db, g):
    p = judge_get(db, g)
    rep = p.get("reputation") or reputation_for(p)
    return (f"YOUR REPUTATION in this server: {rep}. Career: {p['cases_heard']} cases, {p['guilty']} guilty, {p['not_guilty']} not guilty, "
            f"{p['mistrials']} mistrials, {p['custom']} custom verdicts, {p['overturned']} overturned on appeal. Stay in character with it.")


# ---------------------------------------------------------------- Degen News Network wire
def news_add(db, g, kind, text, user_id=None):
    text = " ".join((text or "").split())[:300]
    if not text:
        return None
    cur = _w(db, "INSERT INTO news_items(guild_id,kind,text,user_id,ts) VALUES(?,?,?,?,?)", (g, kind, text, user_id, time.time()))
    over = _q(db, "SELECT COUNT(*) FROM news_items WHERE guild_id=?", (g,), one=True)[0] - NEWS_GUILD_CAP
    if over > 0:
        _w(db, "DELETE FROM news_items WHERE id IN (SELECT id FROM news_items WHERE guild_id=? ORDER BY ts, id LIMIT ?)", (g, over))
    return cur.lastrowid


def news_recent(db, g, limit=12, since=None):
    since = 0 if since is None else since
    return [dict(r) for r in _q(db, "SELECT * FROM news_items WHERE guild_id=? AND ts>=? ORDER BY ts DESC, id DESC LIMIT ?", (g, since, limit))]


def news_about(db, g, u):
    return [dict(r) for r in _q(db, "SELECT * FROM news_items WHERE guild_id=? AND user_id=? ORDER BY ts", (g, u))]


def recent_achievements(db, g, since, limit=8):
    try:
        return [dict(r) for r in _q(db, "SELECT user_id, key, ts FROM achievements WHERE guild_id=? AND ts>=? ORDER BY ts DESC LIMIT ?",
                                    (g, since, limit))]
    except Exception:
        return []


# ---------------------------------------------------------------- scenarios / stories
def story_get(db, g, channel_id):
    r = _q(db, "SELECT * FROM story_sessions WHERE guild_id=? AND channel_id=? AND active=1", (g, channel_id), one=True)
    if not r:
        return None
    d = dict(r)
    try:
        d["log"] = json.loads(d.get("log") or "[]")
    except ValueError:
        d["log"] = []
    return d


def story_start(db, g, channel_id, kind, premise, user_id, opening):
    _w(db, "INSERT OR REPLACE INTO story_sessions VALUES(?,?,?,?,?,?,1,?)",
       (g, channel_id, kind, premise, json.dumps([opening]), user_id, time.time()))


def story_append(db, g, channel_id, line):
    s = story_get(db, g, channel_id)
    if s is None:
        return False
    log = (s["log"] + [line])[-STORY_LOG_KEEP:]
    _w(db, "UPDATE story_sessions SET log=?, ts=? WHERE guild_id=? AND channel_id=?", (json.dumps(log), time.time(), g, channel_id))
    return True


def story_end(db, g, channel_id):
    return _w(db, "UPDATE story_sessions SET active=0 WHERE guild_id=? AND channel_id=? AND active=1", (g, channel_id)).rowcount > 0


# ---------------------------------------------------------------- recurring NPCs
def npc_add(db, g, npc, line):
    _w(db, "INSERT INTO npc_log(guild_id,npc,line,ts) VALUES(?,?,?,?)", (g, npc, line[:300], time.time()))
    _w(db, "DELETE FROM npc_log WHERE guild_id=? AND npc=? AND id NOT IN (SELECT id FROM npc_log WHERE guild_id=? AND npc=? "
           "ORDER BY id DESC LIMIT ?)", (g, npc, g, npc, NPC_KEEP))


def npc_recent(db, g, npc, limit=4):
    return [r[0] for r in _q(db, "SELECT line FROM npc_log WHERE guild_id=? AND npc=? ORDER BY id DESC LIMIT ?", (g, npc, limit))][::-1]


# ---------------------------------------------------------------- /memory export
def export_user(db, g, u):
    """Everything the bot stores that is about (or written by) this user in this server, as a JSON-able dict."""
    out = {"guild_id": g, "user_id": u, "exported_at": time.time(), "opted_out": is_opted_out(db, g, u)}
    try:
        out["memories"] = [{"fact": r["fact"], "source": r["source"], "ts": r["ts"]} for r in db.mem_list(g, u)]
    except Exception:
        out["memories"] = []
    out["lore_written_by_you"] = [{"id": r["id"], "text": r["text"], "ts": r["ts"]} for r in lore_by_author(db, g, u)]
    out["court_cases"] = [{k: r[k] for k in ("id", "plaintiff_name", "defendant_name", "charge", "kind", "verdict", "custom_verdict",
                                              "sentence", "fine", "title", "judge_comment", "opened_ts", "closed_ts")}
                          for r in cases_for(db, g, u, 200)]
    t = title_get(db, g, u)
    out["court_title"] = t["title"] if t else None
    out["news_items_about_you"] = [{"kind": r["kind"], "text": r["text"], "ts": r["ts"]} for r in news_about(db, g, u)]
    try:
        from . import recall
        out["chat_archive"] = recall.user_rows(db, g, u, 500)
    except Exception:
        out["chat_archive"] = []
    try:
        out["settings"] = {"freak_meter": db.get_setting(g, "freak_user_%s" % int(u), None)}
    except Exception:
        out["settings"] = {}
    return out
