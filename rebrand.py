"""One-off: set bot username + avatar (and app name/icon). Never prints the token."""
import base64, io, json, os, sys, urllib.request, urllib.error
from PIL import Image
root = os.path.dirname(os.path.abspath(__file__))
tok = None
for line in open(os.path.join(root, ".env")):
    if line.startswith("DISCORD_BOT_TOKEN="):
        tok = line.split("=", 1)[1].strip()
tok = os.environ.get("DISCORD_BOT_TOKEN") or tok
name = sys.argv[1] if len(sys.argv) > 1 else "Degen"
img = Image.open(os.path.join(root, "assets", "degen_pfp.jpg")).convert("RGB").resize((512, 512), Image.LANCZOS)
buf = io.BytesIO(); img.save(buf, "JPEG", quality=92)
uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
def call(method, path, body):
    req = urllib.request.Request("https://discord.com/api/v10" + path, data=json.dumps(body).encode(), method=method,
        headers={"Authorization": "Bot " + tok, "Content-Type": "application/json", "User-Agent": "DiscordBot (degen, 1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
s, d = call("PATCH", "/users/@me", {"username": name, "avatar": uri})
print("user:", s, {k: d.get(k) for k in ("username", "avatar", "message", "errors", "retry_after")})
s, d = call("PATCH", "/applications/@me", {"name": name, "icon": uri})
print("app:", s, {k: d.get(k) for k in ("name", "icon", "message", "errors", "retry_after")})
