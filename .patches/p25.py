
p='lannerbot/stagegfx.py'
s=open(p).read()
a=s.index('    # sidebar: Most Wanted + Freak of the Day')
b=s.index('    # footer strip: weather + ad')
seg=s[a:b]
for old,new in [("wy + 296","wy + 256"),("wy + 312","wy + 270"),("fy + 296","fy + 256"),
                ("(120, 120)","(100, 100)"),("sw / 2 - 60","sw / 2 - 50"),("sw / 2 + 60","sw / 2 + 50"),
                ("wy + 174","wy + 154"),("wy + 180","wy + 160"),("wy + 214","wy + 192"),
                ("fy + 174","fy + 154"),("fy + 180","fy + 160"),("fy + 214","fy + 192"),
                ("wy + 54","wy + 52"),("fy + 54","fy + 52")]:
    assert old in seg, old
    seg=seg.replace(old,new)
s=s[:a]+seg+s[b:]
open(p,'w').write(s)
