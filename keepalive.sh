#!/usr/bin/env bash
# Supervisor loop: restarts the bot if it crashes. Logs go to logs/supervisor.log and logs/bot.log.
cd "$(dirname "$0")"
mkdir -p logs
while true; do
  ./run.sh >> logs/stdout.log 2>&1
  code=$?
  if [ "$code" -eq 2 ]; then
    echo "$(date) no token, supervisor exiting" >> logs/supervisor.log
    exit 2
  fi
  echo "$(date) bot exited with code $code, restarting in 10s" >> logs/supervisor.log
  sleep 10
done
