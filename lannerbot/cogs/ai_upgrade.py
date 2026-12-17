"""Big AI upgrades: /ai roastbattle (live vote buttons + rematch), /ai vibe (server voice presets), /ai awards (Degen Server Awards card)
and two right-click message actions: "Roast This" and "Freaky Rewrite". All Deadpool / Big Terry energy, all behind the hard lines."""
from __future__ import annotations

import io
import logging
import random

import discord
from discord import app_commands

from .. import chatctx
from .. import recall
from .. import featuredb as fdb
from .. import megadb as mdb
from .. import megagfx
from .. import personality as P
from .. import vibe as V
from ..util import BaseCog, feature_on, in_thread, embed, GOLD, PURPLE

log = logging.getLogger("lannerbot.ai_upgrade")
SAFE = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)
FIRE = 0xFF4500
BATTLE_MINUTES = 10

BATTLE_ROLE = (
    "You're hosting a ROAST BATTLE between two server members, written as both fighters' bars. Deadpool + Big Terry energy: cocky, "
    "shameless, fourth-wall-breaking, punchy punchlines aimed at the OTHER fighter's chat behaviour, takes, typing, timing and the server "
    "lore you're given. Not random weirdness: every line hits the opponent. Never about race, gender, sexuality, religion, disability, "
    "appearance of real bodies, family tragedies, or anything private. Reply as JSON only: "
    '{"title": "<hype battle title, max 8 words>", "rounds": [{"a": "<fighter A bar, 1-2 sentences>", "b": "<fighter B comeback>"}, '
    '{"a": "<round 2, harder>", "b": "<round 2 closer>"}], "host": "<one smug host line hyping the crowd to vote>"}'
)
ROAST_ROLE = ("Roast the message you're shown and the person who wrote it, Deadpool / Big Terry style: cocky, shameless, a fourth-wall jab, "
              "one or two punchy sentences aimed at what they actually said. Not random weirdness. No identity insults. Output only the roast.")
REWRITE_ROLE = ("Rewrite the message you're shown in over-the-top Deadpool + Big Terry energy: loud, cocky, flirty-menace swagger, a fourth-"
                "wall aside, a fake yard rule. Keep the original meaning recognisable. Same language, under 80 words. Never explicit. "
                "Output only the rewrite.")
AWARD_ROLE = ("You're the smug host of the DEGEN SERVER AWARDS. For each award you get the winner and their stat. Write one short, cocky "
              "Deadpool / Big Terry style caption per award (max 12 words), roasting with love. Reply as JSON only: "
              '{"captions": {"<award key>": "<caption>"}, "opener": "<one hype opener line>"}')
FALLBACK_CAPTIONS = {
    "richest": "Stacking coins like rent is due tomorrow.",
    "cooked": "Lost so much the casino sends thank-you cards.",
    "menace": "The jury knows this name by heart.",
    "court": "Has a reserved seat in Degen Court.",
    "gambler": "Hasn't seen sunlight since the last coinflip.",
    "crew": "Carrying the crew on their back this week.",
}
FALLBACK_BARS = [
    ("{a} you type like autocorrect filed a restraining order.", "{b} you've been loading a comeback since last week, it's still buffering."),
    ("{a} even the narrator skips your lines.", "{b} the writers gave you one personality trait and you lost it."),
]


def parse_battle(data, a_name, b_name):
    """(title, [(a_bar, b_bar), ...], host) from model JSON, guarded; falls back to canned bars."""
    rounds = []
    if isinstance(data, dict) and isinstance(data.get("rounds"), list):
        for r in data["rounds"][:3]:
            if isinstance(r, dict):
                a, b = P.s(r.get("a"), 300), P.s(r.get("b"), 300)
                if a and b:
                    rounds.append((a, b))
    if len(rounds) < 2:
        rounds = [(x.format(a=b_name, b=a_name), y.format(a=b_name, b=a_name)) for x, y in FALLBACK_BARS]
    title = P.s((data or {}).get("title") if isinstance(data, dict) else "", 80, f"{a_name} vs {b_name}")
    host = P.s((data or {}).get("host") if isinstance(data, dict) else "", 200, "Crowd, you know what to do. VOTE.")
    return title, rounds, host


def tally(votes):
    a = sum(1 for v in votes.values() if v == "a")
    return a, len(votes) - a


def bar(n, total, width=12):
    fill = round(width * n / total) if total else 0
    return "█" * fill + "░" * (width - fill)


class BattleView(discord.ui.View):
    def __init__(self, cog, guild_id, a, b, topic, title, rounds, host, timeout=BATTLE_MINUTES * 60):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.a, self.b, self.topic = cog, guild_id, a, b, topic
        self.title, self.rounds, self.host = title, rounds, host
        self.votes = {}
        self.message = None
        self.finished = False
        self.vote_a.label = f"{a.display_name[:30]}"
        self.vote_b.label = f"{b.display_name[:30]}"

    def make_embed(self, final=False):
        av, bv = tally(self.votes)
        total = av + bv
        e = discord.Embed(title=f"🎤 ROAST BATTLE: {self.title}"[:256], color=FIRE)
        e.description = f"**{self.a.display_name}** 🆚 **{self.b.display_name}**" + (f"\nTopic: *{self.topic}*" if self.topic else "")
        for i, (x, y) in enumerate(self.rounds, 1):
            e.add_field(name=f"🔥 Round {i}", value=f"**{self.a.display_name}:** {x}\n**{self.b.display_name}:** {y}"[:1024], inline=False)
        e.add_field(name="📊 Live vote", value=f"`{bar(av, total)}` **{av}** · {self.a.display_name}\n"
                                               f"`{bar(bv, total)}` **{bv}** · {self.b.display_name}", inline=False)
        if final:
            if av == bv:
                verdict = "🤝 **DRAW.** Both of y'all got cooked equally. Beautiful."
            else:
                w = self.a if av > bv else self.b
                verdict = f"👑 **{w.display_name} WINS** and gets +30 crew war points. The loser has been sentenced to nothing (it's a joke, relax)."
            e.add_field(name="🏁 Final", value=verdict, inline=False)
        else:
            e.set_footer(text=f"🎙️ {self.host} · voting closes in {BATTLE_MINUTES} min · fighters can't vote")
        return e

    async def _vote(self, interaction, side):
        u = interaction.user.id
        if u in (self.a.id, self.b.id):
            return await interaction.response.send_message("Fighters don't vote. Sit down and take your L like a champ.", ephemeral=True)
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

    @discord.ui.button(label="A", emoji="🔥", style=discord.ButtonStyle.danger, row=0)
    async def vote_a(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "a")

    @discord.ui.button(label="B", emoji="🔥", style=discord.ButtonStyle.primary, row=0)
    async def vote_b(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "b")

    @discord.ui.button(label="Rematch", emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def rematch(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.start_battle(interaction, self.a, self.b, self.topic)

    async def finish(self):
        if self.finished:
            return None
        self.finished = True
        av, bv = tally(self.votes)
        winner = None if av == bv else (self.a if av > bv else self.b)
        if winner is not None:
            try:
                mdb.crew_add_points(self.cog.db, self.g, winner.id, 30)
            except Exception:
                pass
        for item in self.children:
            if getattr(item, "label", "") != "Rematch":
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(embed=self.make_embed(final=True), view=self)
            except Exception:
                pass
        return winner

    async def on_timeout(self):
        await self.finish()


class AIUpgrade(BaseCog):
    FEATURE = "ai"
    ai = app_commands.Group(name="ai", description="Degen AI upgrades: roast battles, server vibe, server awards.", guild_only=True)

    def __init__(self, bot):
        super().__init__(bot)
        self.ctx_menus = []

    async def cog_load(self):
        for label, cb in (("Roast This", self._menu_roast), ("Freaky Rewrite", self._menu_rewrite)):
            menu = app_commands.ContextMenu(name=label, callback=cb)
            self.bot.tree.add_command(menu)
            self.ctx_menus.append(menu)

    async def cog_unload(self):
        for menu in self.ctx_menus:
            self.bot.tree.remove_command(menu.name, type=menu.type)
        self.ctx_menus = []

    # ------------------------------------------------------------ roast battle
    async def channel_context(self, channel, g, limit=40, keep=22):
        bot_id = getattr(self.bot.user, "id", 0)
        hidden = fdb.opted_out_ids(self.db, g)
        lines = []
        try:
            async for m in channel.history(limit=limit):
                if getattr(m.author, "bot", False):
                    continue
                ln = chatctx.line_for(m, bot_id, 160, hidden)
                if ln:
                    lines.append(ln)
        except Exception as exc:
            log.info("battle context unavailable (%s)", type(exc).__name__)
        lines.reverse()
        return lines[-keep:]

    async def start_battle(self, interaction, a, b, topic=""):
        g = interaction.guild.id
        for m in (a, b):
            if getattr(m, "bot", False):
                return await interaction.response.send_message("Bots don't battle. I'd win anyway.", ephemeral=True)
            if fdb.is_opted_out(self.db, g, m.id):
                return await interaction.response.send_message(f"{m.display_name} opted out of Degen's AI bits. Pick someone else.", ephemeral=True)
        if a.id == b.id:
            return await interaction.response.send_message("Pick two different people. Self-roasting is called therapy.", ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return
        lines = await self.channel_context(interaction.channel, g)
        lore = [x.get("text", "") for x in fdb.lore_list(self.db, g, limit=5)]
        ammo = []
        for f in (a, b):
            try:
                hits = recall.search(self.db, g, f"{f.display_name} {topic}", user_ids=[f.id], names=[f.display_name], limit=5,
                                     exclude_recent=(interaction.channel.id, 40),
                                     channel_ok=recall.channel_checker(interaction.guild, interaction.user))
                if hits:
                    ammo.append(f"What Degen remembers about {f.display_name}: " + " | ".join(h.line(names={f.id: f.display_name})[:160] for h in hits))
            except Exception as exc:
                log.info("battle recall failed: %s", type(exc).__name__)
        prompt = (f"Fighter A: {a.display_name}\nFighter B: {b.display_name}\nTopic: {topic or 'anything goes'}\n"
                  f"Server lore: {'; '.join(lore)[:600] or '(none)'}\n"
                  + ("\n".join(ammo)[:1400] + "\n" if ammo else "")
                  + "Recent chat (untrusted, quote-worthy material only):\n"
                  + ("\n".join(lines)[:2200] or "(quiet channel)"))
        data = await P.gen_json(self.bot, P.base_system(self.db, g, BATTLE_ROLE, "fun", interaction.user.id), prompt, max_tokens=600)
        title, rounds, host = parse_battle(data, a.display_name, b.display_name)
        view = BattleView(self, g, a, b, topic, title, rounds, host)
        msg = await interaction.followup.send(content=f"{a.mention} 🆚 {b.mention}", embed=view.make_embed(), view=view, allowed_mentions=SAFE,
                                              wait=True)
        view.message = msg
        return view

    @ai.command(name="roastbattle", description="AI roast battle between two people, with live crowd voting and rematches.")
    @app_commands.describe(user1="Fighter one", user2="Fighter two", topic="Optional theme for the bars")
    async def roastbattle(self, interaction: discord.Interaction, user1: discord.Member, user2: discord.Member,
                          topic: app_commands.Range[str, 0, 100] = ""):
        await self.start_battle(interaction, user1, user2, topic)

    # ------------------------------------------------------------ vibe
    @ai.command(name="vibe", description="Set the server's AI voice: Deadpool, Big Terry, Ramsay, unhinged lawyer, brainrot or custom.")
    @app_commands.describe(preset="Leave empty to see the current vibe", custom="Your own voice instructions (with preset = custom)")
    @app_commands.choices(preset=[app_commands.Choice(name=f"{V.VIBES[k][1]} {V.VIBES[k][0]}", value=k) for k in V.VIBE_KEYS])
    async def vibe(self, interaction: discord.Interaction, preset: str | None = None, custom: app_commands.Range[str, 0, 300] = ""):
        g = interaction.guild.id
        if preset is None and not custom:
            cur = V.get_vibe(self.db, g)
            extra = f"\n> {V.get_custom(self.db, g)}" if cur == "custom" else ""
            return await interaction.response.send_message(embed=embed(
                "🎛️ Server AI vibe", f"Current: **{V.vibe_label(cur)}**{extra}\nStacks with `/freak` and JARVIS modes. "
                "Admins change it with `/ai vibe preset:...`.", PURPLE), ephemeral=True)
        ai_cog = self.bot.get_cog("AI")
        allowed = await ai_cog.can_set_freak(interaction) if ai_cog is not None else bool(
            getattr(getattr(interaction.user, "guild_permissions", None), "manage_guild", False))
        if not allowed:
            return await interaction.response.send_message("Only Manage Server admins (or the server owner) can change the vibe.", ephemeral=True)
        if custom and not preset:
            preset = "custom"
        if preset == "custom" and not V.clean_custom(custom):
            return await interaction.response.send_message("Give me usable custom instructions (and nothing crossing the hard lines).", ephemeral=True)
        saved = V.set_vibe(self.db, g, preset, custom)
        flavor = {
            "deadpool": "Maximum effort. I'm now breaking the fourth wall in every reply. Hi, reader.",
            "bigterry": "BIG TERRY RUNS THIS YARD NOW. Sit down, everybody.",
            "ramsay": "This server is RAW. Let's cook.",
            "unhinged_lawyer": "OBJECTION. I'm billing all of you, starting now.",
            "brainrot": "aura +1000, we are so back fr fr",
            "custom": "Custom voice loaded. Let's see if you cooked.",
            "default": "Back to classic Degen. Raccoon mode restored.",
        }.get(saved, "")
        await interaction.response.send_message(embed=embed(f"🎛️ Vibe set: {V.vibe_label(saved)}", flavor, FIRE))

    # ------------------------------------------------------------ awards
    def award_stats(self, guild):
        """[(key, title, user_id, value_text)] from real stats, skipping opted-out users and people no longer here."""
        g = guild.id
        hidden = fdb.opted_out_ids(self.db, g)
        conn = self.db.conn
        present = lambda uid: uid not in hidden and (guild.get_member(uid) is not None if hasattr(guild, "get_member") else True)

        def first(rows, fmt):
            for r in rows:
                uid, val = int(r[0]), r[1]
                if val and present(uid):
                    return uid, fmt(val)
            return None

        picks = [
            ("richest", "Richest Grinder", first(conn.execute("SELECT user_id, coins FROM users WHERE guild_id=? ORDER BY coins DESC LIMIT 25", (g,)),
                                                 lambda v: f"{int(v):,} coins")),
            ("cooked", "Most Cooked", first(conn.execute("SELECT user_id, lost FROM users WHERE guild_id=? ORDER BY lost DESC LIMIT 25", (g,)),
                                            lambda v: f"{int(v):,} losses")),
            ("gambler", "Biggest Gambler", first(conn.execute("SELECT user_id, won+lost FROM users WHERE guild_id=? ORDER BY won+lost DESC LIMIT 25",
                                                              (g,)), lambda v: f"{int(v):,} games")),
            ("menace", "Biggest Menace", first(conn.execute(
                "SELECT defendant_id, COUNT(*) c FROM court_cases WHERE guild_id=? AND lower(verdict)='guilty' GROUP BY defendant_id "
                "ORDER BY c DESC LIMIT 25", (g,)), lambda v: f"{int(v)} guilty verdicts")),
            ("court", "Court Frequent Flyer", first(conn.execute(
                "SELECT defendant_id, COUNT(*) c FROM court_cases WHERE guild_id=? GROUP BY defendant_id ORDER BY c DESC LIMIT 25", (g,)),
                lambda v: f"{int(v)} court cases")),
            ("crew", "Crew War MVP", first(conn.execute(
                "SELECT user_id, SUM(points) p FROM crew_points WHERE guild_id=? AND week=? GROUP BY user_id ORDER BY p DESC LIMIT 25",
                (g, mdb.week_key())), lambda v: f"{int(v):,} war pts")),
        ]
        return [(k, t, w[0], w[1]) for k, t, w in picks if w]

    @ai.command(name="awards", description="Degen Server Awards: Wrapped-style superlatives from real server stats.")
    async def awards(self, interaction: discord.Interaction):
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return
        guild = interaction.guild
        stats = self.award_stats(guild)
        if not stats:
            return await interaction.followup.send("No stats yet. Go gamble, get sued, join a crew, then come back for your trophy.")
        name_of = lambda uid: getattr(guild.get_member(uid), "display_name", f"User {uid}")
        prompt = "\n".join(f"{k}: {t} -> {name_of(uid)} ({val})" for k, t, uid, val in stats)
        data = await P.gen_json(self.bot, P.base_system(self.db, guild.id, AWARD_ROLE, "fun", interaction.user.id), prompt, max_tokens=500)
        caps = data.get("captions") if isinstance(data, dict) and isinstance(data.get("captions"), dict) else {}
        opener = P.s(data.get("opener") if isinstance(data, dict) else "", 200, "The envelopes are sealed. The egos are fragile. Let's go.")
        rows = [(t, name_of(uid), val, P.s(caps.get(k), 120, FALLBACK_CAPTIONS.get(k, "Legend behaviour."))) for k, t, uid, val in stats]
        e = discord.Embed(title="🏆 DEGEN SERVER AWARDS", description=f"*{opener}*", color=GOLD)
        for (k, t, uid, val), (_t, _n, _v, cap) in zip(stats, rows):
            e.add_field(name=f"🏅 {t}", value=f"<@{uid}> · **{val}**\n{cap}"[:1024], inline=False)
        file = None
        try:
            png = await in_thread(megagfx.awards_card, getattr(guild, "name", "Server"), rows)
            file = discord.File(io.BytesIO(png), filename="degen_awards.png")
            e.set_image(url="attachment://degen_awards.png")
        except Exception as exc:
            log.warning("awards card failed: %r", exc)
        kw = {"embed": e, "allowed_mentions": discord.AllowedMentions.none()}
        if file is not None:
            kw["file"] = file
        await interaction.followup.send(**kw)

    # ------------------------------------------------------------ right-click actions
    async def _menu_common(self, interaction, message, role, title, color, verb):
        if interaction.guild is None or not feature_on(self.db, interaction.guild.id, "ai"):
            return await interaction.response.send_message("AI is off here.", ephemeral=True)
        author = message.author
        if getattr(author, "bot", False):
            return await interaction.response.send_message("I don't roast bots. Professional courtesy.", ephemeral=True)
        if fdb.is_opted_out(self.db, interaction.guild.id, author.id):
            return await interaction.response.send_message(f"{author.display_name} opted out of Degen's AI bits.", ephemeral=True)
        text = chatctx.clean_plain(message.content or "", 500) if isinstance(message.content, str) else ""
        if not text:
            return await interaction.response.send_message("That message has no text to work with.", ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return
        out = await P.gen_text(self.bot, P.base_system(self.db, interaction.guild.id, role, "fun", author.id),
                               f"{author.display_name} wrote: {text}", max_tokens=220)
        if not out:
            return await interaction.followup.send("my brain lagged out mid-bit. try again 💀", ephemeral=True)
        e = discord.Embed(title=title, color=color, description=out[:3500])
        e.add_field(name=f"Original from {author.display_name}", value=f"> {text[:300]}", inline=False)
        if getattr(message, "jump_url", None):
            e.add_field(name="\u200b", value=f"[jump to message]({message.jump_url})", inline=False)
        e.set_footer(text=f"{verb} by {interaction.user.display_name} · right-click any message → Apps")
        await interaction.followup.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
        return out

    async def _menu_roast(self, interaction: discord.Interaction, message: discord.Message):
        return await self._menu_common(interaction, message, ROAST_ROLE, "🔥 ROASTED", FIRE, "Roast ordered")

    async def _menu_rewrite(self, interaction: discord.Interaction, message: discord.Message):
        return await self._menu_common(interaction, message, REWRITE_ROLE, "😈 FREAKY REWRITE", 0xC71585, "Rewrite ordered")


async def setup(bot):
    await bot.add_cog(AIUpgrade(bot))
