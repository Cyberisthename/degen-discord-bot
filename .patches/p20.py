
p='lannerbot/ai.py'
s=open(p).read()
def rep(old, new):
    global s
    assert old in s, old[:50]
    s = s.replace(old, new)
rep(r'''"a custody dispute over a phone charger) and escalate one step further each reply, using the conversation so far. "''',
    r'''"a custody dispute over a phone charger) and escalate one step further each reply, using the conversation so far. "
        "VARIETY RULE: these example props are only a starting point. Use at most one of 'commissary', 'bunk', 'yard' or 'snack privileges' per reply, "
        "and invent a fresh prop, rule and pet name every time so no two replies feel alike. "''')
rep(r'''1-3 short sentences, no emoji spam. "''', r'''1-3 short sentences and under 45 words, no emoji spam. "''')
rep(r'''"Even a plain greeting or a 'why' question gets a freaky or absurd twist instead of a flat answer. ''',
    r'''"Even a plain greeting or a 'why' question gets a freaky or absurd twist instead of a flat answer, so never answer a greeting with a bare 'nothing much, you?'. "
        "To 'whats up' for example you might confess something ridiculous you were just doing, or accuse them of interrupting it. ''')
rep(r'''Stay funny and specific, not horny noise. "''', r'''Stay funny and specific, not horny noise. If it's a plain greeting or a question, answer it but add one weird specific detail or a tiny deadpan accusation. "''')
open(p,'w').write(s)
p='lannerbot/cogs/stage.py'
s=open(p).read()
rep(r'''s(d.get("reveal"), 200,''', r'''s(d.get("reveal"), 320,''')
open(p,'w').write(s)
p='lannerbot/owner.py'
s=open(p).read()
rep(r'''Keep your usual deadpan voice."''', r'''Keep your usual deadpan voice, but answer them like a real friend with an actual line (never just their name)."''')
open(p,'w').write(s)
