# Degen: moving to a free 24/7 host

Prepared 2026-12-07. The box copy at `/workspace/discord-bot` is still the live one. Do not stop it
until the new host shows `Logged in as Degen#2811`.

## What's in this folder
- `pkg/`: the bot source, ready to deploy (no secrets, no database). Upload this folder or `degen-deploy.zip`.
- `degen-deploy.zip`: the same thing zipped, with the files at the root of the zip.
- `data-snapshot/bot.db`: a consistent one-shot copy of the live SQLite DB (coins, settings, memory).
  Refresh it right before the cutover with `python3 snapshot_db.py`. It only reads the live DB.
- `snapshot_db.py`: refreshes that snapshot.

## Changes in `pkg/` compared with the box copy (the box copy is untouched)
- `BOT_DB_PATH` (full file path) or `BOT_DATA_DIR` (folder, uses `<dir>/bot.db`) picks where the SQLite file lives.
  If neither is set it falls back to `./data/bot.db`, same as the box.
- The bot reads `./.env` itself if one exists, and real environment variables win. It accepts `DISCORD_TOKEN`
  as another name for `DISCORD_BOT_TOKEN`.
- Logs always go to the console (the host panel shows them). The log file is skipped if its folder is read-only.
  `BOT_LOG_DIR=none` turns the file off.
- Tests: 153 passed on `pkg/`.

## Entry command
    python -m lannerbot.main
On a panel host, pick Python and set the startup command to that. There's no web server and no keep-alive ping:
a Discord bot holds an outbound websocket, so it only stays up on hosts that don't sleep idle workers.
Pick a host that runs worker processes 24/7 (FadeHost, Botkeep, Wispbyte).

## Environment variables to set in the host panel (copy the values from `/workspace/discord-bot/.env`, never paste them in chat)
| Name | Value |
| --- | --- |
| DISCORD_BOT_TOKEN | from .env (some panels call it DISCORD_TOKEN; either works) |
| AI_API_KEY | Groq key, from .env |
| AI_BASE_URL | https://api.groq.com/openai/v1 |
| AI_MODEL | openai/gpt-oss-120b (from .env) |
| BOT_DATA_DIR | FadeHost: `/data` ; other panel hosts: a folder that survives redeploys (e.g. `/home/container/botdata`) |
| BOT_LOG_DIR | optional, `none` is fine |
| BOT_TZ | optional, default America/New_York |

## Cutover (only one instance may use the token)
1. Create the host account and the bot slot, upload `degen-deploy.zip`, set the env vars above,
   but do NOT press Start yet.
2. `python3 /workspace/discord-bot/deploy/snapshot_db.py` to refresh the DB copy.
3. Stop the box bot: `cd /workspace/discord-bot && ./start.sh stop`, then check `./start.sh status` says "not running".
4. Upload `data-snapshot/bot.db` to the host's persistent folder (on FadeHost that's `/data/bot.db`; stop the app first,
   because FadeHost won't let you replace a .db while it runs).
5. Start the new host bot. Look for `Using database /data/bot.db` and `Logged in as Degen#2811` in its console,
   then try `/balance` in Discord to check the coins carried over.
6. If the new host fails, stop it there, then bring the box back: `cd /workspace/discord-bot && ./start.sh`.
   The box DB is untouched, so nothing is lost.
7. Once the new host has been stable for a day, the box copy can stay stopped as a backup.

## Update 2026-12-08: Jarvis admin commands (code only, no db)
- New: `lannerbot/jarvis.py`, `lannerbot/cogs/jarvis.py`; changed: `ai.py`, `cogs/ai.py`, `cogs/admin.py`, `cogs/fun.py`, `main.py`.
- `degen-deploy.zip` and `pkg/` were rebuilt with it. 190 tests pass on `pkg/`.
- Redeploy = upload the new code over `/.fadehost/code` (never touch `/bot.db`), then press Deploy in the panel (uses 1 of 3 daily free deploys).
- New invite permissions value: `1099998260310` (adds Manage Channels/Roles/Messages/Nicknames, Moderate Members, Kick, Ban, Move Members).
