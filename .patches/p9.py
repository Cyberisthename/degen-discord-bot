
p='lannerbot/memory.py'
s=open(p).read()
old="ROAST_KEEP = 3           # roasts remembered per person\n"
assert old in s
s=s.replace(old, old+"SCAN_ROWS = 25           # recent channel messages handed to the memory scan\nSCAN_CHARS = 2400\n",1)
open(p,'w').write(s)
p='tests/test_newfeatures.py'
s=open(p).read()
s=s.replace("\"the group calls the lobby 'the yard'\"","\"the group calls the lobby the yard\"")
old='''    i = mk_recap_interaction(hist([hm(1, "hi", 1)]))
    await AI.recap.callback(cog, i, 20)'''
assert old in s
s=s.replace(old,'''    i = mk_recap_interaction(hist([hm(1, "hi", 1)]))
    i.user = NS(id=44, guild_permissions=NS(manage_guild=False, administrator=False))
    await AI.recap.callback(cog, i, 20)''')
open(p,'w').write(s)
