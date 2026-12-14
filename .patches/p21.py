
p='lannerbot/cogs/stage.py'
s=open(p).read()
old='''    return t[:limit] if t and mem.is_clean(t) else ""
'''
assert old in s
s=s.replace(old,'''    if not t or not mem.is_clean(t):
        return ""
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end >= limit * 0.5:
        return cut[:end + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:-") + "…"
''',1)
open(p,'w').write(s)
