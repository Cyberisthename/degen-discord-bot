#!/usr/bin/env bash
# Start the bot in the background (only if the token exists). Usage: ./start.sh | ./start.sh stop | ./start.sh status
cd "$(dirname "$0")"
mkdir -p logs data
PIDFILE=data/keepalive.pid
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
case "${1:-start}" in
  stop)
    if running; then
      pid=$(cat "$PIDFILE"); pkill -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null
      rm -f "$PIDFILE"; echo "stopped"
    else echo "not running"; fi ;;
  status) running && echo "running (pid $(cat "$PIDFILE"))" || echo "not running" ;;
  start)
    if running; then echo "already running (pid $(cat "$PIDFILE"))"; exit 0; fi
    if [ -z "${DISCORD_BOT_TOKEN:-}" ] && ! grep -qs '^DISCORD_BOT_TOKEN=.\+' .env; then
      echo "DISCORD_BOT_TOKEN is not set (env or .env). Not starting." >&2; exit 2
    fi
    nohup ./keepalive.sh > /dev/null 2>&1 &
    echo $! > "$PIDFILE"; echo "started (pid $!). Logs: logs/bot.log" ;;
  *) echo "usage: $0 [start|stop|status]"; exit 1 ;;
esac
