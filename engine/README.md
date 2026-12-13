# GridFold engine (Mac mini)

The calculation engine: a small web API (FastAPI) on `127.0.0.1:8070`, running studies in a pool of worker processes, exposed to the website through a Cloudflare quick tunnel.

## Install (once)

In Terminal on the Mac mini:

```bash
git clone https://github.com/Ergplan/loadflow ~/apps/loadflow && bash ~/apps/loadflow/engine/scripts/install-macos.sh
```

The script:

1. creates a Python virtual environment and installs ANDES;
2. creates `~/.gridfold/engine.env` with a new random `ENGINE_TOKEN` and prints it once. Paste it into the Vercel project's environment variables as `ENGINE_TOKEN`, never into chat;
3. installs `cloudflared` with Homebrew if it is missing;
4. starts two background services that run at login and restart themselves:
   - `tech.joulewise.gridfold.engine`: the API;
   - `tech.joulewise.gridfold.tunnel`: the tunnel, which registers its current address with the website every 10 minutes.

## AI agent (optional)

The Studio command bar runs PSS/E-style commands (`solve`, `pout 13`, `n1`, `dcc`, `transfer zone 5 to zone 1`, `pv`, `qv 14`, `help`) without any key. Anything else typed there goes to an agent that plans the studies, runs them on this engine and explains the result. To switch it on, open `~/.gridfold/engine.env` on the Mac in a text editor, add a line `ANTHROPIC_API_KEY=` followed by your key, save, and restart the engine (`launchctl kickstart -k gui/$(id -u)/tech.joulewise.gridfold.engine`). Keep the key in that file only: don't paste it into chat, the website or Vercel. `GRIDFOLD_AI_MODEL` picks the model (default `claude-sonnet-5-5`). The agent's figures come only from studies it ran; the step list in the Studio shows each one.

## Update

```bash
cd ~/apps/loadflow && git pull && bash engine/scripts/install-macos.sh
```

## Check it

```bash
curl -s http://127.0.0.1:8070/health
tail -f ~/Library/Logs/gridfold/engine.log ~/Library/Logs/gridfold/tunnel.log
```

## Stop it

```bash
launchctl unload ~/Library/LaunchAgents/tech.joulewise.gridfold.*.plist
```

## API

All calls need the header `x-engine-token`.

| Call | What it does |
|---|---|
| `GET /health` | Engine status (no token needed) |
| `GET /stock` | Built-in cases (practice grid, IEEE 14, WSCC 9, Kundur, NPCC) |
| `POST /cases` | Upload `main` (.raw) and optional `add` (.dyr); returns a case id |
| `POST /describe` | `{spec}` → buses, lines, generators, model coverage |
| `POST /strength` | `{spec}` → short-circuit level (IEC 60909, c = 1.1) at every bus |
| `POST /jobs` | `{kind, spec, params}`; kind = `loadflow`, `contingency`, `dynamics`, `connection_check` or `site_ranking`; returns a job id |
| `GET /jobs/{id}` | Progress and result |

A `spec` is `{"source": {"kind": "stock", "key": "practice"}}` or `{"source": {"kind": "case", "id": "…"}}`, plus optional `load_scale`, `limits` and `connection`.

## Tests

```bash
cd ~/apps/loadflow/engine && .venv/bin/pip install pytest && .venv/bin/python -m pytest -q
```

About a minute. The New Zealand golden cases run only when you point at the cleaned EA RAW files: `--nz=/path/to/folder`. The version 35 converter is tested on two PowSyBl sample cases in `tests/data` (MPL-2.0); the version 34 reader on a small synthetic case (`tests/data/tiny_v34.raw`) checked against pandapower.

### National cases

The Grid-India NR base case (v34, 13,417 buses) was the test case for large networks: it converts, solves in 10–20 s and every study runs on it (`python3 tools/studio_e2e.py --big <case.zip>` drives them all in the Studio). Such cases are uploaded through the Studio and stay in `~/gridfold-data/cases`; never copy planning data into this repository. One engine worker needs about 1 GB on these cases, up to 3 GB during a redispatch; with `GRIDFOLD_WORKERS=2` an 8 GB Mac mini is enough.

### On a Linux server (Google Cloud VM)

`engine/scripts/install-linux.sh` does what the Mac installer does on Debian or Ubuntu: Python packages, cloudflared, and two systemd services (`gridfold-engine`, `gridfold-tunnel`) that start at boot. The engine listens on localhost only; the tunnel reaches the website, so the server needs no inbound port. Settings live in `~/.gridfold/engine.env` on the server (the engine token, and optionally `ANTHROPIC_API_KEY`); logs in `~/gridfold-logs`, uploaded cases in `~/gridfold-data`.

Useful commands on the server: `systemctl status gridfold-engine gridfold-tunnel`, `tail -f ~/gridfold-logs/engine.log`, and to update: `cd /work/loadflow && git pull && bash engine/scripts/install-linux.sh`.
