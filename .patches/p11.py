
p='lannerbot/fxgfx.py'
s=open(p).read()
a=s.index("def _frame_coronation")
b=s.index("_FRAMES.update")
seg=s[a:b]
seg=seg.replace("size = int(S * 0.56)","size = int(S * 0.48)").replace("S * 0.26","S * 0.20").replace("S * 0.20 - 66 + 90","S * 0.20 - 58 + 90")
seg=seg.replace("block(ld, S / 2, S * 0.80, \"LONG LIVE\"","block(ld, S / 2, S * 0.71, \"LONG LIVE\"").replace("block(ld, S / 2, S * 0.88, clean(name, 22).upper(), \"anton\", 46, S - 20, 54","block(ld, S / 2, S * 0.79, clean(name, 22).upper(), \"anton\", 46, S - 20, 54")
s=s[:a]+seg+s[b:]
open(p,'w').write(s)
