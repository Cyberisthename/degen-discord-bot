
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)
p='lannerbot/fxgfx.py'
s=open(p).read()
s=rep(s,'ANIMATED = ("banish", "deathnote", "freeze", "burn", "ascend")','ANIMATED = ("banish", "deathnote", "freeze", "burn", "ascend", "ryuk", "lockup", "coronation")')
s=rep(s,'''    "ascend": "GIF: floats up to heaven with a halo",
}''','''    "ascend": "GIF: floats up to heaven with a halo",
    "ryuk": "GIF (3 scenes): a shadow god drops the notebook, writes the name, lightning zaps the avatar",
    "lockup": "GIF: jail bars slam down on the avatar",
    "coronation": "GIF: a crown drops onto the avatar",
}''')
# insert the extra frames before the render_frames definition
more = open('.patches/fx_more.py').read()
marker = 'def render_frames(effect, avatar, name="", n=GIF_FRAMES, fate=None):'
s=rep(s, marker, more.split("# appended to lannerbot/fxgfx.py by p10.py")[1].strip("\n") + "\n\n\n" + marker)
s=rep(s,'''    for i in range(n):
        if effect == "deathnote":''','''    n = FRAME_COUNTS.get(effect, n) if n == GIF_FRAMES else n
    for i in range(n):
        if effect == "deathnote":''')
s=rep(s,'''def render_gif(effect, avatar_bytes, name="", n=GIF_FRAMES):''','''def render_gif(effect, avatar_bytes, name="", n=GIF_FRAMES):
    n = FRAME_COUNTS.get(effect, n) if n == GIF_FRAMES else n''')
open(p,'w').write(s)
p='lannerbot/imgspec.py'
s=open(p).read()
s=rep(s,'''    ("deathnote", re.compile(''','''    ("ryuk", re.compile(r"\\bryuk\\b|lightning\\s*(?:strike|bolt)|\\bstrike\\b.{0,20}\\blightning\\b|\\bzap\\b", re.I)),
    ("deathnote", re.compile(''')
open(p,'w').write(s)
