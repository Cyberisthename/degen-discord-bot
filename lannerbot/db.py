"""SQLite storage. All coin movements go through here and can never go negative."""
import sqlite3
import threading
import time

START_COINS = 500


class DB:
    def __init__(self, path=":memory:"):
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                guild_id INTEGER, user_id INTEGER,
                coins INTEGER NOT NULL DEFAULT 0,
                xp INTEGER NOT NULL DEFAULT 0,
                level INTEGER NOT NULL DEFAULT 0,
                streak INTEGER NOT NULL DEFAULT 0,
                won INTEGER NOT NULL DEFAULT 0,
                lost INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id));
            CREATE TABLE IF NOT EXISTS cooldowns(
                guild_id INTEGER, user_id INTEGER, key TEXT, ts REAL,
                PRIMARY KEY(guild_id, user_id, key));
            CREATE TABLE IF NOT EXISTS settings(
                guild_id INTEGER, key TEXT, value TEXT,
                PRIMARY KEY(guild_id, key));
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS stats(
                guild_id INTEGER, user_id INTEGER, key TEXT, value INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id, key));
            CREATE TABLE IF NOT EXISTS inventory(
                guild_id INTEGER, user_id INTEGER, item TEXT, qty INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id, item));
            CREATE TABLE IF NOT EXISTS pets(
                guild_id INTEGER, user_id INTEGER, kind TEXT, name TEXT,
                xp INTEGER NOT NULL DEFAULT 0, fed_ts REAL, PRIMARY KEY(guild_id, user_id));
            CREATE TABLE IF NOT EXISTS marriages(
                guild_id INTEGER, a INTEGER, b INTEGER, ts REAL, PRIMARY KEY(guild_id, a));
            CREATE TABLE IF NOT EXISTS bounties(
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, target INTEGER, placer INTEGER, amount INTEGER);
            CREATE TABLE IF NOT EXISTS market(
                sym TEXT PRIMARY KEY, price REAL, prev REAL, ts REAL);
            CREATE TABLE IF NOT EXISTS holdings(
                guild_id INTEGER, user_id INTEGER, sym TEXT, qty INTEGER NOT NULL DEFAULT 0, cost INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id, sym));
            CREATE TABLE IF NOT EXISTS lottery(
                guild_id INTEGER, user_id INTEGER, tickets INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id));
            CREATE TABLE IF NOT EXISTS giveaways(
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER, message_id INTEGER,
                host INTEGER, prize_coins INTEGER, prize_text TEXT, winners INTEGER, ends REAL, done INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS giveaway_entries(
                giveaway_id INTEGER, user_id INTEGER, PRIMARY KEY(giveaway_id, user_id));
            CREATE TABLE IF NOT EXISTS reminders(
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER, user_id INTEGER,
                ts REAL, text TEXT, done INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS afk(
                guild_id INTEGER, user_id INTEGER, reason TEXT, ts REAL, PRIMARY KEY(guild_id, user_id));
            CREATE TABLE IF NOT EXISTS memories(
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, fact TEXT, ts REAL,
                source TEXT DEFAULT 'auto');
            CREATE INDEX IF NOT EXISTS idx_memories ON memories(guild_id, user_id);
            CREATE TABLE IF NOT EXISTS achievements(
                guild_id INTEGER, user_id INTEGER, key TEXT, ts REAL, PRIMARY KEY(guild_id, user_id, key));
            CREATE TABLE IF NOT EXISTS wheel_wins(
                guild_id INTEGER, user_id INTEGER, rarity TEXT, title TEXT,
                count INTEGER NOT NULL DEFAULT 0, first_ts REAL, last_ts REAL,
                PRIMARY KEY(guild_id, user_id, rarity, title));
            """
        )
        self.conn.commit()
        # JARVIS suite tables (court history, lore, privacy, news...): new tables only, created if missing
        from . import featuredb
        featuredb.ensure(self.conn)
        # Mega Update tables (custom commands, crews, crew wars, daily quests): new tables only, created if missing
        from . import megadb
        megadb.ensure(self.conn)
        # Recall upgrade: rolling chat archive (chat_log), new table only, created if missing
        from . import recall
        recall.ensure(self.conn)

    # ---- users
    def user(self, g, u):
        """Fetch (and lazily create) a user. Only commits when a new row is inserted."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO users(guild_id,user_id,coins) VALUES(?,?,?)", (g, u, START_COINS))
        if cur.rowcount:
            self.conn.commit()
        return self.conn.execute(
            "SELECT * FROM users WHERE guild_id=? AND user_id=?", (g, u)).fetchone()

    def balance(self, g, u):
        return self.user(g, u)["coins"]

    def credit(self, g, u, amount):
        """Add coins (amount >= 0). Returns new balance."""
        amount = int(amount)
        if amount < 0:
            raise ValueError("credit needs a non-negative amount")
        self.user(g, u)
        self.conn.execute(
            "UPDATE users SET coins=coins+? WHERE guild_id=? AND user_id=?", (amount, g, u))
        self.conn.commit()
        return self.balance(g, u)

    def debit(self, g, u, amount):
        """Remove coins if the user can afford it. Returns True/False."""
        amount = int(amount)
        if amount < 0:
            raise ValueError("debit needs a non-negative amount")
        self.user(g, u)
        cur = self.conn.execute(
            "UPDATE users SET coins=coins-? WHERE guild_id=? AND user_id=? AND coins>=?",
            (amount, g, u, amount))
        self.conn.commit()
        return cur.rowcount == 1

    def set_coins(self, g, u, amount):
        self.user(g, u)
        self.conn.execute("UPDATE users SET coins=? WHERE guild_id=? AND user_id=?",
                          (max(0, int(amount)), g, u))
        self.conn.commit()

    def transfer(self, g, a, b, amount):
        if amount <= 0 or not self.debit(g, a, amount):
            return False
        self.credit(g, b, amount)
        return True

    def record_result(self, g, u, net):
        """Track gambling profit/loss for stats."""
        col = "won" if net > 0 else "lost"
        if net == 0:
            self.stat_add(g, u, "games")
            return
        self.user(g, u)
        self.stat_add(g, u, "games")
        self.stat_max(g, u, "bigwin" if net > 0 else "bigloss", abs(int(net)))
        self.conn.execute(f"UPDATE users SET {col}={col}+? WHERE guild_id=? AND user_id=?",
                          (abs(int(net)), g, u))
        self.conn.commit()

    def set_fields(self, g, u, **fields):
        self.user(g, u)
        allowed = {"xp", "level", "streak"}
        for k in fields:
            if k not in allowed:
                raise ValueError(k)
        sets = ",".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE users SET {sets} WHERE guild_id=? AND user_id=?",
                          (*fields.values(), g, u))
        self.conn.commit()

    def top(self, g, by="coins", limit=10):
        if by not in ("coins", "xp", "streak", "won", "lost"):
            raise ValueError(by)
        return self.conn.execute(
            f"SELECT * FROM users WHERE guild_id=? ORDER BY {by} DESC, user_id LIMIT ?",
            (g, limit)).fetchall()

    def rank_of(self, g, u, by="xp"):
        me = self.user(g, u)[by]
        return self.conn.execute(
            f"SELECT COUNT(*)+1 FROM users WHERE guild_id=? AND {by}>?", (g, me)).fetchone()[0]

    # ---- rarity wheel collection
    def wheel_count_rarity(self, g, u, rarity):
        row = self.conn.execute("SELECT COALESCE(SUM(count),0) FROM wheel_wins WHERE guild_id=? AND user_id=? AND rarity=?",
                                (g, u, rarity)).fetchone()
        return int(row[0])

    def wheel_record(self, g, u, rarity, title):
        """Record a win; returns how many times this exact title has now been won."""
        now = time.time()
        self.conn.execute(
            "INSERT INTO wheel_wins VALUES(?,?,?,?,1,?,?) ON CONFLICT(guild_id,user_id,rarity,title) "
            "DO UPDATE SET count=count+1, last_ts=?", (g, u, rarity, title, now, now, now))
        self.conn.commit()
        return self.conn.execute(
            "SELECT count FROM wheel_wins WHERE guild_id=? AND user_id=? AND rarity=? AND title=?",
            (g, u, rarity, title)).fetchone()[0]

    def wheel_collection(self, g, u):
        return self.conn.execute(
            "SELECT rarity, title, count FROM wheel_wins WHERE guild_id=? AND user_id=? ORDER BY last_ts DESC",
            (g, u)).fetchall()

    def wheel_totals(self, g):
        return self.conn.execute(
            "SELECT rarity, SUM(count) AS n FROM wheel_wins WHERE guild_id=? GROUP BY rarity", (g,)).fetchall()

    # ---- cooldowns
    def cd_remaining(self, g, u, key, length):
        row = self.conn.execute(
            "SELECT ts FROM cooldowns WHERE guild_id=? AND user_id=? AND key=?", (g, u, key)).fetchone()
        if not row:
            return 0
        return max(0, row["ts"] + length - time.time())

    def cd_get(self, g, u, key):
        row = self.conn.execute(
            "SELECT ts FROM cooldowns WHERE guild_id=? AND user_id=? AND key=?", (g, u, key)).fetchone()
        return row["ts"] if row else None

    def cd_set(self, g, u, key, ts=None):
        self.conn.execute("INSERT OR REPLACE INTO cooldowns VALUES(?,?,?,?)",
                          (g, u, key, time.time() if ts is None else ts))
        self.conn.commit()

    # ---- settings / kv
    def get_setting(self, g, key, default=None):
        row = self.conn.execute(
            "SELECT value FROM settings WHERE guild_id=? AND key=?", (g, key)).fetchone()
        return row["value"] if row else default

    def set_setting(self, g, key, value):
        self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?,?)", (g, key, str(value)))
        self.conn.commit()

    def kv_get(self, key, default=None):
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def kv_set(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, str(value)))
        self.conn.commit()

    # ---- per-user stats (counters / maxima)
    def stat_get(self, g, u, key):
        row = self.conn.execute(
            "SELECT value FROM stats WHERE guild_id=? AND user_id=? AND key=?", (g, u, key)).fetchone()
        return row["value"] if row else 0

    def stat_add(self, g, u, key, n=1):
        self.conn.execute(
            "INSERT INTO stats VALUES(?,?,?,?) ON CONFLICT(guild_id,user_id,key) DO UPDATE SET value=value+?",
            (g, u, key, int(n), int(n)))
        self.conn.commit()
        return self.stat_get(g, u, key)

    def stat_max(self, g, u, key, val):
        self.conn.execute(
            "INSERT INTO stats VALUES(?,?,?,?) ON CONFLICT(guild_id,user_id,key) DO UPDATE SET value=MAX(value,?)",
            (g, u, key, int(val), int(val)))
        self.conn.commit()

    def stat_set(self, g, u, key, val):
        self.conn.execute("INSERT OR REPLACE INTO stats VALUES(?,?,?,?)", (g, u, key, int(val)))
        self.conn.commit()

    def top_stat(self, g, key, limit=10):
        return self.conn.execute(
            "SELECT user_id, value FROM stats WHERE guild_id=? AND key=? AND value>0 ORDER BY value DESC, user_id LIMIT ?",
            (g, key, limit)).fetchall()

    # ---- inventory
    def inv_add(self, g, u, item, n=1):
        self.conn.execute(
            "INSERT INTO inventory VALUES(?,?,?,?) ON CONFLICT(guild_id,user_id,item) DO UPDATE SET qty=qty+?",
            (g, u, item, int(n), int(n)))
        self.conn.commit()

    def inv_take(self, g, u, item, n=1):
        cur = self.conn.execute(
            "UPDATE inventory SET qty=qty-? WHERE guild_id=? AND user_id=? AND item=? AND qty>=?",
            (int(n), g, u, item, int(n)))
        self.conn.commit()
        return cur.rowcount == 1

    def inv_qty(self, g, u, item):
        row = self.conn.execute(
            "SELECT qty FROM inventory WHERE guild_id=? AND user_id=? AND item=?", (g, u, item)).fetchone()
        return row["qty"] if row else 0

    def inv_all(self, g, u):
        return {r["item"]: r["qty"] for r in self.conn.execute(
            "SELECT item, qty FROM inventory WHERE guild_id=? AND user_id=? AND qty>0 ORDER BY item", (g, u))}

    # ---- pets
    def pet_get(self, g, u):
        return self.conn.execute("SELECT * FROM pets WHERE guild_id=? AND user_id=?", (g, u)).fetchone()

    def pet_create(self, g, u, kind, name):
        self.conn.execute("INSERT OR REPLACE INTO pets VALUES(?,?,?,?,0,?)", (g, u, kind, name, time.time()))
        self.conn.commit()

    def pet_update(self, g, u, **f):
        for k in f:
            if k not in ("name", "xp", "fed_ts"):
                raise ValueError(k)
        sets = ",".join(f"{k}=?" for k in f)
        self.conn.execute(f"UPDATE pets SET {sets} WHERE guild_id=? AND user_id=?", (*f.values(), g, u))
        self.conn.commit()

    # ---- marriage
    def spouse_of(self, g, u):
        row = self.conn.execute(
            "SELECT * FROM marriages WHERE guild_id=? AND (a=? OR b=?)", (g, u, u)).fetchone()
        if not row:
            return None
        return row["b"] if row["a"] == u else row["a"]

    def marry(self, g, a, b):
        if self.spouse_of(g, a) or self.spouse_of(g, b) or a == b:
            return False
        self.conn.execute("INSERT INTO marriages VALUES(?,?,?,?)", (g, a, b, time.time()))
        self.conn.commit()
        return True

    def divorce(self, g, u):
        cur = self.conn.execute("DELETE FROM marriages WHERE guild_id=? AND (a=? OR b=?)", (g, u, u))
        self.conn.commit()
        return cur.rowcount > 0

    def married_since(self, g, u):
        row = self.conn.execute(
            "SELECT ts FROM marriages WHERE guild_id=? AND (a=? OR b=?)", (g, u, u)).fetchone()
        return row["ts"] if row else None

    # ---- bounties
    def bounty_add(self, g, target, placer, amount):
        self.conn.execute("INSERT INTO bounties(guild_id,target,placer,amount) VALUES(?,?,?,?)",
                          (g, target, placer, int(amount)))
        self.conn.commit()

    def bounty_total(self, g, target):
        return self.conn.execute("SELECT COALESCE(SUM(amount),0) FROM bounties WHERE guild_id=? AND target=?",
                                 (g, target)).fetchone()[0]

    def bounty_list(self, g, limit=10):
        return self.conn.execute(
            "SELECT target, SUM(amount) AS total FROM bounties WHERE guild_id=? GROUP BY target "
            "ORDER BY total DESC LIMIT ?", (g, limit)).fetchall()

    def bounty_claim(self, g, target):
        total = self.bounty_total(g, target)
        self.conn.execute("DELETE FROM bounties WHERE guild_id=? AND target=?", (g, target))
        self.conn.commit()
        return total

    # ---- market
    def market_get(self):
        return {r["sym"]: r for r in self.conn.execute("SELECT * FROM market")}

    def market_set(self, sym, price, prev):
        self.conn.execute("INSERT OR REPLACE INTO market VALUES(?,?,?,?)", (sym, float(price), float(prev), time.time()))
        self.conn.commit()

    def hold_get(self, g, u, sym):
        row = self.conn.execute("SELECT qty, cost FROM holdings WHERE guild_id=? AND user_id=? AND sym=?",
                                (g, u, sym)).fetchone()
        return (row["qty"], row["cost"]) if row else (0, 0)

    def hold_all(self, g, u):
        return {r["sym"]: (r["qty"], r["cost"]) for r in self.conn.execute(
            "SELECT * FROM holdings WHERE guild_id=? AND user_id=? AND qty>0", (g, u))}

    def hold_set(self, g, u, sym, qty, cost):
        self.conn.execute("INSERT OR REPLACE INTO holdings VALUES(?,?,?,?,?)", (g, u, sym, int(qty), int(cost)))
        self.conn.commit()

    # ---- lottery
    def lottery_add(self, g, u, n):
        self.conn.execute(
            "INSERT INTO lottery VALUES(?,?,?) ON CONFLICT(guild_id,user_id) DO UPDATE SET tickets=tickets+?",
            (g, u, int(n), int(n)))
        self.conn.commit()

    def lottery_tickets(self, g):
        return {r["user_id"]: r["tickets"] for r in self.conn.execute(
            "SELECT user_id, tickets FROM lottery WHERE guild_id=? AND tickets>0", (g,))}

    def lottery_clear(self, g):
        self.conn.execute("DELETE FROM lottery WHERE guild_id=?", (g,))
        self.conn.commit()

    # ---- giveaways
    def giveaway_create(self, g, channel_id, host, coins_prize, text, winners, ends):
        cur = self.conn.execute(
            "INSERT INTO giveaways(guild_id,channel_id,message_id,host,prize_coins,prize_text,winners,ends) "
            "VALUES(?,?,0,?,?,?,?,?)", (g, channel_id, host, int(coins_prize), text, int(winners), ends))
        self.conn.commit()
        return cur.lastrowid

    def giveaway_set_message(self, gid, message_id):
        self.conn.execute("UPDATE giveaways SET message_id=? WHERE id=?", (message_id, gid))
        self.conn.commit()

    def giveaway_get(self, gid):
        return self.conn.execute("SELECT * FROM giveaways WHERE id=?", (gid,)).fetchone()

    def giveaway_due(self, now):
        return self.conn.execute("SELECT * FROM giveaways WHERE done=0 AND ends<=?", (now,)).fetchall()

    def giveaway_enter(self, gid, u):
        cur = self.conn.execute("INSERT OR IGNORE INTO giveaway_entries VALUES(?,?)", (gid, u))
        self.conn.commit()
        return cur.rowcount == 1

    def giveaway_entries(self, gid):
        return [r["user_id"] for r in self.conn.execute(
            "SELECT user_id FROM giveaway_entries WHERE giveaway_id=? ORDER BY user_id", (gid,))]

    def giveaway_done(self, gid):
        self.conn.execute("UPDATE giveaways SET done=1 WHERE id=?", (gid,))
        self.conn.commit()

    # ---- reminders
    def remind_add(self, g, channel_id, u, ts, text):
        cur = self.conn.execute("INSERT INTO reminders(guild_id,channel_id,user_id,ts,text) VALUES(?,?,?,?,?)",
                                (g, channel_id, u, ts, text))
        self.conn.commit()
        return cur.lastrowid

    def remind_pending_count(self, u):
        return self.conn.execute("SELECT COUNT(*) FROM reminders WHERE user_id=? AND done=0", (u,)).fetchone()[0]

    def remind_due(self, now):
        return self.conn.execute("SELECT * FROM reminders WHERE done=0 AND ts<=?", (now,)).fetchall()

    def remind_done(self, rid):
        self.conn.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,))
        self.conn.commit()

    # ---- afk
    def afk_set(self, g, u, reason):
        self.conn.execute("INSERT OR REPLACE INTO afk VALUES(?,?,?,?)", (g, u, reason, time.time()))
        self.conn.commit()

    def afk_get(self, g, u):
        return self.conn.execute("SELECT * FROM afk WHERE guild_id=? AND user_id=?", (g, u)).fetchone()

    def afk_clear(self, g, u):
        cur = self.conn.execute("DELETE FROM afk WHERE guild_id=? AND user_id=?", (g, u))
        self.conn.commit()
        return cur.rowcount > 0

    # ---- achievements
    def ach_has(self, g, u):
        return {r["key"] for r in self.conn.execute(
            "SELECT key FROM achievements WHERE guild_id=? AND user_id=?", (g, u))}

    def ach_grant(self, g, u, key):
        cur = self.conn.execute("INSERT OR IGNORE INTO achievements VALUES(?,?,?,?)", (g, u, key, time.time()))
        self.conn.commit()
        return cur.rowcount == 1

    # ---- long-term memory (user_id 0 = server-wide lore)
    def mem_list(self, g, u):
        return self.conn.execute(
            "SELECT * FROM memories WHERE guild_id=? AND user_id=? ORDER BY ts, id", (g, u)).fetchall()

    def mem_add(self, g, u, fact, source="auto", cap=20):
        """Insert a fact (caller sanitizes). Returns False if it was a duplicate. Drops the oldest beyond `cap`."""
        key = " ".join(fact.lower().split())
        for r in self.mem_list(g, u):
            old = " ".join(r["fact"].lower().split())
            if old == key or key in old or old in key:
                return False
        self.conn.execute("INSERT INTO memories(guild_id,user_id,fact,ts,source) VALUES(?,?,?,?,?)",
                          (g, u, fact, time.time(), source))
        self.conn.execute(
            "DELETE FROM memories WHERE guild_id=? AND user_id=? AND id NOT IN "
            "(SELECT id FROM memories WHERE guild_id=? AND user_id=? ORDER BY ts DESC, id DESC LIMIT ?)",
            (g, u, g, u, cap))
        self.conn.commit()
        return True

    def mem_clear(self, g, u=None):
        """Wipe one user's memories, or everything in the guild when u is None. Returns rows deleted."""
        if u is None:
            cur = self.conn.execute("DELETE FROM memories WHERE guild_id=?", (g,))
        else:
            cur = self.conn.execute("DELETE FROM memories WHERE guild_id=? AND user_id=?", (g, u))
        self.conn.commit()
        n = cur.rowcount
        # forgetting someone also forgets what they said in the rolling chat archive (chat_log)
        from . import recall
        recall.forget(self, g, u)
        return n

    def mem_add_roast(self, g, u, fact, keep=3):
        """Store a roast Degen gave someone (source 'roast'); only the newest keep stay. Returns False for a repeat."""
        key = " ".join(fact.lower().split())
        for r in self.mem_list(g, u):
            if r["source"] == "roast" and " ".join(r["fact"].lower().split()) == key:
                return False
        self.conn.execute("INSERT INTO memories(guild_id,user_id,fact,ts,source) VALUES(?,?,?,?,'roast')", (g, u, fact, time.time()))
        self.conn.execute(
            "DELETE FROM memories WHERE guild_id=? AND user_id=? AND source='roast' AND id NOT IN "
            "(SELECT id FROM memories WHERE guild_id=? AND user_id=? AND source='roast' ORDER BY ts DESC, id DESC LIMIT ?)",
            (g, u, g, u, keep))
        self.conn.commit()
        return True

    def mem_count(self, g):
        return self.conn.execute("SELECT COUNT(*) FROM memories WHERE guild_id=?", (g,)).fetchone()[0]

    def mem_prune(self, g, stale_before, server_cap):
        """Drop old automatic memories (never ones people told him on purpose) and keep the server under server_cap.
        Returns rows deleted."""
        n = self.conn.execute("DELETE FROM memories WHERE guild_id=? AND source IN ('auto','roast') AND ts<?",
                              (g, stale_before)).rowcount
        over = self.mem_count(g) - server_cap
        if over > 0:
            n += self.conn.execute(
                "DELETE FROM memories WHERE id IN (SELECT id FROM memories WHERE guild_id=? AND source IN ('auto','roast') "
                "ORDER BY ts, id LIMIT ?)", (g, over)).rowcount
        self.conn.commit()
        return n

    def mem_delete(self, g, u, mem_id):
        cur = self.conn.execute("DELETE FROM memories WHERE guild_id=? AND user_id=? AND id=?", (g, u, mem_id))
        self.conn.commit()
        return cur.rowcount > 0


    def _locked_call(self, fn, *a, **k):
        with self._lock:
            return fn(*a, **k)

    def __getattribute__(self, name):
        attr = object.__getattribute__(self, name)
        if name.startswith("_") or name in ("conn", "path") or not callable(attr):
            return attr
        def wrapped(*a, **k):
            with object.__getattribute__(self, "_lock"):
                return attr(*a, **k)
        return wrapped
