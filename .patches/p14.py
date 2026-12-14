
p='lannerbot/cogs/stage.py'
s=open(p).read()
old=r'''_GAZETTE_RE = re.compile(r"\b(?:the\s+)?(?:degen\s+)?gazette\b|\bnewspaper\b|\bfront\s+page\b", re.I)'''
assert old in s
s=s.replace(old,r'''_GAZETTE_RE = re.compile(r"\b(?:make|print|show|give|get|publish|write|send|post|do|run|drop)\b.{0,25}\b(?:gazette|newspaper|front\s+page)\b", re.I)''')
open(p,'w').write(s)
