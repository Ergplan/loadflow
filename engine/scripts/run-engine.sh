#!/bin/bash
# Started by launchd (Mac) or systemd (Linux). Runs the engine API on localhost only; the tunnel exposes it.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a; source "$HOME/.gridfold/engine.env"; set +a
cd "$HERE"
exec "$HERE/.venv/bin/python" -m uvicorn gridfold_engine.api:app --host 127.0.0.1 --port "${ENGINE_PORT:-8070}"
