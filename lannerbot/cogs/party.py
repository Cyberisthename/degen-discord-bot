"""Party stuff: hangman, wordle, emoji guess, counting, giveaways, confessions, AFK, reminders, snipe, starboard."""
import asyncio
import logging
import random
import re
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import games, logic
from ..memory import is_clean
from ..util import BaseCog, OwnerView, coins, embed, fmt_duration, in_thread, GOLD, GREEN, RED, BLUE, PURPLE

log = logging.getLogger("lannerbot.party")
NO_PINGS = discord.AllowedMentions.none()
USER_PINGS = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)
WORDLE_CD = 3600
SNIPE_TTL = 600


# ------------------------------------------------------------------ hangman
class GuessModal(discord.ui.Modal):
    def __init__(self, view):
        super().__init__(title="Hangman guess")
        self.view = view
        self.guess = discord.ui.TextInput(label="A letter, or the whole word", min_length=1, max_length=20)
        self.add_item(self.guess)

    async def on_submit(self, interaction):
        await self.view.handle(interaction, str(self.guess.value))


class HangmanView(discord.ui.View):
    MAX_WRONG = 6

    def __init__(self, cog, word, reward=150):
        super().__init__(timeout=300)
        self.cog, self.word, self.reward = cog, word, reward
        self.guessed, self.wrong = set(), set()
        self.over = False
        self.message = None

    def build(self, note=""):
        w = len(self.wrong)
        return embed(f"{games.HANGMAN_STAGES[w]} Hangman", (
            f"`{games.hangman_mask(self.word, self.guessed)}`\n\nWrong ({w}/{self.MAX_WRONG}): "
            f"{' '.join(sorted(self.wrong)) or '-'}\nAnyone can guess! Solver wins **{coins(self.reward)}**.\n{note}"), PURPLE)

    @discord.ui.button(label="Guess", style=discord.ButtonStyle.primary, emoji="🔤")
    async def guess_btn(self, interaction, button):
        if self.over:
            return await interaction.response.defer()
        await interaction.response.send_modal(GuessModal(self))

    async def handle(self, interaction, raw):
        if self.over:
            return await interaction.response.defer()
        g = re.sub(r"[^a-z]", "", raw.lower())
        if not g:
            return await interaction.response.send_message("Letters only.", ephemeral=True)
        note = ""
        if len(g) > 1:
            if g == self.word:
                self.guessed |= set(self.word)
                return await self.win(interaction)
            self.wrong.add(g[:12])
            note = f"❌ **{g}** isn't it."
        elif g in self.guessed or g in self.wrong:
            return await interaction.response.send_message("Already guessed.", ephemeral=True)
        elif g in self.word:
            self.guessed.add(g)
            note = f"✅ **{g.upper()}** is in the word ({interaction.user.display_name})."
            if set(self.word) <= self.guessed:
                return await self.win(interaction)
        else:
            self.wrong.add(g)
            note = f"❌ no **{g.upper()}**."
        if len(self.wrong) >= self.MAX_WRONG:
            return await self.lose(interaction)
        await interaction.response.edit_message(embed=self.build(note), view=self)

    async def win(self, interaction):
        self.over = True
        self.stop()
        self.cog.db.credit(interaction.guild.id, interaction.user.id, self.reward)
        e = self.build(f"🏆 {interaction.user.mention} solved it: **{self.word}** (+{coins(self.reward)})")
        e.color = GREEN
        self.children[0].disabled = True
        await interaction.response.edit_message(embed=e, view=self)

    async def lose(self, interaction):
        self.over = True
        self.stop()
        e = self.build(f"💀 Dead. The word was **{self.word}**.")
        e.color = RED
        self.children[0].disabled = True
        await interaction.response.edit_message(embed=e, view=self)

    async def on_timeout(self):
        self.over = True
        if self.message:
            try:
                self.children[0].disabled = True
                await self.message.edit(embed=self.build(f"⌛ Time's up. It was **{self.word}**."), view=self)
            except discord.HTTPException:
                pass


# ------------------------------------------------------------------ wordle
class WordleModal(discord.ui.Modal):
    def __init__(self, view):
        super().__init__(title="Wordle guess")
        self.view = view
        self.guess = discord.ui.TextInput(label="5-letter word", min_length=5, max_length=5)
        self.add_item(self.guess)

    async def on_submit(self, interaction):
        await self.view.handle(interaction, str(self.guess.value))


class WordleView(OwnerView):
    def __init__(self, cog, owner_id, guild_id, answer):
        super().__init__(owner_id, timeout=600)
        self.cog, self.guild_id, self.answer = cog, guild_id, answer
        self.rows = []
        self.over = False

    def build(self, note=""):
        board = "\n".join(f"{games.wordle_row(r, self.answer)} `{r.upper()}`" for r in self.rows) or "No guesses yet."
        return embed("🟩 Wordle", f"{board}\n\nGuesses: {len(self.rows)}/6\n{note}", GREEN)

    @discord.ui.button(label="Guess", style=discord.ButtonStyle.primary, emoji="🔤")
    async def guess_btn(self, interaction, button):
        await interaction.response.send_modal(WordleModal(self))

    async def handle(self, interaction, raw):
        w = raw.strip().lower()
        if self.over or len(w) != 5 or not w.isalpha():
            return await interaction.response.send_message("Five letters, a-z only.", ephemeral=True)
        self.rows.append(w)
        if w == self.answer:
            self.over = True
            self.stop()
            reward = max(150, 700 - 100 * (len(self.rows) - 1))
            self.cog.db.credit(self.guild_id, self.owner_id, reward)
            self.cog.db.stat_add(self.guild_id, self.owner_id, "wordles")
            self.children[0].disabled = True
            return await interaction.response.edit_message(
                embed=self.build(f"🎉 Solved in **{len(self.rows)}**! +{coins(reward)}"), view=self)
        if len(self.rows) >= 6:
            self.over = True
            self.stop()
            self.children[0].disabled = True
            return await interaction.response.edit_message(
                embed=self.build(f"💀 Out of guesses. The word was **{self.answer}**."), view=self)
        await interaction.response.edit_message(embed=self.build(), view=self)


# ------------------------------------------------------------------ giveaways
class GiveawayView(discord.ui.View):
    def __init__(self, cog, gid):
        super().__init__(timeout=None)
        self.cog, self.gid = cog, gid

    @discord.ui.button(label="Enter", style=discord.ButtonStyle.success, emoji="🎉", custom_id="degen:giveaway")
    async def enter(self, interaction, button):
        row = self.cog.db.giveaway_get(self.gid)
        if not row or row["done"]:
            return await interaction.response.send_message("This giveaway is over.", ephemeral=True)
        if interaction.user.id == row["host"]:
            return await interaction.response.send_message("You're the host.", ephemeral=True)
        if self.cog.db.giveaway_enter(self.gid, interaction.user.id):
            n = len(self.cog.db.giveaway_entries(self.gid))
            return await interaction.response.send_message(f"You're in! ({n} entered)", ephemeral=True)
        await interaction.response.send_message("You're already entered.", ephemeral=True)


EMOJI_REWARD = 150


AFK_NOTICE_COOLDOWN = 120   # seconds before the same AFK notice can repeat in the same channel


class Party(BaseCog):
    def __init__(self, bot):
        super().__init__(bot)
        self.snipes = {}
        self.edits = {}
        self.emoji_active = set()
        self.afk_notices = {}   # (guild, channel, afk user) -> last notice time

    async def cog_load(self):
        self.party_ticker.start()
        def _open_giveaways():
            return list(self.db.conn.execute("SELECT id, message_id FROM giveaways WHERE done=0 AND message_id>0"))
        for row in await in_thread(_open_giveaways):
            try:  # re-attach the Enter button after a restart
                self.bot.add_view(GiveawayView(self, row["id"]), message_id=row["message_id"])
            except Exception:
                log.exception("could not restore giveaway view")

    async def cog_unload(self):
        self.party_ticker.cancel()

    # ------------------------------------------------------------ hangman / wordle / emoji guess
    @app_commands.command(description="Start a hangman game anyone in the channel can play.")
    async def hangman(self, interaction: discord.Interaction):
        view = HangmanView(self, random.choice(games.HANGMAN_WORDS))
        await interaction.response.send_message(embed=view.build("Hit **Guess**!"), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(description="Play wordle (6 guesses). Solve it for coins, faster = more.")
    async def wordle(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        left = self.db.cd_remaining(g, u, "wordle", WORDLE_CD)
        if left:
            return await interaction.response.send_message(f"Next wordle in **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "wordle")
        view = WordleView(self, u, g, random.choice(games.WORDLE_WORDS))
        await interaction.response.send_message(embed=view.build("🟩 right spot · 🟨 wrong spot · ⬛ not in word"), view=view, ephemeral=True)

    @app_commands.command(description="Guess the movie/game/thing from the emojis. First to type it wins!")
    async def emojiguess(self, interaction: discord.Interaction):
        ch = interaction.channel.id
        if ch in self.emoji_active:
            return await interaction.response.send_message("There's already a puzzle running here.", ephemeral=True)
        puzzle, answer = random.choice(games.EMOJI_PUZZLES)
        self.emoji_active.add(ch)
        try:
            await interaction.response.send_message(embed=embed(
                "🧩 Emoji guess", f"# {puzzle}\nFirst person to type the answer in chat wins **{coins(EMOJI_REWARD)}**. 30 seconds!", PURPLE))

            def check(m):
                return (m.channel.id == ch and not m.author.bot and games.emoji_answer_ok(m.content, answer))
            try:
                msg = await self.bot.wait_for("message", check=check, timeout=30)
            except asyncio.TimeoutError:
                return await interaction.followup.send(f"⌛ Nobody got it. It was **{answer}**.")
            self.db.credit(interaction.guild.id, msg.author.id, EMOJI_REWARD)
            await interaction.followup.send(f"🏆 {msg.author.mention} got it: **{answer}**! +{coins(EMOJI_REWARD)}", allowed_mentions=USER_PINGS)
        finally:
            self.emoji_active.discard(ch)

    # ------------------------------------------------------------ counting game
    def counting_state(self, g):
        return (int(self.db.kv_get(f"count:{g}", 0)), int(self.db.kv_get(f"countlast:{g}", 0)),
                int(self.db.kv_get(f"counthigh:{g}", 0)))

    async def handle_counting(self, m):
        g = m.guild.id
        cid = self.db.get_setting(g, "counting_channel")
        if not cid or int(cid) != m.channel.id:
            return False
        text = m.content.strip()
        if not re.fullmatch(r"\d{1,9}", text):
            return False
        cur, last, high = self.counting_state(g)
        n = int(text)
        if n == cur + 1 and m.author.id != last:
            self.db.kv_set(f"count:{g}", n)
            self.db.kv_set(f"countlast:{g}", m.author.id)
            if n > high:
                self.db.kv_set(f"counthigh:{g}", n)
            try:
                await m.add_reaction("✅")
            except discord.HTTPException:
                pass
            if n % 100 == 0:
                self.db.credit(g, m.author.id, 100)
                try:
                    await m.channel.send(f"🎉 **{n}!** {m.author.mention} hit the milestone and gets **{coins(100)}**.", allowed_mentions=USER_PINGS)
                except discord.HTTPException:
                    pass
            return True
        why = "counted twice in a row" if n == cur + 1 else f"said {n} instead of {cur + 1}"
        self.db.kv_set(f"count:{g}", 0)
        self.db.kv_set(f"countlast:{g}", 0)
        try:
            await m.add_reaction("❌")
            await m.channel.send(f"💥 {m.author.mention} {why} and ruined it at **{cur}**. Best ever: **{max(high, cur)}**. Start again from **1**.",
                                 allowed_mentions=USER_PINGS)
        except discord.HTTPException:
            pass
        return True

    @app_commands.command(description="See the counting game's current number and record.")
    async def counting(self, interaction: discord.Interaction):
        cur, last, high = self.counting_state(interaction.guild.id)
        cid = self.db.get_setting(interaction.guild.id, "counting_channel")
        await interaction.response.send_message(embed=embed(
            "🔢 Counting", f"Channel: {f'<#{cid}>' if cid else 'not set (admins: `/setup counting`)'}\nCurrent: **{cur}**\nRecord: **{high}**", BLUE))

    # ------------------------------------------------------------ listeners: counting, afk, snipe, starboard
    @commands.Cog.listener()
    async def on_message(self, m: discord.Message):
        if m.author.bot or m.guild is None:
            return
        g = m.guild.id
        await self.handle_counting(m)
        if self.db.afk_clear(g, m.author.id):
            try:
                await m.channel.send(f"👋 Welcome back {m.author.mention}, I took you off AFK.", allowed_mentions=USER_PINGS, delete_after=10)
            except discord.HTTPException:
                pass
        for u in getattr(m, "mentions", [])[:5]:
            row = self.db.afk_get(g, u.id)
            if row and u.id != m.author.id:
                key, now = (g, getattr(m.channel, "id", 0), u.id), time.time()
                if now - self.afk_notices.get(key, 0) < AFK_NOTICE_COOLDOWN:
                    continue   # already told this channel recently: no back-to-back AFK spam
                self.afk_notices[key] = now
                if len(self.afk_notices) > 500:
                    self.afk_notices = {k: v for k, v in self.afk_notices.items() if now - v < AFK_NOTICE_COOLDOWN}
                try:
                    await m.reply(f"💤 **{u.display_name}** is AFK: {row['reason']} (since {fmt_duration(time.time() - row['ts'])} ago)",
                                  mention_author=False, allowed_mentions=NO_PINGS)
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_message_delete(self, m: discord.Message):
        if m.author.bot or m.guild is None or not m.content:
            return
        self.snipes[m.channel.id] = (m.author.display_name, m.content[:1000], time.time())

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.author.bot or before.guild is None or not before.content or before.content == after.content:
            return
        self.edits[before.channel.id] = (before.author.display_name, before.content[:1000], after.content[:1000], time.time())

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if str(payload.emoji) != "⭐" or not payload.guild_id:
            return
        g = payload.guild_id
        sb = self.db.get_setting(g, "starboard_channel")
        if not sb:
            return
        guild = self.bot.get_guild(g)
        if guild is None or self.db.kv_get(f"star:{payload.message_id}"):
            return
        try:
            ch = guild.get_channel(payload.channel_id) or await guild.fetch_channel(payload.channel_id)
            msg = await ch.fetch_message(payload.message_id)
        except discord.HTTPException:
            return
        stars = sum(r.count for r in msg.reactions if str(r.emoji) == "⭐")
        need = int(self.db.get_setting(g, "starboard_min", 3))
        if stars < need or msg.author.bot or int(sb) == ch.id:
            return
        target = guild.get_channel(int(sb))
        if target is None:
            return
        self.db.kv_set(f"star:{payload.message_id}", 1)
        e = discord.Embed(description=msg.content[:2000] or "(attachment)", color=GOLD)
        e.set_author(name=msg.author.display_name, icon_url=getattr(getattr(msg.author, "display_avatar", None), "url", None))
        if msg.attachments:
            e.set_image(url=msg.attachments[0].url)
        e.add_field(name="Source", value=f"[Jump to message]({msg.jump_url})")
        try:
            await target.send(f"⭐ **{stars}** in {ch.mention}", embed=e, allowed_mentions=NO_PINGS)
            self.db.credit(g, msg.author.id, 50)
        except discord.HTTPException:
            pass

    @app_commands.command(description="Show the last deleted message in this channel.")
    async def snipe(self, interaction: discord.Interaction):
        s = self.snipes.get(interaction.channel.id)
        if not s or time.time() - s[2] > SNIPE_TTL:
            return await interaction.response.send_message("Nothing to snipe. Clean channel.", ephemeral=True)
        await interaction.response.send_message(embed=embed("🔫 Sniped", f"**{s[0]}** deleted:\n{discord.utils.escape_mentions(s[1])}", RED), allowed_mentions=NO_PINGS)

    @app_commands.command(description="Show the last edited message in this channel.")
    async def editsnipe(self, interaction: discord.Interaction):
        s = self.edits.get(interaction.channel.id)
        if not s or time.time() - s[3] > SNIPE_TTL:
            return await interaction.response.send_message("Nobody's been editing. Suspicious.", ephemeral=True)
        await interaction.response.send_message(embed=embed(
            "✏️ Edit sniped", f"**{s[0]}** changed:\n~~{discord.utils.escape_mentions(s[1])}~~\n→ {discord.utils.escape_mentions(s[2])}", PURPLE), allowed_mentions=NO_PINGS)

    # ------------------------------------------------------------ afk / remind / confess
    @app_commands.command(description="Go AFK. I'll tell people who ping you.")
    async def afk(self, interaction: discord.Interaction, reason: app_commands.Range[str, 1, 100] = "touching grass"):
        if not is_clean(reason):
            return await interaction.response.send_message("Pick a different reason.", ephemeral=True)
        self.db.afk_set(interaction.guild.id, interaction.user.id, discord.utils.escape_mentions(reason))
        await interaction.response.send_message(f"💤 {interaction.user.mention} is now AFK: {discord.utils.escape_mentions(reason)}", allowed_mentions=NO_PINGS)

    @app_commands.command(description="Remind me later, e.g. /remind 30m take out the trash.")
    @app_commands.describe(when="Like 10m, 2h, 1d or 1h30m", what="What to remind you about")
    async def remind(self, interaction: discord.Interaction, when: str, what: app_commands.Range[str, 1, 200]):
        secs = games.parse_duration(when)
        if not secs or secs < 10 or secs > 30 * 86400:
            return await interaction.response.send_message("Give me a time between 10s and 30d, like `15m` or `2h30m`.", ephemeral=True)
        if self.db.remind_pending_count(interaction.user.id) >= 25:
            return await interaction.response.send_message("You have 25 reminders already. Chill.", ephemeral=True)
        ts = time.time() + secs
        self.db.remind_add(interaction.guild.id, interaction.channel.id, interaction.user.id, ts, what)
        await interaction.response.send_message(f"⏰ Got it. I'll remind you in **{fmt_duration(secs)}**: {discord.utils.escape_mentions(what)}", ephemeral=True)

    @app_commands.command(description="Post an anonymous confession to the confessions channel.")
    @app_commands.describe(text="Your confession (anonymous, nobody can see who sent it)")
    async def confess(self, interaction: discord.Interaction, text: app_commands.Range[str, 5, 1500]):
        g, u = interaction.guild.id, interaction.user.id
        cid = self.db.get_setting(g, "confession_channel")
        ch = interaction.guild.get_channel(int(cid)) if cid else None
        if ch is None:
            return await interaction.response.send_message("No confessions channel yet. An admin needs `/setup confessions`.", ephemeral=True)
        if not is_clean(text):
            return await interaction.response.send_message("Nope. Keep it clean (no slurs/sexual stuff/private info).", ephemeral=True)
        left = self.db.cd_remaining(g, u, "confess", 60)
        if left:
            return await interaction.response.send_message(f"Slow down. **{fmt_duration(left)}**.", ephemeral=True)
        self.db.cd_set(g, u, "confess")
        n = int(self.db.kv_get(f"confnum:{g}", 0)) + 1
        self.db.kv_set(f"confnum:{g}", n)
        safe = discord.utils.escape_mentions(text)
        try:
            await ch.send(embed=embed(f"🤫 Anonymous confession #{n}", safe, PURPLE), allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            return await interaction.response.send_message("I can't post in the confessions channel.", ephemeral=True)
        await interaction.response.send_message(f"Posted as confession **#{n}**. Nobody can see it was you.", ephemeral=True)

    # ------------------------------------------------------------ giveaways
    giveaway = app_commands.Group(name="giveaway", description="Run giveaways.", guild_only=True)

    @giveaway.command(name="start", description="Start a giveaway. A number prize is paid from YOUR wallet.")
    @app_commands.describe(prize="Coins (e.g. 500, 2k) or a text prize", duration="Like 10m, 2h, 1d", winners="How many winners")
    async def giveaway_start(self, interaction: discord.Interaction, prize: app_commands.Range[str, 1, 100],
                             duration: str, winners: app_commands.Range[int, 1, 10] = 1):
        g, u = interaction.guild.id, interaction.user.id
        secs = games.parse_duration(duration)
        if not secs or secs < 10 or secs > 14 * 86400:
            return await interaction.response.send_message("Duration must be between 10s and 14d (e.g. `30m`).", ephemeral=True)
        pc, text = 0, discord.utils.escape_mentions(prize)
        if re.fullmatch(r"[\d.,]+[kKmM]?", prize.strip()):
            amt, err = logic.parse_bet(prize, self.db.balance(g, u), 10)
            if err:
                return await interaction.response.send_message(err, ephemeral=True)
            self.db.debit(g, u, amt)
            pc, text = amt, f"{amt:,} coins"
        gid = self.db.giveaway_create(g, interaction.channel.id, u, pc, text, winners, time.time() + secs)
        e = embed("🎉 GIVEAWAY", f"**Prize:** {text}\n**Winners:** {winners}\n**Host:** {interaction.user.mention}\nEnds in **{fmt_duration(secs)}**. Press the button!", GOLD)
        await interaction.response.send_message(embed=e, view=GiveawayView(self, gid))
        msg = await interaction.original_response()
        self.db.giveaway_set_message(gid, msg.id)

    @giveaway.command(name="end", description="End one of your giveaways right now.")
    async def giveaway_end(self, interaction: discord.Interaction, giveaway_id: int):
        row = self.db.giveaway_get(giveaway_id)
        if not row or row["guild_id"] != interaction.guild.id or row["done"]:
            return await interaction.response.send_message("No active giveaway with that id.", ephemeral=True)
        if row["host"] != interaction.user.id and not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("Only the host (or an admin) can end it.", ephemeral=True)
        await interaction.response.send_message("Ending it…", ephemeral=True)
        await self.finish_giveaway(row)

    async def finish_giveaway(self, row, rng=random):
        """Pick winners, pay coin prizes, announce. Returns the list of winner ids."""
        self.db.giveaway_done(row["id"])
        entries = self.db.giveaway_entries(row["id"])
        g = row["guild_id"]
        winners = rng.sample(entries, min(row["winners"], len(entries))) if entries else []
        if row["prize_coins"]:
            if winners:
                share, extra = divmod(row["prize_coins"], len(winners))
                for i, w in enumerate(winners):
                    self.db.credit(g, w, share + (extra if i == 0 else 0))
            else:
                self.db.credit(g, row["host"], row["prize_coins"])  # nobody entered: refund
        guild = self.bot.get_guild(g)
        ch = guild.get_channel(row["channel_id"]) if guild else None
        if ch:
            text = (f"🎉 Giveaway ended! **{row['prize_text']}** goes to " + ", ".join(f"<@{w}>" for w in winners) + "!"
                    if winners else f"🎉 Giveaway for **{row['prize_text']}** ended with no entries.")
            try:
                await ch.send(text, allowed_mentions=USER_PINGS)
            except discord.HTTPException:
                pass
        return winners

    # ------------------------------------------------------------ background: reminders + giveaways
    async def party_tick(self, now=None):
        now = now or time.time()
        for row in self.db.giveaway_due(now):
            try:
                await self.finish_giveaway(row)
            except Exception:
                log.exception("giveaway %s failed", row["id"])
        for r in self.db.remind_due(now):
            self.db.remind_done(r["id"])
            text = f"⏰ <@{r['user_id']}> reminder: {discord.utils.escape_mentions(r['text'])}"
            guild = self.bot.get_guild(r["guild_id"])
            ch = guild.get_channel(r["channel_id"]) if guild else None
            try:
                if ch:
                    await ch.send(text, allowed_mentions=USER_PINGS)
                else:
                    user = await self.bot.fetch_user(r["user_id"])
                    await user.send(text)
            except discord.HTTPException:
                pass

    @tasks.loop(seconds=20)
    async def party_ticker(self):
        try:
            await self.party_tick()
        except Exception:
            log.exception("party tick failed")

    @party_ticker.before_loop
    async def _before_party(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Party(bot))
