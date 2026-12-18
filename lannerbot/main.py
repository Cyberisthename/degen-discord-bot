import asyncio
import logging
import logging.handlers
import os
import sys

import discord
from discord import app_commands
from discord.ext import commands

from .db import DB
from .util import loop_watchdog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXTENSIONS = ["lannerbot.cogs.economy", "lannerbot.cogs.casino", "lannerbot.cogs.engage",
              "lannerbot.cogs.fun", "lannerbot.cogs.ai", "lannerbot.cogs.admin",
              "lannerbot.cogs.grind", "lannerbot.cogs.life", "lannerbot.cogs.arcade", "lannerbot.cogs.party",
              "lannerbot.cogs.aifun", "lannerbot.cogs.memory", "lannerbot.cogs.jarvis",
              "lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage",
              # JARVIS personality suite: AI personality/reactions/lore, Degen Court 2.0, scenarios, Degen News Network, meme engine
              "lannerbot.cogs.jarvis_ai", "lannerbot.cogs.lore", "lannerbot.cogs.court", "lannerbot.cogs.scenarios",
              "lannerbot.cogs.news", "lannerbot.cogs.memegen",
              # Mega Update: Custom Commands 2.0 (/cmd + !triggers), AI upgrades (/ai + right-click actions), Crews & Crew Wars (/crew)
              "lannerbot.cogs.customcmds", "lannerbot.cogs.ai_upgrade", "lannerbot.cogs.crews",
              # Full-history scanner: /thefiles declassified dossier
              "lannerbot.cogs.thefiles"]
# optional: if one of these fails to load, the rest of the bot still starts (logged as an error)
OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage",
                       "lannerbot.cogs.jarvis_ai", "lannerbot.cogs.lore", "lannerbot.cogs.court", "lannerbot.cogs.scenarios",
                       "lannerbot.cogs.news", "lannerbot.cogs.memegen",
                       "lannerbot.cogs.customcmds", "lannerbot.cogs.ai_upgrade", "lannerbot.cogs.crews"}
log = logging.getLogger("lannerbot")


class LannerBot(commands.Bot):
    def __init__(self, db_path=None):
        intents = discord.Intents.default()
        intents.message_content = True  # privileged: enable in the Developer Portal
        intents.members = True          # privileged: enable in the Developer Portal
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            heartbeat_timeout=90.0,  # shared box can stall briefly; still prefer not to block the loop
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
        )
        self._watchdog_task = None
        self.loop_lag = 0.0
        self.db = DB(db_path or os.path.join(ROOT, "data", "bot.db"))
        self.tree.on_error = self.on_app_error

    async def load_cogs(self):
        for ext in EXTENSIONS:
            try:
                await self.load_extension(ext)
            except Exception as exc:
                if ext not in OPTIONAL_EXTENSIONS:
                    raise
                # the picture features need Pillow; if the host failed to install it, the rest of the bot must still start
                log.error("Optional extension %s failed to load (%s): %r", ext, type(exc).__name__, exc)

    async def setup_hook(self):
        await self.load_cogs()
        gid = os.environ.get("DISCORD_GUILD_ID")  # optional: instant command sync for one server
        if gid:
            guild = discord.Object(int(gid))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("Synced %d slash commands", len(synced))
        self._watchdog_task = asyncio.create_task(loop_watchdog(self), name="loop-watchdog")

    async def on_ready(self):
        log.info("Logged in as %s in %d server(s)", self.user, len(self.guilds))
        await self.change_presence(activity=discord.Game("with your coins | /daily | /help"))
        # apply /setup persona nicknames (fails quietly without Change Nickname perm)
        from .cogs.admin import apply_persona_nicks
        await apply_persona_nicks(self)

    async def on_command_error(self, ctx, error):
        # The prefix is "@Degen", so any other mention ("@Degen hello") looks like an unknown command: stay quiet.
        if isinstance(error, commands.CommandNotFound):
            return
        log.error("Prefix command error: %r", error, exc_info=error)

    async def on_disconnect(self):
        log.warning("Disconnected from Discord (will auto-reconnect)")

    async def on_resumed(self):
        log.info("Resumed Discord session")

    async def on_app_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            if isinstance(error, app_commands.MissingPermissions):
                msg = "Nice try, but you need **Manage Server** for that."
            else:
                return  # interaction_check already replied
        else:
            log.error("Command error in /%s: %r", getattr(interaction.command, "qualified_name", "?"), error,
                      exc_info=error)
            msg = "Something broke on my end. Your coins are safe (probably). Try again!"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass


def setup_logging():
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(ROOT, "logs", "bot.log"), maxBytes=1_000_000, backupCount=2)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)


def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        print("DISCORD_BOT_TOKEN is not set. Put it in the environment (see README).", file=sys.stderr)
        return 2
    setup_logging()
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    bot = LannerBot()
    bot.run(token, log_handler=None)  # we configured logging ourselves
    return 0


if __name__ == "__main__":
    sys.exit(main())
