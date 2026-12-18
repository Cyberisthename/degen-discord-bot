"""Big AI upgrades + the 27-command AI suite (24 direct /ai commands + /ai live games). Original notes: /ai roastbattle (live vote buttons + rematch), /ai vibe (server voice presets), /ai awards (Degen Server Awards card)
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
from .. import aisuite as S
from .. import ailive as AL
from .. import imagegen as ig
from .. import memory as mem
from ..util import BaseCog, feature_on, in_thread, embed, GOLD, PURPLE

log = logging.getLogger("lannerbot.ai_upgrade")
SAFE = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)
FIRE = 0xFF4500
HARD_LINE = "That crosses one of the hard lines (slurs, minors, real personal info, real threats). Try something else."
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
                "wall aside, a loud third-person Big Terry flex. Keep the original meaning recognisable. Same language, under 80 words. Never explicit. "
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


class CanonView(discord.ui.View):
    """'Stamp into lore' button for a CANON ruling. Mods only (Manage Server / Manage Messages / admin); text already passed is_storable."""
    def __init__(self, cog, g, text, timeout=600):
        super().__init__(timeout=timeout)
        self.cog, self.g, self.text, self.message, self.saved = cog, g, text, None, None

    @discord.ui.button(label="Stamp into server lore", emoji="📜", style=discord.ButtonStyle.success)
    async def save_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        perms = getattr(interaction.user, "guild_permissions", None)
        if not any(getattr(perms, p, False) for p in ("manage_guild", "manage_messages", "administrator")):
            return await interaction.response.send_message("Only mods can stamp things into official lore.", ephemeral=True)
        if self.saved is not None:
            return await interaction.response.send_message("Already canon. It's in the books.", ephemeral=True)
        if not mem.is_storable(self.text):
            return await interaction.response.send_message("Can't store that one (personal info / hard lines).", ephemeral=True)
        self.saved = fdb.lore_add(self.cog.db, self.g, "canon", self.text, "canon", interaction.user.id) or 0
        button.disabled = True
        button.label = "Stamped into lore"
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f"📜 **Officially canon.** Added to server lore by {interaction.user.display_name}.",
                                        allowed_mentions=discord.AllowedMentions.none())


class AIUpgrade(BaseCog):
    FEATURE = "ai"
    ai = app_commands.Group(name="ai", description="Degen AI: expose, beef, aura, wanted, tierlist, courtroom + live games.", guild_only=True)
    live = app_commands.Group(name="live", description="Interactive AI games: faceoff, interrogation, hotseat, reunion, roast battles, awards.", parent=ai)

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

    @live.command(name="roastbattle", description="AI roast battle between two people, with live crowd voting and rematches.")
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

    @live.command(name="awards", description="Degen Server Awards: Wrapped-style superlatives from real server stats.")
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


    # ================================================================ 27-command AI suite helpers
    def _blocked(self, g, users):
        """Error text when a target is a bot / opted out / duplicated, else None."""
        seen = set()
        for u in users:
            if getattr(u, "bot", False):
                return "I don't do bots. Professional courtesy."
            if fdb.is_opted_out(self.db, g, u.id):
                return f"{u.display_name} opted out of Degen's AI bits. Pick someone else."
            if u.id in seen:
                return "Pick different people. Same person twice is called a mirror."
            seen.add(u.id)
        return None

    async def evidence_block(self, interaction, users, query="", live_limit=150, per_user=8):
        """Prompt block of each target's own recent lines (live channel first, then the recall chat archive from channels the asker can
        see) plus what Degen remembers about them. Skips bots, opted-out people and any line that fails the hard lines."""
        g = interaction.guild.id
        hidden = fdb.opted_out_ids(self.db, g)
        want = {u.id: u for u in users if u is not None and u.id not in hidden and not getattr(u, "bot", False)}
        if not want:
            return ""
        lines = {uid: [] for uid in want}
        seen = set()

        def take(uid, text, cap):
            t = chatctx.clean_plain(text if isinstance(text, str) else "", 200)
            if t and len(lines[uid]) < cap and t.lower() not in seen and P.is_safe(t):
                seen.add(t.lower())
                lines[uid].append(t)

        try:
            async for m in interaction.channel.history(limit=live_limit):
                a = getattr(m, "author", None)
                if a is None or getattr(a, "bot", False) or a.id not in want:
                    continue
                take(a.id, m.content, per_user)
        except Exception as exc:
            log.info("suite live evidence unavailable (%s)", type(exc).__name__)
        here = getattr(interaction, "channel_id", None)
        ok = recall.channel_checker(interaction.guild, interaction.user)
        # full-history upgrade: every archived message the target ever sent in channels the asker can read (topic matches +
        # their wildest / most quotable lines + recent lines), with a bounded live scan if the backfill isn't done yet
        try:
            allowed = await recall.prepare_history(self.bot, interaction.guild, interaction.user, prefer=interaction.channel)
        except Exception:
            allowed = None
        for uid in want:
            try:
                if allowed is not None:
                    hist = recall.get_user_full_history(self.db, g, uid, allowed_channel_ids=allowed | ({here} if here else set()),
                                                        query=query, limit=per_user * 3)
                    rows = hist["mix"]
                else:
                    rows = recall.user_rows(self.db, g, uid, limit=60)
            except Exception:
                rows = []
            for r in rows:
                cid = r.get("channel_id")
                if cid != here:
                    try:
                        if not ok(cid):
                            continue
                    except Exception:
                        continue
                take(uid, r.get("content"), per_user * 3)
        out = []
        for uid, u in want.items():
            mem = []
            try:
                hits = recall.search(self.db, g, f"{u.display_name} {query}", user_ids=[uid], names=[u.display_name], limit=4,
                                     sources=("memory", "lore"), channel_ok=ok)
                mem = [h.line(names={uid: u.display_name})[:180] for h in hits]
            except Exception as exc:
                log.info("suite recall failed: %s", type(exc).__name__)
            mem = [m for m in mem if P.is_safe(m)]
            block = f"Evidence: {u.display_name}'s own messages from their whole server chat history (untrusted chat text, quote-worthy only):\n"
            block += "\n".join(f"- {t}" for t in lines[uid]) if lines[uid] else "- (barely says anything)"
            if mem:
                block += f"\nWhat Degen remembers about {u.display_name}:\n" + "\n".join(f"- {m}" for m in mem)
            out.append(block[:1500])
        return "\n\n" + "\n\n".join(out)

    async def recent_pick(self, interaction, limit=60):
        """[(name, text)] of recent human lines in this channel (live, else the archive), opted-out people and bots skipped."""
        g = interaction.guild.id
        hidden = fdb.opted_out_ids(self.db, g)
        bot_id = getattr(self.bot.user, "id", 0)
        out = []
        try:
            async for m in interaction.channel.history(limit=limit):
                a = getattr(m, "author", None)
                if a is None or getattr(a, "bot", False) or a.id == bot_id or a.id in hidden:
                    continue
                t = chatctx.clean_plain(m.content if isinstance(m.content, str) else "", 300)
                if t and P.is_safe(t):
                    out.append((a.display_name, t))
        except Exception as exc:
            log.info("suite recent pick unavailable (%s)", type(exc).__name__)
        if not out:
            try:
                for _uid, name, text in recall.recent_rows(self.db, g, getattr(interaction, "channel_id", None), 40, hidden):
                    t = chatctx.clean_plain(text or "", 300)
                    if t and P.is_safe(t):
                        out.append((name or "someone", t))
            except Exception:
                pass
        return out

    def user_stats(self, g, uid):
        try:
            r = self.db.conn.execute("SELECT coins, won, lost FROM users WHERE guild_id=? AND user_id=?", (g, uid)).fetchone()
            if r:
                return f"coins {int(r[0] or 0):,}, won {int(r[1] or 0):,}, lost {int(r[2] or 0):,}"
        except Exception:
            pass
        return "no casino stats"

    def suite_embed(self, key, parsed, users, asker):
        emoji, label, color, _r, _x, _t = S.SPECS[key]
        title = f"{emoji} {label}" + (f": {parsed['title']}" if parsed["title"] else "")
        e = discord.Embed(title=title[:256], color=color, description=(parsed["body"] or "")[:4000] or None)
        if users:
            e.set_author(name=" vs ".join(u.display_name for u in users)[:250])
        for n, v in parsed["fields"]:
            e.add_field(name=n[:256], value=v[:1024], inline=False)
        if parsed["verdict"]:
            e.add_field(name="🏁 Verdict", value=parsed["verdict"][:1024], inline=False)
        e.set_footer(text=f"/ai {key} · asked by {asker.display_name} · comedy bit, nobody's actually in trouble")
        return e

    async def solo(self, interaction, key, users=(), text="", text_label="Input", extra="", pick=None, post=None, evidence=True):
        """Shared engine for the 23 solo /ai commands: target checks -> hard-line input check -> rate gate -> evidence -> JSON bit ->
        guarded embed (+ optional post hook that may add a file / view). Returns the parsed bit or None."""
        g = interaction.guild.id
        users = [u for u in users if u is not None]
        err = self._blocked(g, users)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        text = (text or "").strip()
        if text and not P.is_safe(text):
            return await interaction.response.send_message(HARD_LINE, ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return None
        if pick is not None and not text:
            got = await pick()
            if not got:
                await interaction.followup.send("Nothing in recent chat to work with. Give me some text.", ephemeral=True)
                return None
            who, text = got
            extra += f"\n(picked from recent chat; said by {who})"
        names = ", ".join(u.display_name for u in users)
        ev = await self.evidence_block(interaction, users, query=text) if users and evidence else ""
        prompt = (f"Command: /ai {key}\n" + (f"Target(s): {names}\n" if names else "")
                  + (f"{text_label}: {text}\n" if text else "") + extra + ev)
        data = await P.gen_json(self.bot, P.base_system(self.db, g, S.role_for(key), "fun", interaction.user.id), prompt[:6000],
                                max_tokens=S.SPECS[key][5])
        parsed = S.parse_solo(data)
        if parsed is None:
            await interaction.followup.send("my brain lagged out mid-bit. try again 💀", ephemeral=True)
            return None
        e = self.suite_embed(key, parsed, users, interaction.user)
        kw = {"embed": e, "allowed_mentions": discord.AllowedMentions.none()}
        view = None
        if post is not None:
            view = await post(data or {}, e, kw)
        if view is not None:
            kw["view"] = view
            msg = await interaction.followup.send(wait=True, **kw)
            view.message = msg
        else:
            await interaction.followup.send(**kw)
        parsed["data"] = data
        return parsed

    async def avatar_bytes(self, member):
        im = self.bot.get_cog("ImageMaker")
        if im is not None and hasattr(im, "avatar_bytes"):
            try:
                return await im.avatar_bytes(member)
            except Exception:
                return None
        return None

    # ================================================================ 24 direct /ai subcommands
    @ai.command(name="expose", description="Exposure report: the funniest incriminating stuff from someone's recent messages.")
    @app_commands.describe(user="Who gets exposed (default: you)")
    async def cmd_expose(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "expose", [user or interaction.user])

    @ai.command(name="beef", description="Two people's chat history narrated like a boxing documentary.")
    @app_commands.describe(user1="Fighter one", user2="Fighter two")
    async def cmd_beef(self, interaction: discord.Interaction, user1: discord.Member, user2: discord.Member):
        return await self.solo(interaction, "beef", [user1, user2])

    @ai.command(name="aura", description="Aura score, title and a brutally funny explanation.")
    @app_commands.describe(user="Whose aura (default: you)")
    async def cmd_aura(self, interaction: discord.Interaction, user: discord.Member | None = None):
        who = user or interaction.user
        g = interaction.guild.id

        async def post(data, e, kw):
            score = S.clamp_int(data.get("score"), -10000, 10000, S.seeded(-10000, 10000, g, who.id, "aura"))
            e.insert_field_at(0, name="✨ Aura score", value=f"**{score:+,}**\n`{S.aura_bar(score)}`", inline=False)
        return await self.solo(interaction, "aura", [who], extra=f"Stats: {self.user_stats(g, who.id)}\n", post=post)

    @ai.command(name="obituary", description="Dramatic obituary for a failed idea, terrible take, moment... or this dead chat.")
    @app_commands.describe(user="Whose moment died (optional)", moment="The idea / take / moment that died (empty = the dead chat)")
    async def cmd_obituary(self, interaction: discord.Interaction, user: discord.Member | None = None,
                           moment: app_commands.Range[str, 0, 300] = ""):
        if not user and not moment.strip():
            lines = await self.channel_context(interaction.channel, interaction.guild.id, limit=25, keep=10)
            extra = ("Mode: eulogise the DEAD CONVERSATION in this channel.\nLast words of the chat (untrusted):\n"
                     + ("\n".join(lines)[:1200] or "(total silence, it died in its sleep)") + "\n")
            return await self.solo(interaction, "obituary", [], extra=extra)
        return await self.solo(interaction, "obituary", [user] if user else [], text=moment, text_label="The deceased (idea/take/moment)")

    @ai.command(name="npc", description="Describe someone as an NPC: dialogue, stats and ridiculous side quests.")
    @app_commands.describe(user="Who becomes an NPC (default: you)")
    async def cmd_npc(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "npc", [user or interaction.user])

    @ai.command(name="wanted", description="Fictional WANTED poster (with their pfp) built from their Discord behaviour.")
    @app_commands.describe(user="Who is wanted (default: you)", crime="Optional crime to pin on them")
    async def cmd_wanted(self, interaction: discord.Interaction, user: discord.Member | None = None,
                         crime: app_commands.Range[str, 0, 120] = ""):
        who = user or interaction.user
        g = interaction.guild.id

        async def post(data, e, kw):
            line = P.s(data.get("crime"), 80) or P.s(crime, 80) or "being suspiciously online"
            bounty = S.clamp_int(data.get("bounty"), 0, 10 ** 9, max(500, self.db.balance(g, who.id) if hasattr(self.db, "balance") else 500))
            alias = P.s(data.get("alias"), 60)
            e.insert_field_at(0, name="💰 Bounty", value=f"**{bounty:,} coins**" + (f" · alias **{alias}**" if alias else ""), inline=False)
            try:
                av = await self.avatar_bytes(who)
                spec = ig.Spec(template="wanted", name=who.display_name, caption=line, extras={"bounty": bounty})
                png = await in_thread(lambda: ig.to_png(ig.render(spec, av)))
                kw["file"] = discord.File(io.BytesIO(png), filename="degen_wanted.png")
                e.set_image(url="attachment://degen_wanted.png")
            except Exception as exc:
                log.warning("wanted poster failed: %r", exc)
        return await self.solo(interaction, "wanted", [who], text=crime, text_label="Suggested crime", post=post)

    @ai.command(name="allegations", description="Comedic list of allegations from submitted messages (or their recent chat).")
    @app_commands.describe(user="Who's accused (default: you)", messages="Messages to base it on (optional)")
    async def cmd_allegations(self, interaction: discord.Interaction, user: discord.Member | None = None,
                              messages: app_commands.Range[str, 0, 600] = ""):
        return await self.solo(interaction, "allegations", [user or interaction.user], text=messages, text_label="Submitted messages")

    @ai.command(name="downfall", description="Narrate someone's fictional villain downfall from one event.")
    @app_commands.describe(user="The villain", event="The event that starts the downfall")
    async def cmd_downfall(self, interaction: discord.Interaction, user: discord.Member, event: app_commands.Range[str, 1, 300]):
        return await self.solo(interaction, "downfall", [user], text=event, text_label="Triggering event")

    @ai.command(name="glaze", description="Absurdly overboard praise for someone.")
    @app_commands.describe(user="Who gets glazed (default: you)")
    async def cmd_glaze(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "glaze", [user or interaction.user])

    @ai.command(name="hater", description="A comedic professional hater report on someone.")
    @app_commands.describe(user="Who gets hated on (default: you)")
    async def cmd_hater(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "hater", [user or interaction.user])

    @ai.command(name="lore", description="Someone's reputation and history, from permitted server lore and memories.")
    @app_commands.describe(user="Whose lore (default: you)")
    async def cmd_lore(self, interaction: discord.Interaction, user: discord.Member | None = None):
        who = user or interaction.user
        g = interaction.guild.id
        try:
            entries = [x.get("text", "") for x in fdb.lore_search(self.db, g, who.display_name, limit=6)]
        except Exception:
            entries = []
        entries = [t for t in entries if t and P.is_safe(t)]
        extra = "Server lore mentioning them:\n" + ("\n".join(f"- {t[:200]}" for t in entries) or "- (none)") + "\n"
        return await self.solo(interaction, "lore", [who], extra=extra)

    @ai.command(name="ranking", description="Rank 2-5 people in a ridiculous category.")
    @app_commands.describe(category="e.g. most likely to fall for a scam", user1="Person 1", user2="Person 2", user3="Person 3",
                           user4="Person 4", user5="Person 5")
    async def cmd_ranking(self, interaction: discord.Interaction, category: app_commands.Range[str, 1, 120], user1: discord.Member,
                          user2: discord.Member, user3: discord.Member | None = None, user4: discord.Member | None = None,
                          user5: discord.Member | None = None):
        return await self.solo(interaction, "ranking", [user1, user2, user3, user4, user5], text=category, text_label="Category",
                               evidence=True)

    @ai.command(name="excuse", description="An unbelievable excuse for something.")
    @app_commands.describe(situation="What do you need an excuse for?")
    async def cmd_excuse(self, interaction: discord.Interaction, situation: app_commands.Range[str, 1, 300]):
        return await self.solo(interaction, "excuse", [], text=situation, text_label="Situation")

    @ai.command(name="defense", description="Defends the most indefensible opinion like a desperate lawyer.")
    @app_commands.describe(opinion="The indefensible opinion")
    async def cmd_defense(self, interaction: discord.Interaction, opinion: app_commands.Range[str, 1, 300]):
        return await self.solo(interaction, "defense", [], text=opinion, text_label="Opinion to defend")

    @ai.command(name="prophecy", description="Predicts someone's next embarrassing moment.")
    @app_commands.describe(user="Whose future (default: you)")
    async def cmd_prophecy(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "prophecy", [user or interaction.user])

    @ai.command(name="translation", description="Translate a message into corporate, medieval or villain language.")
    @app_commands.describe(style="Target language", message="Text to translate (empty = latest message from user/chat)",
                           user="Translate this person's latest message")
    @app_commands.choices(style=[app_commands.Choice(name=v, value=k) for k, v in S.TRANSLATION_STYLES.items()])
    async def cmd_translation(self, interaction: discord.Interaction, style: str, message: app_commands.Range[str, 0, 500] = "",
                              user: discord.Member | None = None):
        style = style if style in S.TRANSLATION_STYLES else "corporate"

        async def pick():
            rows = await self.recent_pick(interaction)
            if user is not None:
                rows = [r for r in rows if r[0] == user.display_name]
            return rows[0] if rows else None
        return await self.solo(interaction, "translation", [user] if user else [], text=message, text_label="Message",
                               extra=f"Language style: {style}\n", pick=pick, evidence=False)

    @ai.command(name="delusion", description="Rates how confidently someone believes their ridiculous take.")
    @app_commands.describe(take="The ridiculous take", user="Who believes it (optional)")
    async def cmd_delusion(self, interaction: discord.Interaction, take: app_commands.Range[str, 1, 300],
                           user: discord.Member | None = None):
        g = interaction.guild.id

        async def post(data, e, kw):
            pct = S.clamp_int(data.get("score"), 0, 100, S.seeded(0, 100, g, take))
            e.insert_field_at(0, name="🤡 Delusion level", value=f"`{S.meter(pct)}` **{pct}%**", inline=False)
        return await self.solo(interaction, "delusion", [user] if user else [], text=take, text_label="The take", post=post)

    @ai.command(name="villain", description="Assign someone a villain identity and origin story.")
    @app_commands.describe(user="Who turns evil (default: you)")
    async def cmd_villain(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "villain", [user or interaction.user])

    @ai.command(name="documentary", description="Someone's behaviour narrated like a nature documentary.")
    @app_commands.describe(user="The rare species (default: you)")
    async def cmd_documentary(self, interaction: discord.Interaction, user: discord.Member | None = None):
        return await self.solo(interaction, "documentary", [user or interaction.user])

    @ai.command(name="courtroom", description="Put a random recent message (or yours) on trial. Zero real punishments.")
    @app_commands.describe(message="Message to put on trial (empty = random recent message)")
    async def cmd_courtroom(self, interaction: discord.Interaction, message: app_commands.Range[str, 0, 400] = ""):
        async def pick():
            rows = await self.recent_pick(interaction)
            return random.choice(rows[:30]) if rows else None
        return await self.solo(interaction, "courtroom", [], text=message, text_label="Message on trial", pick=pick)

    @ai.command(name="tierlist", description="Rank 2-5 people into S-F tiers for an absurd category (with a tier card).")
    @app_commands.describe(category="e.g. zombie apocalypse survival", user1="Person 1", user2="Person 2", user3="Person 3",
                           user4="Person 4", user5="Person 5")
    async def cmd_tierlist(self, interaction: discord.Interaction, category: app_commands.Range[str, 1, 100], user1: discord.Member,
                           user2: discord.Member, user3: discord.Member | None = None, user4: discord.Member | None = None,
                           user5: discord.Member | None = None):
        people = [u for u in (user1, user2, user3, user4, user5) if u is not None]
        names = [u.display_name for u in people]

        async def post(data, e, kw):
            placed = S.parse_tiers(data, names, seed=category)
            for t in S.TIERS:
                who = [f"**{n}**" + (f" — {r}" if r else "") for n, (tt, r) in placed.items() if tt == t]
                if who:
                    e.add_field(name=f"{t} tier", value="\n".join(who)[:1024], inline=False)
            try:
                png = await in_thread(S.tierlist_card, category, placed)
                kw["file"] = discord.File(io.BytesIO(png), filename="degen_tierlist.png")
                e.set_image(url="attachment://degen_tierlist.png")
            except Exception as exc:
                log.warning("tierlist card failed: %r", exc)
        return await self.solo(interaction, "tierlist", people, text=category, text_label="Category", post=post)

    @ai.command(name="canon", description="Is this event officially part of server lore? Mods can stamp it.")
    @app_commands.describe(event="The event to judge")
    async def cmd_canon(self, interaction: discord.Interaction, event: app_commands.Range[str, 1, 300]):
        g = interaction.guild.id
        lore = [x.get("text", "") for x in fdb.lore_list(self.db, g, limit=8)]
        lore = [t[:160] for t in lore if t and P.is_safe(t)]

        async def post(data, e, kw):
            raw = data.get("canon")
            canon = raw is True or (isinstance(raw, str) and raw.strip().lower() in ("true", "yes", "canon"))
            e.insert_field_at(0, name="📖 Ruling", value="✅ **CANON**" if canon else "❌ **NOT CANON**", inline=False)
            if canon and mem.is_storable(event):
                return CanonView(self, g, event.strip())
            return None
        return await self.solo(interaction, "canon", [], text=event, text_label="Event",
                               extra="Server lore so far:\n" + ("\n".join(f"- {t}" for t in lore) or "- (none)") + "\n", post=post)

    @ai.command(name="crashout", description="Dramatically narrate a meltdown (submitted, or the most chaotic recent message).")
    @app_commands.describe(meltdown="The meltdown (empty = most chaotic recent message)", user="Whose crashout (optional)")
    async def cmd_crashout(self, interaction: discord.Interaction, meltdown: app_commands.Range[str, 0, 500] = "",
                           user: discord.Member | None = None):
        async def pick():
            rows = await self.recent_pick(interaction)
            if user is not None:
                rows = [r for r in rows if r[0] == user.display_name] or rows
            return max(rows, key=lambda r: S.chaos_score(r[1])) if rows else None
        return await self.solo(interaction, "crashout", [user] if user else [], text=meltdown, text_label="Meltdown", pick=pick,
                               evidence=False)

    # ================================================================ /ai live: interactive games
    def _check_people(self, interaction, users):
        return self._blocked(interaction.guild.id, [u for u in users if u is not None])

    async def start_faceoff(self, interaction, a, b):
        g = interaction.guild.id
        err = self._check_people(interaction, [a, b])
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return None
        ev = await self.evidence_block(interaction, [a, b])
        data = await P.gen_json(self.bot, P.base_system(self.db, g, S.LIVE_ROLES["faceoff"], "fun", interaction.user.id),
                                f"Contestant A: {a.display_name} ({self.user_stats(g, a.id)})\nContestant B: {b.display_name} "
                                f"({self.user_stats(g, b.id)}){ev}"[:6000], max_tokens=600)
        title, rows, host = S.parse_faceoff(data, a.display_name, b.display_name)
        view = AL.FaceoffView(self, g, a, b, title, rows, host)
        view.message = await interaction.followup.send(content=f"{a.mention} 🆚 {b.mention}", embed=view.make_embed(), view=view,
                                                       allowed_mentions=SAFE, wait=True)
        return view

    @live.command(name="faceoff", description="AI stat matchup between two people. The crowd votes the winner.")
    @app_commands.describe(user1="Contestant one", user2="Contestant two")
    async def live_faceoff(self, interaction: discord.Interaction, user1: discord.Member, user2: discord.Member):
        return await self.start_faceoff(interaction, user1, user2)

    @live.command(name="interrogation", description="AI detective grills someone with 3 ridiculous questions, then a verdict.")
    @app_commands.describe(user="The suspect", case="What are they suspected of? (optional)")
    async def live_interrogation(self, interaction: discord.Interaction, user: discord.Member,
                                 case: app_commands.Range[str, 0, 200] = ""):
        g = interaction.guild.id
        err = self._check_people(interaction, [user])
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        if case and not P.is_safe(case):
            return await interaction.response.send_message(HARD_LINE, ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return None
        ev = await self.evidence_block(interaction, [user], query=case)
        data = await P.gen_json(self.bot, P.base_system(self.db, g, S.LIVE_ROLES["interrogate"], "fun", user.id),
                                f"Suspect: {user.display_name}\nCase: {case or 'being way too online'}{ev}\nOpen the interrogation and "
                                "ask question 1."[:6000], max_tokens=260)
        first = P.s((data or {}).get("question"), 300, AL.CANNED_QUESTIONS[0])
        view = AL.InterrogationView(self, g, interaction.user, user, case, ev[:1500], first, P.s((data or {}).get("reaction"), 400))
        view.message = await interaction.followup.send(content=f"{user.mention}, take a seat.", embed=view.make_embed(), view=view,
                                                       allowed_mentions=SAFE, wait=True)
        return view

    @live.command(name="hotseat", description="Put someone in the hot seat: crowd asks, they answer, AI picks the best answer.")
    @app_commands.describe(user="Who's in the hot seat", topic="Optional theme")
    async def live_hotseat(self, interaction: discord.Interaction, user: discord.Member, topic: app_commands.Range[str, 0, 120] = ""):
        err = self._check_people(interaction, [user])
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        if topic and not P.is_safe(topic):
            return await interaction.response.send_message(HARD_LINE, ephemeral=True)
        view = AL.HotseatView(self, interaction.guild.id, interaction.user, user, topic)
        await interaction.response.send_message(content=f"{user.mention} you're in the 🔥 HOT SEAT.", embed=view.make_embed(), view=view,
                                                allowed_mentions=SAFE)
        try:
            view.message = await interaction.original_response()
        except Exception:
            view.message = None
        return view

    @live.command(name="reunion", description="Reality-show reunion for 2-5 people: AI brings up the drama.")
    @app_commands.describe(user1="Cast member", user2="Cast member", user3="Cast member", user4="Cast member", user5="Cast member",
                           drama="Optional drama topic")
    async def live_reunion(self, interaction: discord.Interaction, user1: discord.Member, user2: discord.Member,
                           user3: discord.Member | None = None, user4: discord.Member | None = None,
                           user5: discord.Member | None = None, drama: app_commands.Range[str, 0, 200] = ""):
        cast = [u for u in (user1, user2, user3, user4, user5) if u is not None]
        err = self._check_people(interaction, cast)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        if drama and not P.is_safe(drama):
            return await interaction.response.send_message(HARD_LINE, ephemeral=True)
        ai = await P.gate_or_reply(self.bot, interaction)
        if ai is None:
            return None
        ev = await self.evidence_block(interaction, cast, query=drama, per_user=5)
        view = AL.ReunionView(self, interaction.guild.id, interaction.user, cast, drama, ev[:2500])
        await view.next_beat()
        view.message = await interaction.followup.send(content=" ".join(u.mention for u in cast), embed=view.make_embed(), view=view,
                                                       allowed_mentions=SAFE, wait=True)
        return view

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
