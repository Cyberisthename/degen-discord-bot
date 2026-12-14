
p='lannerbot/db.py'
s=open(p).read()
new_db = r'''    def mem_add_roast(self, g, u, fact, keep=3):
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

'''
assert '    def mem_delete(self, g, u, mem_id):' in s
s=s.replace('    def mem_delete(self, g, u, mem_id):', new_db + '    def mem_delete(self, g, u, mem_id):',1)
open(p,'w').write(s)

p='lannerbot/memory.py'
s=open(p).read()
s=s.replace('''EXTRACT_COOLDOWN = 240   # and at most once per this many seconds per user
''','''EXTRACT_COOLDOWN = 240   # and at most once per this many seconds per user
SERVER_CAP = 400         # memories per server; only automatic ones are auto-dropped
STALE_DAYS = 120         # automatic memories older than this are dropped
ROAST_KEEP = 3           # roasts remembered per person
''',1)
old = r'''    mine = [r["fact"] for r in db.mem_list(g, speaker_id)][-per_user:]
    if mine:
        parts.append(f"About {speaker_name} (the person talking to you): " + "; ".join(mine))
    for uid, name in list(others)[:3]:
        if uid == speaker_id:
            continue
        facts = [r["fact"] for r in db.mem_list(g, uid)][-8:]
'''
new = r'''    rows = db.mem_list(g, speaker_id)
    mine = [r["fact"] for r in rows if r["source"] != "roast"][-per_user:]
    if mine:
        parts.append(f"About {speaker_name} (the person talking to you): " + "; ".join(mine))
    roasts = [r["fact"] for r in rows if r["source"] == "roast"][-ROAST_KEEP:]
    if roasts:
        parts.append(f"Roasts you already gave {speaker_name} (callback material: bring one back only if it really fits, in new words, "
                     "not every reply): " + " | ".join(roasts))
    for uid, name in list(others)[:3]:
        if uid == speaker_id:
            continue
        facts = [r["fact"] for r in db.mem_list(g, uid) if r["source"] != "roast"][-8:]
'''
assert old in s
s=s.replace(old,new,1)
s += open('/tmp/snip_mem.py').read()
open(p,'w').write(s)

p='lannerbot/chatctx.py'
s=open(p).read()
s += open('/tmp/snip_ctx.py').read()
open(p,'w').write(s)
