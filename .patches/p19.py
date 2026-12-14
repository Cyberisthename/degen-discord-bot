
p='tests/test_cogs.py'
s=open(p).read()
old='''    payload = [c.to_dict(env.bot.tree) for c in env.bot.tree.get_commands()]
    assert 0 < len(payload) <= 100'''
assert old in s
s=s.replace(old,'''    menus = [c.to_dict(env.bot.tree) for c in env.bot.tree.get_commands()
             if not isinstance(c, (discord.app_commands.Command, discord.app_commands.Group))]
    for m in menus:
        assert 1 <= len(m["name"]) <= 32 and m["type"] in (2, 3), m
    payload = [c.to_dict(env.bot.tree) for c in env.bot.tree.get_commands()
               if isinstance(c, (discord.app_commands.Command, discord.app_commands.Group))]
    assert 0 < len(payload) <= 100''')
if 'import discord\n' not in s.split('\n\n')[0] and '\nimport discord' not in s:
    s='import discord\n'+s
open(p,'w').write(s)
