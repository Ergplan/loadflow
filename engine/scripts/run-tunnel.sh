#!/bin/bash
# Started by launchd (Mac) or systemd (Linux). Opens a Cloudflare quick tunnel to the local engine and tells the
# website its address (the address changes whenever the tunnel restarts).
set -a; source "$HOME/.gridfold/engine.env"; set +a
LOGS="${GRIDFOLD_LOGS:-$HOME/Library/Logs/gridfold}"; mkdir -p "$LOGS"
LOG="$LOGS/cloudflared.log"
: > "$LOG"
cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:${ENGINE_PORT:-8070}" >>"$LOG" 2>&1 &
CF=$!
trap 'kill $CF 2>/dev/null' EXIT
URL=""
for i in $(seq 1 60); do
  URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | head -1)
  [ -n "$URL" ] && break
  sleep 2
done
[ -n "$URL" ] || { echo "$(date) no tunnel address"; exit 1; }
echo "$(date) tunnel: $URL"
register() {
  curl -s -m 20 -X POST "$PUBLIC_SITE/api/register" -H "content-type: application/json" \
    -H "x-engine-token: $ENGINE_TOKEN" -d "{\"url\":\"$URL\"}"; echo
}
sleep 5; register
while kill -0 $CF 2>/dev/null; do
  sleep 600
  register     # re-announce every 10 minutes
done
