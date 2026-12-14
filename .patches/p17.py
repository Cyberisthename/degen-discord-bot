
p='tests/test_stage.py'
s=open(p).read()
s+='''

async def test_stage_cog_really_loads_and_stays_under_discords_command_limits(monkeypatch):
    """Stage is an optional extension, so a load error would be swallowed in production: make sure it loads."""
    from discord.ext import tasks
    from lannerbot.main import LannerBot
    monkeypatch.setattr(tasks.Loop, "start", lambda self, *a, **k: None)
    bot = LannerBot(":memory:")
    bot._connection.user = NS(id=999, mention="<@999>", bot=True)
    await bot.load_cogs()
    try:
        assert bot.get_cog("Stage") is not None and bot.get_cog("ImageMaker") is not None
        slash = bot.tree.get_commands(type=discord.AppCommandType.chat_input)
        users = bot.tree.get_commands(type=discord.AppCommandType.user)
        msgs = bot.tree.get_commands(type=discord.AppCommandType.message)
        assert len(slash) <= 100 and len(users) <= 5 and len(msgs) <= 5
        names = {c.name for c in slash}
        assert {"trial", "gazette", "stage", "fx", "recap", "freak", "memory"} <= names
        sub = {c.name for c in bot.tree.get_command("stage").commands}
        assert sub == {"speak", "voicemail", "sticker", "emoji", "mystery", "event"}
        assert len(bot.tree.get_command("fx").parameters[0].choices) == 11
    finally:
        for name in list(bot.cogs):
            await bot.remove_cog(name)
'''
open(p,'w').write(s)
