import discord
from discord.ext import commands

from . import logic

COIN = "🪙"
FEATURES = ["casino", "xp", "drops", "qotd", "revival", "mentions", "memes", "rob", "ai", "images"]

GOLD = 0xF1C40F
GREEN = 0x2ECC71
RED = 0xE74C3C
BLUE = 0x3498DB
PURPLE = 0x9B59B6


def coins(n):
    return f"{int(n):,} {COIN}"


def feature_on(db, guild_id, feature):
    return db.get_setting(guild_id, f"feat_{feature}", "1") == "1"


def fmt_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def embed(title, desc=None, color=GOLD):
    return discord.Embed(title=title, description=desc, color=color)


class BaseCog(commands.Cog):
    """Guild-only + optional feature toggle for every slash command in the cog."""
    FEATURE = None

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message("Use me inside a server, dummy.", ephemeral=True)
            return False
        if self.FEATURE and not feature_on(self.db, interaction.guild.id, self.FEATURE):
            await interaction.response.send_message(
                f"The **{self.FEATURE}** feature is turned off in this server.", ephemeral=True)
            return False
        return True

    async def bet_or_error(self, interaction, raw, minimum=1):
        """Parse a bet against the caller's balance. Sends the error itself; returns None on error."""
        bal = self.db.balance(interaction.guild.id, interaction.user.id)
        amt, err = logic.parse_bet(raw, bal, minimum)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return None
        return amt


class OwnerView(discord.ui.View):
    """A view only one user can click."""

    def __init__(self, owner_id, timeout=60):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.message = None

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game, spectator.", ephemeral=True)
            return False
        return True


# ---------------------------------------------------------------- shared helpers for the Degen cogs
import os as _os
try:
    from zoneinfo import ZoneInfo as _ZI
    TZ = _ZI(_os.environ.get("BOT_TZ", "America/New_York"))
except Exception:  # pragma: no cover
    TZ = None

BOT_NAME = "Degen"


def jail_left(db, g, u):
    """Seconds of jail time left (0 = free). Jail is stored as a cooldown whose ts is the release time."""
    return db.cd_remaining(g, u, "jail", 0)


def send_to_jail(db, g, u, seconds):
    import time as _t
    db.cd_set(g, u, "jail", _t.time() + seconds)
    db.stat_add(g, u, "jails")


def luck_bonus(db, g, u):
    return 0.15 if db.cd_remaining(g, u, "luck", 0) > 0 else 0.0


class GameCog(BaseCog):
    """BaseCog + 'one live game at a time' + payout bookkeeping shared across the arcade."""

    @property
    def busy(self):
        if not hasattr(self.bot, "busy_games"):
            self.bot.busy_games = set()
        return self.bot.busy_games

    def finish(self, g, u, bet, returned):
        if returned:
            self.db.credit(g, u, returned)
        net = returned - bet
        self.db.record_result(g, u, net)
        return net

    async def start_bet(self, interaction, raw, minimum=1, maximum=None):
        """Common opening: not busy, parse + debit the bet. Returns amount or None (error already sent)."""
        g, u = interaction.guild.id, interaction.user.id
        if (g, u) in self.busy:
            await interaction.response.send_message("Finish your current game first!", ephemeral=True)
            return None
        amt = await self.bet_or_error(interaction, raw, minimum)
        if amt is None:
            return None
        if maximum and amt > maximum:
            await interaction.response.send_message(f"Max bet here is {coins(maximum)}.", ephemeral=True)
            return None
        if not self.db.debit(g, u, amt):
            await interaction.response.send_message("Not enough coins.", ephemeral=True)
            return None
        return amt


# ---------------------------------------------------------------- event-loop hygiene
import asyncio as _asyncio
import logging as _logging
import time as _time

loop_log = _logging.getLogger("lannerbot.loop")


def compute_lag(now, last, interval):
    """How far the loop ran behind the expected wake-up (seconds)."""
    return now - last - interval


async def in_thread(fn, *args, **kwargs):
    """Run a sync function (sqlite, CPU) off the event loop."""
    return await _asyncio.to_thread(fn, *args, **kwargs)


async def loop_watchdog(bot, interval=5.0, warn_s=0.5, error_s=5.0):
    """Log event-loop lag so a blocked heartbeat can be diagnosed from logs.

    Discord's keep-alive thread flags the shard as dead after ~60s without a
    received gateway message. A lag spike here is the usual cause.
    """
    loop = _asyncio.get_running_loop()
    try:
        loop.slow_callback_duration = 0.25
    except Exception:
        pass
    interval = float(interval)
    last = loop.time()
    bot.loop_lag = 0.0
    loop_log.info("event-loop watchdog started (warn ≥ %.2fs, error ≥ %.2fs)", warn_s, error_s)
    try:
        while not bot.is_closed():
            await _asyncio.sleep(interval)
            now = loop.time()
            lag = compute_lag(now, last, interval)
            last = now
            bot.loop_lag = lag
            bot.loop_lag_max = max(getattr(bot, "loop_lag_max", 0.0), lag)
            if lag >= error_s:
                loop_log.error(
                    "event loop lagged %.2fs — Discord heartbeats may fail and the bot can show offline", lag)
            elif lag >= warn_s:
                loop_log.warning("event loop lagged %.2fs", lag)
    except _asyncio.CancelledError:
        loop_log.info("event-loop watchdog stopped")
        raise
