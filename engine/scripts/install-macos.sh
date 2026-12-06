#!/bin/bash
# GridFold engine — one-time install on the Mac mini.
# Usage (from anywhere):  bash ~/apps/loadflow/engine/scripts/install-macos.sh
# Safe to run again: it updates packages and restarts the services.
(
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"          # .../engine
CONF="$HOME/.gridfold"; mkdir -p "$CONF" "$HOME/gridfold-data" "$HOME/Library/Logs/gridfold"
echo "Engine folder: $HERE"

# 1. Python 3.11+ (Homebrew's if available)
PY=""
for c in python3.12 python3.13 python3.11 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 "$HOME/.homebrew/bin/python3.12" python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)' 2>/dev/null; then PY="$(command -v "$c")"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.11 or newer is needed. Install it with: brew install python@3.12"; exit 1; }
echo "Python: $PY ($("$PY" --version))"

# 2. Virtual environment and packages
[ -d "$HERE/.venv" ] || "$PY" -m venv "$HERE/.venv"
"$HERE/.venv/bin/pip" install -q --upgrade pip
"$HERE/.venv/bin/pip" install -q -r "$HERE/requirements.txt"
"$HERE/.venv/bin/python" -c "import andes; print('ANDES', andes.__version__)"
"$HERE/.venv/bin/andes" prepare -q >/dev/null 2>&1 || true   # build ANDES's generated code once

# 3. Settings (the token is shared with the website; keep this file private)
ENVF="$CONF/engine.env"
SEED="$HOME/apps/.gridfold-engine.env"     # placed by jouleWise so the token never travels through chat
if [ -f "$SEED" ] && [ ! -f "$ENVF" ]; then
  cp "$SEED" "$ENVF" && chmod 600 "$ENVF" && rm -f "$SEED" && echo "Imported settings from $SEED"
fi
if [ ! -f "$ENVF" ]; then
  TOKEN="${ENGINE_TOKEN:-$(openssl rand -hex 24)}"
  cat > "$ENVF" <<EOT
ENGINE_TOKEN=$TOKEN
GRIDFOLD_DATA=$HOME/gridfold-data
ENGINE_PORT=8070
PUBLIC_SITE=https://gridfoldai.joulewise.tech
# AI agent for the Studio command bar (optional). Add your own key on this Mac only:
# ANTHROPIC_API_KEY=
# GRIDFOLD_AI_MODEL=claude-sonnet-5-5
EOT
  chmod 600 "$ENVF"
  echo "Created $ENVF"
  NEWTOKEN=1
fi

# 4. cloudflared for the secure tunnel
if ! command -v cloudflared >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then brew install cloudflared; else echo "Install cloudflared: brew install cloudflared"; exit 1; fi
fi

# 5. Background services (start at login, restart if they stop)
LA="$HOME/Library/LaunchAgents"; mkdir -p "$LA"
for name in engine tunnel; do
  label="tech.joulewise.gridfold.$name"
  cat > "$LA/$label.plist" <<EOT
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$HERE/scripts/run-$name.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/gridfold/$name.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/gridfold/$name.log</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:$HOME/.homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
</dict></plist>
EOT
  launchctl unload "$LA/$label.plist" 2>/dev/null || true
  launchctl load "$LA/$label.plist"
done

# 6. Wait for the engine
echo "Starting the engine (first start takes about a minute)…"
for i in $(seq 1 60); do
  if curl -s "http://127.0.0.1:8070/health" | grep -q '"ok":true'; then echo "Engine is running."; break; fi
  sleep 3
done
curl -s "http://127.0.0.1:8070/health" || { echo "Engine did not start. See ~/Library/Logs/gridfold/engine.log"; exit 1; }
echo
echo "Tunnel log: ~/Library/Logs/gridfold/tunnel.log (it registers the engine with the website)."
echo "Tip: stop the Mac mini sleeping so the engine stays reachable: System Settings > Energy > Prevent automatic sleeping."
if [ "${NEWTOKEN:-0}" = "1" ]; then
  echo
  echo "================ ONE MORE STEP ================"
  echo "Copy this engine token into Vercel, so the website may talk to this engine:"
  echo
  echo "   $(grep ^ENGINE_TOKEN= "$ENVF" | cut -d= -f2)"
  echo
  echo "Vercel > project gridfoldai-loadflow > Settings > Environment Variables >"
  echo "  Key: ENGINE_TOKEN   Value: (the token above)   Environments: all   > Save"
  echo "Then tell Claude 'token added' (do not paste the token in chat); Claude redeploys the site."
  echo "==============================================="
fi
echo "Done."
)
