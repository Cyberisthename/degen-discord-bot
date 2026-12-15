"""Degen Court 2.0: file a case, the AI judge/prosecutor/defense, evidence, AI questioning, a SECRET jury vote, verdict, sentencing,
appeals, objections, Court TV mode, and a judge with a persistent memory and reputation.

EVERYTHING HERE IS FICTIONAL. Sentences are funny titles, fake-coin fines (in-bot coins only), community-service challenges and,
only if an admin turns it on, a COSMETIC role created with zero permissions that is removed automatically. This cog never kicks, bans,
times out, mutes, deafens, moves, renames or restricts anyone, and it refuses to use any role that has permissions or channel overwrites.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import tasks

from .. import chatctx
from .. import featuredb as fdb
from .. import personality as P
from ..util import BaseCog, coins, embed, feature_on, GOLD, RED, GREEN, BLUE, PURPLE

log = logging.getLogger("lannerbot.cog.court")
NO_PINGS = discord.AllowedMentions.none()

EVIDENCE_SECONDS = 90
QUESTION_SECONDS = 60
JURY_SECONDS = 75
REVEAL_PAUSE = 2.5
APPEAL_DAYS = 7
FINE_MAX = 300
FINE_SHARE = 0.25          # a fine never takes more than this share of someone's fake-coin wallet
TITLE_DAYS = 7
ROLE_HOURS = 24
ROLE_NAME = "⚖️ Court Convict (joke)"
VERDICTS = ("guilty", "not_guilty", "mistrial", "custom")
SENTENCE_TYPES = ("title", "fine", "role", "community_service")

CHARGES = ("stealing the last slice and lying about it", "crimes against the group chat's vibe", "hoarding all the good gifs",
           "being suspiciously good at Mario Kart", "telling the same story for the fourth time", "borrowing a charger and never returning it",
           "replying 'k' to a paragraph", "starting a rumor that the toaster is in charge", "leaving a voice chat without saying bye")
TITLES = ("Certified Menace", "Snack Bandit", "Vibe Criminal", "Professional Yapper", "Gif Hoarder", "Chief Chaos Officer",
          "Convicted Clown", "Prisoner of the Group Chat")
SERVICES = ("compliment three people in chat today", "post a formal apology to a houseplant", "narrate your next 5 messages like a nature documentary",
            "start every message with 'your honor' for an hour", "write a 4-line poem about your crime", "hype up the next person who talks")
AUDIENCE = ("😱 The gallery GASPS.", "🍿 Someone in the back drops their popcorn.", "👏 Slow clap from the cheap seats.",
            "📸 Flashbulbs everywhere.", "🤫 A bailiff shushes the crowd. The crowd does not shush.")

JUDGE_ROLE = (
    "You are JUDGE DEGEN, presiding judge of Degen Court 2.0, a JOKE courtroom in this Discord server. Pompous, theatrical, sharp, with a long "
    "memory: you remember previous cases, recognize repeat offenders from their record, and reference past verdicts by case number when they "
    "exist (never invent past cases). You care about your reputation. Quote or point at what people actually said; never invent quotes or facts. "
    "Nobody is ever really punished: sentences are fictional and cosmetic only."
)


def clean(text, limit):
    return P.s(text, limit)


def jury_outcome(votes):
    """votes: {user_id: (choice, custom_text)}. Returns (outcome, counts, custom_text).
    outcome: one of VERDICTS, 'hung' (tie at the top) or 'bench' (nobody voted: the judge decides alone)."""
    counts = Counter(c for c, _t in votes.values() if c in VERDICTS)
    if not counts:
        return "bench", {}, ""
    top = counts.most_common()
    if len(top) > 1 and top[0][1] == top[1][1]:
        return "hung", dict(counts), ""
    winner = top[0][0]
    custom = ""
    if winner == "custom":
        texts = Counter(t for c, t in votes.values() if c == "custom" and t)
        custom = texts.most_common(1)[0][0] if texts else ""
    return winner, dict(counts), custom


def normalize_verdict(raw):
    v = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    return {"innocent": "not_guilty", "notguilty": "not_guilty"}.get(v, v)


def clamp_fine(raw, balance):
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 0
    return max(0, min(n, FINE_MAX, int(max(0, balance) * FINE_SHARE)))


def is_cosmetic(role, guild=None):
    """True only for a role that grants nothing and is not referenced by any channel overwrite (so it can't restrict anyone)."""
    if role is None or getattr(getattr(role, "permissions", None), "value", 1) != 0:
        return False
    for ch in (getattr(guild, "channels", None) or []):
        try:
            if role in ch.overwrites:
                return False
        except Exception:
            return False
    return True


class CaseSession:
    def __init__(self, case_id, guild, channel, plaintiff, defendant, charge, tv=True, kind="trial", appeal_row=None):
        self.case_id = case_id
        self.guild, self.channel = guild, channel
        self.plaintiff, self.defendant = plaintiff, defendant
        self.charge, self.tv, self.kind, self.appeal_row = charge, tv, kind, appeal_row
        self.evidence = []          # [str] submitted with /court evidence (and the filing message)
        self.objections = []        # [str]
        self.skip = asyncio.Event() # /court jury: jump straight to deliberation
        self.phase = "opening"
        self.anchor_id = None       # message id after which channel chat counts as testimony
        self.jury = None


class BallotView(discord.ui.View):
    """The private ballot a juror gets (ephemeral, nobody else sees it)."""

    def __init__(self, jury):
        super().__init__(timeout=JURY_SECONDS + 30)
        self.jury = jury

    @discord.ui.button(label="Guilty", style=discord.ButtonStyle.danger, emoji="🔨")
    async def guilty(self, interaction, button):
        await self.jury.cast(interaction, "guilty")

    @discord.ui.button(label="Not guilty", style=discord.ButtonStyle.success, emoji="😇")
    async def not_guilty(self, interaction, button):
        await self.jury.cast(interaction, "not_guilty")

    @discord.ui.button(label="Mistrial", style=discord.ButtonStyle.secondary, emoji="🌀")
    async def mistrial(self, interaction, button):
        await self.jury.cast(interaction, "mistrial")

    @discord.ui.button(label="Custom verdict…", style=discord.ButtonStyle.primary, emoji="✍️")
    async def custom(self, interaction, button):
        if not await self.jury.check(interaction):
            return
        await interaction.response.send_modal(CustomVerdictModal(self.jury))


class CustomVerdictModal(discord.ui.Modal, title="Your ridiculous custom verdict"):
    verdict = discord.ui.TextInput(label="Your custom verdict", max_length=80,
                                   placeholder="guilty of crimes against fashion")

    def __init__(self, jury):
        super().__init__()
        self.jury = jury

    async def on_submit(self, interaction):
        text = clean(str(self.verdict.value or ""), 80)
        if not text:
            return await interaction.response.send_message("Keep the custom verdict clean (no slurs, sexual stuff or private info).", ephemeral=True)
        await self.jury.cast(interaction, "custom", text)


class JuryView(discord.ui.View):
    """Public 'open your ballot' button. Each vote is cast in an ephemeral ballot, so votes stay hidden until the tally."""

    def __init__(self, session, timeout=JURY_SECONDS):
        super().__init__(timeout=timeout)
        self.session = session
        self.votes = {}

    def eligible(self, user):
        return not getattr(user, "bot", False) and user.id not in (self.session.defendant.id, self.session.plaintiff.id)

    async def check(self, interaction):
        if not self.eligible(interaction.user):
            await interaction.response.send_message("You're a party to this case, so you can't sit on the jury. Nice try.", ephemeral=True)
            return False
        if self.is_finished():
            await interaction.response.send_message("Deliberations are over.", ephemeral=True)
            return False
        return True

    async def cast(self, interaction, choice, text=""):
        if not await self.check(interaction):
            return
        self.votes[interaction.user.id] = (choice, text)
        label = {"guilty": "Guilty", "not_guilty": "Not guilty", "mistrial": "Mistrial", "custom": f"Custom: {text}"}[choice]
        await interaction.response.send_message(f"🗳️ Secret vote recorded: **{label}**. You can change it until the jury is dismissed.",
                                                ephemeral=True)

    @discord.ui.button(label="Open my secret ballot", style=discord.ButtonStyle.primary, emoji="🗳️")
    async def ballot(self, interaction, button):
        if not await self.check(interaction):
            return
        await interaction.response.send_message("Your ballot (only you can see this):", view=BallotView(self), ephemeral=True)

    @discord.ui.button(label="How many voted?", style=discord.ButtonStyle.secondary, emoji="🔢")
    async def count(self, interaction, button):
        await interaction.response.send_message(f"**{len(self.votes)}** juror(s) have voted. Results stay sealed until the reveal.", ephemeral=True)


class Court(BaseCog):
    FEATURE = "ai"

    def __init__(self, bot):
        super().__init__(bot)
        self.sessions = {}      # channel_id -> CaseSession
        self.bg = set()
        self.ctx_menu = None

    async def cog_load(self):
        self.ctx_menu = app_commands.ContextMenu(name="Take to Degen Court", callback=self._menu_file)
        self.bot.tree.add_command(self.ctx_menu)
        self.role_sweeper.start()

    async def cog_unload(self):
        self.role_sweeper.cancel()
        if self.ctx_menu is not None:
            self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)
        for t in list(self.bg):
            t.cancel()

    def spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self.bg.add(t)
        t.add_done_callback(self.bg.discard)
        return t

    # ------------------------------------------------------------ output helpers
    async def send(self, channel, **kw):
        kw.setdefault("allowed_mentions", NO_PINGS)
        try:
            return await channel.send(**kw)
        except discord.HTTPException as exc:
            log.warning("court send failed: %s", getattr(exc, "status", "?"))
            return None

    async def say(self, channel, who, text):
        """who: judge | anchor (Stage characters when loaded) | prosecutor | defense | clerk."""
        text = (text or "").strip()
        if not text:
            return None
        stage = self.bot.get_cog("Stage")
        if who in ("judge", "anchor") and stage is not None:
            try:
                if await stage.post_as(channel, who, text):
                    return True
            except Exception as exc:
                log.info("stage post failed: %r", exc)
        label = {"judge": "⚖️ **Judge Degen:**", "anchor": "📺 **Court TV:**", "prosecutor": "🗂️ **Prosecutor Degen:**",
                 "defense": "🛡️ **Defense Attorney Degen:**", "clerk": "📋 **Court Clerk:**"}.get(who, "")
        return await self.send(channel, content=f"{label} {text}"[:1990])

    async def wait_phase(self, session, seconds):
        if session.skip.is_set() or seconds <= 0:
            return
        try:
            await asyncio.wait_for(session.skip.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def testimony(self, session, after_id, limit=60):
        try:
            kw = {"limit": limit}
            if isinstance(after_id, int):
                kw["after"] = discord.Object(id=after_id)
            msgs = [x async for x in session.channel.history(**kw)]
        except Exception as exc:
            log.info("testimony unavailable: %s", type(exc).__name__)
            return ""
        msgs.sort(key=lambda x: getattr(x, "id", 0) if isinstance(getattr(x, "id", 0), int) else 0)
        seen = {}
        stage = self.bot.get_cog("Stage")
        if stage is not None:
            try:
                seen = await stage.see_evidence(msgs)
            except Exception:
                seen = {}
        return chatctx.evidence_log(msgs, self.bot.user.id, session.defendant.id, session.plaintiff.id,
                                    chatctx.EVID_TRIAL_MSGS, chatctx.EVID_TRIAL_CHARS, seen)

    def case_header(self, session):
        g = session.guild.id
        hist = fdb.history_text(self.db, g, session.defendant.id, exclude_case=session.case_id)
        lines = [f"CASE #{session.case_id}: {session.plaintiff.display_name} (plaintiff) vs {session.defendant.display_name} (defendant).",
                 f"CHARGE: {session.charge}"]
        if session.appeal_row:
            a = session.appeal_row
            lines.append(f"THIS IS AN APPEAL of case #{a['id']} (verdict {a.get('custom_verdict') or a.get('verdict')}, sentence: {a.get('sentence') or 'none'}). "
                         "Re-examine it; you may uphold it or overturn it, and you're touchy about being overturned.")
        lines.append(hist or "Defendant record: no prior cases (first offense).")
        if session.evidence:
            lines.append("SUBMITTED EVIDENCE:\n" + "\n".join(f"- {e}" for e in session.evidence[-12:]))
        if session.objections:
            lines.append("OBJECTIONS RAISED:\n" + "\n".join(f"- {o}" for o in session.objections[-6:]))
        return "\n".join(lines)

    def system(self, g, extra):
        return P.base_system(self.db, g, JUDGE_ROLE + " " + fdb.judge_block(self.db, g) + " " + extra, "fun")

    # ------------------------------------------------------------ the case
    async def run_case(self, session):
        g = session.guild.id
        ch = session.channel
        try:
            priors = fdb.priors(self.db, g, session.defendant.id, session.case_id)
            label, n_conv = fdb.offender_label(priors)
            e = embed(f"⚖️ Degen Court 2.0 · Case #{session.case_id}" + (" (APPEAL)" if session.appeal_row else ""),
                      f"**{discord.utils.escape_markdown(session.plaintiff.display_name)}** vs **{discord.utils.escape_markdown(session.defendant.display_name)}**\n"
                      f"**Charge:** {session.charge}\n**Defendant's record:** {label}" + (f" ({n_conv} conviction{'s' if n_conv != 1 else ''})" if n_conv else ""),
                      GOLD)
            e.add_field(name="How it works", inline=False, value=(
                f"1️⃣ Opening statements  2️⃣ **Evidence** ({EVIDENCE_SECONDS}s): talk in this channel or use `/court evidence` "
                "(text, screenshots, links)  3️⃣ The judge **questions** you  4️⃣ Closing arguments  5️⃣ **Secret jury vote**  6️⃣ Verdict + sentence.\n"
                "`/court objection` any time. `/court jury` (plaintiff/admin) skips to the vote."))
            e.set_footer(text="Joke court: every sentence is fictional or cosmetic. Nobody gets kicked, banned, muted or restricted.")
            docket = await self.send(ch, embed=e)
            session.anchor_id = getattr(docket, "id", None)
            g_name = session.guild.name if isinstance(getattr(session.guild, "name", None), str) else "the server"
            if session.tv:
                await self.say(ch, "anchor", f"📺 LIVE on COURT TV: {session.defendant.display_name} stands accused of {session.charge}. "
                                             f"The courtroom in {g_name} is PACKED. Stay tuned.")
            # 1. openings
            op = await P.gen_json(self.bot, self.system(g, (
                "Return ONLY JSON: {\"judge\":\"opening remarks, <=320 chars; mention the defendant's record or a past case if there is one\","
                "\"prosecution\":\"prosecutor's opening, <=230 chars\",\"defense\":\"defense attorney's opening, <=230 chars\"}.")),
                self.case_header(session), 500)
            op = op or {}
            await self.say(ch, "judge", clean(op.get("judge"), 400) or f"Order! Case #{session.case_id} is now in session. "
                                                                      f"{session.defendant.display_name}, you're charged with {session.charge}. How do you plead? (Don't answer, it's rhetorical.)")
            await self.say(ch, "prosecutor", clean(op.get("prosecution"), 300) or "The People will prove the defendant did it, and did it with style.")
            await self.say(ch, "defense", clean(op.get("defense"), 300) or "My client is innocent, and also extremely tired of this server.")
            # 2. evidence
            session.phase = "evidence"
            await self.send(ch, content=f"🧾 **Evidence phase** ({EVIDENCE_SECONDS}s): drop messages, screenshots and links here, or use `/court evidence`.")
            await self.wait_phase(session, EVIDENCE_SECONDS)
            testimony = await self.testimony(session, session.anchor_id)
            # 3. questioning
            answers = ""
            if not session.skip.is_set():
                session.phase = "questioning"
                q = await P.gen_json(self.bot, self.system(g, (
                    "You are now questioning the parties. Return ONLY JSON: {\"questions\":[{\"to\":\"<a party's name exactly>\",\"q\":\"<=180 chars\"}] "
                    "(1-3 pointed questions), \"contradictions\":[\"<=160 chars, a contradiction or gap you caught in the evidence\"] (0-2), "
                    "\"clarify\":\"<=160 chars: one thing you need clarified, or empty\"}.")),
                    self.case_header(session) + "\n\nTESTIMONY SO FAR:\n" + (testimony or "(nobody said anything)"), 450)
                q = q or {}
                qs = [f"**{clean(x.get('to'), 40) or 'Defendant'}**, {clean(x.get('q'), 200)}" for x in (q.get("questions") or [])
                      if isinstance(x, dict) and clean(x.get("q"), 200)][:3]
                if not qs:
                    qs = [f"**{session.defendant.display_name}**, where were you when {session.charge} happened?",
                          f"**{session.plaintiff.display_name}**, do you have ANY evidence or just vibes?"]
                cons = [clean(c, 170) for c in (q.get("contradictions") or []) if isinstance(c, str)][:2]
                body = "🔎 **The judge has questions.** Answer in chat (" + str(QUESTION_SECONDS) + "s):\n" + "\n".join(f"• {x}" for x in qs)
                if [c for c in cons if c]:
                    body += "\n\n⚠️ **Contradictions noted:**\n" + "\n".join(f"• {c}" for c in cons if c)
                if clean(q.get("clarify"), 170):
                    body += f"\n\n❓ **Clarify:** {clean(q.get('clarify'), 170)}"
                qmsg = await self.say(ch, "judge", body)
                if session.tv:
                    await self.say(ch, "anchor", random.choice(("The tension in here is UNREAL.", "The defendant is sweating. Live. On air.",
                                                                "Legal experts are calling this 'a lot'.")))
                await self.wait_phase(session, QUESTION_SECONDS)
                answers = await self.testimony(session, getattr(qmsg, "id", None) if not isinstance(qmsg, bool) else session.anchor_id)
            # 4. closings
            session.phase = "closing"
            cl = await P.gen_json(self.bot, self.system(g, (
                "Closing arguments. Return ONLY JSON: {\"prosecution\":\"<=230 chars, cite real evidence\",\"defense\":\"<=230 chars, poke holes\"}.")),
                self.case_header(session) + "\n\nTESTIMONY:\n" + (testimony or "(none)") + "\n\nANSWERS TO THE JUDGE:\n" + (answers or "(none)"), 350)
            cl = cl or {}
            await self.say(ch, "prosecutor", clean(cl.get("prosecution"), 300) or "The evidence speaks for itself. Loudly. Guilty.")
            await self.say(ch, "defense", clean(cl.get("defense"), 300) or "Reasonable doubt? There's UNREASONABLE doubt. Acquit.")
            # 5. secret jury
            session.phase = "jury"
            view = JuryView(session)
            session.jury = view
            jmsg = await self.send(ch, content=(f"🗳️ **Jury deliberation** ({JURY_SECONDS}s). Everyone except the plaintiff and defendant can vote. "
                                                "Votes are **secret** until the reveal: click to open your private ballot."), view=view)
            if session.tv:
                await self.say(ch, "anchor", "The jury is OUT. Nobody knows anything. Snacks are being passed around the gallery.")
            try:   # the view's own timeout only starts once Discord accepted the message, so never wait forever
                await asyncio.wait_for(view.wait(), JURY_SECONDS + 5)
            except asyncio.TimeoutError:
                view.stop()
            for child in view.children:
                child.disabled = True
            try:
                if jmsg is not None:
                    await jmsg.edit(view=view)
            except discord.HTTPException:
                pass
            outcome, counts, custom_text = jury_outcome(view.votes)
            # 6. verdict
            session.phase = "verdict"
            await self.deliver_verdict(session, outcome, counts, custom_text, testimony, answers)
        except Exception as exc:
            log.error("court case %s crashed: %r", session.case_id, exc, exc_info=True)
            try:
                fdb.case_close(self.db, g, session.case_id, verdict="mistrial", comment="The court clerk tripped over a cable.", status="closed")
            except Exception:
                pass
            await self.send(ch, content="🌀 The court clerk tripped over a cable. **Mistrial.** Nobody is sentenced; refile any time.")
        finally:
            self.sessions.pop(ch.id, None)

    async def deliver_verdict(self, session, outcome, counts, custom_text, testimony, answers):
        g, ch = session.guild.id, session.channel
        jury_line = {"bench": "NO JURORS VOTED: this is a bench trial. You decide alone.",
                     "hung": f"THE JURY IS HUNG ({counts}). You break the tie with any verdict.",
                     "custom": f"THE JURY RETURNED A CUSTOM VERDICT: '{custom_text}'. Your verdict MUST be custom, and use it.",
                     }.get(outcome, f"THE JURY VERDICT IS {outcome.upper()} ({counts}). Your verdict MUST be {outcome}.")
        data = await P.gen_json(self.bot, self.system(g, (
            "Deliver the verdict. Return ONLY JSON: {\"verdict\":\"guilty|not_guilty|mistrial|custom\",\"custom_verdict\":\"<=80 chars, only for custom\","
            "\"comment\":\"2-4 punchy sentences <=420 chars; reference the record or a past verdict if any\","
            "\"sentence\":{\"type\":\"title|fine|role|community_service\",\"title\":\"<=36 chars funny title\",\"fine\":<0-300 fake coins>,"
            "\"detail\":\"<=140 chars: the fictional punishment / community-service challenge\"},\"audience\":\"<=110 chars audience reaction\"}. "
            "For not_guilty or mistrial, the sentence is empty and you roast the prosecution instead. Sentences are ONLY fictional: a funny title, "
            "a fake-coin fine, a cosmetic court role, or a silly community-service challenge. Never real moderation, real money or real harm.")),
            self.case_header(session) + f"\n\n{jury_line}\n\nTESTIMONY:\n{testimony or '(none)'}\n\nANSWERS:\n{answers or '(none)'}", 600)
        data = data or {}
        verdict = normalize_verdict(data.get("verdict"))
        if outcome in VERDICTS:
            verdict = outcome
        elif verdict not in VERDICTS:
            verdict = random.choice(("guilty", "not_guilty"))
        cv = clean(data.get("custom_verdict"), 80) or custom_text if verdict == "custom" else ""
        if verdict == "custom" and not cv:
            cv = "guilty of being way too much"
        comment = clean(data.get("comment"), 480) or {"guilty": "The evidence was thin but the vibes were DAMNING.",
                                                     "not_guilty": "Case dismissed. The prosecution wasted the court's time and my good gavel.",
                                                     "mistrial": "This trial was a circus and I am the ringmaster. Mistrial.",
                                                     "custom": "The jury has spoken, and frankly I'm scared of them."}[verdict]
        sent = data.get("sentence") if isinstance(data.get("sentence"), dict) else {}
        if session.tv:
            await self.say(ch, "anchor", "📺 We go LIVE to the courtroom. The judge is opening the envelope...")
            await asyncio.sleep(REVEAL_PAUSE)
            await self.send(ch, content="🥁 *drumroll*")
            await asyncio.sleep(REVEAL_PAUSE)
        heads = {"guilty": "🔨 **GUILTY!**", "not_guilty": "😇 **NOT GUILTY!**", "mistrial": "🌀 **MISTRIAL!**", "custom": f"✍️ **{cv.upper()}**"}
        lines = []
        fine = 0
        title = ""
        sentence_txt = ""
        if verdict in ("guilty", "custom"):
            lines, fine, title, sentence_txt = await self.apply_sentence(session, sent)
        tally = ""
        if counts:
            tally = "\n-# Jury: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items())
        elif outcome == "bench":
            tally = "\n-# No jurors voted: bench trial."
        e = embed(f"Case #{session.case_id}: {session.defendant.display_name}"[:250],
                  f"{heads[verdict]}\n{comment}" + ("\n\n**Sentence (fictional):**\n" + "\n".join(lines) if lines else "") + tally,
                  RED if verdict in ("guilty", "custom") else GREEN if verdict == "not_guilty" else PURPLE)
        msg = await self.send(ch, embed=e)
        if msg is not None:
            for emo in ("😱", "🔨", "👏", "🍿"):
                try:
                    await msg.add_reaction(emo)
                except Exception:
                    break
        await self.send(ch, content=clean(data.get("audience"), 120) or random.choice(AUDIENCE))
        # bookkeeping: case history, judge memory/reputation, appeals, the news wire
        fdb.case_close(self.db, g, session.case_id, verdict=verdict, custom_verdict=cv, sentence=sentence_txt, fine=fine, title=title,
                       comment=comment, votes=counts)
        overturned = False
        if session.appeal_row and verdict == "not_guilty":
            overturned = True
            a = session.appeal_row
            if a.get("fine"):
                self.db.credit(g, a["defendant_id"], int(a["fine"]))
            fdb.title_clear(self.db, g, case_id=a["id"])
            await self.say(ch, "judge", f"Fine. FINE. Case #{a['id']} is overturned. The fine of {coins(a.get('fine') or 0)} is refunded and the title is gone. "
                                        "I will remember this.")
        p = fdb.judge_record(self.db, g, verdict, overturned=overturned)
        verdict_word = cv if verdict == "custom" else verdict.replace("_", " ")
        fdb.news_add(self.db, g, "court", f"Case #{session.case_id}: {session.defendant.display_name} found {verdict_word} of {session.charge}"
                     + (f" (sentence: {sentence_txt})" if sentence_txt else "") + (" on appeal" if session.appeal_row else ""), session.defendant.id)
        if p["cases_heard"] in (5, 10, 25, 50, 100):
            await self.say(ch, "judge", f"That's case number {p['cases_heard']} for me. My reputation: {p['reputation']}.")

    async def apply_sentence(self, session, sent):
        """Fictional sentencing. Returns (lines, fine_charged, title, summary). Never a real moderation action."""
        g, u = session.guild.id, session.defendant.id
        kind = str(sent.get("type") or "").lower()
        kind = kind if kind in SENTENCE_TYPES else random.choice(("title", "fine", "community_service"))
        title = clean(sent.get("title"), 36) or random.choice(TITLES)
        detail = clean(sent.get("detail"), 140)
        lines = []
        fdb.title_set(self.db, g, u, title, session.case_id, TITLE_DAYS)
        lines.append(f"🏷️ Title for {TITLE_DAYS} days: **{title}** (shows in `/court record`)")
        fine = 0
        if kind == "fine" or (kind != "community_service" and random.random() < 0.3):
            fine = clamp_fine(sent.get("fine") or random.randint(25, 150), self.db.balance(g, u))
            if fine and self.db.debit(g, u, fine):
                lines.append(f"🪙 Fine: **{coins(fine)}** (fake coins, paid to the court's snack fund)")
            else:
                fine = 0
        if kind == "community_service" or not detail:
            detail = detail or random.choice(SERVICES)
        if kind == "role":
            got = await self.give_cosmetic_role(session)
            lines.append(f"🎭 Cosmetic role **{ROLE_NAME}** for {ROLE_HOURS}h (no permissions, auto-removed)" if got
                         else "🎭 (Cosmetic court roles are off here, so the title will have to do.)")
        lines.append(f"🧹 Community service: {detail}")
        summary = f"title '{title}'" + (f", fine {fine}" if fine else "") + f", {detail}"
        return lines, fine, title, summary[:300]

    async def give_cosmetic_role(self, session):
        """Adds the zero-permission joke role ONLY if an admin enabled court roles. Returns True when added."""
        guild, member = session.guild, session.defendant
        if self.db.get_setting(guild.id, "court_roles", "0") != "1":
            return False
        me = getattr(guild, "me", None)
        if me is None or not getattr(me.guild_permissions, "manage_roles", False):
            return False
        try:
            role = discord.utils.get(guild.roles, name=ROLE_NAME)
            if role is None:
                role = await guild.create_role(name=ROLE_NAME, permissions=discord.Permissions.none(), colour=discord.Colour(0x8B5A2B),
                                               hoist=False, mentionable=False, reason="Degen Court: cosmetic joke role with NO permissions")
            if not is_cosmetic(role, guild) or role >= me.top_role:
                log.warning("court role refused: not cosmetic or above my role")
                return False
            await member.add_roles(role, reason=f"Degen Court case #{session.case_id}: cosmetic joke role, auto-removed in {ROLE_HOURS}h")
            fdb.role_record(self.db, guild.id, member.id, role.id, session.case_id, ROLE_HOURS)
            return True
        except (discord.Forbidden, discord.HTTPException, AttributeError, TypeError) as exc:
            log.info("cosmetic role failed: %r", exc)
            return False

    async def remove_roles(self, rows):
        n = 0
        for r in rows:
            guild = self.bot.get_guild(r["guild_id"])
            member = guild.get_member(r["user_id"]) if guild else None
            role = guild.get_role(r["role_id"]) if guild else None
            try:
                if member is not None and role is not None and role in member.roles:
                    await member.remove_roles(role, reason="Degen Court: cosmetic sentence served")
                    n += 1
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.info("court role removal failed: %r", exc)
            fdb.role_forget(self.db, r["guild_id"], r["user_id"], r["role_id"])
        return n

    @tasks.loop(minutes=10)
    async def role_sweeper(self):
        try:
            await self.remove_roles(fdb.roles_due(self.db))
        except Exception as exc:
            log.warning("role sweeper failed: %r", exc)

    @role_sweeper.before_loop
    async def _before_sweeper(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ opening a case
    async def ai_charge(self, g, name):
        t = await P.gen_text(self.bot, P.base_system(self.db, g, (
            "Write ONE absurd, harmless charge for a joke courtroom against the named person: the crime only, under 90 characters, like "
            "'stealing the last slice and lying about it'. No name, no quotes, nothing violent, sexual, drug-related or real."), "fun"),
            f"Defendant: {name}", 60)
        t = clean((t or "").strip(" .\"'"), 100)
        return t or random.choice(CHARGES)

    async def open_case(self, interaction_or_none, channel, plaintiff, defendant, charge=None, evidence=None, tv=True, kind="trial",
                        appeal_row=None):
        """Validates and starts a case in the background. Returns (session, error_text)."""
        g = channel.guild.id
        if channel.id in self.sessions:
            return None, "Court is already in session in this channel. Wait for the verdict (or `/court objection`)."
        if getattr(defendant, "bot", False):
            if self.bot.user and defendant.id == self.bot.user.id:
                defendant = plaintiff          # uno reverse
            else:
                return None, "Bots have diplomatic immunity. Pick a human."
        if fdb.is_opted_out(self.db, g, defendant.id):
            return None, f"**{defendant.display_name}** opted out of being remembered, so they're off the record in Degen Court."
        charge = clean(charge, 100) if charge else ""
        charge = charge or await self.ai_charge(g, defendant.display_name)
        cid = fdb.case_open(self.db, g, channel.id, (plaintiff.id, plaintiff.display_name), (defendant.id, defendant.display_name), charge,
                            kind, appeal_row["id"] if appeal_row else None)
        s = CaseSession(cid, channel.guild, channel, plaintiff, defendant, charge, tv, kind, appeal_row)
        for ev in (evidence or []):
            if ev:
                s.evidence.append(ev)
                fdb.case_add_evidence(self.db, g, cid, ev)
        if appeal_row:
            fdb.case_mark_appealed(self.db, g, appeal_row["id"])
        self.sessions[channel.id] = s
        self.spawn(self.run_case(s))
        return s, None

    async def _start_from_interaction(self, interaction, defendant, charge=None, evidence=None, tv=True, kind="trial", appeal_row=None):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        s, err = await self.open_case(interaction, interaction.channel, interaction.user, defendant, charge, evidence, tv, kind, appeal_row)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        await interaction.followup.send(f"📜 Case **#{s.case_id}** filed: **{discord.utils.escape_markdown(s.plaintiff.display_name)}** vs "
                                        f"**{discord.utils.escape_markdown(s.defendant.display_name)}** for *{s.charge}*. All rise!",
                                        allowed_mentions=NO_PINGS)

    async def _menu_file(self, interaction: discord.Interaction, message: discord.Message):
        if interaction.guild is None or not feature_on(self.db, interaction.guild.id, "ai"):
            return await interaction.response.send_message("Degen Court is closed here (AI is off).", ephemeral=True)
        line = chatctx.line_for(message, self.bot.user.id, 300) or ""
        ev = f"Filed message from {message.author.display_name}: {line}" if line else None
        member = interaction.guild.get_member(message.author.id) or message.author
        await self._start_from_interaction(interaction, member, None, [ev] if ev else None)

    # ------------------------------------------------------------ /court
    court = app_commands.Group(name="court", description="Degen Court 2.0: a joke courtroom with an AI judge and a secret jury.", guild_only=True)

    @court.command(name="file", description="File a case: accuse someone, attach a message link, or let the AI invent a charge.")
    @app_commands.describe(defendant="Who you're accusing", charge="The charge (leave empty and the AI invents a ridiculous one)",
                           message_link="A message to submit as the main evidence (this server)", tv="Court TV mode: live narration + dramatic reveal")
    async def file(self, interaction: discord.Interaction, defendant: discord.Member, charge: app_commands.Range[str, 0, 120] = "",
                   message_link: str = "", tv: bool = True):
        evidence = []
        if message_link:
            msg = await self.fetch_link(interaction, message_link)
            if isinstance(msg, str):
                return await interaction.response.send_message(msg, ephemeral=True)
            line = chatctx.line_for(msg, self.bot.user.id, 300)
            if line:
                evidence.append(f"Submitted message: {line}")
                if not charge:
                    charge = clean(f"saying '{(msg.content or '')[:70]}'", 100)
        await self._start_from_interaction(interaction, defendant, charge or None, evidence, tv)

    async def fetch_link(self, interaction, link):
        mo = re.search(r"channels/(\d+)/(\d+)/(\d+)", link or "")
        if not mo or int(mo.group(1)) != interaction.guild.id:
            return "That link isn't a message from this server."
        ch = interaction.guild.get_channel(int(mo.group(2)))
        if ch is None or not getattr(ch.permissions_for(interaction.user), "read_message_history", False):
            return "I can't find that message (or you can't see that channel)."
        try:
            return await ch.fetch_message(int(mo.group(3)))
        except discord.HTTPException:
            return "I couldn't open that message."

    @court.command(name="random", description="A ridiculous random case against someone from the recent chat.")
    @app_commands.describe(defendant="Optional: who gets the random case (default: a random recent chatter)")
    async def random_case(self, interaction: discord.Interaction, defendant: discord.Member | None = None):
        if defendant is None:
            pool = []
            try:
                skip = fdb.opted_out_ids(self.db, interaction.guild.id)
                async for x in interaction.channel.history(limit=50):
                    a = x.author
                    if not getattr(a, "bot", False) and a.id not in skip and a.id != interaction.user.id and a not in pool:
                        pool.append(a)
            except Exception:
                pass
            defendant = random.choice(pool) if pool else interaction.user
            defendant = interaction.guild.get_member(defendant.id) or defendant
        await self._start_from_interaction(interaction, defendant, None, ["(Random docket: the court picked this case out of a hat.)"], True, "random")

    @court.command(name="evidence", description="Submit evidence in the current case: text, a screenshot, or a link.")
    @app_commands.describe(text="Your written argument or evidence", screenshot="An image", link="A link")
    async def evidence(self, interaction: discord.Interaction, text: app_commands.Range[str, 0, 500] = "",
                       screenshot: discord.Attachment | None = None, link: app_commands.Range[str, 0, 300] = ""):
        s = self.sessions.get(interaction.channel.id)
        if s is None or s.phase in ("jury", "verdict"):
            return await interaction.response.send_message("There's no case taking evidence in this channel right now.", ephemeral=True)
        parts = []
        if text.strip():
            parts.append(text.strip())
        seen = ""
        if screenshot is not None:
            if (screenshot.content_type or "").startswith("image/"):
                from .. import ai as ai_client
                ai = self.bot.get_cog("AI")
                if ai is not None and ai_client.vision_model():
                    try:
                        seen = await asyncio.wait_for(ai_client.describe_image(ai.http(), screenshot.url, max_chars=240), 12) or ""
                    except Exception:
                        seen = ""
                parts.append(f"[screenshot: {seen if seen and P.is_safe(seen) else screenshot.filename}]")
        if link.strip():
            dom = re.sub(r"^https?://", "", link.strip()).split("/")[0][:60]
            parts.append(f"[link to {dom}]")
        if not parts:
            return await interaction.response.send_message("Give me text, a screenshot or a link.", ephemeral=True)
        item = f"{interaction.user.display_name}: " + " ".join(parts)
        s.evidence.append(item[:600])
        fdb.case_add_evidence(self.db, interaction.guild.id, s.case_id, item[:600])
        await interaction.response.send_message(f"🧾 Evidence entered into the record for case #{s.case_id} by **{discord.utils.escape_markdown(interaction.user.display_name)}**.",
                                                allowed_mentions=NO_PINGS)

    @court.command(name="objection", description="OBJECTION! Interrupt the current trial.")
    @app_commands.describe(reason="Why you object (e.g. 'hearsay', 'leading the witness', 'that's just rude')")
    async def objection(self, interaction: discord.Interaction, reason: app_commands.Range[str, 2, 200] = "hearsay"):
        s = self.sessions.get(interaction.channel.id)
        if s is None or s.phase == "verdict":
            return await interaction.response.send_message("There's nothing to object to. Court isn't in session here.", ephemeral=True)
        if not await P.gate_or_reply(self.bot, interaction):
            return
        r = clean(reason, 200) or "hearsay"
        s.objections.append(f"{interaction.user.display_name}: {r}")
        data = await P.gen_json(self.bot, self.system(interaction.guild.id, (
            "Someone just yelled OBJECTION. Rule on it. Return ONLY JSON: {\"ruling\":\"sustained|overruled\",\"line\":\"<=200 chars, dramatic\"}.")),
            self.case_header(s) + f"\n\nOBJECTION by {interaction.user.display_name}: {r}", 200)
        data = data or {}
        ruling = str(data.get("ruling") or random.choice(("sustained", "overruled"))).lower()
        ruling = ruling if ruling in ("sustained", "overruled") else "overruled"
        line = clean(data.get("line"), 220) or ("Sustained. The jury will disregard that. They won't, but still." if ruling == "sustained"
                                                 else "Overruled. Sit down. You're making the gallery nervous.")
        await interaction.followup.send(f"‼️ **OBJECTION!** — *{discord.utils.escape_markdown(interaction.user.display_name)}: {r}*\n"
                                        f"⚖️ **{ruling.upper()}.** {line}", allowed_mentions=NO_PINGS)
        if s.tv:
            await self.send(interaction.channel, content=random.choice(AUDIENCE))

    @court.command(name="jury", description="(Plaintiff or admin) Skip ahead and open the secret jury vote now.")
    async def jury(self, interaction: discord.Interaction):
        s = self.sessions.get(interaction.channel.id)
        if s is None:
            return await interaction.response.send_message("No case in session here.", ephemeral=True)
        if s.phase in ("jury", "verdict"):
            return await interaction.response.send_message("The jury is already out.", ephemeral=True)
        perms = getattr(interaction.user, "guild_permissions", None)
        if interaction.user.id != s.plaintiff.id and not getattr(perms, "manage_guild", False):
            return await interaction.response.send_message("Only the plaintiff or an admin can rush the jury.", ephemeral=True)
        s.skip.set()
        await interaction.response.send_message("🗳️ The court skips ahead: closing arguments, then the **secret jury vote** opens.")

    @court.command(name="appeal", description="Appeal a guilty verdict (defendant or admin, within 7 days, once per case).")
    @app_commands.describe(case_id="The case number", reason="Why the verdict was wrong")
    async def appeal(self, interaction: discord.Interaction, case_id: int, reason: app_commands.Range[str, 0, 300] = ""):
        g = interaction.guild.id
        row = fdb.case_get(self.db, g, case_id)
        err = self.appeal_error(row, interaction.user)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        defendant = interaction.guild.get_member(row["defendant_id"])
        if defendant is None:
            return await interaction.response.send_message("The defendant isn't in the server anymore.", ephemeral=True)
        if interaction.channel.id in self.sessions:
            return await interaction.response.send_message("Court is busy in this channel. Try another channel or wait.", ephemeral=True)
        ev = [f"Appeal of case #{case_id} filed by {interaction.user.display_name}" + (f": {clean(reason, 300)}" if reason else "")]
        try:
            ev += json.loads(row.get("evidence") or "[]")[-6:]
        except ValueError:
            pass
        await self._start_from_interaction(interaction, defendant, row["charge"], ev, True, "appeal", row)

    @staticmethod
    def appeal_error(row, user, now=None):
        now = time.time() if now is None else now
        if row is None:
            return "No such case."
        if row.get("status") != "closed" or row.get("verdict") not in ("guilty", "custom"):
            return "Only closed guilty (or custom) verdicts can be appealed."
        if row.get("appealed"):
            return "That case was already appealed. The court's patience is finite."
        if row.get("kind") == "appeal":
            return "You can't appeal an appeal. This isn't the Supreme Court."
        if now - (row.get("closed_ts") or 0) > APPEAL_DAYS * 86400:
            return f"Appeals must be filed within {APPEAL_DAYS} days."
        perms = getattr(user, "guild_permissions", None)
        if user.id != row.get("defendant_id") and not getattr(perms, "manage_guild", False):
            return "Only the defendant (or an admin) can appeal."
        return None

    @court.command(name="record", description="Someone's court record, title and past verdicts.")
    async def record(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild.id
        rows = fdb.priors(self.db, g, user.id)
        label, n = fdb.offender_label(rows)
        t = fdb.title_get(self.db, g, user.id)
        lines = [f"#{r['id']} · {r['charge']} → **{(r.get('custom_verdict') or (r.get('verdict') or '?').replace('_', ' '))}**"
                 + (" (appealed)" if r.get("appealed") else "") for r in rows[:10]]
        await interaction.response.send_message(embed=embed(
            f"📁 Court record: {user.display_name}", f"**Status:** {label} · {n} conviction(s)\n**Title:** {t['title'] if t else 'none'}\n\n"
            + ("\n".join(lines) or "Clean record. Suspiciously clean."), BLUE), allowed_mentions=NO_PINGS)

    @court.command(name="judge", description="Judge Degen's career stats and reputation.")
    async def judge(self, interaction: discord.Interaction):
        p = fdb.judge_get(self.db, interaction.guild.id)
        await interaction.response.send_message(embed=embed("⚖️ The Honorable Judge Degen", (
            f"**Reputation:** {p.get('reputation') or fdb.reputation_for(p)}\n**Cases heard:** {p['cases_heard']}\n"
            f"Guilty {p['guilty']} · Not guilty {p['not_guilty']} · Mistrials {p['mistrials']} · Custom {p['custom']} · Overturned {p['overturned']}"), GOLD))

    @court.command(name="docket", description="Recent verdicts in this server.")
    async def docket(self, interaction: discord.Interaction):
        rows = fdb.recent_cases(self.db, interaction.guild.id, 10)
        lines = [f"#{r['id']} · {r['defendant_name']}: {r['charge']} → **{(r.get('custom_verdict') or (r.get('verdict') or '?').replace('_', ' '))}**"
                 for r in rows]
        await interaction.response.send_message(embed=embed("📜 Degen Court docket", "\n".join(lines) or "No cases yet. Go accuse someone.", BLUE),
                                                allowed_mentions=NO_PINGS)

    @court.command(name="settings", description="(Admin) Cosmetic court roles on/off, or clear every court role and title now.")
    @app_commands.describe(action="roles_on, roles_off, or clear (removes all court roles + titles right now)")
    @app_commands.choices(action=[app_commands.Choice(name=x, value=x) for x in ("status", "roles_on", "roles_off", "clear")])
    async def settings(self, interaction: discord.Interaction, action: str = "status"):
        g = interaction.guild.id
        perms = getattr(interaction.user, "guild_permissions", None)
        if action != "status" and not getattr(perms, "manage_guild", False):
            return await interaction.response.send_message("That needs **Manage Server**.", ephemeral=True)
        if action in ("roles_on", "roles_off"):
            self.db.set_setting(g, "court_roles", "1" if action == "roles_on" else "0")
        elif action == "clear":
            await interaction.response.defer(ephemeral=True)
            n = await self.remove_roles(fdb.roles_due(self.db, g=g))
            t = fdb.title_clear(self.db, g)
            return await interaction.followup.send(f"🧽 Removed {n} court role(s) and {t} title(s).", ephemeral=True)
        on = self.db.get_setting(g, "court_roles", "0") == "1"
        await interaction.response.send_message(
            f"Cosmetic court roles: **{'on' if on else 'off'}** (role '{ROLE_NAME}', zero permissions, auto-removed after {ROLE_HOURS}h; "
            "needs my Manage Roles). Everything else in court is titles, fake coins and challenges.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Court(bot))
