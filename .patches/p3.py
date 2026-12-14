
def rep(s, old, new, count=1):
    assert old in s, old[:60]
    return s.replace(old, new, count)
p='lannerbot/cogs/ai.py'
s=open(p).read()
# stash scan rows in gather_context
s=rep(s, '''        replied, thread = None, []
        try:
            ref = getattr(m, "reference", None)''', '''        try:
            rows = chatctx.scan_rows(recent + [m], bot_id, mem.SCAN_ROWS, mem.SCAN_CHARS)
            logs = getattr(self, "_scan_logs", None)
            if logs is None:
                logs = self._scan_logs = {}
            if len(logs) > 200:
                logs.clear()
            if rows:
                logs[m.channel.id] = rows
        except Exception as exc:
            log.info("scan rows unavailable (%s)", type(exc).__name__)
        replied, thread = None, []
        try:
            ref = getattr(m, "reference", None)''')

# freak commands: show personal level, /freak me
s=rep(s, '''    @freak.command(name="show", description="Show Degen's current freak meter level.")
    async def freak_show(self, interaction: discord.Interaction):
        lvl = ai_client.freak_level(self.db, interaction.guild.id)''', '''    @freak.command(name="show", description="Show Degen's current freak meter level.")
    async def freak_show(self, interaction: discord.Interaction):
        lvl = ai_client.freak_level(self.db, interaction.guild.id)
        mine = ai_client.freak_level_for(self.db, interaction.guild.id, interaction.user.id)''')
s=rep(s, '''            "Admins change it with `freak set`. Crude meme banter only, at every level.", ephemeral=True)''', '''XX''') if False else s
open(p,'w').write(s)
