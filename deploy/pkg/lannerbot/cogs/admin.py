import logging
import time

import discord
from discord import app_commands

from .. import ai as ai_client
from ..util import BaseCog, coins, embed, feature_on, FEATURES, BLUE

async def apply_persona_nick(guild, persona):
    """Set the bot's nickname to L or Degen. Returns True on success, False if missing perms or skipped."""
    me = getattr(guild, "me", None)
    if me is None:
        return False
    want = ai_client.PERSONA_NICK.get(ai_client.normalize_persona(persona), "Degen")
    current = me.nick or me.name
    if current == want:
        return True
    try:
        await me.edit(nick=want)
        return True
    except discord.Forbidden:
        log.info("no permission to nickname myself %r in guild %s", want, getattr(guild, "id", "?"))
        return False
    except discord.HTTPException as exc:
        log.info("couldn't set nickname to %r in guild %s: %s", want, getattr(guild, "id", "?"), exc)
        return False


async def apply_persona_nicks(bot):
    for guild in list(bot.guilds):
        try:
            persona = bot.db.get_setting(guild.id, "persona", ai_client.PERSONA_DEGEN)
            await apply_persona_nick(guild, persona)
        except Exception:
            log.exception("persona nick failed for guild %s", getattr(guild, "id", "?"))


import time

import discord
from discord import app_commands

from ..util import BaseCog, coins, embed, feature_on, FEATURES, BLUE
perm = app_commands.checks.has_permissions(manage_guild=True)
log = logging.getLogger("lannerbot.admin")


class Admin(BaseCog):
    setup = app_commands.Group(
        name="setup", description="Configure the bot (admins only).",
        default_permissions=discord.Permissions(manage_guild=True), guild_only=True)
    coinadmin = app_commands.Group(
        name="coins", description="Admin coin tools.",
        default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    # ------------------------------------------------------------ /setup
    @setup.command(name="revival", description="Set the dead-chat revival channel (and quiet hours threshold).")
    @app_commands.describe(channel="Where revival prompts go", hours="Post if quiet for this many hours (default 6)")
    @perm
    async def set_revival(self, interaction: discord.Interaction, channel: discord.TextChannel,
                          hours: app_commands.Range[float, 0.5, 168.0] = 6):
        g = interaction.guild.id
        self.db.set_setting(g, "revival_channel", channel.id)
        self.db.set_setting(g, "revival_hours", hours)
        self.db.kv_set(f"lastmsg:{g}", time.time())
        await interaction.response.send_message(f"Revival channel: {channel.mention}, after **{hours}h** of quiet.")

    @setup.command(name="qotd", description="Set the Question of the Day channel and hour (24h, US Eastern).")
    @app_commands.describe(channel="Where the daily question goes", hour="Hour of day to post, 0-23 (default 12)")
    @perm
    async def set_qotd(self, interaction: discord.Interaction, channel: discord.TextChannel,
                       hour: app_commands.Range[int, 0, 23] = 12):
        g = interaction.guild.id
        self.db.set_setting(g, "qotd_channel", channel.id)
        self.db.set_setting(g, "qotd_hour", hour)
        await interaction.response.send_message(f"QOTD goes to {channel.mention} at **{hour}:00** Eastern.")

    @setup.command(name="confessions", description="Set the channel where /confess posts go.")
    @perm
    async def set_confessions(self, interaction: discord.Interaction, channel: discord.TextChannel):
        self.db.set_setting(interaction.guild.id, "confession_channel", channel.id)
        await interaction.response.send_message(f"Confessions will be posted in {channel.mention}.")

    @setup.command(name="starboard", description="Set the starboard channel (and stars needed).")
    @app_commands.describe(channel="Where starred messages go", stars="⭐ reactions needed (default 3)")
    @perm
    async def set_starboard(self, interaction: discord.Interaction, channel: discord.TextChannel,
                            stars: app_commands.Range[int, 1, 50] = 3):
        self.db.set_setting(interaction.guild.id, "starboard_channel", channel.id)
        self.db.set_setting(interaction.guild.id, "starboard_min", stars)
        await interaction.response.send_message(f"Starboard: {channel.mention} at **{stars}** ⭐.")

    @setup.command(name="counting", description="Set the counting game channel (start at 1).")
    @perm
    async def set_counting(self, interaction: discord.Interaction, channel: discord.TextChannel):
        g = interaction.guild.id
        self.db.set_setting(g, "counting_channel", channel.id)
        self.db.kv_set(f"count:{g}", 0)
        self.db.kv_set(f"countlast:{g}", 0)
        await interaction.response.send_message(f"Counting game is live in {channel.mention}. Start with **1**!")


    @setup.command(name="persona", description="Switch Degen's AI personality (Degen or L).")
    @app_commands.describe(mode="degen = chaotic raccoon (default). l = Death Note detective.")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Degen (default)", value="degen"),
        app_commands.Choice(name="L (Death Note)", value="l"),
    ])
    @perm
    async def set_persona(self, interaction: discord.Interaction, mode: str):
        mode = ai_client.normalize_persona(mode)
        self.db.set_setting(interaction.guild.id, "persona", mode)
        nick = ai_client.PERSONA_NICK[mode]
        renamed = await apply_persona_nick(interaction.guild, mode)
        extra = (f" I also changed my nickname to **{nick}**." if renamed
                 else f" I couldn't change my nickname to **{nick}** (I need the **Change Nickname** permission).")
        if mode == ai_client.PERSONA_L:
            desc = ("Persona is now **L**. I'll talk like the detective: quiet, percentages, sweets, slightly rude." + extra)
        else:
            desc = ("Persona is now **Degen**. Back to the usual dry, blunt energy." + extra)
        await interaction.response.send_message(desc)

    @setup.command(name="jarvis", description="Natural-language admin commands: on/off, allow or deny a user or role, list.")
    @app_commands.describe(action="What to do", user="User to allow/deny", role="Role to allow/deny")
    @app_commands.choices(action=[app_commands.Choice(name=n, value=n) for n in
                                  ("list", "enable", "disable", "allow", "deny")])
    @perm
    async def set_jarvis(self, interaction: discord.Interaction, action: str,
                         user: discord.Member | None = None, role: discord.Role | None = None):
        from .. import jarvis as jv
        g = interaction.guild.id
        cog = self.bot.get_cog("Jarvis")
        if action != "list":
            if cog is None or not await cog.can_manage(interaction.user, interaction.guild):
                return await interaction.response.send_message(
                    "Only the server owner (or my owner) can change who can use Jarvis.", ephemeral=True)
        if action == "enable":
            jv.set_enabled(self.db, g, True)
            msg = "Jarvis is **ON**. @mention me with a plain-English admin request."
        elif action == "disable":
            jv.set_enabled(self.db, g, False)
            msg = "Jarvis is **OFF**."
        elif action in ("allow", "deny"):
            if (user is None) == (role is None):
                return await interaction.response.send_message("Pick exactly one: a **user** or a **role**.", ephemeral=True)
            on = action == "allow"
            if user is not None:
                if user.bot:
                    return await interaction.response.send_message("Bots can't be allowed.", ephemeral=True)
                jv.allow_user(self.db, g, user.id, on)
                who = user.mention
            else:
                if role.is_default():
                    return await interaction.response.send_message("Not allowing @everyone. Nice try.", ephemeral=True)
                jv.allow_role(self.db, g, role.id, on)
                who = role.mention
            msg = (f"{who} can now use Jarvis (they still need the matching Discord permissions)." if on
                   else f"{who} can no longer use Jarvis.")
        else:
            users = [f"<@{i}>" for i in sorted(jv.jarvis_users(self.db, g))] or ["nobody extra"]
            roles = [f"<@&{i}>" for i in sorted(jv.jarvis_roles(self.db, g))] or ["no roles"]
            state = "ON" if jv.jarvis_enabled(self.db, g) else "OFF"
            msg = (f"Jarvis is **{state}**. Always allowed: the server owner and my owner.\n"
                   f"Allowed users: {', '.join(users)}\nAllowed roles: {', '.join(roles)}")
        await interaction.response.send_message(msg, allowed_mentions=discord.AllowedMentions.none())

    @setup.command(name="toggle", description="Turn a feature on or off.")
    @app_commands.describe(feature="Which feature", enabled="On or off")
    @app_commands.choices(feature=[app_commands.Choice(name=f, value=f) for f in FEATURES])
    @perm
    async def toggle(self, interaction: discord.Interaction, feature: str, enabled: bool):
        self.db.set_setting(interaction.guild.id, f"feat_{feature}", "1" if enabled else "0")
        await interaction.response.send_message(f"**{feature}** is now **{'ON' if enabled else 'OFF'}**.")

    @setup.command(name="status", description="Show current bot settings.")
    @perm
    async def status(self, interaction: discord.Interaction):
        g = interaction.guild.id
        rc, qc = self.db.get_setting(g, "revival_channel"), self.db.get_setting(g, "qotd_channel")
        feats = "\n".join(f"{'✅' if feature_on(self.db, g, f) else '❌'} {f}" for f in FEATURES)
        persona = ai_client.PERSONA_NICK[ai_client.normalize_persona(self.db.get_setting(g, "persona", "degen"))]
        from .. import jarvis as jv
        desc = (f"Persona: **{persona}** (`/setup persona`)\n"
                f"Jarvis admin commands: **{'ON' if jv.jarvis_enabled(self.db, g) else 'OFF'}** (`/setup jarvis`)\n"
                f"Revival channel: {f'<#{rc}>' if rc else 'not set'} (every {self.db.get_setting(g, 'revival_hours', '6')}h quiet)\n"
                f"QOTD channel: {f'<#{qc}>' if qc else 'not set'} at {self.db.get_setting(g, 'qotd_hour', '12')}:00 ET\n\n{feats}")
        await interaction.response.send_message(embed=embed("Bot settings", desc, BLUE), ephemeral=True)

    @setup.command(name="post_qotd", description="Post a question of the day right now.")
    @perm
    async def post_qotd(self, interaction: discord.Interaction):
        ch = self.db.get_setting(interaction.guild.id, "qotd_channel")
        channel = interaction.guild.get_channel(int(ch)) if ch else interaction.channel
        await interaction.response.send_message("Posting.", ephemeral=True)
        await self.bot.get_cog("Engage").post_qotd(channel)

    @setup.command(name="revive_now", description="Post a revival prompt right now.")
    @perm
    async def revive_now(self, interaction: discord.Interaction):
        ch = self.db.get_setting(interaction.guild.id, "revival_channel")
        channel = interaction.guild.get_channel(int(ch)) if ch else interaction.channel
        await interaction.response.send_message("Reviving.", ephemeral=True)
        await self.bot.get_cog("Engage").post_revival(channel)

    @setup.command(name="drop", description="Drop a bag of coins in this channel right now.")
    @app_commands.describe(amount="Coins in the drop (default random)")
    @perm
    async def drop(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100000] | None = None):
        await interaction.response.send_message("Dropped.", ephemeral=True)
        await self.bot.get_cog("Engage").spawn_drop(interaction.channel, amount)

    # ------------------------------------------------------------ /coins
    @coinadmin.command(name="give", description="Create coins out of thin air for someone.")
    @perm
    async def admin_give(self, interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, 10_000_000]):
        bal = self.db.credit(interaction.guild.id, user.id, amount)
        await interaction.response.send_message(f"Gave {user.mention} **{coins(amount)}**. New balance: {coins(bal)}")

    @coinadmin.command(name="take", description="Remove coins from someone.")
    @perm
    async def admin_take(self, interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, 10_000_000]):
        g = interaction.guild.id
        taken = min(amount, self.db.balance(g, user.id))
        self.db.debit(g, user.id, taken)
        await interaction.response.send_message(f"Took **{coins(taken)}** from {user.mention}. New balance: {coins(self.db.balance(g, user.id))}")

    @coinadmin.command(name="set", description="Set someone's balance exactly.")
    @perm
    async def admin_set(self, interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 0, 100_000_000]):
        self.db.set_coins(interaction.guild.id, user.id, amount)
        await interaction.response.send_message(f"{user.mention}'s balance is now **{coins(amount)}**.")


async def setup(bot):
    await bot.add_cog(Admin(bot))
