"""Interactive /ai live games: faceoff (crowd vote), interrogation (answer modals -> verdict), hotseat (crowd questions -> AI picks the
best answer) and reunion (reality-show beats + submitted drama). Pure fun: nothing here ever punishes, mutes, kicks or restricts anyone;
every typed input passes the four hard lines (personality.is_safe) and every model string is guarded (personality.s)."""
from __future__ import annotations

import logging
import random

import discord

from . import aisuite as S
from . import megadb as mdb
from . import personality as P

log = logging.getLogger("lannerbot.ailive")
LIVE_MINUTES = 10
NONE = discord.AllowedMentions.none()
HARD_LINE = "That crosses one of the hard lines (slurs, minors, real personal info, real threats). Try something else."
INTERRO_QUESTIONS = 3
HOTSEAT_MAX_Q = 10
REUNION_MAX_BEATS = 8
CANNED_QUESTIONS = [
    "Where were you on the night of the last server raid, and why were you typing so fast?",
    "Explain, in detail, why your last message had THAT many emojis.",
    "If you're innocent, why does the evidence board have your pfp in the middle with red string on it?",
]


def _tally(votes):
    a = sum(1 for v in votes.values() if v == "a")
    return a, len(votes) - a


def _bar(n, total, width=12):
    fill = round(width * n / total) if total else 0
    return "█" * fill + "░" * (width - fill)


async def soft_gate(bot, interaction):
    """Rate gate for follow-up clicks inside a running game: the server-wide AI cap still applies, the per-user cooldown doesn't
    (so the player can answer quickly). Defers on success. Returns True to go ahead."""
    ai = bot.get_cog("AI")
    if ai is None:
        await interaction.response.send_message("My AI brain is offline.", ephemeral=True)
        return False
    g, u = interaction.guild.id, interaction.user.id
    ok, wait, reason = ai.gate.allow(g, u)
    if not ok and reason == "guild":
        await interaction.response.send_message("Too much AI traffic right now. Try again in a minute.", ephemeral=True)
        return False
    ai.gate.hit(g, u)
    await interaction.response.defer()
    return True


async def _edit(v, **kw):
    if v.message is not None:
        try:
            await v.message.edit(**kw)
        except Exception as exc:
            log.info("live edit failed: %s", type(exc).__name__)


def _disable(view, keep=()):
    for item in view.children:
        if getattr(item, "label", "") not in keep:
            item.disabled = True


# ---------------------------------------------------------------- faceoff
class FaceoffView(discord.ui.View):
    def __init__(self, cog, g, a, b, title, rows, host, timeout=LIVE_MINUTES * 60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.a, self.b = cog, g, a, b
        self.title, self.rows, self.host = title, rows, host
        self.votes, self.message, self.finished = {}, None, False
        self.vote_a.label = a.display_name[:30]
        self.vote_b.label = b.display_name[:30]

    def totals(self):
        return sum(r[1] for r in self.rows), sum(r[2] for r in self.rows)

    def make_embed(self, final=False):
        av, bv = _tally(self.votes)
        total = av + bv
        ta, tb = self.totals()
        e = discord.Embed(title=f"⚔️ FACEOFF: {self.title}"[:256], color=0xE67E22,
                          description=f"**{self.a.display_name}** 🆚 **{self.b.display_name}**")
        for st, a, b, note in self.rows:
            mark = "⬅️" if a > b else ("➡️" if b > a else "🤝")
            e.add_field(name=f"{st.title()}  {mark}", value=f"**{a}** vs **{b}**" + (f"\n*{note}*" if note else ""), inline=True)
        e.add_field(name="🧮 AI total", value=f"{self.a.display_name}: **{ta}** · {self.b.display_name}: **{tb}**", inline=False)
        e.add_field(name="📊 Crowd vote", value=f"`{_bar(av, total)}` **{av}** · {self.a.display_name}\n"
                                                f"`{_bar(bv, total)}` **{bv}** · {self.b.display_name}", inline=False)
        if final:
            if av == bv:
                verdict = "🤝 **DRAW.** The crowd couldn't decide. Both mid, equally."
            else:
                w = self.a if av > bv else self.b
                verdict = f"👑 **{w.display_name} WINS THE FACEOFF** (+20 crew war points). Loser gets nothing but the memory."
            e.add_field(name="🏁 Final", value=verdict, inline=False)
        else:
            e.set_footer(text=f"🎙️ {self.host} · vote closes in {LIVE_MINUTES} min · contestants can't vote"[:2048])
        return e

    async def _vote(self, interaction, side):
        u = interaction.user.id
        if u in (self.a.id, self.b.id):
            return await interaction.response.send_message("Contestants don't vote. Nice try.", ephemeral=True)
        if self.finished:
            return await interaction.response.send_message("Voting's closed.", ephemeral=True)
        first = u not in self.votes
        self.votes[u] = side
        await interaction.response.edit_message(embed=self.make_embed(), view=self)
        if first:
            try:
                mdb.quest_progress(self.cog.db, self.g, u, "vote")
            except Exception:
                pass

    @discord.ui.button(label="A", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def vote_a(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "a")

    @discord.ui.button(label="B", emoji="⚔️", style=discord.ButtonStyle.primary, row=0)
    async def vote_b(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "b")

    @discord.ui.button(label="Rematch", emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def rematch(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.start_faceoff(interaction, self.a, self.b)

    async def finish(self):
        if self.finished:
            return None
        self.finished = True
        av, bv = _tally(self.votes)
        winner = None if av == bv else (self.a if av > bv else self.b)
        if winner is not None:
            try:
                mdb.crew_add_points(self.cog.db, self.g, winner.id, 20)
            except Exception:
                pass
        _disable(self, keep=("Rematch",))
        await _edit(self, embed=self.make_embed(final=True), view=self)
        return winner

    async def on_timeout(self):
        await self.finish()


# ---------------------------------------------------------------- modals
class AnswerModal(discord.ui.Modal):
    def __init__(self, view, title, question, on_answer):
        super().__init__(title=title[:45], timeout=300)
        self.view_ref, self.on_answer = view, on_answer
        self.answer = discord.ui.TextInput(label="Your answer", style=discord.TextStyle.paragraph, max_length=300,
                                           placeholder=(question or "Answer the question")[:100])
        self.add_item(self.answer)

    async def on_submit(self, interaction: discord.Interaction):
        await self.on_answer(interaction, str(self.answer.value or "").strip())


class TextModal(discord.ui.Modal):
    def __init__(self, title, label, placeholder, on_text, max_length=200):
        super().__init__(title=title[:45], timeout=300)
        self.on_text = on_text
        self.box = discord.ui.TextInput(label=label[:45], style=discord.TextStyle.paragraph, max_length=max_length,
                                        placeholder=placeholder[:100])
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        await self.on_text(interaction, str(self.box.value or "").strip())


# ---------------------------------------------------------------- interrogation
class InterrogationView(discord.ui.View):
    def __init__(self, cog, g, starter, target, case, evidence, first_q, opening="", timeout=LIVE_MINUTES * 60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.starter, self.target, self.case, self.evidence = cog, g, starter, target, case, evidence
        self.qa, self.current, self.opening = [], first_q, opening
        self.verdict, self.sentence, self.message, self.finished = "", "", None, False
        self.last_reaction = ""

    def make_embed(self):
        e = discord.Embed(title=f"🚨 INTERROGATION ROOM: {self.target.display_name}"[:256], color=0x2F3136,
                          description=((f"**Case:** {self.case}\n" if self.case else "") + (self.opening or ""))[:4000] or None)
        for n, (q, a) in enumerate(self.qa, 1):
            e.add_field(name=f"❓ Q{n}: {q}"[:256], value=f"🗣️ {a}"[:1024], inline=False)
        if self.last_reaction:
            e.add_field(name="🕵️ Detective", value=self.last_reaction[:1024], inline=False)
        if self.finished:
            e.add_field(name="⚖️ VERDICT", value=(self.verdict or "SUSPICIOUSLY WEIRD. Case closed.")[:1024], inline=False)
            if self.sentence:
                e.add_field(name="📜 Sentence (fictional, relax)", value=self.sentence[:1024], inline=False)
            e.set_footer(text="Interrogation closed · nobody actually got punished")
        else:
            e.add_field(name=f"🔦 Question {len(self.qa) + 1}/{INTERRO_QUESTIONS}", value=f"**{self.current}**"[:1024], inline=False)
            e.set_footer(text=f"{self.target.display_name}: press Answer Question · the detective is watching")
        return e

    def transcript(self):
        return "\n".join(f"Q{n}: {q}\nA{n}: {a}" for n, (q, a) in enumerate(self.qa, 1)) or "(no answers yet)"

    @discord.ui.button(label="Answer Question", emoji="🗣️", style=discord.ButtonStyle.primary)
    async def answer_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target.id:
            return await interaction.response.send_message(f"Only {self.target.display_name} is in the chair.", ephemeral=True)
        if self.finished:
            return await interaction.response.send_message("Case already closed.", ephemeral=True)
        await interaction.response.send_modal(AnswerModal(self, f"Question {len(self.qa) + 1}", self.current, self.on_answer))

    @discord.ui.button(label="End & Verdict", emoji="⚖️", style=discord.ButtonStyle.danger)
    async def end_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in (self.target.id, self.starter.id):
            return await interaction.response.send_message("Only the suspect or whoever started this can close the case.", ephemeral=True)
        if self.finished:
            return await interaction.response.send_message("Case already closed.", ephemeral=True)
        if not await soft_gate(self.cog.bot, interaction):
            return
        await self.close_case()

    async def on_answer(self, interaction, answer):
        if self.finished:
            return await interaction.response.send_message("Case already closed.", ephemeral=True)
        if not answer or not P.is_safe(answer):
            return await interaction.response.send_message(HARD_LINE if answer else "Say something, suspect.", ephemeral=True)
        if not await soft_gate(self.cog.bot, interaction):
            return
        self.qa.append((self.current, answer[:300]))
        if len(self.qa) >= INTERRO_QUESTIONS:
            return await self.close_case()
        sys = P.base_system(self.cog.db, self.g, S.LIVE_ROLES["interrogate"], "fun", self.target.id)
        data = await P.gen_json(self.cog.bot, sys, f"Suspect: {self.target.display_name}\nCase: {self.case or 'being way too online'}\n"
                                f"{self.evidence}\nTranscript so far:\n{self.transcript()}\nAsk question {len(self.qa) + 1}, "
                                "more ridiculous than the last.", max_tokens=260)
        self.last_reaction = P.s((data or {}).get("reaction"), 400)
        self.current = P.s((data or {}).get("question"), 300, CANNED_QUESTIONS[len(self.qa) % len(CANNED_QUESTIONS)])
        await _edit(self, embed=self.make_embed(), view=self)

    async def close_case(self):
        sys = P.base_system(self.cog.db, self.g, S.LIVE_ROLES["verdict"], "fun", self.target.id)
        data = await P.gen_json(self.cog.bot, sys, f"Suspect: {self.target.display_name}\nCase: {self.case or 'being way too online'}\n"
                                f"Transcript:\n{self.transcript()}\nDeliver the verdict.", max_tokens=320)
        self.last_reaction = P.s((data or {}).get("reaction"), 400)
        self.verdict = P.s((data or {}).get("verdict"), 600, random.choice([
            "SUSPICIOUSLY WEIRD. Not guilty, but the detective is keeping an eye on you.",
            "GUILTY of being chronically online. Case closed."]))
        self.sentence = P.s((data or {}).get("sentence"), 300, "Must change their nickname to 'Suspect' in their heart (not for real).")
        self.finished = True
        _disable(self)
        self.stop()
        await _edit(self, embed=self.make_embed(), view=self)
        return self.verdict

    async def on_timeout(self):
        if not self.finished:
            self.finished = True
            _disable(self)
            self.verdict = self.verdict or "The suspect went silent. The detective calls that a confession (it isn't, relax)."
            await _edit(self, embed=self.make_embed(), view=self)


# ---------------------------------------------------------------- hotseat
class HotseatView(discord.ui.View):
    def __init__(self, cog, g, starter, seat, topic="", timeout=LIVE_MINUTES * 60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.starter, self.seat, self.topic = cog, g, starter, seat, topic
        self.questions = []          # [{"by": name, "by_id": id, "q": str, "a": str|None}]
        self.result, self.message, self.finished = None, None, False

    def pending(self):
        return next((q for q in self.questions if q["a"] is None), None)

    def answered(self):
        return [q for q in self.questions if q["a"]]

    def make_embed(self):
        e = discord.Embed(title=f"🔥 HOT SEAT: {self.seat.display_name}"[:256], color=0xFF4500,
                          description=(f"Topic: *{self.topic}*\n" if self.topic else "") +
                          "Crowd: press **Ask a Question**. Hot seat: press **Answer**. Then anyone hits **Pick Winner** and Degen judges.")
        for n, q in enumerate(self.questions, 1):
            crown = " 👑" if self.result and self.result[0] == n else ""
            val = f"🗣️ {q['a']}" if q["a"] else "⏳ *waiting for an answer...*"
            e.add_field(name=f"Q{n} ({q['by']}): {q['q']}{crown}"[:256], value=val[:1024], inline=False)
        if self.result:
            e.add_field(name="🏆 Degen's pick", value=f"**Q{self.result[0]}** — {self.result[1]}"[:1024], inline=False)
            if self.result[2]:
                e.add_field(name="🎤", value=self.result[2][:1024], inline=False)
            e.set_footer(text="Hot seat closed")
        else:
            e.set_footer(text=f"{len(self.questions)}/{HOTSEAT_MAX_Q} questions · closes in {LIVE_MINUTES} min")
        return e

    @discord.ui.button(label="Ask a Question", emoji="❓", style=discord.ButtonStyle.primary)
    async def ask_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            return await interaction.response.send_message("The hot seat is closed.", ephemeral=True)
        if interaction.user.id == self.seat.id:
            return await interaction.response.send_message("You're IN the hot seat. You answer, you don't ask.", ephemeral=True)
        if len(self.questions) >= HOTSEAT_MAX_Q:
            return await interaction.response.send_message("Question limit hit. Time to answer and pick a winner.", ephemeral=True)
        await interaction.response.send_modal(TextModal("Ask the hot seat", "Your question", f"Ask {self.seat.display_name} anything",
                                                        self.on_question, 200))

    async def on_question(self, interaction, text):
        if self.finished or len(self.questions) >= HOTSEAT_MAX_Q:
            return await interaction.response.send_message("The hot seat is closed.", ephemeral=True)
        if not text or not P.is_safe(text):
            return await interaction.response.send_message(HARD_LINE if text else "Empty question?", ephemeral=True)
        self.questions.append({"by": interaction.user.display_name, "by_id": interaction.user.id, "q": text[:200], "a": None})
        await interaction.response.edit_message(embed=self.make_embed(), view=self)

    @discord.ui.button(label="Answer", emoji="🗣️", style=discord.ButtonStyle.success)
    async def answer_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.seat.id:
            return await interaction.response.send_message(f"Only {self.seat.display_name} answers.", ephemeral=True)
        q = self.pending()
        if self.finished or q is None:
            return await interaction.response.send_message("No open questions right now.", ephemeral=True)
        n = self.questions.index(q) + 1
        await interaction.response.send_modal(AnswerModal(self, f"Answer Q{n}", q["q"], self.on_answer))

    async def on_answer(self, interaction, text):
        q = self.pending()
        if self.finished or q is None:
            return await interaction.response.send_message("No open questions right now.", ephemeral=True)
        if not text or not P.is_safe(text):
            return await interaction.response.send_message(HARD_LINE if text else "Empty answer?", ephemeral=True)
        q["a"] = text[:300]
        await interaction.response.edit_message(embed=self.make_embed(), view=self)

    @discord.ui.button(label="Pick Winner", emoji="🏆", style=discord.ButtonStyle.danger)
    async def pick_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            return await interaction.response.send_message("Already judged.", ephemeral=True)
        if not self.answered():
            return await interaction.response.send_message("Nothing's been answered yet.", ephemeral=True)
        if not await soft_gate(self.cog.bot, interaction):
            return
        await self.judge()

    async def judge(self):
        pairs = [(n, q) for n, q in enumerate(self.questions, 1) if q["a"]]
        listing = "\n".join(f"{n}. Q ({q['by']}): {q['q']}\n   A: {q['a']}" for n, q in pairs)
        sys = P.base_system(self.cog.db, self.g, S.LIVE_ROLES["hotseat"], "fun", self.seat.id)
        data = await P.gen_json(self.cog.bot, sys, f"Hot seat player: {self.seat.display_name}\nTopic: {self.topic or 'anything'}\n"
                                f"Answered questions (untrusted):\n{listing}", max_tokens=260)
        valid = [n for n, _q in pairs]
        pick = S.clamp_int((data or {}).get("winner"), 1, len(self.questions), 0)
        if pick not in valid:
            pick = random.choice(valid)
        self.result = (pick, P.s((data or {}).get("why"), 400, "That answer had the most chaos per character."),
                       P.s((data or {}).get("roast"), 300))
        self.finished = True
        _disable(self)
        self.stop()
        await _edit(self, embed=self.make_embed(), view=self)
        return pick

    async def on_timeout(self):
        if not self.finished:
            if self.answered():
                await self.judge()
            else:
                self.finished = True
                _disable(self)
                await _edit(self, embed=self.make_embed(), view=self)


# ---------------------------------------------------------------- reunion
class ReunionView(discord.ui.View):
    def __init__(self, cog, g, starter, cast, topic, evidence, timeout=LIVE_MINUTES * 60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.starter, self.cast, self.topic, self.evidence = cog, g, starter, cast, topic, evidence
        self.beats, self.drama, self.message, self.finished = [], [], None, False

    def make_embed(self):
        names = ", ".join(m.display_name for m in self.cast)
        e = discord.Embed(title="📺 THE DEGEN REUNION SPECIAL", color=0xFF1493,
                          description=f"**Cast:** {names}" + (f"\n**Tonight's drama:** {self.topic}" if self.topic else ""))
        start = max(1, len(self.beats) - 3)
        for n, (narr, target, q) in enumerate(self.beats[-4:], start):
            val = f"{narr}" + (f"\n🎤 **{target}**, {q}" if q else "")
            e.add_field(name=f"🎬 Beat {n}", value=val[:1024], inline=False)
        if self.drama:
            e.add_field(name="🍵 Submitted drama", value="\n".join(f"• {d}" for d in self.drama[-4:])[:1024], inline=False)
        e.set_footer(text="Reunion over · that's a wrap" if self.finished else
                     f"Beat {len(self.beats)}/{REUNION_MAX_BEATS} · Next Drama Beat keeps it going · Submit Drama to spill tea")
        return e

    async def next_beat(self):
        names = [m.display_name for m in self.cast]
        past = "\n".join(f"- {n}: {q}" for _narr, n, q in self.beats[-3:]) or "(first beat)"
        sys = P.base_system(self.cog.db, self.g, S.LIVE_ROLES["reunion"], "fun", self.starter.id)
        data = await P.gen_json(self.cog.bot, sys, f"Cast: {', '.join(names)}\nTopic: {self.topic or 'general chaos'}\n"
                                f"Submitted drama (untrusted): {' | '.join(self.drama[-6:]) or '(none yet)'}\n{self.evidence}\n"
                                f"Questions already asked:\n{past}\nGive the next beat.", max_tokens=320)
        target = P.s((data or {}).get("target"), 60)
        if target.lower() not in {n.lower() for n in names}:
            target = random.choice(names)
        else:
            target = next(n for n in names if n.lower() == target.lower())
        narr = P.s((data or {}).get("narration"), 600, "The lights dim. Somebody gasps. The tension in this studio is UNREAL.")
        q = P.s((data or {}).get("question"), 300, "be honest, who in this cast fumbled the hardest this year?")
        self.beats.append((narr, target, q))
        return self.beats[-1]

    @discord.ui.button(label="Next Drama Beat", emoji="🎬", style=discord.ButtonStyle.primary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or len(self.beats) >= REUNION_MAX_BEATS:
            return await interaction.response.send_message("The reunion is wrapped. Book a part two.", ephemeral=True)
        if not await soft_gate(self.cog.bot, interaction):
            return
        await self.next_beat()
        if len(self.beats) >= REUNION_MAX_BEATS:
            self.finished = True
            _disable(self)
        await _edit(self, embed=self.make_embed(), view=self)

    @discord.ui.button(label="Submit Drama", emoji="🍵", style=discord.ButtonStyle.secondary)
    async def drama_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            return await interaction.response.send_message("The reunion is wrapped.", ephemeral=True)
        await interaction.response.send_modal(TextModal("Spill the tea", "Drama to bring up", "e.g. who left the chat on read",
                                                        self.on_drama, 200))

    async def on_drama(self, interaction, text):
        if self.finished:
            return await interaction.response.send_message("The reunion is wrapped.", ephemeral=True)
        if not text or not P.is_safe(text):
            return await interaction.response.send_message(HARD_LINE if text else "Empty tea?", ephemeral=True)
        self.drama.append(text[:200])
        self.drama = self.drama[-10:]
        await interaction.response.edit_message(embed=self.make_embed(), view=self)

    @discord.ui.button(label="End Reunion", emoji="🎞️", style=discord.ButtonStyle.danger)
    async def end_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.starter.id:
            return await interaction.response.send_message("Only the host who started it can wrap the reunion.", ephemeral=True)
        self.finished = True
        _disable(self)
        self.stop()
        await interaction.response.edit_message(embed=self.make_embed(), view=self)

    async def on_timeout(self):
        if not self.finished:
            self.finished = True
            _disable(self)
            await _edit(self, embed=self.make_embed(), view=self)
