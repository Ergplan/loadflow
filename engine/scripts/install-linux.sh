#!/bin/bash
# GridFold engine — one-time install on a Linux server (Debian 12/13, Ubuntu 24.04), e.g. a
# Google Cloud VM. Runs the engine on localhost only and reaches the website through a
# Cloudflare quick tunnel, as on the Mac mini; no inbound port is opened.
# Usage:  bash /work/loadflow/engine/scripts/install-linux.sh
# Safe to run again: it updates packages and restarts the services.
(
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"          # .../engine
CONF="$HOME/.gridfold"; LOGS="$HOME/gridfold-logs"; DATA="$HOME/gridfold-data"
mkdir -p "$CONF" "$LOGS" "$DATA"
echo "Engine folder: $HERE"

# 1. System packages: Python, build tools, cloudflared
sudo apt-get update -y -q
sudo apt-get install -y -q python3 python3-venv python3-dev build-essential curl ca-certificates gnupg openssl
if ! command -v cloudflared >/dev/null 2>&1; then
  sudo mkdir -p --mode=0755 /usr/share/keyrings
  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
  echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
    | sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null
  sudo apt-get update -y -q && sudo apt-get install -y -q cloudflared
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Python 3.11 or newer is needed (this system has $(python3 --version))."; exit 1; }
echo "Python: $(python3 --version), $(cloudflared --version 2>&1 | head -1)"

# 2. Virtual environment and packages
[ -d "$HERE/.venv" ] || python3 -m venv "$HERE/.venv"
"$HERE/.venv/bin/pip" install -q --upgrade pip
"$HERE/.venv/bin/pip" install -q -r "$HERE/requirements.txt"
"$HERE/.venv/bin/python" -c "import andes; print('ANDES', andes.__version__)"
"$HERE/.venv/bin/andes" prepare -q >/dev/null 2>&1 || true   # build ANDES's generated code once

# 3. Settings (the token is shared with the website; this file stays private on the server)
ENVF="$CONF/engine.env"
if [ ! -f "$ENVF" ]; then
  cat > "$ENVF" <<EOT
ENGINE_TOKEN=$(openssl rand -hex 24)
GRIDFOLD_DATA=$DATA
GRIDFOLD_LOGS=$LOGS
ENGINE_PORT=8070
ENGINE_WORKERS=2
PUBLIC_SITE=${PUBLIC_SITE:-https://loadflow.joulewise.tech}
# AI agent for the Studio command bar (optional). Add the key here, on the server only:
# ANTHROPIC_API_KEY=
# GRIDFOLD_AI_MODEL=claude-sonnet-5-5
EOT
  chmod 600 "$ENVF"
  echo "Created $ENVF"
  NEWTOKEN=1
fi

# 3b. Name this server on every result ("Run by GridFold engine ... on ..."): on Google Cloud, its machine type and zone
MD="http://metadata.google.internal/computeMetadata/v1/instance"
MT=$(curl -s -m 2 -H "Metadata-Flavor: Google" "$MD/machine-type" 2>/dev/null | awk -F/ '{print $NF}' || true)
ZN=$(curl -s -m 2 -H "Metadata-Flavor: Google" "$MD/zone" 2>/dev/null | awk -F/ '{print $NF}' || true)
if [ -n "$MT" ] && [ -n "$ZN" ] && ! grep -q '^ENGINE_HOST_LABEL=' "$ENVF"; then
  echo "ENGINE_HOST_LABEL=\"Google Cloud $MT in $ZN, $(nproc) CPU cores\"" >> "$ENVF"
fi

# 4. Services: start at boot, restart if they stop
for name in engine tunnel; do
  AFTER=""
  if [ "$name" = tunnel ]; then AFTER="After=gridfold-engine.service"; fi
  sudo tee "/etc/systemd/system/gridfold-$name.service" >/dev/null <<EOT
[Unit]
Description=GridFold $name
After=network-online.target
Wants=network-online.target
$AFTER

[Service]
User=$USER
WorkingDirectory=$HERE
ExecStart=/bin/bash $HERE/scripts/run-$name.sh
Restart=always
RestartSec=10
StandardOutput=append:$LOGS/$name.log
StandardError=append:$LOGS/$name.log

[Install]
WantedBy=multi-user.target
EOT
done
sudo systemctl daemon-reload
sudo systemctl enable -q gridfold-engine gridfold-tunnel
sudo systemctl restart gridfold-engine gridfold-tunnel

# 5. Wait for the engine
echo "Starting the engine (first start takes about a minute)…"
for i in $(seq 1 60); do
  if curl -s "http://127.0.0.1:8070/health" | grep -q '"ok":true'; then echo "Engine is running."; break; fi
  sleep 3
done
curl -s "http://127.0.0.1:8070/health" || { echo "Engine did not start. See $LOGS/engine.log"; exit 1; }
echo
echo "Tunnel log: $LOGS/tunnel.log (it registers the engine with the website every 10 minutes)."
if [ "${NEWTOKEN:-0}" = "1" ]; then
  echo
  echo "================ ONE MORE STEP ================"
  echo "Copy this engine token into Vercel, so the website may talk to this engine:"
  echo
  echo "   $(grep ^ENGINE_TOKEN= "$ENVF" | cut -d= -f2)"
  echo
  echo "Vercel > project loadflow > Settings > Environment Variables >"
  echo "  Key: ENGINE_TOKEN   Value: (the token above)   Environments: all   > Save"
  echo "Then tell Claude 'token added' (do not paste the token in chat); Claude redeploys the site."
  echo "==============================================="
fi
echo "Done."
)
