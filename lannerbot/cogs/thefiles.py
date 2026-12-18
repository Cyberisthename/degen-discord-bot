"""/thefiles: a declassified dossier of the craziest REAL things someone has said, pulled from their whole server chat history.

Every quote shown is the exact archived message text (looked up by index), never rewritten by the AI: the model only picks which
candidates are the craziest and writes a one-line Degen comment. Only channels the command runner can view + read history in are
used; bots, opted-out people, PII (is_storable) and hard-line violations are skipped."""
from __future__ import annotations

import datetime as _dt
import logging
import random
import time

import discord
from discord import app_commands

from .. import featuredb as fdb
from .. import memory as mem
from .. import personality as P
from .. import recall
from ..util import BaseCog

log = logging.getLogger("lannerbot.thefiles")
NO_PINGS = discord.AllowedMentions.none()
PAGE = 6
POOL = 30
COOLDOWN = 4.0
COLOR = 0x2B2D31

FILES_ROLE = (
    "You are Degen, leaking THE FILES: a declassified dossier of the craziest, most out-of-pocket, funniest, most unhinged things a "
    "server member actually said. You get a numbered list of their real messages. Pick the {n} craziest ones (most out-of-pocket / "
    "funniest / most unhinged first) and write ONE sharp, funny Degen commentary line for each (max 22 words), roasting what they said. "
    "Never rewrite, quote back, or invent messages; refer to them only by number. No identity insults, nothing about real private info. "
    'Reply as JSON only: {{"picks": [{{"i": <number>, "comment": "<commentary>"}}, ...]}}'
)

FALLBACK_COMMENTS = [
    "Yeah, this one's going in the permanent record.",
    "Somebody check on them. Actually, don't.",
    "Bold thing to type with witnesses around.",
    "The FBI agent assigned to this chat just sighed.",
    "No notes. Actually, all the notes.",
    "This is why the group chat has trust issues.",
]


def _safe_row(r):
    t = r.get("content") or ""
    return bool(t) and mem.is_storable(t) and P.is_safe(t)


def candidate_pool(hist, exclude_ids=(), topic=""):
    """Top craziest eligible rows from a full-history result, near-duplicates removed, already-shown rows skipped."""
    ex = set(exclude_ids or ())
    terms = set(recall.query_terms(topic)) if topic else set()
    rows = list(hist.get("wildest") or [])
    if terms:
        matched = [r for r in rows if terms & set(recall.tokens(r["content"]))]
        extra = [r for r in (hist.get("relevant") or []) if recall.chaos_score(r["content"]) > 0]
        rows = matched + [r for r in extra if r not in matched]
    pool, seen = [], set()
    for r in rows:
        if r["id"] in ex or not _safe_row(r):
            continue
        k = recall._norm_key(r["content"])
        if not k or k in seen:
            continue
        seen.add(k)
        pool.append(r)
        if len(pool) >= POOL:
            break
    return pool


def parse_picks(data, n_pool, n=PAGE):
    """[(index0, comment)] validated from model JSON; ignores bad / duplicate / out-of-range indexes."""
    out, used = [], set()
    picks = data.get("picks") if isinstance(data, dict) else None
    for p in picks if isinstance(picks, list) else []:
        if not isinstance(p, dict):
            continue
        try:
            i = int(p.get("i"))
        except (TypeError, ValueError):
            continue
        if not 1 <= i <= n_pool or i in used:
            continue
        used.add(i)
        out.append((i - 1, P.s(p.get("comment"), 180)))
        if len(out) >= n:
            break
    return out


async def pick_quotes(bot, g, target_name, pool, user_id=None, topic="", n=PAGE):
    """[(row, comment)] of up to n quotes. Rows are ALWAYS the real archived rows; AI only chooses + comments."""
    picks = []
    if pool:
        try:
            listing = "\n".join(f"[{i + 1}] {r['content'][:220]}" for i, r in enumerate(pool))
            prompt = (f"Target: {target_name}\n" + (f"Topic filter: {topic}\n" if topic else "")
                      + f"Their real messages:\n{listing}")
            data = await P.gen_json(bot, P.base_system(bot.db, g, FILES_ROLE.format(n=n), "fun", user_id), prompt[:6000],
                                    max_tokens=520, temperature=0.8)
            picks = parse_picks(data, len(pool), n)
        except Exception as exc:
            log.info("thefiles AI pick failed: %s", type(exc).__name__)
    chosen = {i for i, _c in picks}
    for i in range(len(pool)):          # AI unavailable / too few picks: fill from the heuristic ranking
        if len(picks) >= min(n, len(pool)):
            break
        if i not in chosen:
            picks.append((i, ""))
            chosen.add(i)
    out = []
    for k, (i, c) in enumerate(picks):
        out.append((pool[i], c or FALLBACK_COMMENTS[k % len(FALLBACK_COMMENTS)]))
    return out


def _date(ts):
    try:
        return _dt.datetime.fromtimestamp(float(ts), _dt.timezone.utc).strftime("%b %d, %Y") if ts else "unknown date"
    except Exception:
        return "unknown date"


def quote_block(g, row, comment, guild=None):
    text = discord.utils.escape_markdown(row["content"])[:300]
    cname = row.get("channel_name")
    if not cname and guild is not None:
        ch = guild.get_channel(row["channel_id"]) if hasattr(guild, "get_channel") else None
        cname = getattr(ch, "name", None)
    where = f"#{cname}" if cname else "#unknown-channel"
    receipt = f"{where} · {_date(row.get('ts'))}"
    if row.get("message_id") and row.get("channel_id"):
        receipt += f" · [jump](https://discord.com/channels/{g}/{row['channel_id']}/{row['message_id']})"
    line = f'> "{text}"\n-# {receipt}'
    if comment:
        line += f"\n🗒️ *{discord.utils.escape_markdown(comment)}*"
    return line


class FilesView(discord.ui.View):
    def __init__(self, cog, guild_id, target_id, target_name, topic, shown_ids, page=1, timeout=900):
        super().__init__(timeout=timeout)
        self.cog, self.guild_id, self.target_id, self.target_name, self.topic = cog, guild_id, target_id, target_name, topic
        self.shown = list(shown_ids)
        self.page = page
        self.last = {}
        self.message = None

    @discord.ui.button(label="Dig Deeper", emoji="🔍", style=discord.ButtonStyle.primary)
    async def deeper(self, interaction: discord.Interaction, button: discord.ui.Button):
        now = time.time()
        if now - self.last.get(interaction.user.id, 0) < COOLDOWN:
            return await interaction.response.send_message("Slow down, detective. Give it a few seconds.", ephemeral=True)
        self.last[interaction.user.id] = now
        await interaction.response.defer()
        try:
            e, more = await self.cog.build(interaction.guild, interaction.user, self.target_id, self.target_name, self.topic,
                                           exclude_ids=self.shown, page=self.page + 1, prepare=False)
        except Exception as exc:
            log.warning("dig deeper failed: %r", exc)
            return await interaction.followup.send("The file cabinet jammed. Try again.", ephemeral=True)
        if not more:
            button.disabled = True
            button.label = "End of file"
            try:
                await interaction.edit_original_response(view=self)
            except Exception:
                pass
            return await interaction.followup.send(
                f"That's the bottom of {self.target_name}'s file (from channels you can read). Nothing crazier left.", ephemeral=True)
        self.page += 1
        self.shown.extend(r["id"] for r in more)
        await interaction.edit_original_response(embed=e, view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


class TheFiles(BaseCog):
    @app_commands.command(name="thefiles", description="🗂️ Declassified dossier: the craziest real things someone said, with receipts.")
    @app_commands.describe(target="Whose files to declassify", topic="Optional topic filter, e.g. gaming, school, love")
    @app_commands.guild_only()
    async def thefiles(self, interaction: discord.Interaction, target: discord.Member,
                       topic: app_commands.Range[str, 0, 60] = ""):
        g = interaction.guild.id
        if getattr(target, "bot", False):
            return await interaction.response.send_message("Bots don't leave files. We shred ours.", ephemeral=True)
        if fdb.is_opted_out(self.db, g, target.id):
            return await interaction.response.send_message(
                f"**{target.display_name}** opted out of being remembered, so their file is sealed.", ephemeral=True)
        topic = " ".join((topic or "").split())
        if topic and not P.is_safe(topic):
            return await interaction.response.send_message("Not digging for that topic (hard line).", ephemeral=True)
        await interaction.response.defer(thinking=True)
        try:
            e, rows = await self.build(interaction.guild, interaction.user, target.id, target.display_name, topic,
                                       prefer=interaction.channel)
        except Exception as exc:
            log.warning("/thefiles failed: %r", exc)
            return await interaction.followup.send("The file cabinet jammed. Try again in a bit.", ephemeral=True)
        if not rows:
            return await interaction.followup.send(embed=e, allowed_mentions=NO_PINGS)
        view = FilesView(self, g, target.id, target.display_name, topic, [r["id"] for r in rows])
        msg = await interaction.followup.send(embed=e, view=view, allowed_mentions=NO_PINGS, wait=True)
        view.message = msg

    async def build(self, guild, viewer, target_id, target_name, topic="", *, exclude_ids=(), page=1, prefer=None, prepare=True):
        """(embed, rows shown). viewer = the person whose channel permissions decide what can be surfaced."""
        g = guild.id
        if prepare:
            allowed = await recall.prepare_history(self.bot, guild, viewer, prefer=prefer)
        else:
            allowed = recall.readable_channel_ids(guild, viewer)
        hist = recall.get_user_full_history(self.db, g, target_id, allowed_channel_ids=allowed, query=topic, limit=60)
        pool = candidate_pool(hist, exclude_ids, topic)
        status = recall.archive_status(self.db, guild, allowed)
        case = f"TF-{random.randint(1000, 9999)}-{target_id % 1000:03d}"
        title = f"🗂️ THE FILES — DECLASSIFIED: {target_name}" + (f" · page {page}" if page > 1 else "")
        e = discord.Embed(title=title[:256], color=COLOR)
        e.set_footer(text=f"Case ID {case} · Scanned {hist['total']:,} messages across {hist['channels']} channels · Archive: {status}"[:2048])
        if not pool:
            if exclude_ids:
                return e, []
            e.description = (f"No quotable chaos found for **{discord.utils.escape_markdown(target_name)}**"
                             + (f" about *{discord.utils.escape_markdown(topic)}*" if topic else "")
                             + " in the channels you can read yet. Either they're suspiciously clean, or the full-history scan is "
                               "still running (`/memory backfill` shows progress).")
            return e, []
        picks = await pick_quotes(self.bot, g, target_name, pool, getattr(viewer, "id", None), topic)
        head = "**CLASSIFIED NO LONGER.** The most out-of-pocket real quotes on record" + (
            f" about *{discord.utils.escape_markdown(topic)}*" if topic else "") + ":"
        blocks = [f"**#{k + 1 + (page - 1) * PAGE}**\n" + quote_block(g, r, c, guild) for k, (r, c) in enumerate(picks)]
        body = head + "\n\n" + "\n\n".join(blocks)
        e.description = body[:4090]
        return e, [r for r, _c in picks]


async def setup(bot):
    await bot.add_cog(TheFiles(bot))
