
p='lannerbot/cogs/fun.py'
s=open(p).read()
old='''        e.add_field(name="🧠 Memory", value="`/memory view` `/memory forget` `/remember`", inline=False)'''
assert old in s
s=s.replace(old,'''        e.add_field(name="🧠 Memory", value="`/memory show` `/memory forget` `/remember` `/recap` `/freak me`", inline=False)
        e.add_field(name="🎬 Stage", value="`/trial` `/gazette` `/fx` `/stage speak|voicemail|sticker|emoji|mystery|event` + right-click a member: "
                    "Degen: Banish, Death Note, Goth, Crown, Put on trial. Ping me: *put @Mike on trial*, *make the gazette*, *banish @Mike*, "
                    "*have big terry talk*. All jokes, nobody gets punished.", inline=False)''')
open(p,'w').write(s)
