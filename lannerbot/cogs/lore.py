"""/lore: the server's searchable history. Lore is learned by JARVIS (if the server allows it), added by people, and joined with
Degen Court verdicts and DNN news so memorable moments are searchable. Admins control learning and can wipe it all.
"""
from __future__ import annotations

import logging
from datetime import datetime

import discord
from discord import app_commands

from .. import featuredb as fdb
from .. import memory as mem
from .. import personality as P
from ..util import BaseCog, embed, TZ, BLUE, PURPLE

log = logging.getLogger("lannerbot.cog.lore")
NO_PINGS = discord.AllowedMentions.none()
ICON = {"running_joke": "😂", "event": "📅", "culture": "🏛️", "quote": "💬", "tradition": "🎉", "rivalry": "⚔️", "lore": "📜",
        "court": "⚖️", "news": "🗞️"}


def when(ts):
    try:
        return datetime.fromtimestamp(ts, TZ).strftime("%b %d, %Y") if TZ else datetime.fromtimestamp(ts).strftime("%b %d, %Y")
    except Exception:
        return "?"


def is_admin(member):
    perms = getattr(member, "guild_permissions", None)
    return bool(getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False))


class Lore(BaseCog):
    lore = app_commands.Group(name="lore", description="The server's lore book: searchable history of running jokes, events and verdicts.",
                              guild_only=True)

    def search_all(self, g, query, limit=15):
        """Lore entries + legacy lore notes + court cases + news items matching every word."""
        words = [w for w in (query or "").lower().split() if len(w) > 1]
        hits = [(r["ts"], ICON.get(r["kind"], "📜"), f"#{r['id']} {r['text']}") for r in fdb.lore_search(self.db, g, query, limit)]
        match = lambda t: all(w in (t or "").lower() for w in words)
        for r in self.db.mem_list(g, mem.LORE_ID):
            if match(r["fact"]):
                hits.append((r["ts"], "📜", r["fact"]))
        for r in fdb.recent_cases(self.db, g, 200):
            txt = f"Case #{r['id']}: {r['defendant_name']} - {r['charge']} - {(r.get('custom_verdict') or (r.get('verdict') or '')).replace('_', ' ')}"
            if match(txt):
                hits.append((r.get("closed_ts") or 0, "⚖️", txt))
        for r in fdb.news_recent(self.db, g, 200):
            if match(r["text"]):
                hits.append((r["ts"], "🗞️", r["text"]))
        hits.sort(key=lambda h: -(h[0] or 0))
        return hits[:limit]

    @lore.command(name="search", description="Search the server's history: lore, running jokes, court cases and news.")
    async def search(self, interaction: discord.Interaction, query: app_commands.Range[str, 2, 80]):
        hits = self.search_all(interaction.guild.id, query)
        body = "\n".join(f"{icon} {txt[:200]} · *{when(ts)}*" for ts, icon, txt in hits) or "Nothing in the history books about that."
        await interaction.response.send_message(embed=embed(f"🔎 Lore search: {query}"[:250], body[:4000], BLUE), allowed_mentions=NO_PINGS)

    @lore.command(name="view", description="The lore book, newest first.")
    @app_commands.describe(page="Page number")
    async def view(self, interaction: discord.Interaction, page: app_commands.Range[int, 1, 50] = 1):
        g = interaction.guild.id
        rows = fdb.lore_list(self.db, g, 15, (page - 1) * 15)
        old = self.db.mem_list(g, mem.LORE_ID) if page == 1 else []
        body = "\n".join(f"{ICON.get(r['kind'], '📜')} #{r['id']} {r['text']} · *{when(r['ts'])}*" for r in rows)
        if old:
            body += "\n\n**Older lore notes:**\n" + "\n".join(f"📜 {r['fact']}" for r in old[-10:])
        status = "on" if fdb.lore_learning_on(self.db, g) else "off"
        await interaction.response.send_message(embed=embed(f"📜 Server lore (page {page})", (body or "No lore yet.")[:3900]
                                                            + f"\n\n-# Lore learning is {status}. Opted-out people are never recorded.", PURPLE),
                                                allowed_mentions=NO_PINGS)

    @lore.command(name="add", description="Add a memorable moment, running joke or tradition to the lore book.")
    @app_commands.choices(kind=[app_commands.Choice(name=k.replace("_", " "), value=k) for k in
                                ("running_joke", "event", "culture", "quote", "tradition", "rivalry")])
    async def add(self, interaction: discord.Interaction, text: app_commands.Range[str, 4, 140], kind: str = "event"):
        clean = mem.sanitize_fact(text)
        if not clean or not P.is_safe(clean):
            return await interaction.response.send_message("Can't store that (no slurs, sexual stuff or private info).", ephemeral=True)
        lid = fdb.lore_add(self.db, interaction.guild.id, kind, clean, "manual", interaction.user.id)
        await interaction.response.send_message(f"📜 Added to the lore book as #{lid}." if lid else "That's already in the lore book.", ephemeral=True)

    @lore.command(name="remove", description="Remove a lore entry (its author or an admin).")
    async def remove(self, interaction: discord.Interaction, entry: int):
        g = interaction.guild.id
        row = fdb.lore_get(self.db, g, entry)
        if row is None:
            return await interaction.response.send_message("No such lore entry.", ephemeral=True)
        if row.get("author_id") != interaction.user.id and not is_admin(interaction.user):
            return await interaction.response.send_message("Only its author or an admin can remove that.", ephemeral=True)
        fdb.lore_delete(self.db, g, entry)
        await interaction.response.send_message("🧽 Removed.", ephemeral=True)

    @lore.command(name="learning", description="(Admin) Turn JARVIS's automatic lore learning on or off for this server.")
    @app_commands.choices(action=[app_commands.Choice(name=x, value=x) for x in ("status", "on", "off")])
    async def learning(self, interaction: discord.Interaction, action: str = "status"):
        g = interaction.guild.id
        if action != "status":
            if not is_admin(interaction.user):
                return await interaction.response.send_message("That needs **Manage Server**.", ephemeral=True)
            fdb.set_lore_learning(self.db, g, action == "on")
        on = fdb.lore_learning_on(self.db, g)
        await interaction.response.send_message(
            f"🧠 Automatic lore learning is **{'on' if on else 'off'}**. " + ("I quietly note running jokes and events from chat "
            "(skipping anyone who opted out with /jarvis privacy)." if on else "I won't learn anything new on my own; people can still /lore add."),
            ephemeral=True)

    @lore.command(name="wipe", description="(Admin) Delete ALL stored server lore (lore book + legacy lore notes).")
    @app_commands.describe(confirm="Type YES to confirm")
    async def wipe(self, interaction: discord.Interaction, confirm: str = ""):
        if not is_admin(interaction.user):
            return await interaction.response.send_message("That needs **Manage Server**.", ephemeral=True)
        if confirm.strip().upper() != "YES":
            return await interaction.response.send_message("This deletes all server lore. Run it again with confirm: YES.", ephemeral=True)
        g = interaction.guild.id
        n = fdb.lore_wipe(self.db, g) + self.db.mem_clear(g, mem.LORE_ID)
        await interaction.response.send_message(f"💥 Wiped **{n}** lore entries. The server has amnesia now.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Lore(bot))
