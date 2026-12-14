set -e
cd /workspace/discord-bot
cp -a deploy/pkg /workspace/fadehost-backup/pkg-before-freak4-sync 2>/dev/null || true
for f in $(diff -rq lannerbot deploy/pkg/lannerbot -x __pycache__ | grep -v "main.py" | sed -E 's/^Files ([^ ]+) and .*/\1/; s/^Only in ([^:]+): (.*)/\1\/\2/' ); do
  [ -d "$f" ] && continue
  case "$f" in lannerbot/*) mkdir -p "deploy/pkg/$(dirname $f)"; cp "$f" "deploy/pkg/$f";; esac
done
sed -i 's/"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel"\]/"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"]/; s/OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel"}/OPTIONAL_EXTENSIONS = {"lannerbot.cogs.imagemaker", "lannerbot.cogs.wheel", "lannerbot.cogs.stage"}/' deploy/pkg/lannerbot/main.py
diff -rq lannerbot deploy/pkg/lannerbot -x __pycache__ || true
grep -n "stage" deploy/pkg/lannerbot/main.py
