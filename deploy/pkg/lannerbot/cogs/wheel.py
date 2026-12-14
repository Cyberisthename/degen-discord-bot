"""/wheel: spend coins to spin for a rarity. Roles if the admins mapped them, otherwise rarity titles kept in the db."""
from __future__ import annotations

import asyncio
import io
import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import wheel as wh
from .. import imagegen, wheelgfx
from ..util import BaseCog, coins, embed, fmt_duration, in_thread

log = logging.getLogger("lannerbot.cog.wheel")
NO_MENTIONS = discord.AllowedMentions.none()
RARITY_CHOICES = [app_commands.Choice(name=r.name, value=r.key) for r in wh.RARITIES]


def color_of(r):
    return discord.Color.from_rgb(*r.color)


class Wheel(BaseCog):
    wheel = app_commands.Group(name="wheel", description="Spend coins to spin for roles and titles of different rarities.",
                               guild_only=True)

    def __init__(self, bot):
        super().__init__(bot)
        self.spinning = set()               # (guild, user) with a spin in flight

    # ------------------------------------------------------------ role handout
    async def give_role(self, guild, member, r):
        """Returns (text for the embed, granted?)."""
        rid = wh.role_id(self.db, guild.id, r.key)
        if not rid:
            return "No role is linked to this rarity yet, so you got the **title** only. (Admins: `/wheel setup`.)", False
        role = guild.get_role(rid)
        problem = wh.role_problem(guild, role)
        if problem:
            return f"Your win is saved, but I couldn't hand out the role: {problem}.", False
        if role in getattr(member, "roles", []):
            return f"You already have {role.mention}.", True
        try:
            await member.add_roles(role, reason="Degen wheel win")
            return f"You got the {role.mention} role!", True
        except discord.HTTPException as exc:
            log.warning("wheel role grant failed: %s", type(exc).__name__)
            return "Your win is saved, but Discord refused to give me the role. An admin needs to check my permissions.", False

    # ------------------------------------------------------------ /wheel spin
    @wheel.command(name="spin", description="Spend coins and spin the rarity wheel.")
    async def spin(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        key = (g, u)
        if key in self.spinning:
            return await interaction.response.send_message("Your wheel is still spinning, chill.", ephemeral=True)
        res = wh.spin(self.db, g, u)
        if not res.ok:
            if res.reason == "off":
                msg = "The wheel is turned off in this server."
            elif res.reason == "cooldown":
                msg = f"The wheel is still cooling down. Try again in **{fmt_duration(res.wait)}**."
            else:
                msg = (f"A spin costs **{coins(res.cost)}** and you only have **{coins(res.balance)}**. "
                       f"Try `/daily` or `/work` first.")
            return await interaction.response.send_message(msg, ephemeral=True)
        self.spinning.add(key)
        try:
            await interaction.response.defer()
            name = interaction.user.display_name
            try:
                async with imagegen.render_lock():
                    gif, secs = await in_thread(wheelgfx.render_gif, res, name, res.cost)
                msg = await interaction.followup.send("🎡 spinning the wheel...", wait=True,
                                                      file=discord.File(io.BytesIO(gif), filename="wheel.gif"))
                await asyncio.sleep(min(secs + 0.5, 6))
            except Exception as exc:       # the spin already happened and was paid; never lose the result
                log.error("wheel animation failed: %r", exc)
                msg = None
            await self.finish(interaction, msg, res)
        finally:
            self.spinning.discard(key)

    async def finish(self, interaction, msg, res):
        r = res.rarity
        role_text, _ok = await self.give_role(interaction.guild, interaction.user, r)
        lines = [f"{r.emoji} **{r.name}** — **{res.title}**"]
        lines.append("✨ New rarity unlocked!" if res.is_new else f"You've pulled this title **{res.count}x**.")
        if res.refund:
            lines.append(f"Duplicate rarity refund: **+{coins(res.refund)}**")
        lines.append(role_text)
        e = embed(f"🎡 {interaction.user.display_name} spun the wheel", "\n".join(lines), color_of(r))
        e.set_footer(text=f"Cost {res.cost:,} coins · balance {res.balance:,} · /wheel collection")
        if msg is not None:
            try:
                await msg.edit(content=None, embed=e, allowed_mentions=NO_MENTIONS)
                return
            except discord.HTTPException:
                pass
        await interaction.followup.send(embed=e, allowed_mentions=NO_MENTIONS)

    # ------------------------------------------------------------ /wheel odds & info
    @wheel.command(name="odds", description="Show the odds and what each rarity gives.")
    async def odds(self, interaction: discord.Interaction):
        g = interaction.guild.id
        rows = []
        for r, pct in wh.odds_table():
            rid = wh.role_id(self.db, g, r.key)
            prize = f"<@&{rid}>" if rid else "title only"
            rows.append(f"{r.emoji} **{r.name}** — {pct:g}% — {prize}")
        e = embed("🎡 Wheel odds", "\n".join(rows), discord.Color.gold())
        e.add_field(name="Cost", value=f"{coins(wh.cost(self.db, g))} per spin")
        e.add_field(name="Duplicates", value="Pulling a rarity you already own refunds part of the cost "
                    "(" + ", ".join(f"{r.name} {int(r.refund * 100)}%" for r in wh.RARITIES) + ").", inline=False)
        e.set_footer(text="The wheel picture shows 18 slices for looks; the real odds are the percentages above.")
        await interaction.response.send_message(embed=e, allowed_mentions=NO_MENTIONS)

    @wheel.command(name="info", description="How the wheel works, its cost and cooldown, and your stats.")
    async def info(self, interaction: discord.Interaction):
        g, u = interaction.guild.id, interaction.user.id
        mapped = [r for r in wh.RARITIES if wh.role_id(self.db, g, r.key)]
        state = "ON" if wh.enabled(self.db, g) else "OFF"
        desc = (f"Spend coins to spin and win a rarity: {', '.join(r.name for r in wh.RARITIES)}.\n"
                "Each win is saved in your collection. If admins linked a role to that rarity, you also get the role.\n"
                "No role linked? You still get a rarity **title** to flex in `/wheel collection`.")
        e = embed("🎡 Degen Wheel", desc, discord.Color.gold())
        e.add_field(name="Status", value=state)
        e.add_field(name="Cost", value=coins(wh.cost(self.db, g)))
        e.add_field(name="Cooldown", value=fmt_duration(wh.cooldown(self.db, g)))
        e.add_field(name="Roles linked", value=f"{len(mapped)}/{len(wh.RARITIES)}")
        spins = self.db.stat_get(g, u, "wheel_spins")
        e.add_field(name="Your spins", value=f"{spins:,} ({coins(self.db.stat_get(g, u, 'wheel_spent'))} spent)")
        e.add_field(name="Your balance", value=coins(self.db.balance(g, u)))
        e.set_footer(text="/wheel spin · /wheel odds · /wheel collection")
        await interaction.response.send_message(embed=e, allowed_mentions=NO_MENTIONS)

    # ------------------------------------------------------------ /wheel collection
    @wheel.command(name="collection", description="See the rarities and titles someone has won.")
    @app_commands.describe(user="Whose collection (default: you)")
    async def collection(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild.id
        rows = self.db.wheel_collection(g, user.id)
        if not rows:
            return await interaction.response.send_message(
                f"{user.display_name} hasn't won anything yet. `/wheel spin`!", allowed_mentions=NO_MENTIONS)
        have = {}
        for row in rows:
            have.setdefault(row["rarity"], []).append(f"{row['title']} x{row['count']}")
        out = []
        for r in reversed(wh.RARITIES):          # best first
            if r.key in have:
                out.append(f"{r.emoji} **{r.name}**: " + ", ".join(have[r.key]))
        total = sum(row["count"] for row in rows)
        e = embed(f"🎡 {user.display_name}'s wheel collection", "\n".join(out), discord.Color.gold())
        e.set_footer(text=f"{total} win(s) · {len(have)}/{len(wh.RARITIES)} rarities")
        await interaction.response.send_message(embed=e, allowed_mentions=NO_MENTIONS)

    # ------------------------------------------------------------ /wheel setup (admins)
    @wheel.command(name="setup", description="Admins: set the cost, cooldown, on/off, or link a rarity to a role.")
    @app_commands.describe(cost="Coins per spin", cooldown="Seconds between spins per person", enabled="Turn the wheel on or off",
                           rarity="Rarity to link a role to", role="The role players get for that rarity",
                           clear_role="Unlink the role from that rarity")
    @app_commands.choices(rarity=RARITY_CHOICES)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setup_cmd(self, interaction: discord.Interaction, cost: app_commands.Range[int, wh.MIN_COST, wh.MAX_COST] | None = None,
                        cooldown: app_commands.Range[int, 0, wh.MAX_COOLDOWN] | None = None, enabled: bool | None = None,
                        rarity: str | None = None, role: discord.Role | None = None, clear_role: bool = False):
        g = interaction.guild.id
        notes = []
        if cost is not None:
            self.db.set_setting(g, "wheel_cost", cost)
            notes.append(f"Cost is now **{coins(cost)}** per spin.")
        if cooldown is not None:
            self.db.set_setting(g, "wheel_cd", cooldown)
            notes.append(f"Cooldown is now **{fmt_duration(cooldown)}**.")
        if enabled is not None:
            self.db.set_setting(g, "wheel_on", "1" if enabled else "0")
            notes.append(f"Wheel is **{'ON' if enabled else 'OFF'}**.")
        if (role is not None or clear_role) and rarity is None:
            return await interaction.response.send_message("Pick a **rarity** to link the role to.", ephemeral=True)
        if rarity is not None and (role is not None or clear_role):
            r = wh.rarity(rarity)
            if clear_role and role is None:
                wh.set_role(self.db, g, r.key, None)
                notes.append(f"{r.emoji} **{r.name}** now gives a title only.")
            else:
                if role.is_default():
                    return await interaction.response.send_message("Not linking @everyone, nice try.", ephemeral=True)
                wh.set_role(self.db, g, r.key, role.id)
                problem = wh.role_problem(interaction.guild, role)
                notes.append(f"{r.emoji} **{r.name}** now gives {role.mention}."
                             + (f"\n⚠️ Heads up: {problem}." if problem else ""))
        if not notes:
            mapped = wh.roles_map(self.db, g)
            lines = [f"{r.emoji} {r.name}: " + (f"<@&{mapped[r.key]}>" if mapped[r.key] else "title only") for r in wh.RARITIES]
            notes = [f"Wheel is **{'ON' if wh.enabled(self.db, g) else 'OFF'}** · {coins(wh.cost(self.db, g))} per spin · "
                     f"{fmt_duration(wh.cooldown(self.db, g))} cooldown", *lines,
                     "To link a role: `/wheel setup rarity:<rarity> role:<role>`. I need **Manage Roles** and my role must "
                     "sit above the roles I hand out."]
        await interaction.response.send_message("\n".join(notes), allowed_mentions=NO_MENTIONS)


async def setup(bot):
    await bot.add_cog(Wheel(bot))
