
p='lannerbot/stagegfx.py'
s=open(p).read()
s=s.replace("fy2 + 160","fy2 + 140").replace('d.text((W / 2, H - 52), "Printed by Degen.','d.text((W / 2, H - 46), "Printed by Degen.')
s=s.replace("fy2 = H - 200","fy2 = H - 210")
open(p,'w').write(s)
