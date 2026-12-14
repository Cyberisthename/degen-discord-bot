
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)
p='lannerbot/main.py'
s=open(p).read()
s=rep(s,'"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel"]','"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"]')
s=rep(s,'OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel"}','OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"}')
open(p,'w').write(s)
p='lannerbot/cogs/ai.py'
s=open(p).read()
s=rep(s,'''        ok, _wait, reason = self.gate.allow(g, m.author.id)
        if not ok:
            # Rate limited''','''        stage = self.bot.get_cog("Stage")
        if stage is not None and user_text:
            try:
                if await stage.handle_message(m, user_text):
                    self._note_answered(m)
                    return
            except Exception as exc:  # the stage features must never break normal chat
                log.error("stage handler failed: %r", exc)
        ok, _wait, reason = self.gate.allow(g, m.author.id)
        if not ok:
            # Rate limited''')
open(p,'w').write(s)
p='tests/test_cogs.py'
s=open(p).read()
s=rep(s,'assert len(EXTENSIONS) == 15','assert len(EXTENSIONS) == 16')
open(p,'w').write(s)
