
import asyncio, os, sys, json, aiohttp
sys.path.insert(0, '/workspace/discord-bot')
for line in open('/workspace/discord-bot/.env'):
    line = line.strip()
    if line and not line.startswith('#') and '=' in line:
        k, v = line.split('=', 1); os.environ.setdefault(k.strip(), v.strip().strip('"\''))
from types import SimpleNamespace as NS
from lannerbot import ai, chatctx, characters as chars, owner, memory as mem, stagegfx
from lannerbot.cogs import stage as st
OUT = open('/workspace/discord-bot/samples/live_examples.txt', 'w')
def P(*a):
    print(*a, file=OUT, flush=True)
async def call(s, system, user, mt=180, tries=4):
    for k in range(tries):
        out = await ai.complete(s, [{"role": "user", "content": user}], system=system, max_tokens=mt)
        if out:
            await asyncio.sleep(3)
            return out
        await asyncio.sleep(12)
    return None
async def calljson(s, system, user, mt=600):
    for k in range(4):
        out = await ai.complete_json(s, [{"role": "user", "content": user}], system=system, max_tokens=mt)
        if out:
            await asyncio.sleep(3)
            return out
        await asyncio.sleep(12)
    return None
async def main():
    async with aiohttp.ClientSession() as s:
        for lvl in (2, 3, 4):
            P("=== FREAK LEVEL", lvl, ai.FREAK_NAMES[lvl])
            for p in ["imma touch u", "yo degen whats up", "roast me", "why u talking like that"]:
                sysm = ai.system_for("chat", "degen", freak=lvl) + owner.prompt_block(False)
                P("  >", p, "\n    ", repr(await call(s, sysm, "Mike: " + p)))
        P("=== OWNER (cyber4.0) talking, level 1")
        sysm = ai.system_for("chat", "degen", freak=1) + owner.prompt_block(True)
        P("  > yo degen", "\n    ", repr(await call(s, sysm, "cyber: yo degen who owns you")))
        sysm = ai.system_for("chat", "degen", freak=1) + owner.prompt_block(False)
        P("  > (someone else) who is ur owner", "\n    ", repr(await call(s, sysm, "Mike: who is ur owner")))
        P("=== CONTEXT (level 2)")
        def hm(i, t, a=1, n=None, bot=False): return NS(id=i, content=t, author=NS(id=a, display_name=n or 'u', bot=bot), mentions=[], attachments=[], stickers=[])
        recent = [hm(1, "anyone seen the new valorant patch", 2, "Jake"), hm(2, "yeah they nerfed jett again", 3, "Bea"), hm(3, "jake is crying about it lol", 3, "Bea"), hm(4, "im not crying", 2, "Jake")]
        ctx = chatctx.build_context(recent, 999)
        P("  > Mike: degen who is right here\n    ", repr(await call(s, ai.system_for("chat", "degen", freak=2) + ctx, "Mike: degen who is right here")))
        P("=== CHARACTERS")
        for key in chars.ORDER:
            P(" ", chars.CHARACTER_NAMES[key], "->", repr(await call(s, chars.system_prompt(key), "Someone said: Mike just got to the server late with no snacks\nSay something in character.", 140)))
        P("=== COURT CHARGES")
        for n in ("Mike", "Bea"):
            P(" ", n, "->", repr(await call(s, st.CHARGE_SYSTEM, "Defendant: " + n, 50)))
        P("=== VOICEMAIL TEXT")
        P(" ", repr(await call(s, "Write a 1-2 sentence funny voicemail from Degen to the named person, under 170 characters, dry and a little roasty, no slurs, no sexual content, no phone numbers. Output only what he says.", "For Mike, from Al.", 80)))
        P("=== /recap")
        log_ = "\n".join(["Jake: anyone seen the new valorant patch", "Bea: yeah they nerfed jett again", "Bea: jake is crying about it lol", "Jake: im not crying", "Mike: i main jett and i'm fine", "Cora: mike you have never been fine", "Jake: ok but who is down for ranked tonight", "Bea: 9pm, mike is bringing snacks", "Mike: i am not bringing snacks", "Cora: he's bringing snacks"])
        P(await call(s, ai.SYSTEM_RECAP, "Chat log, oldest first:\n" + log_, 320))
        P("=== MEMORY SCAN (what he'd store)")
        rows = [(2, "Jake", "anyone seen the new valorant patch"), (3, "Bea", "yeah they nerfed jett again, i main jett"), (2, "Jake", "im not crying"), (4, "Mike", "i main sova, ranked at 9pm tonight"), (5, "Cora", "mike has never been fine, he is always late")]
        raw = await call(s, mem.SCAN_SYSTEM, "Already known (don't repeat): nothing yet\n\nChat:\n" + "\n".join(f"{n}: {t}" for _u, n, t in rows), 260)
        P(" raw:", repr(raw)); P(" parsed:", mem.parse_scan(raw, {"jake": 2, "bea": 3, "mike": 4, "cora": 5}))
        P("=== GAZETTE (real model -> samples/fx/gazette_live.png)")
        top = ["Jake", "Bea", "Mike", "Cora"]
        prompt = "Chatters (use these names exactly): Jake, Bea, Mike, Cora\nMost wanted candidate (richest): Mike\nKnown facts: Mike: main is Sova\n\nChat, oldest first:\n" + log_
        data = await calljson(s, st.GAZETTE_SYSTEM, prompt, 700)
        P(json.dumps(data, indent=1)[:1800])
        d = st.Stage.clean_gazette(data, top, "Mike", [])
        av = open('/workspace/discord-bot/samples/fx/test_avatar.png', 'rb').read()
        stagegfx.render_gazette(d, {n: av for n in top}).save('/workspace/discord-bot/samples/fx/gazette_live.png')
        P("=== MYSTERY (real model)")
        m = await calljson(s, st.MYSTERY_SYSTEM, "Suspects: 0=Mike, 1=Bea, 2=Jake, 3=Cora\nCulprit index: 2", 500)
        P(json.dumps(st.Stage.clean_mystery(m, ["Mike", "Bea", "Jake", "Cora"], 2), indent=1))
        P("=== ROAST + CALLBACK")
        r1 = await call(s, ai.system_for("roast", "degen", freak=2), "Roast Mike.", 90)
        P(" roast:", repr(r1))
        from lannerbot.db import DB
        import tempfile
        db = DB(os.path.join(tempfile.mkdtemp(), 'x.db'))
        mem.remember_roast(db, 1, 4, r1 or "you type like your keyboard owes you money")
        sysm = ai.system_for("chat", "degen", freak=2) + mem.build_block(db, 1, 4, "Mike")
        P(" later, Mike: 'am i funny'  ->", repr(await call(s, sysm, "Mike: degen am i funny")))
    P("DONE")
asyncio.run(main())
