
p='tests/test_alwaysreply.py'
s=open(p).read()
old='"one reply in three" in blocks[2]'
assert old in s
s=s.replace(old,'"every other reply" in blocks[2]')
open(p,'w').write(s)
