#!/usr/bin/env python3
"""One-shot consistent copy of the live SQLite DB (safe while the box bot is running, read-only on source).
Usage: python3 snapshot_db.py  -> writes deploy/data-snapshot/bot.db (single file, no WAL)."""
import os, sqlite3, datetime
here = os.path.dirname(os.path.abspath(__file__))
src_path = os.environ.get("SRC_DB", os.path.join(os.path.dirname(here), "data", "bot.db"))
out_dir = os.path.join(here, "data-snapshot")
os.makedirs(out_dir, exist_ok=True)
out = os.path.join(out_dir, "bot.db")
tmp = out + ".tmp"
if os.path.exists(tmp):
    os.remove(tmp)
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
dst = sqlite3.connect(tmp)
src.backup(dst)
assert dst.execute("pragma integrity_check").fetchone()[0] == "ok"
dst.execute("pragma journal_mode=delete")
users = dst.execute("select count(*) from users").fetchone()[0]
mem = dst.execute("select count(*) from memories").fetchone()[0]
dst.close(); src.close()
os.replace(tmp, out)
print(f"snapshot ok: {out} ({os.path.getsize(out)} bytes, users={users}, memories={mem}) at {datetime.datetime.now():%Y-%m-%d %H:%M}")
