#!/usr/bin/env bash
# Runs the bot once in the foreground. Token comes from env DISCORD_BOT_TOKEN
# (or from ./.env containing a line: DISCORD_BOT_TOKEN=xxxx  — chmod 600, never commit it).
cd "$(dirname "$0")"
if [ -z "${DISCORD_BOT_TOKEN:-}" ] && [ -f .env ]; then
  set -a; . ./.env; set +a
fi
if [ -z "${DISCORD_BOT_TOKEN:-}" ]; then
  echo "DISCORD_BOT_TOKEN is not set. Not starting." >&2
  exit 2
fi
exec .venv/bin/python -m lannerbot.main
