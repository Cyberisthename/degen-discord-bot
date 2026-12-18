"""Degen's long-term memory commands: /memory view|search|lore|forget|wipe|addlore and /remember."""
import discord
from discord import app_commands
from discord.ext import commands

from .. import memory as mem
from .. import recall
from ..util import BaseCog, embed, PURPLE, BLUE

perm = app_commands.checks.has_permissions(manage_guild=True)
NO_PINGS = discord.AllowedMentions.none()


def format_facts(rows):
    return "\n".join(f"`{i + 1}.` {discord.utils.escape_mentions(r['fact'])}"
                     + (" ✍️" if r["source"] == "manual" else " 🔥" if r["source"] == "roast" else "") for i, r in enumerate(rows))


class Memory(BaseCog):
    memory = app_commands.Group(name="memory", description="What Degen remembers about people here.", guild_only=True)

    @memory.command(name="view", description="See what Degen remembers about you (or someone else).")
    @app_commands.describe(user="Whose memories (default: you)")
    async def view(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        rows = self.db.mem_list(interaction.guild.id, user.id)
        if not rows:
            return await interaction.response.send_message(
                f"I don't remember anything about **{user.display_name}** yet. Talk to me, or `/remember`.", ephemeral=True)
        await interaction.response.send_message(embed=embed(
            f"🧠 What I remember about {user.display_name}", format_facts(rows) + "\n\n✍️ = told to me on purpose, 🔥 = a roast I remember\n"
            "Remove one with `/memory forget number:N`, or all of yours with `/memory forget`.", PURPLE),
            allowed_mentions=NO_PINGS)

    @memory.command(name="show", description="Same as view: see what Degen remembers about you (or someone else).")
    @app_commands.describe(user="Whose memories (default: you)")
    async def show(self, interaction: discord.Interaction, user: discord.Member | None = None):
        await self.view.callback(self, interaction, user)

    @memory.command(name="search", description="Ask what Degen remembers about a person or topic (facts, lore and old chats).")
    @app_commands.describe(query="A topic, inside joke or question, e.g. 'valorant' or 'the pizza incident'",
                           user="Focus on what Degen remembers about this person")
    async def search(self, interaction: discord.Interaction, query: app_commands.Range[str, 0, 100] = "",
                     user: discord.Member | None = None):
        g = interaction.guild.id
        q = " ".join((query or "").split())
        if not q and user is None:
            return await interaction.response.send_message("Give me a `query`, a `user`, or both.", ephemeral=True)
        if q and not mem.is_clean(q):
            return await interaction.response.send_message("Not searching for that one (hard line).", ephemeral=True)
        from .. import featuredb
        if user is not None and featuredb.is_opted_out(self.db, g, user.id):
            return await interaction.response.send_message(
                f"**{user.display_name}** opted out of being remembered, so I've got nothing to share.", ephemeral=True)
        hits = recall.search(self.db, g, q, user_ids=[user.id] if user else [], names=[user.display_name] if user else [],
                             limit=12, channel_ok=recall.channel_checker(interaction.guild, interaction.user))
        title = "🔎 What I remember" + (f" about {user.display_name}" if user else "") + (f": {q}" if q else "")
        if not hits:
            return await interaction.response.send_message(embed=embed(title[:250], "Nothing comes to mind. Either it never happened "
                                                                       "or y'all never talked about it around me.", PURPLE),
                                                           ephemeral=True, allowed_mentions=NO_PINGS)
        names = {}
        getm = getattr(interaction.guild, "get_member", None)
        for h in hits:
            if h.user_id and h.user_id not in names and getm:
                m = getm(h.user_id)
                names[h.user_id] = getattr(m, "display_name", None) or "someone"
        groups = {"🧠 Facts": [], "📜 Lore": [], "💬 From past chats": []}
        for h in hits:
            key = "💬 From past chats" if h.source == "chat" else "📜 Lore" if h.source in ("lore", "jlore") else "🧠 Facts"
            groups[key].append(discord.utils.escape_mentions(h.line(names=names))[:300])
        body = "\n\n".join(f"**{k}**\n" + "\n".join("• " + x for x in v) for k, v in groups.items() if v)
        await interaction.response.send_message(embed=embed(title[:250], body[:3900] + "\n\n-# Only you can see this. Opted-out people "
                                                            "and channels you can't read are never shown.", PURPLE),
                                                ephemeral=True, allowed_mentions=NO_PINGS)

    @memory.command(name="lore", description="See Degen's server-wide lore notes.")
    async def lore(self, interaction: discord.Interaction):
        rows = self.db.mem_list(interaction.guild.id, mem.LORE_ID)
        if not rows:
            return await interaction.response.send_message("No server lore yet.", ephemeral=True)
        await interaction.response.send_message(embed=embed("📜 Server lore", format_facts(rows), BLUE), allowed_mentions=NO_PINGS)

    @memory.command(name="forget", description="Forget one thing (by number) or everything Degen remembers about YOU.")
    @app_commands.describe(number="The number from /memory show (leave empty to forget everything about you)",
                           user="(Admins) forget things about someone else instead")
    async def forget(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 200] | None = None,
                     user: discord.Member | None = None):
        g = interaction.guild.id
        target = user or interaction.user
        if target.id != interaction.user.id and not self._is_admin(interaction):
            return await interaction.response.send_message(
                "You can only make me forget your own stuff. Admins need **Manage Server** for other people.", ephemeral=True)
        if number is None:
            n = self.db.mem_clear(g, target.id)
            who = "you" if target.id == interaction.user.id else target.display_name
            return await interaction.response.send_message(
                f"🧽 Wiped **{n}** memor{'y' if n == 1 else 'ies'} about {who}. Who are you again?" if n else "I had nothing on you anyway.",
                ephemeral=True)
        rows = self.db.mem_list(g, target.id)
        if number > len(rows):
            return await interaction.response.send_message(f"There's no #{number}. Check `/memory show`.", ephemeral=True)
        row = rows[number - 1]
        self.db.mem_delete(g, target.id, row["id"])
        await interaction.response.send_message(
            f"🧽 Forgot: *{discord.utils.escape_mentions(row['fact'])}*", ephemeral=True, allowed_mentions=NO_PINGS)

    @staticmethod
    def _is_admin(interaction):
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False))

    @memory.command(name="unlore", description="(Admin) Remove one server lore note by its number.")
    @app_commands.default_permissions(manage_guild=True)
    @perm
    async def unlore(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 100]):
        rows = self.db.mem_list(interaction.guild.id, mem.LORE_ID)
        if number > len(rows):
            return await interaction.response.send_message(f"There's no lore #{number}.", ephemeral=True)
        self.db.mem_delete(interaction.guild.id, mem.LORE_ID, rows[number - 1]["id"])
        await interaction.response.send_message("📜 Removed that lore note.", ephemeral=True)

    @memory.command(name="wipe", description="(Admin) Wipe one person's memories, or everyone's + server lore.")
    @app_commands.describe(user="Leave empty to wipe EVERYTHING in this server", confirm="Type YES to confirm a full wipe")
    @app_commands.default_permissions(manage_guild=True)
    @perm
    async def wipe(self, interaction: discord.Interaction, user: discord.Member | None = None, confirm: str = ""):
        g = interaction.guild.id
        if user is not None:
            n = self.db.mem_clear(g, user.id)
            return await interaction.response.send_message(f"Wiped **{n}** memories about {user.display_name}.", ephemeral=True)
        if confirm.strip().upper() != "YES":
            return await interaction.response.send_message(
                "That wipes **everything** I know in this server. Run it again with `confirm: YES`.", ephemeral=True)
        n = self.db.mem_clear(g)
        await interaction.response.send_message(f"💥 Wiped all **{n}** memories (users + lore) for this server.", ephemeral=True)

    @memory.command(name="addlore", description="(Admin) Add a server-wide lore note Degen will know.")
    @app_commands.default_permissions(manage_guild=True)
    @perm
    async def addlore(self, interaction: discord.Interaction, fact: app_commands.Range[str, 4, 140]):
        clean = mem.sanitize_fact(fact)
        if not clean:
            return await interaction.response.send_message("Can't store that (slurs/sexual stuff/private info aren't allowed).", ephemeral=True)
        added = self.db.mem_add(interaction.guild.id, mem.LORE_ID, clean, "manual", mem.LORE_CAP)
        await interaction.response.send_message("📜 Added to server lore." if added else "I already know that one.", ephemeral=True)

    @memory.command(name="export", description="Download everything Degen stores about you in this server (private file).")
    async def export(self, interaction: discord.Interaction):
        import io
        import json
        from .. import featuredb
        data = featuredb.export_user(self.db, interaction.guild.id, interaction.user.id)
        raw = json.dumps(data, indent=2, ensure_ascii=False, default=str).encode("utf-8")
        await interaction.response.send_message(
            "📦 Here's everything I store about you in this server (memories, lore you wrote, court cases, titles, news items, privacy status). "
            "Only you can see this. Delete memories with `/memory forget`, or stop new ones with `/jarvis privacy action:optout`.",
            file=discord.File(io.BytesIO(raw), filename=f"degen_memory_export_{interaction.user.id}.json"), ephemeral=True)

    @memory.command(name="backfill", description="(Admin) Full-server chat history scan: show progress or start scanning now.")
    @app_commands.describe(action="status = show progress, start = scan the whole server's history now")
    @app_commands.choices(action=[app_commands.Choice(name="status", value="status"),
                                  app_commands.Choice(name="start", value="start")])
    @app_commands.default_permissions(manage_guild=True)
    async def backfill(self, interaction: discord.Interaction, action: app_commands.Choice[str] | None = None):
        from .. import owner as owner_mod
        guild, u = interaction.guild, interaction.user
        allowed = self._is_admin(interaction) or u.id == getattr(guild, "owner_id", None) or owner_mod.is_owner_user(self.db, u)
        if not allowed:
            return await interaction.response.send_message(
                "Only mods/admins (**Manage Server**), the server owner or cyber4.0 can run the history scanner.", ephemeral=True)
        act = action.value if action is not None else "status"
        done, total, n = recall.guild_progress(self.db, guild)
        if act == "status":
            state = "running right now" if recall.is_backfilling(guild.id) else ("complete" if total and done >= total else "idle")
            return await interaction.response.send_message(embed=embed(
                "📚 Full-history scanner", f"Channels fully scanned: **{done}/{total}**\nMessages archived: **{n:,}** "
                f"(cap {recall.GUILD_KEEP:,} per server)\nStatus: **{state}**\n\nUse `/memory backfill action: start` to scan now.",
                PURPLE), ephemeral=True)
        if recall.is_backfilling(guild.id):
            return await interaction.response.send_message(
                f"Already scanning. Progress: **{done}/{total}** channels, **{n:,}** messages archived.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        res = await recall.backfill_guild(self.db, guild)
        done, total, n = recall.guild_progress(self.db, guild)
        if res is None:
            txt = "Another scan is already running."
        else:
            txt = (f"✅ History scan finished this pass: **{res['stored']:,}** new messages indexed.\n"
                   f"Channels fully scanned: **{done}/{total}** · Messages archived: **{n:,}**."
                   + ("" if total and done >= total else " Big channels continue in the background; run this again to check."))
        await interaction.followup.send(txt, ephemeral=True)

    @commands.Cog.listener()
    async def on_ready(self):
        import asyncio
        if getattr(self.bot, "_degen_backfill_task", None) is None:
            try:
                self.bot._degen_backfill_task = asyncio.create_task(recall.background_backfill(self.bot), name="degen-backfill")
            except Exception:
                pass

    @app_commands.command(name="remember", description="Tell Degen something to remember about you.")
    @app_commands.describe(fact="e.g. 'main is Jett' or 'calls his dog Gamble'")
    async def remember(self, interaction: discord.Interaction, fact: app_commands.Range[str, 4, 140]):
        clean = mem.sanitize_fact(fact)
        if not clean:
            return await interaction.response.send_message(
                "Can't store that. No slurs, sexual stuff, or private info (addresses, phone numbers, real names).", ephemeral=True)
        added = self.db.mem_add(interaction.guild.id, interaction.user.id, clean, "manual", mem.USER_CAP)
        if not added:
            return await interaction.response.send_message("I already know that. Keep up.", ephemeral=True)
        await interaction.response.send_message(f"🧠 Noted: *{discord.utils.escape_mentions(clean)}*", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Memory(bot))
