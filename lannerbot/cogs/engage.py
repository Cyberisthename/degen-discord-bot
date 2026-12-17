import asyncio
import html
import json
import logging
import os
import random
import time
import urllib.parse
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import content, logic
from ..trivia_bank import TRIVIA
from ..util import BaseCog, OwnerView, coins, embed, feature_on, GOLD, GREEN, RED, BLUE, PURPLE

log = logging.getLogger("lannerbot.engage")

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.environ.get("BOT_TZ", "America/New_York"))
except Exception:  # no tzdata
    TZ = timezone.utc

XP_COOLDOWN = 60
DROP_CHANCE = 0.03
DROP_CHANNEL_COOLDOWN = 15 * 60
TRIVIA_CD = 30
NUM_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"]
REVIVAL_HEADERS = ["💀 Chat is dead.", "🪦 Moment of silence for this channel...", "👀 Hello? Anyone alive?",
                   "🦗 *cricket noises*", "📣 WAKE UP, LOSERS (affectionate)", "🛎️ Ding ding! Chat revival time."]


async def fetch_trivia(session=None):
    """Open Trivia DB if reachable, else local bank. Returns dict."""
    rewards = {"easy": 75, "medium": 125, "hard": 200}
    if session is not None:
        try:
            async with session.get("https://opentdb.com/api.php?amount=1&type=multiple&encode=url3986",
                                   timeout=aiohttp.ClientTimeout(total=5)) as r:
                data = await r.json()
            q = data["results"][0]
            dec = urllib.parse.unquote
            correct = dec(q["correct_answer"])
            answers = [dec(a) for a in q["incorrect_answers"]] + [correct]
            random.shuffle(answers)
            return {"q": dec(q["question"]), "correct": correct, "answers": answers,
                    "reward": rewards.get(q["difficulty"], 100), "difficulty": q["difficulty"]}
        except Exception:
            pass
    q, correct, wrong, diff = random.choice(TRIVIA)
    answers = wrong + [correct]
    random.shuffle(answers)
    return {"q": q, "correct": correct, "answers": answers, "reward": rewards[diff], "difficulty": diff}


def make_minigame():
    """Return (prompt_text, answer, reward)."""
    kind = random.choice(["type", "math", "scramble", "riddle"])
    if kind == "type":
        w = random.choice(content.TYPE_WORDS)
        return f"⌨️ **Typing race!** First to type `{w}` exactly wins!", w, 100
    if kind == "math":
        a, b = random.randint(6, 19), random.randint(6, 19)
        return f"🧮 **Quick math!** What is **{a} × {b}**? First correct answer wins!", str(a * b), 120
    if kind == "scramble":
        w = random.choice(content.SCRAMBLE_WORDS)
        letters = list(w)
        for _ in range(10):
            random.shuffle(letters)
            if "".join(letters) != w:
                break
        return f"🔤 **Unscramble it!** `{''.join(letters)}`. First correct answer wins!", w, 120
    q, a = random.choice(content.RIDDLES)
    return f"🧩 **Riddle time!** {q} First correct answer wins!", a, 150


class DropView(discord.ui.View):
    def __init__(self, cog, amount):
        super().__init__(timeout=300)
        self.cog, self.amount, self.claimed = cog, amount, False
        self.message = None

    @discord.ui.button(label="Grab it!", style=discord.ButtonStyle.success, emoji="🪙")
    async def grab(self, interaction, button):
        if self.claimed:
            return await interaction.response.send_message("Too slow!", ephemeral=True)
        self.claimed = True
        self.cog.db.credit(interaction.guild.id, interaction.user.id, self.amount)
        button.disabled = True
        button.label = "Claimed"
        self.stop()
        await interaction.response.edit_message(
            content=f"💰 {interaction.user.mention} grabbed **{coins(self.amount)}** first!", view=self)

    async def on_timeout(self):
        if not self.claimed and self.message:
            try:
                await self.message.edit(content="The coins rolled away into the void. 💨", view=None)
            except discord.HTTPException:
                pass


class TriviaView(OwnerView):
    def __init__(self, cog, owner, data):
        super().__init__(owner.id, timeout=25)
        self.cog, self.owner, self.data = cog, owner, data
        self.answered = False
        for i, a in enumerate(data["answers"]):
            b = discord.ui.Button(label=a[:80], style=discord.ButtonStyle.primary, row=i // 2)
            b.callback = self.make_cb(a)
            self.add_item(b)

    def make_cb(self, answer):
        async def cb(interaction):
            self.answered = True
            ok = answer == self.data["correct"]
            if ok:
                self.cog.db.credit(interaction.guild.id, interaction.user.id, self.data["reward"])
                e = embed("🧠 Trivia: CORRECT!", f"**{html.unescape(self.data['q'])}**\n\n✅ {answer}\n"
                          f"You earned **{coins(self.data['reward'])}**!", GREEN)
            else:
                e = embed("🧠 Trivia: WRONG", f"**{html.unescape(self.data['q'])}**\n\n❌ {answer}\n"
                          f"The answer was **{self.data['correct']}**. Big yikes.", RED)
            for c in self.children:
                c.disabled = True
            self.stop()
            await interaction.response.edit_message(embed=e, view=self)
        return cb

    async def on_timeout(self):
        if not self.answered and self.message:
            for c in self.children:
                c.disabled = True
            try:
                await self.message.edit(embed=embed(
                    "🧠 Trivia: too slow", f"The answer was **{self.data['correct']}**.", RED), view=self)
            except discord.HTTPException:
                pass


HUMAN_MARK_EVERY = 60   # seconds between persisted "a human talked here" marks per channel (keeps SQLite writes light)


def mark_human(db, g, channel_id, now=None, cache=None):
    """Persist that a real (non-bot) person spoke in this channel. Throttled through cache; survives restarts via kv."""
    now = time.time() if now is None else now
    key = (g, channel_id)
    if cache is not None and now - cache.get(key, 0) < HUMAN_MARK_EVERY:
        return False
    if cache is not None:
        cache[key] = now
    db.kv_set(f"chanhuman:{g}:{channel_id}", now)
    return True


def last_human(db, g, channel_id):
    """Last persisted human-message time in a channel (0 when unknown)."""
    try:
        return float(db.kv_get(f"chanhuman:{g}:{channel_id}", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


class Engage(BaseCog):
    def __init__(self, bot):
        super().__init__(bot)
        self.xp_seen = {}
        self.drop_seen = {}
        self.human_marks = {}   # (guild, channel) -> last persisted human-message time (throttles the kv write)
        self.pending = {}  # channel_id -> dict(answer, reward, expires)
        self.session = None

    async def cog_load(self):
        self.ticker.start()

    async def cog_unload(self):
        self.ticker.cancel()
        if self.session:
            await self.session.close()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    # ------------------------------------------------------------ chat listener
    @commands.Cog.listener()
    async def on_message(self, m: discord.Message):
        if m.author.bot or m.guild is None:
            return
        g, u, now = m.guild.id, m.author.id, time.time()
        rc = self.db.get_setting(g, "revival_channel")
        if rc and int(rc) == m.channel.id:
            self.db.kv_set(f"lastmsg:{g}", now)
        mark_human(self.db, g, getattr(m.channel, "id", 0), now, self.human_marks)
        # pending mini-game answers
        p = self.pending.get(m.channel.id)
        if p and now < p["expires"] and m.content.strip().lower() == p["answer"].lower():
            del self.pending[m.channel.id]
            self.db.credit(g, u, p["reward"])
            await m.reply(f"🏆 {m.author.mention} got it first and wins **{coins(p['reward'])}**!", mention_author=False)
        elif p and now >= p["expires"]:
            del self.pending[m.channel.id]
        # xp
        if feature_on(self.db, g, "xp") and now - self.xp_seen.get((g, u), 0) >= XP_COOLDOWN and m.content:
            self.xp_seen[(g, u)] = now
            await self.give_xp(m, random.randint(15, 25))
        # coin drops
        if (feature_on(self.db, g, "drops") and random.random() < DROP_CHANCE
                and now - self.drop_seen.get(m.channel.id, 0) >= DROP_CHANNEL_COOLDOWN):
            self.drop_seen[m.channel.id] = now
            await self.spawn_drop(m.channel)

    async def give_xp(self, m, gain):
        g, u = m.guild.id, m.author.id
        row = self.db.user(g, u)
        if self.db.cd_remaining(g, u, "xpboost", 0) > 0:
            gain *= 2
        total = row["xp"] + gain
        new_level, _ = logic.level_from_xp(total)
        self.db.set_fields(g, u, xp=total, level=max(new_level, row["level"]))
        if new_level > row["level"]:
            bonus = 50 * new_level
            self.db.credit(g, u, bonus)
            try:
                await m.channel.send(random.choice(content.LEVEL_UP).format(u=m.author.mention, l=new_level, c=bonus))
            except discord.HTTPException:
                pass

    async def spawn_drop(self, channel, amount=None):
        amount = amount or random.randint(50, 300)
        view = DropView(self, amount)
        view.message = await channel.send(f"🪙 {random.choice(content.DROP_FLAVOR)} (**{coins(amount)}**)", view=view)
        return view

    # ------------------------------------------------------------ scheduled posts
    def pick_qotd(self):
        used = json.loads(self.db.kv_get("qotd_used", "[]"))
        pool = [i for i in range(len(content.QOTD)) if i not in used]
        if not pool:
            used, pool = [], list(range(len(content.QOTD)))
        i = random.choice(pool)
        self.db.kv_set("qotd_used", json.dumps(used + [i]))
        return content.QOTD[i]

    async def post_qotd(self, channel):
        q = self.pick_qotd()
        e = embed("❓ Question of the Day", f"**{q}**\n\nAnswer below! Best/funniest answer gets my respect (and nothing else).", PURPLE)
        return await channel.send(embed=e)

    async def post_revival(self, channel):
        header = random.choice(REVIVAL_HEADERS)
        kind = random.choices(["prompt", "poll", "game", "drop"], [35, 25, 25, 15])[0]
        if kind == "prompt":
            text = None
            guild = getattr(channel, "guild", None)
            gid = getattr(guild, "id", None)
            if isinstance(gid, int) and feature_on(self.db, gid, "ai"):
                ai = self.bot.get_cog("AI")
                if ai:
                    text = await ai.revival_prompt(guild_id=gid)
            return await channel.send(f"{header}\n{text or random.choice(content.PROMPTS)}")
        if kind == "poll":
            a, b = random.choice(content.WYR)
            msg = await channel.send(embed=embed(f"{header} Would you rather...", f"🅰️ **{a}**\n\n🅱️ **{b}**", PURPLE))
            for r in ("🅰️", "🅱️"):
                await msg.add_reaction(r)
            return msg
        if kind == "game":
            text, answer, reward = make_minigame()
            self.pending[channel.id] = {"answer": answer, "reward": reward, "expires": time.time() + 600}
            return await channel.send(f"{header}\n{text}\nPrize: **{coins(reward)}**")
        await channel.send(header)
        return await self.spawn_drop(channel, random.randint(100, 400))

    async def last_human_activity(self, guild, channel):
        ts = self.db.kv_get(f"lastmsg:{guild.id}")
        if ts:
            return float(ts)
        try:
            async for m in channel.history(limit=30):
                if not m.author.bot:
                    return m.created_at.timestamp()
        except discord.HTTPException:
            pass
        return time.time()  # unknown: start the clock now

    async def tick_guild(self, guild, now=None):
        g = guild.id
        now_dt = now or datetime.now(TZ)
        # QOTD
        qc = self.db.get_setting(g, "qotd_channel")
        if qc and feature_on(self.db, g, "qotd"):
            hour = int(self.db.get_setting(g, "qotd_hour", "12"))
            today = now_dt.strftime("%Y-%m-%d")
            if now_dt.hour >= hour and self.db.kv_get(f"qotd_last:{g}") != today:
                ch = guild.get_channel(int(qc))
                self.db.kv_set(f"qotd_last:{g}", today)
                if ch:
                    await self.post_qotd(ch)
        # dead chat revival
        rc = self.db.get_setting(g, "revival_channel")
        if rc and feature_on(self.db, g, "revival"):
            if 0 <= now_dt.hour < 8:  # let people sleep
                return
            ch = guild.get_channel(int(rc))
            if not ch:
                return
            hours = float(self.db.get_setting(g, "revival_hours", "6"))
            human = await self.last_human_activity(guild, ch)
            last_rev = float(self.db.kv_get(f"lastrev:{g}", 0) or 0)
            if last_rev and last_rev >= human:
                return   # already revived this quiet stretch: stay quiet until a real person talks again (no AFK-chat spam)
            if time.time() - human >= hours * 3600:
                self.db.kv_set(f"lastrev:{g}", time.time())
                await self.post_revival(ch)

    @tasks.loop(minutes=5)
    async def ticker(self):
        for guild in list(self.bot.guilds):
            try:
                await self.tick_guild(guild)
            except Exception:
                log.exception("tick failed for guild %s", guild.id)

    @ticker.before_loop
    async def before_ticker(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ commands
    @app_commands.command(description="See your level, XP and rank.")
    @app_commands.describe(user="Whose rank card")
    async def rank(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild.id
        row = self.db.user(g, user.id)
        level, into = logic.level_from_xp(row["xp"])
        need = logic.xp_for_level(level)
        filled = int(10 * into / need)
        bar = "🟩" * filled + "⬛" * (10 - filled)
        e = embed(f"{user.display_name}'s rank", f"Level **{level}**\n{bar} {into}/{need} XP\nServer rank: **#{self.db.rank_of(g, user.id)}**", BLUE)
        await interaction.response.send_message(embed=e)

    @app_commands.command(description="Answer a trivia question for coins.")
    async def trivia(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "trivia", TRIVIA_CD)
        if left:
            return await interaction.response.send_message(f"Chill, next question in {int(left)}s.", ephemeral=True)
        self.db.cd_set(g, u, "trivia")
        await interaction.response.defer()
        data = await fetch_trivia(self.http())
        view = TriviaView(self, interaction.user, data)
        e = embed("🧠 Trivia", f"**{html.unescape(data['q'])}**\n\nDifficulty: {data['difficulty']} | Prize: {coins(data['reward'])} | 25s", BLUE)
        view.message = await interaction.followup.send(embed=e, view=view, wait=True)

    @app_commands.command(description="Would you rather... (vote with reactions)")
    async def wouldyourather(self, interaction: discord.Interaction):
        a, b = random.choice(content.WYR)
        await interaction.response.send_message(embed=embed("🤔 Would you rather...", f"🅰️ **{a}**\n\n🅱️ **{b}**", PURPLE))
        msg = await interaction.original_response()
        for r in ("🅰️", "🅱️"):
            await msg.add_reaction(r)

    @app_commands.command(description="Make a quick poll. Separate options with |  (up to 9). No options = yes/no.")
    @app_commands.describe(question="What are you asking?", options="Options separated by |  e.g. pizza | tacos | sushi")
    async def poll(self, interaction: discord.Interaction, question: str, options: str | None = None):
        opts = [o.strip() for o in (options or "").split("|") if o.strip()]
        if len(opts) > 9:
            return await interaction.response.send_message("Max 9 options.", ephemeral=True)
        if len(opts) == 1:
            return await interaction.response.send_message("Give at least 2 options (or none for yes/no).", ephemeral=True)
        if opts:
            desc = "\n".join(f"{NUM_EMOJI[i]} {o}" for i, o in enumerate(opts))
            reactions = NUM_EMOJI[:len(opts)]
        else:
            desc, reactions = "👍 Yes\n👎 No", ["👍", "👎"]
        await interaction.response.send_message(embed=embed(f"📊 {question}", desc, BLUE))
        msg = await interaction.original_response()
        for r in reactions:
            await msg.add_reaction(r)


async def setup(bot):
    await bot.add_cog(Engage(bot))
