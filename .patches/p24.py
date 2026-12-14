
p='lannerbot/stagegfx.py'
s=open(p).read()
a=s.index('    # sidebar: Most Wanted + Freak of the Day')
b=s.index('    # footer strip: weather + ad')
seg=s[a:b]
for old,new in [("wy + 330","wy + 296"),("wy + 350","wy + 312"),("fy + 330","fy + 296"),
                ("(150, 150)","(120, 120)"),("sw / 2 - 75","sw / 2 - 60"),("sw / 2 + 75","sw / 2 + 60"),
                ("wy + 62","wy + 54"),("wy + 212","wy + 174"),("wy + 218","wy + 180"),("wy + 252","wy + 214"),
                ("fy + 62","fy + 54"),("fy + 212","fy + 174"),("fy + 218","fy + 180"),("fy + 252","fy + 214")]:
    assert old in seg, old
    seg=seg.replace(old,new)
s=s[:a]+seg+s[b:]
open(p,'w').write(s)
p='lannerbot/cogs/stage.py'
s=open(p).read()
old='''def _clean_line(text, limit=200):
    t = re.sub(r"<@[!&]?\\d+>", "", text or "")'''
assert old in s
s=s.replace(old,'''_ASCII = str.maketrans({"\\u2011": "-", "\\u2010": "-", "\\u2012": "-", "\\u2013": "-", "\\u2014": "-", "\\u2212": "-", "\\u202f": " ", "\\u00a0": " ",
                        "\\u2018": "'", "\\u2019": "'", "\\u201c": '"', "\\u201d": '"', "\\u2026": "..."})


def _clean_line(text, limit=200):
    t = re.sub(r"<@[!&]?\\d+>", "", (text or "").translate(_ASCII))''')
open(p,'w').write(s)
