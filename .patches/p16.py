
p='tests/test_stage.py'
s=open(p).read()
s=s.replace("    starter = MagicMock()\n    starter.create_thread","    starter = MagicMock(edit=AsyncMock())\n    starter.create_thread")
old='''    cog = make_stage()
    cog.gazette_loop = MagicMock()
    await Stage.cog_load(cog)'''
assert old in s
s=s.replace(old,'''    from discord import app_commands
    cog = make_stage()
    cog.bot = NS(tree=app_commands.CommandTree(discord.Client(intents=discord.Intents.none())), user=cog.bot.user)
    cog.gazette_loop = MagicMock()
    await Stage.cog_load(cog)''')
open(p,'w').write(s)
