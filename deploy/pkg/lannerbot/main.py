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
              "lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"]
OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"}
log = logging.getLogger("lannerbot")


def resolve_db_path():
    """SQLite location. BOT_DB_PATH (full file path) wins, then BOT_DATA_DIR/bot.db,
    otherwise ./data/bot.db next to the code (the box default)."""
    p = os.environ.get("BOT_DB_PATH", "").strip()
    if not p:
        d = os.environ.get("BOT_DATA_DIR", "").strip()
        p = os.path.join(d, "bot.db") if d else os.path.join(ROOT, "data", "bot.db")
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    return p


def load_dotenv_file():
    """Load KEY=VALUE lines from ./.env (or $BOT_ENV_FILE) without overriding real env vars."""
    path = os.environ.get("BOT_ENV_FILE") or os.path.join(ROOT, ".env")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k and k not in os.environ:
            os.environ[k] = v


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
        self.db = DB(db_path or resolve_db_path())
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
    """Console logging always; file logging only if the logs folder is writable
    (BOT_LOG_DIR overrides; BOT_LOG_DIR=none disables the file)."""
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    log_dir = os.environ.get("BOT_LOG_DIR", "").strip() or os.path.join(ROOT, "logs")
    if log_dir.lower() == "none":
        return
    try:
        os.makedirs(log_dir, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            os.path.join(log_dir, "bot.log"), maxBytes=1_000_000, backupCount=2)
        handler.setFormatter(fmt)
        root.addHandler(handler)
    except OSError:
        log.warning("Log folder %s is not writable; logging to console only", log_dir)


def main():
    load_dotenv_file()
    token = (os.environ.get("DISCORD_BOT_TOKEN") or os.environ.get("DISCORD_TOKEN") or "").strip()
    if not token:
        print("DISCORD_BOT_TOKEN is not set. Put it in the environment (see README).", file=sys.stderr)
        return 2
    setup_logging()
    db_path = resolve_db_path()
    log.info("Using database %s", db_path)
    bot = LannerBot(db_path=db_path)
    bot.run(token, log_handler=None)  # we configured logging ourselves
    return 0


if __name__ == "__main__":
    sys.exit(main())
