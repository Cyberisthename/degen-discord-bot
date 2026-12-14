# LannerBot: fake-coin chaos for a quiet Discord server

Slash-command Discord bot (Python, discord.py 2.x, SQLite). **All coins are fake, in-bot only.** There is no real money,
no buying coins and no crypto anywhere in it.

## 1. Create the bot in the Discord Developer Portal

1. Go to <https://discord.com/developers/applications> and click **New Application**. Name it (e.g. "LannerBot") and accept the terms.
2. Open the **Bot** tab on the left.
3. Click **Reset Token**, confirm, and **copy the token right away** (Discord only shows it once). Treat it like a password: never paste it in a server, a screenshot, or GitHub. If it leaks, hit Reset Token again.
4. Still on the **Bot** tab, scroll to **Privileged Gateway Intents** and turn ON:
   - **Message Content Intent** (needed for chat XP, typing games, mention replies)
   - **Server Members Intent** (needed for member names on leaderboards, ship, roast)
   - (Presence Intent is NOT needed. Leave it off.)
   Click **Save Changes**.
5. Copy your **Application ID** (a.k.a. Client ID) from the **General Information** tab.
6. Invite the bot with this URL (replace `YOUR_CLIENT_ID`):

```
https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&scope=bot+applications.commands&permissions=85056
```

   `permissions=85056` = View Channels + Send Messages + Embed Links + Add Reactions + Read Message History.
   Scopes: `bot` and `applications.commands`. (Or in the portal: **OAuth2 > URL Generator**, tick `bot` + `applications.commands`, then those 5 permissions.)
   You need **Manage Server** in the target server to add a bot.

## 2. Run it

```bash
cd /workspace/discord-bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # already done on this box

export DISCORD_BOT_TOKEN='paste-token-here'     # the env var the bot reads
./start.sh            # background, auto-restarts on crash, logs in logs/
./start.sh status
./start.sh stop
./run.sh              # or run once in the foreground
```

- The token is read from the env var `DISCORD_BOT_TOKEN`. If it isn't in the environment, `run.sh`/`start.sh` also read a
  `.env` file in this folder containing the line `DISCORD_BOT_TOKEN=...` (do `chmod 600 .env`; it's git-ignored).
  This is how it survives a box restart. The bot never prints or logs the token.
- With no token, nothing starts (exit code 2).
- Logs: `logs/bot.log` (rotating), `logs/stdout.log`, `logs/supervisor.log`. Data: `data/bot.db`.
- Optional: `export DISCORD_GUILD_ID=<your server id>` makes slash commands appear in that server instantly.
  Without it they sync globally (can take a few minutes the first time).
- Optional: `BOT_TZ` (default `America/New_York`) controls QOTD hour and the overnight quiet window.

## 3. First-time server setup (needs Manage Server)

```
/setup revival channel:#general hours:6     dead-chat revival after 6h of quiet
/setup qotd channel:#general hour:12        question of the day at 12:00
/setup toggle feature:casino enabled:false  (casino, xp, drops, qotd, revival, mentions, memes, rob)
/setup status | /setup post_qotd | /setup revive_now | /setup drop
/coins give|take|set user amount            admin coin tools
```
Revival never posts between midnight and 8 AM (bot time zone).

## 4. Commands

| Area | Commands |
|---|---|
| Economy | `/balance` `/daily` (streak bonus, +500 every 7th day) `/work` `/give` `/leaderboard` `/rob` (45% win, fail = fine paid to victim) `/rank` |
| Casino | `/slots` `/coinflip` `/blackjack` (buttons: Hit/Stand/Double, 3:2) `/roulette` `/dice` `/crash` (cash-out button) `/duel` (accept button) |
| Engagement | chat XP + level-ups (with coin bonus), random coin drops (first click wins), daily question, dead-chat revival (prompts / would-you-rather polls / typing, math, riddle, unscramble games / coin drops), `/trivia`, `/wouldyourather`, `/poll` |
| Funny / AI | `/ask` (AI chat), `/roast` (AI when a user is given, canned fallback) `/8ball` `/rate` `/ship` `/meme` (meme-api.com, NSFW filtered, local fallback). @mention the bot or reply to its messages for an AI answer (canned fallback if the AI is down). |
| Admin | `/setup ...` and `/coins ...` (hidden from non-admins, also permission-checked) |

Bets accept `100`, `2k`, `1m`, `half`, `all`. New members start with 500 coins. Every coin movement is atomic and
balances can never go negative.

## 5. Tests

```bash
.venv/bin/pytest -q      # logic, DB and a mock run of every slash command, fully offline
```

## Files

`lannerbot/logic.py` pure game rules · `db.py` SQLite · `content.py` all the jokes/prompts (edit freely) ·
`cogs/` economy, casino, engage, fun, admin · `start.sh` / `keepalive.sh` / `run.sh`.

## AI chat

On by default (`/setup toggle feature:ai`). The bot talks like a chaotic Discord homie: short replies, hypes chat, nudges people toward the game commands, and refuses slurs, sexual content, hate, or self-harm with a joke. It will not ping `@everyone` or `@here`.

- **Triggers:** `@mention` the bot, reply to one of its messages, or `/ask <prompt>`.
- **Memory:** last ~10 messages per channel. **Limits:** ~5 seconds per user, 12 AI calls per server per minute. If the provider is down, it falls back to the canned jokes.
- **Revival:** dead-chat prompts can be AI-written, with the built-in list as fallback.
- **Provider (free, no key):** [Pollinations](https://text.pollinations.ai/openai) OpenAI-compatible API, model `openai`.
- To swap in Groq, Gemini, OpenAI, etc., put this in `.env` (never commit it) or the environment:

```
AI_BASE_URL=https://api.groq.com/openai/v1
AI_API_KEY=your-key
AI_MODEL=llama-3.1-8b-instant
```

`AI_BASE_URL` should be an OpenAI-compatible root (the bot appends `/chat/completions`). Leave `AI_API_KEY` empty for Pollinations. Restart after changing these (`./start.sh stop && ./start.sh`).


## Degen pack (v2)
The bot is now **Degen** (raccoon gambler). Everything is fake in-bot coins.
New modules: `games.py` (pure logic), `memory.py` (long-term memory filters), cogs `grind`, `life`, `arcade`, `party`, `aifun`, `memory`.
- Economy/crime: /weekly /beg /crime /bail /heist /lottery /bounty
- Life: /profile /achievements /shop /inventory /use /pet /marry /divorce /market
- Arcade: /mines /plinko /hilo /scratch /horserace /russianroulette /rps /tictactoe
- Party: /hangman /wordle /emojiguess /counting /giveaway /confess /afk /remind /snipe /editsnipe + starboard
- AI: /rizz /cook /story /aita /debate /brainrot /fakenews (Groq via `lannerbot/ai.py`)
- Memory: /memory view|lore|forget|wipe|addlore, /remember. Facts are stored per guild in SQLite (`memories` table, 20 per user, 30 lore),
  extracted every 6 chats per user by a small AI call, filtered for slurs/sexual/private info.
- Admin: /setup confessions|starboard|counting
Rebrand helper: `rebrand.py` sets username + avatar (assets/degen_pfp.jpg). The *application* name can only be changed in the Developer Portal.
