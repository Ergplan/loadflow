# Grid Studio: master build prompt

> **Deployment update (6 Dec 2026):** the product is now **GridFold AI** at gridfoldai.joulewise.tech, in this repo (`Ergplan/loadflow`). The site runs on Vercel (`web/`) and the engine runs on the jouleWise Mac mini (`engine/`). Read the VM-specific parts of this plan (GCP VM, Docker Compose, Caddy) with that in mind. The staged plan, invariants and engine notes still apply.

Version 1.0, 6 December 2026. Owner: jouleWise.

Grid Studio is jouleWise's internal tool for grid-connection pre-studies. It runs AC load flow, N-1 contingency screening, short-circuit levels, voltage stability and RMS dynamic simulation on PSS/E-format networks, in a browser, for a small team: power engineers, and colleagues who are not power engineers (sales, business development, project managers) who need answers such as "can this site take a 30 MW plant?". The interface must work for both, in plain English. A working single-user prototype (V1) is in `reference/gridstudio-v1/`. It was validated against the New Zealand Electricity Authority's published PSS/E cases. This document turns V1 into a full application built and deployed on one GCP VM, stage by stage.

---

<!-- CLAUDE.md BEGIN: sections 1 to 5A are copied verbatim into CLAUDE.md -->

## 1. How to use this prompt

- This file lives at `docs/MASTER-PROMPT.md`. Sections 1 to 5A are copied verbatim into `CLAUDE.md` and are always in force.
- The user starts each session with one line: `Run Stage N of docs/MASTER-PROMPT.md`. Read section 7 (that stage's prompt), section 8 (reference data) and section 9 (that stage's definition of done), and do only that stage.
- Every stage ends at a hard **STOP**: tests green, the app running, the living documents updated, an independent review done, and a stage report written to `docs/reports/stage-N.md`. Then stop and wait. Never start the next stage's work early.
- If something in a stage prompt conflicts with an invariant (section 3), the invariant wins. Flag the conflict in the report.
- Open questions go at the end of the stage report, numbered. The user answers them in one message.

## 2. Operating rules

1. Work stage by stage. Tag the start of each stage `stage-N-start` before the first change, so the stage diff is well defined.
2. A stage is done only when its definition of done (section 9) is met. Run every check yourself and paste the outputs into the report.
3. Write tests with the code, not after it: unit tests for every rule, conversion and state transition; integration tests for every API endpoint; at least one end-to-end test per stage on a real case file.
4. **Engineering correctness beats speed and features.** A result that is wrong is worse than a result that is missing. When in doubt, refuse to produce a number, and say why in the result.
5. Read `.status/checks.json` (written by the watcher) before every commit. Never commit over a red check. Never skip, delete, loosen or mark expected-failure a test to get green; fix the code or record the problem in `docs/KNOWN-GAPS.md` and leave the test failing on a branch.
6. Small commits after each working increment, with messages that say what and why.
7. `reference/` is read-only input. Copy from it with a comment naming the source file, never import from it at runtime.
8. One language per layer: Python 3.12 for the engine, API and workers; TypeScript for the frontend. No framework changes mid-build.
9. Every call to an external language model (the reviewer, and the assistant in Stage 10) goes through `backend/app/llm/client.py`, with typed input and output, a versioned prompt loaded from `backend/app/llm/prompts/`, retries, and a log row per call. The engine never calls a model.
10. Keep the folder layout in section 5 exactly. A new top-level folder is added to `docs/ARCHITECTURE.md` before it holds code. No `utils/`, `misc/`, `temp/`, `old/` or `new/` folders.
11. Secrets come from environment variables. `.env` is gitignored; `.env.example` lists every variable with a comment and no value. Never print, log or commit a secret, and never ask for one in chat: write empty slots to `.env` and ask the user to fill them on the VM.
12. Security in phase 1 is sign-in with an email allowlist, HTTPS, and the VM firewall. Deferred until after Stage 11: SSO with the company identity provider, role-based permissions beyond admin/engineer, and encryption at rest beyond GCP defaults. Do not add these early and do not forget them; they are listed in `docs/KNOWN-GAPS.md`.
13. Living documents are updated in the same commit as the code that changes them (section 5).
14. Rebuild container images whenever dependencies change. Check container health at the start of every session.
15. Pin every engine library to an exact version in `pyproject.toml`. Upgrading a pinned engine library is a stage task of its own: rerun the full golden suite before and after, and record both results in `docs/DECISIONS.md`.
16. When a third-party library behaves wrongly, fix it in our adapter layer (`engine/gridcore/adapters/`), with a regression test that reproduces the original problem and a comment explaining it. Never edit files inside `site-packages`. Where useful, prepare an upstream issue text in `docs/upstream/`.
17. Use sequential work and narrow reads (file trees, greps, specific line ranges) rather than whole-directory reads. On a rate-limit error, wait 60 seconds and resume; do not fan out further.
18. Record the real model cost of each stage (builder and reviewer) in the stage report.
19. **Every user-facing feature ships with its plain-English layer in the same stage**: a one-line "what this is" and "why it matters" on its screen, glossary entries for every new term, verdict sentence templates for its results, its entry in the question-led wizard, and a Learn page (section 5A). A feature without these is not done.

### Independent review

Before each stage report, from Stage 1 onward, run a reviewer using a model from a different family than the builder (an OpenAI model via `OPENAI_API_KEY`, with the model name in `REVIEW_MODEL`), in a fresh context with no access to this session. It receives only three things: the stage diff (`git diff stage-N-start..HEAD`), `CLAUDE.md`, and the stage prompt. It answers a fixed checklist and nothing else:

- (a) Is every invariant upheld? Cite file and line, or the violation.
- (b) Does every new endpoint and every new engine function have a test?
- (c) Is every write to cases, scenarios and results audited?
- (d) Do generated documents regenerate without a diff?
- (e) Does every new numeric result path carry its status and warnings (invariant 4)?
- (f) Are there any claims in the draft stage report that the code does not support?
- (g) Does every new screen and result meet section 5A (plain-English header, glossary links on technical terms, verdict sentence from a template, no unexplained jargon or raw errors)?

Fix every finding and rerun the reviewer until it reports no new code defect. Findings that cannot be resolved by code (by-design behaviour, statements a diff cannot prove, decisions pending from the user) are listed in the report with a one-line rationale and do not block the stage. If `OPENAI_API_KEY` is empty, stop at the review step and ask the user; do not substitute a reviewer from the same family.

## 3. Invariants

These hold in every stage and override anything else in this document.

1. **One engine.** Every electrical calculation (load flow, contingency, short circuit, voltage stability, dynamics, per-unit conversion, flows, losses) is done in the `engine/gridcore` package. The API, workers and frontend only orchestrate, store and display. A test asserts that no module outside `engine/` imports `andes`, `pypowsybl` or `pandapower`.
2. **Source files are immutable.** Uploaded RAW, DYR and other files are stored content-addressed (SHA-256) and never modified. Every correction made on import is applied to the in-memory model and recorded as a row in `import_adjustments`: kind, element, original value, new value, reason. The original file is always downloadable, unchanged.
3. **Reproducible results.** Every result row records the case version hash, scenario version, study settings, engine version and every pinned engine library's version. Rerunning a stored study must reproduce the same numbers to 1e-6 pu. A test enforces this for each study type.
4. **Honest results.** Every result carries a status (`ok`, `warning`, `failed`, `partial`) and a list of warnings. A failed solve is never shown as numbers. Any time the engine changes what the user asked for (a fault re-run with added reactance, a unit held at a limit, an outage skipped for time, an approximated dynamic model), the change is in the warnings and shown in the UI next to the result.
5. **Golden accuracy gate.** The golden suite (section 8.3) runs in CI and on every engine change. Its thresholds can only change through a dated entry in `docs/DECISIONS.md` that the user has approved in a stage report. A red golden suite blocks every commit to `engine/`.
6. **Model coverage is explicit.** Every dynamic model record in an uploaded DYR is classified as native, converted (with the approximation named) or unsupported. Unsupported records are listed in the import report and, where they matter (a machine left without dynamics), raised as warnings on every dynamic result for that case. Nothing is dropped silently.
7. **Studies run as jobs.** Every study runs in a worker through the job queue. No API request runs a solve. Jobs are idempotent (same inputs give the same job key and reuse the stored result), cancellable, and report progress.
8. **Audit and ownership from day one.** Every table has `created_by`, `created_at` and `updated_at`. Every insert, update or delete on `cases`, `case_versions`, `scenarios`, `studies` and `results` appends a row to `audit_log`, enforced by database triggers, not only by application code. Results are written only by workers, through `backend/app/services/results_writer.py`; a database trigger rejects any other writer.
9. **Plain-English text never invents numbers.** Every sentence that explains a result (verdicts, "what this means", "what you could try") is produced by a versioned template in `backend/app/explain/templates/` filled only with fields from the stored result. A language model may rephrase a template in the Stage 10 assistant, but every number it shows must match a result field (tested). If a template has no field for something, the sentence is not shown.

## 4. Locked decisions

Not reopened unless a stage finds something materially better and the user approves it in a report.

| Area | Decision | Why |
|---|---|---|
| Repository | `Ergplan/gridstudio`, one repo, monorepo layout (section 5) | One place for engine, API, UI and docs |
| Engine language | Python 3.12 | Every library below has wheels for it |
| Dynamics and primary load flow | **ANDES 2.0.0** (GPL-3.0) behind `gridcore` adapters | Symbolic DAE framework, about 100 dynamic models including WECC second-generation renewables, verified against commercial tools. GPL-3 is fine for internal use and hosted service; **the app is never distributed as software** |
| Second load-flow engine (cross-check) | **pypowsybl (PowSyBl OpenLoadFlow)** 1.17.x (MPL-2.0) | An independent parser and solver for the same RAW file. It reads RAW v33 and v35 and RAWX, and has transformer tap and switched-shunt voltage control, distributed slack, security and sensitivity analysis, and network-area diagrams |
| Short circuit | **pandapower** 3.5.x `calc_sc` (BSD-3), fed by a gridcore → pandapower converter | The most complete open IEC 60909 implementation (3-phase, 2-phase and 1-phase, max/min, peak and thermal currents), tested against commercial software |
| Voltage stability | ANDES continuation power flow, with a stepped load-scaling fallback in gridcore | Native to the primary engine |
| Small-signal | ANDES eigenvalue routine | Needed to check stabiliser models and damping |
| Reference implementations (not runtime) | PowerSimulationsDynamics.jl / PowerSystems.jl (Julia, Sienna), OpenIPSL (Modelica), Dynaωo (C++/Modelica, MPL-2.0) | Sources of model equations and independent reference traces for models ANDES lacks (GENSAL, PSS2A, GGOV1, storage). Run offline in `tools/crossval/` containers only |
| Out of scope (noted for later) | ParaEMT (EMT, BSD-3), power-grid-model and OpenDSS (distribution), VeraGrid (MPL-2.0, planning GUI) | EMT and distribution studies are separate products |
| API | FastAPI, Pydantic v2, SQLAlchemy 2, Alembic | Typed, async-capable, standard |
| Database | PostgreSQL 16 | JSONB for study settings and summaries, triggers for audit and single-writer |
| Large result arrays | Parquet files under `/data/results/<result_id>/` (pyarrow), checksum stored in Postgres | Time series and per-bus tables are too big for rows |
| Case file storage | `/data/files/<sha256>` on the VM disk, nightly sync to a GCS bucket | Content-addressed, immutable |
| Job queue | Redis 7 + `arq` workers; N-1 and sweeps parallelised with a process pool inside the worker | Simple, async, enough for a team |
| Frontend | React 18 + TypeScript + Vite, TanStack Query, Tailwind, Plotly.js for charts, Cytoscape.js (fcose layout) for the network view | Handles 1,000+ bus graphs; Plotly matches V1 |
| Reports | python-docx with a jouleWise template; PDF via LibreOffice headless in the worker image | Engineers send Word and PDF |
| Auth (phase 1) | Google sign-in (OIDC) restricted to an email allowlist kept in the database, admin and engineer roles | Real accounts, no IP allowlists for users on changing connections |
| Deployment | Docker Compose on one GCP VM (asia-south1): `caddy`, `web`, `api`, `worker` × N, `postgres`, `redis`, `watcher` | One box, built and deployed in place by the agent |
| HTTPS | Caddy with automatic certificates on a subdomain the user provides | Needed for OAuth redirects |
| Builder / reviewer | Claude Code (subscription) builds; an OpenAI model reviews (section 2) | A different model family catches different mistakes |
| Assistant access (Stage 10) | An MCP server over the public API, plus API keys per user | Lets Claude and other assistants run studies the same way the UI does |

## 5. Folder layout, continuous testing, living documents

```
gridstudio/
├── CLAUDE.md                     # sections 1–5A of this file, verbatim
├── docs/
│   ├── MASTER-PROMPT.md          # this file
│   ├── ARCHITECTURE.md           # living: components, data model, critical paths, API, deployment
│   ├── DECISIONS.md              # living: dated decisions log
│   ├── KNOWN-GAPS.md             # living: known gaps and deferred work
│   ├── MODEL-COVERAGE.md         # generated from engine/gridcore/models/registry.py
│   ├── VALIDATION.md             # generated from the golden suite results
│   ├── USER-GUIDE.md             # living; rendered in the app
│   ├── VM-SETUP.md               # how the VM was set up
│   ├── upstream/                 # draft issue texts for third-party libraries
│   └── reports/stage-N.md        # stage reports
├── reference/gridstudio-v1/      # read-only V1 prototype
├── engine/
│   ├── pyproject.toml            # package gridcore, pinned engine libraries
│   ├── gridcore/
│   │   ├── io/                   # RAW/DYR reading, import fixes, import report, RAW writer
│   │   ├── network/              # canonical network model (dataclasses), topology, islands
│   │   ├── adapters/             # andes_adapter, powsybl_adapter, pandapower_adapter
│   │   ├── models/               # dynamic model registry, custom ANDES models, plant templates
│   │   ├── studies/              # loadflow, contingency, shortcircuit, voltage_stability, dynamics, hosting
│   │   ├── criteria/             # limits, grid-code templates, verdict rules
│   │   └── results/              # typed result objects, status and warnings
│   └── tests/                    # mirrors gridcore/; golden/ holds the golden suite
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── api/                  # FastAPI routers
│   │   ├── db/                   # SQLAlchemy models, Alembic migrations, triggers
│   │   ├── services/             # case import, scenario, study orchestration, results_writer
│   │   ├── workers/              # arq worker tasks
│   │   ├── auth/                 # OIDC, allowlist, API keys
│   │   ├── explain/              # verdict and explanation templates (invariant 9)
│   │   ├── reports/              # Word/PDF report builder and template
│   │   ├── llm/                  # client.py and prompts/ (reviewer, assistant)
│   │   └── mcp/                  # MCP server (Stage 10)
│   └── tests/                    # mirrors app/
├── frontend/
│   ├── src/{pages,components,api,charts,network,lib}
│   ├── src/content/              # glossary.yaml, learn/*.md, wizards/*.yaml (plain-English copy)
│   └── tests/                    # vitest unit tests; e2e/ for Playwright
├── deploy/
│   ├── compose.yaml, Caddyfile, Dockerfiles
│   ├── firewall/allowlist.yaml + apply.sh
│   └── backup/                   # pg_dump + GCS sync scripts, restore runbook
├── tools/
│   ├── watch.py                  # the watcher
│   ├── golden/                   # fetch and refresh golden data
│   └── crossval/                 # offline reference runs (Julia, Modelica) in containers
└── .status/                      # watcher output (gitignored)
```

**Continuous testing.** `tools/watch.py` runs as the `watcher` service, started with the app. On every save it runs ruff (lint and format check), mypy on changed Python packages, pytest for changed packages and then the full fast suite, `tsc --noEmit`, vitest, and `alembic check` for migration drift. It writes `.status/checks.json` (each check with pass/fail, duration and the first failure lines) and `.status/watch.log`. Tests marked `slow` (golden dynamics, full N-1 on large cases, e2e) are excluded from the watcher and run in CI on push and at every stage end. CI (GitHub Actions) runs the full suite including `slow`.

**Living documents**, updated in the same commit as the code they describe:

- `ARCHITECTURE.md`: component diagram (Mermaid), data model table, the critical paths with real function names (import → model → study → result → UI), API surface, deployment, and a "what changed" list per stage.
- `DECISIONS.md`: dated entries (decision, alternatives, reason, who approved).
- `KNOWN-GAPS.md`: what is missing, why, and when it is planned.
- `MODEL-COVERAGE.md` and `VALIDATION.md`: generated by `make docs`. CI fails if regenerating them produces a diff.
- `USER-GUIDE.md`: updated whenever a user-visible behaviour changes. The app renders it.

## 5A. User experience principles

Grid Studio has two kinds of user, and the default screen is built for the one who knows less:

- **Guided mode (default):** colleagues who are not power engineers. They ask a question, answer a few prompts with sensible defaults, and get a one-page answer in plain English.
- **Expert mode (one toggle, remembered per user):** power engineers. Full tables, every setting, raw values, CSV.

Both modes use the same studies and the same stored results; only the presentation differs.

Rules for every screen:

1. **Plain English first.** Short sentences, everyday words, about the reading level of a good newspaper. Write "the voltage stays healthy", not "no bus violates Vmin". Use a technical term only when it is the real name of something, and then link it to the glossary.
2. **Each screen answers three questions at the top:** what is this, why does it matter, what do I do next. One line each.
3. **Results start with the answer.** A traffic-light verdict (green "Yes", amber "Yes, with conditions", red "No", grey "Couldn't tell") and one or two sentences built from a template, for example: "Yes. Bus 13 can take a 30 MW solar plant. The lowest voltage nearby stays at 0.97 pu (97% of normal), inside the 95–105% limit." Then the evidence (key figures with plain labels), then "What you could try" when the answer is amber or red, then the details for experts.
4. **Units in words.** Every per-unit value also shows its percentage and real value: "0.97 pu (97% of normal, 32.0 kV)". Every MW/MVAr figure has a hover note explaining it ("MVAr: reactive power, which holds voltage up; it does no useful work").
5. **One glossary.** `frontend/src/content/glossary.yaml` is the single source for every term, with a one-sentence plain definition, a longer explanation, and a link to its Learn page. A CI check fails if a term in the term list appears in UI text without a glossary link on first use per screen.
6. **Defaults everywhere.** Every input has a sensible default and an example ("Typical 33 kV overhead line: R 0.27 Ω/km"). Every input with a unit shows the unit. Validation messages say what is wrong and how to fix it.
7. **Never a raw error.** Errors are shown in plain English with a next step ("The network didn't solve. This usually means the new plant is too large for this point. Try a smaller size, or pick a stronger bus."). Technical detail is folded away under "Details for engineers".
8. **Empty states teach.** An empty page says what goes there and offers the next step, including a practice case.
9. **Show, don't only tell.** Diagrams, a highlighted network area around the connection, and charts with the limit lines drawn in and labelled in words ("Must recover above this line").
10. **Accessible.** Colour is never the only signal (icons and words too), keyboard navigation works, text contrast meets WCAG AA, and result pages read well on a phone.

Content lives in `frontend/src/content/` (glossary, Learn pages, wizard copy, explanation templates' wording) as Markdown and YAML, so wording can be edited without touching code, reviewed in diffs, and checked by tests.

<!-- CLAUDE.md END -->

---

## 6. Plan

Thirteen stages (0 to 11, plus 5B), ordered by what becomes permanent earliest. Rough durations assume one focused session per stage, with the user reading the report between stages.

| Stage | Content | Rough length |
|---|---|---|
| 0 | Bootstrap: repo, Compose skeleton, watcher, CI, credentials, network, golden data fetched | 0.5 day |
| 1 | `gridcore` load flow engine: V1 ported, import fixes, remote regulation, golden gate | 1.5 days |
| 2 | Cross-check engine: PowSyBl OpenLoadFlow adapter, dual-solve comparison, RAW v35 and RAWX import route | 1 day |
| 3 | Data model, storage, audit, auth, case import pipeline as jobs | 1.5 days |
| 4 | Job system at scale: load flow and parallel N-1 as jobs, results storage | 1 day |
| 5 | Frontend foundation: case library, import report, scenario builder, load-flow and N-1 views, network view, expert mode | 2 days |
| 5B | Guided experience: question-led wizards, plain-English verdicts, glossary, Learn centre, practice case, onboarding | 2 days |
| 6 | Dynamics: event builder, criteria templates, plant templates, golden dynamic traces | 2 days |
| 7 | Model coverage: GENSAL, PSS2A, GGOV1, storage (REEC_C type) as native models, cross-validated | 2 days |
| 8 | Short circuit (IEC 60909), SCR at the POI, voltage stability (PV/QV), hosting capacity | 1.5 days |
| 9 | Reports and exports: Word/PDF study reports, RAW export of the modified case, PSS/E comparison import | 1 day |
| 10 | Assistant access: MCP server, API keys, study assistant | 1 day |
| 11 | Hardening and release: performance, backups, monitoring, acceptance on Indian cases, v1.0 tag | 1 day |

Stop points are the end of every stage. The user may reorder Stages 8 to 10.

## 7. Stage prompts

### Stage 0: bootstrap

```
Stage 0 sets up the repository, the running skeleton and the tools. No engine or product code yet.

1. Set a repo-local git identity (ask the user for name and email if `git config user.email` is empty). Tag stage-0-start.
2. Create the folder layout in section 5 with placeholder READMEs. Copy sections 1–5A of docs/MASTER-PROMPT.md verbatim into CLAUDE.md (between the BEGIN/END markers).
3. Create .env (gitignored) and .env.example with these names and no values:
   OPENAI_API_KEY, REVIEW_MODEL, ANTHROPIC_API_KEY (for the Stage 10 assistant only; not the builder's),
   GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, SESSION_SECRET, ADMIN_EMAILS,
   POSTGRES_PASSWORD, PUBLIC_HOSTNAME, GCS_BACKUP_BUCKET.
   Ask the user to fill them on the VM in a second tmux window (Ctrl+B then C, `nano .env`). Generate SESSION_SECRET and POSTGRES_PASSWORD yourself with `openssl rand -hex 32` and write them directly.
4. Ask the user, once, in the Stage 0 report if not already answered:
   (a) the hostname for HTTPS (for example gridstudio.<their domain>) and whether they can add a DNS A record pointing at the VM's static IP;
   (b) the email addresses allowed to sign in, and who is admin;
   (c) whether they have PSS/E access to produce reference results (bus voltages, branch flows and dynamic traces) for two or three Indian cases;
   (d) which Indian cases (CTU/STU/client RAW+DYR) can be used for acceptance tests, and where they are.
5. Read project, zone and instance name from the metadata server or gcloud config. Confirm the static IP and the IAP-only SSH rules from VM setup Step 1 exist; do not recreate them. Write deploy/firewall/allowlist.yaml and deploy/firewall/apply.sh that create tag-scoped rules prefixed `gridstudio-` opening 80 and 443 to 0.0.0.0/0 (the app has real sign-in) and nothing else. Never change a firewall rule this project did not create; list any others you find in the report.
6. deploy/compose.yaml with services caddy, web (placeholder page), api (FastAPI with /healthz), worker (arq, one no-op task), postgres, redis, watcher. Caddy serves the placeholder over HTTPS on PUBLIC_HOSTNAME if it is set, otherwise HTTP on the static IP with a banner saying "no HTTPS yet".
7. tools/watch.py and .status/checks.json as described in section 5. GitHub Actions workflow running the same checks plus `slow` tests.
8. tools/golden/fetch.py downloads the golden inputs listed in section 8.3 into /data/golden (not into git), records SHA-256 of each file in tools/golden/manifest.json (committed), and verifies checksums on every later run.
9. Copy V1's validation scripts' intent into tests only in Stage 1; in this stage just confirm the V1 reference runs: create a venv, install reference/gridstudio-v1/requirements.txt, run its NZ comparison (re-implement the comparison as tools/golden/v1_check.py reading /data/golden), and record the numbers in the report as the baseline Stage 1 must match or beat.
10. Living documents created with initial content. docs/VM-SETUP.md filled with what was actually done.

Tests: api /healthz integration test; watcher writes a valid status file; golden fetch verifies checksums.
Done when: section 9 Stage 0 checks pass. Write docs/reports/stage-0.md. STOP.
```

### Stage 1: gridcore load flow engine

```
Stage 1 builds the engine package for steady state. No database, no API beyond /healthz, no UI.

Port from reference/gridstudio-v1/backend/engine.py into engine/gridcore, restructured, with a comment naming the V1 origin of each ported function:

- gridcore.io.raw: read a RAW file into the canonical network model (gridcore.network) through andes_adapter, then apply import fixes, each producing an ImportAdjustment(kind, element, original, new, reason):
  overflowed '****' fields; three-winding winding taps for CW=2/3 using NOMV; three-winding STAT (0 all out, 2/3/4 one winding out); QT==QB units as fixed injections; islands with no in-service path to a slack bus de-energised.
  Section 8.2 lists every known ANDES behaviour these fixes cover and why. Each fix gets a regression test built from a minimal synthetic RAW snippet that reproduces the original bug.
- gridcore.network: canonical dataclasses (Bus, Branch, Transformer2W/3W with star bus, Generator with VS/IREG/QT/QB/Pmax/Pmin, Load, FixedShunt, SwitchedShunt, Area) independent of any library, so the PowSyBl and pandapower adapters (later stages) consume the same model. Topology utilities: islands, reachability without one branch, k-hop neighbourhood of a bus.
- gridcore.studies.loadflow: Newton-Raphson via ANDES with the V1 outer loop: units on the same terminal bus act as one plant; each plant holds VS at its regulated bus (IREG) by moving its terminal set point; reactive limits pooled per plant, with pin-and-release logic; damped steps (≤0.02 pu per outer iteration). Results: bus V/angle, branch flows both ends (computed from the same equations ANDES uses), losses, power-balance check, generator P/Q and limit state, violations against limits. Status and warnings per invariant 4.
- gridcore.studies.contingency: N-1 for branches and generators. Islanding screen first (reachability without the outaged branch), reported with MW of load and generation cut off. Lost generation shared over online units by headroom. Violations judged relative to the base case (new, or worse by >0.005 pu / >5 percentage points). Warm start from base-case set points. Failed solve → rebuild and retry cold, then report critical. A time budget with explicit 'skipped' accounting. This stage: single-process; Stage 4 parallelises.
- gridcore.criteria.limits: normal and emergency voltage bands, overload threshold, default rating for unrated branches.
- A CLI: `gridcore lf <case.raw> [--json]`, `gridcore n1 <case.raw>`, `gridcore compare <case.raw>` (solution vs the voltages stored in the RAW file).

Golden suite (section 8.3), as pytest under engine/tests/golden, marked slow where large:
- every load-flow golden case meets its thresholds;
- power balance closes to <1e-4 MW on every case;
- the V1 baseline numbers from Stage 0 are met or beaten.

Tests: unit tests per import fix (synthetic RAW snippets), per outer-loop behaviour (pin, release, shared plant, remote regulation), per N-1 rule (islanding, headroom sharing, relative-to-base); a property test that rerunning gives identical results (invariant 3).
Done when: section 9 Stage 1 checks pass. Generate docs/VALIDATION.md from the golden run. STOP.
```

### Stage 2: cross-check engine

```
Stage 2 adds PowSyBl OpenLoadFlow as an independent second solve. It does not replace ANDES.

1. gridcore.adapters.powsybl_adapter: load the same source file with pypowsybl (RAW v32/v33/v35, RAWX), map its buses to gridcore buses by number, and run AC load flow with parameters chosen to match PSS/E behaviour: use_reactive_limits on; voltage_init_mode from the case; transformer_voltage_control_on and shunt_compensator_voltage_control_on OFF by default (taps and shunts held as in the file, like the gridcore solve) with a study option to turn them on; distributed_slack off by default (single slack as in the file).
   Record every parameter in the result. If OpenLoadFlow fails to converge (it does on the NZ South Island case with defaults), investigate parameters before concluding; record what was tried.
2. gridcore.studies.crosscheck: run both engines, compare bus |V| and angle (relative to the slack) and branch MW/MVAr, and report agreement statistics. Thresholds: mean |ΔV| ≤ 0.002 pu, max |ΔV| ≤ 0.01 pu, max |Δθ| ≤ 0.5°. Disagreement is a warning on the load-flow result, never a silent pick. The UI later shows the second engine's values in an adjacent column.
3. Import route for RAW v35 and RAWX, which ANDES cannot read: read with pypowsybl, convert into the gridcore network model, and write a v33 RAW for ANDES through gridcore.io.raw_writer. Record the conversion as an import adjustment. Golden test: a v35 file produced from a golden v33 case (export with pypowsybl) round-trips to the same solution within thresholds.
4. Use the comparison to find import differences: for every golden case, list buses or branches where the engines disagree beyond threshold, explain each in the report, and fix whichever side is wrong (in our adapter, rule 16).
5. Network-area diagram: gridcore.network.diagram can produce a PowSyBl network-area diagram (SVG) for a voltage level and depth, as an alternative view for Stage 5.

Tests: adapter mapping tests; crosscheck statistics on IEEE 14 (exact agreement expected within 1e-4 pu); v35 round trip; disagreement produces a warning.
Done when: section 9 Stage 2 checks pass. STOP.
```

### Stage 3: data model, storage, audit, auth

```
Stage 3 creates the permanent data model. It is the hardest thing to change later, so review it carefully.

Tables (all with id UUID, created_by, created_at, updated_at; audit triggers per invariant 8):
- users(email unique, name, role admin|engineer, active, last_login_at)
- api_keys(user_id, hash, label, last_used_at, revoked_at)
- files(sha256 PK, size, original_name, media_type, storage_path) - immutable; a trigger rejects UPDATE and DELETE
- cases(name, description, region, voltage_levels, tags[])
- case_versions(case_id, version int, raw_sha256, dyr_sha256 nullable, extra_files[], raw_version, import_status, engine_versions JSONB, stats JSONB) - immutable once import_status = 'imported'
- import_adjustments(case_version_id, kind, element, original, new, reason)
- model_coverage(case_version_id, dyr_model, count, classification native|converted|unsupported, approximation, affected_units[])
- scenarios(case_version_id, name, version int, spec JSONB, parent_scenario_id) - append-only; an edit creates a new version
- studies(scenario_id, kind loadflow|n1|dynamics|shortcircuit|voltage_stability|hosting|crosscheck, settings JSONB, job_key unique, status, progress, started_at, finished_at, cancelled_at)
- results(study_id, status, warnings JSONB, summary JSONB, artefacts JSONB [{name, path, sha256, rows}], engine_versions JSONB) - single writer: a trigger allows INSERT only when the session variable app.writer = 'results_writer'
- audit_log(table_name, row_id, action, actor, at, diff JSONB)
- grid_code_templates(name, version, body JSONB, approved_by) - Stage 6 fills
- plant_templates(name, version, body JSONB) - Stage 6 fills

Services:
- services/case_import.py: upload → store files → create case_version 'pending' → enqueue import job. The worker runs gridcore import + model coverage + base load flow + crosscheck, and writes adjustments, coverage and stats. Duplicate upload (same hashes) reuses the existing version.
- services/scenarios.py: scenario spec schema (Pydantic) covering load scaling (global and per area), generator dispatch edits, element edits, new connections (load, inverter plant from a plant template, synchronous plant), and limits. Validation against the case (POI exists, kV matches).
- services/results_writer.py: the only writer of results.
- auth/: Google OIDC sign-in, allowlist check against users, session cookies (HttpOnly, Secure, SameSite=Lax), ADMIN_EMAILS seeded as admins, and an admin endpoint to add or remove users. API keys for Stage 10 created here but used later.

API (all authenticated): POST /cases (multipart), GET /cases, GET /cases/{id}, GET /case-versions/{id} (stats, adjustments, coverage), GET /files/{sha256} (download original), POST/GET /scenarios, GET /me, admin /users.

Tests: trigger tests (immutability, single writer, audit rows), auth flow with a mocked OIDC provider, import job end to end on a golden case, duplicate upload reuse, scenario validation errors.
Done when: section 9 Stage 3 checks pass. Include the ER diagram in ARCHITECTURE.md. STOP.
```

### Stage 4: job system at scale

```
Stage 4 runs load flow and N-1 as jobs, fast enough for real networks.

1. workers/: arq tasks run_study(study_id). The job key is a hash of (case_version, scenario version, kind, settings, engine version), so identical requests reuse results (invariant 7). Progress is written every second, cancellation is checked between outages, and the time budget is per study setting.
2. Parallel N-1: split outages into chunks across a process pool (workers = vCPUs − 1). Each process builds the system once, solves its chunk with warm starts, and rebuilds only after a failed solve. Target: the NZ North Island peak case (871 outages) in under 60 s on a 4-vCPU VM, and results identical to the single-process run (test).
3. Prebuild ANDES generated code in the worker image (`andes prepare`) so the first study after a deploy is not slow.
4. Results: summary in Postgres, per-bus/per-branch/per-outage tables in Parquet, written by results_writer.
5. API: POST /studies (returns study id; reuses an existing result if the job key matches), GET /studies/{id} (status, progress), POST /studies/{id}/cancel, GET /results/{id}, GET /results/{id}/tables/{name}?filter&sort&page (server-side paging for large tables), GET /results/{id}/export.csv.
6. Server-sent events at GET /studies/{id}/events for live progress.

Tests: job key reuse, cancel mid-N-1, parallel equals serial, time budget reports skipped outages, paging and filters.
Done when: section 9 Stage 4 checks pass, including the 60 s target (or a measured number and a plan if not met). STOP.
```

### Stage 5: frontend foundation

```
Stage 5 builds the main UI on the Stage 3/4 API: the expert-mode screens and the shared building blocks the guided mode (Stage 5B) reuses. Start from V1's workflow (reference/gridstudio-v1/frontend), and apply section 5A to every screen from the start: header lines, glossary links, units in words, plain-English errors.

Pages: Sign-in; Case library (search, tags, upload with progress, import status); Case version (summary, import adjustments, model coverage, engine cross-check agreement, download originals); Scenario builder (connections with the length/per-km line helper from V1, load scaling, dispatch edits, limits; versioned with diff to parent); Load flow results (KPIs, violations, bus/branch/generator tables with server-side paging and the second-engine column, CSV); N-1 results (KPIs including islanding, table with ΔV vs base, filters by severity/area/kV); Network view.

Network view: Cytoscape.js with fcose layout computed once per case version and stored (positions saved by the user persist). For more than 300 buses default to a focus mode: k-hop neighbourhood of the POI or a chosen bus, with a voltage-level filter. Colour by voltage, edge width by loading, transformers dashed, islands greyed, new connection highlighted. A toggle to show the PowSyBl network-area diagram SVG for the same area.

Every result view shows status and warnings at the top (invariant 4). Every number shown comes from the API; the frontend computes nothing electrical (invariant 1).

Tests: vitest for components and the API client; Playwright e2e: sign in (mocked), upload a golden case, build a scenario with a 30 MW inverter plant, run load flow and N-1, check KPIs against the API.
Done when: section 9 Stage 5 checks pass. Screenshots of each page in the report. STOP.
```

### Stage 5B: guided experience and Learn centre

```
Stage 5B makes Grid Studio usable by someone who has never run a load flow. No new engine features.

1. Home page in guided mode: "What do you want to find out?" with large cards, each a question in plain words:
   - "Can a new solar, wind or battery plant connect here?"
   - "Can a new factory or data centre load connect here?"
   - "How big a plant can this point take?" (enabled in Stage 8; shown now as "coming soon")
   - "What happens if a line or generator trips?"
   - "Will the grid stay stable after a fault?" (enabled in Stage 6)
   - "Just show me the network"
   Each card says in one line what it checks and how long it takes.

2. Wizards (frontend/src/content/wizards/*.yaml drive the steps, so wording and defaults are content, not code). Each is at most five steps, each step one question with a default, an example and a "Not sure? Use the default" link:
   Step 1 Which network? (practice grid, or pick a case; search by name or place)
   Step 2 Where does it connect? (pick on the map-like network view or from a list; shows the nearest substations with voltage in words, "132 kV substation, strong connection" using the short-circuit strength when available)
   Step 3 What is it and how big? (type cards with pictures: solar, wind, battery, solar+battery, factory, data centre; size in MW; power factor or reactive capability with a default and an explanation)
   Step 4 How is it connected? (line length and type from a list: "33 kV overhead, typical", "132 kV overhead", "cable"; per-km values filled from a small table, editable in expert mode)
   Step 5 Which checks? (pre-ticked study pack for the question: e.g. connection of a plant = load flow at peak and light load + N-1 around the connection + a fault at the connection point when dynamics exist; each tick box explains the check in one line and its run time)
   Then "Run checks". One click creates the scenario (versioned, visible in expert mode) and queues the study pack.

3. Study packs: services/study_packs.py defines each pack as data (which studies, which settings, which scenario variants such as peak and light load). Progress page in plain words ("Checking normal conditions… Checking what happens if each nearby line trips… 120 of 300 done"), with an honest time estimate.

4. Answer page (one page per pack), built from explain/ templates only (invariant 9):
   - Verdict banner: green / amber / red / grey with the headline sentence.
   - "Why": three to five bullet sentences, each tied to a check, with the deciding figures in words and numbers.
   - "What you could try" for amber/red, from rules in explain/suggestions.yaml (examples: reduce the size to the largest size that passed, if known; connect at a stronger nearby substation, named; add reactive power support of about X MVAr when voltage is the limit; use a shorter or higher-voltage line; note that a specific line overloads only when another trips). Each suggestion can be run as a new scenario in one click.
   - A small network picture of the area with the problem spots marked and labelled in words.
   - "Show me the details" opens the expert result pages for the same studies.
   - "Download a short report" (a one-page PDF now; the full report comes in Stage 9).

5. Glossary and hover help: frontend/src/content/glossary.yaml with at least these terms: bus, substation, line, transformer, load, generator, voltage, per unit (pu), MW, MVAr, MVA, power factor, load flow, slack bus, reactive power, voltage limits, thermal limit / loading, N-1, islanding, contingency, short-circuit level, SCR, X/R, fault, fault clearing time, ride-through, frequency, inertia, rotor angle, stability, point of interconnection (POI), inverter-based resource, synchronous machine, PSS/E, RAW file, DYR file. Each has a one-sentence definition a non-engineer can follow, a longer explanation, and a Learn link. Hovering or tapping a dotted-underlined term shows the definition.

6. Learn centre ("Grid basics"), Markdown pages in frontend/src/content/learn/, each readable in about two minutes, with one picture or small interactive example:
   1 What the grid is made of (buses, lines, transformers, generators, loads)
   2 Voltage and why it must stay between limits (pu explained as "percent of normal")
   3 MW, MVAr and MVA, with the power triangle
   4 What a load flow does ("a snapshot of the grid on a given day")
   5 Lines and transformers getting too hot (loading and ratings)
   6 N-1: planning for something to break
   7 Faults and short-circuit strength (why a weak point struggles to take a large inverter plant)
   8 Stability: what happens in the seconds after a fault
   9 How to read a Grid Studio answer
   10 What Grid Studio can and cannot tell you (pre-study, not a CTU/STU submission)
   Interactive examples use a tiny two-bus or three-bus case solved by the real engine through GET /learn/examples/{name}?params (cached), never by frontend arithmetic (invariant 1). Example: a slider for plant MW on a two-bus line showing receiving-end voltage and line loading change.

7. Practice grid: the IEEE 14-bus case loaded for every user as a read-only "Practice grid", with friendly bus names (for example "Hill Town 132 kV") stored as display names over the real numbers, and three ready-made practice questions with their expected answers.

8. First-run tour: on first sign-in, a five-step tour (skippable, replayable from the help menu): pick a question, use the practice grid, run the checks, read the answer, open the details.

9. Mode switch: a "Guided / Expert" toggle in the header, remembered per user. Experts can open any guided answer's underlying studies and vice versa.

10. Plain-English errors: map every API error code to a message + next step in frontend/src/content/errors.yaml; unmapped errors fail a test.

Tests:
- Content tests: every wizard step has a default and an example; every glossary term has all fields; every term used in UI copy is in the glossary; every explain/ template renders for every result status (ok, warning, failed, partial) on golden results without missing fields; every number in a rendered sentence equals a result field (invariant 9).
- Readability check on all content files (Flesch reading ease ≥ 60 or equivalent), with an allowlist for glossary term names.
- Playwright e2e "first-time user": sign in, take the tour, answer the "Can a new solar plant connect here?" wizard on the practice grid with defaults only, get a verdict, open details, download the one-page PDF, all without typing anything except the plant size.
- Playwright e2e for each wizard on the practice grid, checking the verdict against the stored expected answer.
Done when: section 9 Stage 5B checks pass, including the hallway test. Screenshots of the home page, each wizard step, an answer page for each verdict colour, a Learn page and the glossary hover. STOP.
```

### Stage 6: dynamics

```
Stage 6 adds RMS dynamic studies, ported from V1 and made robust.

1. gridcore.studies.dynamics: events (3-phase fault at a bus with clearing time and fault impedance, optional branch trip at clearing; branch trip; generator trip including its exciter, governor and stabiliser; load step; set-point steps for plant P/Q/V references). Simulation settings: end time, step, output decimation. ANDES TDS criteria off; gridcore criteria instead.
2. V1 safeguards, each with a regression test: flat-start check before the first event; a bus stuck near 0 V after all faults cleared marks the run failed unless machines lost synchronism; near-bolted faults beside inverter plants retried with fault reactance 0.01, 0.02 and then 0.05 pu, flagged as a warning; tripped units excluded from centre-of-inertia frequency and angle spread.
3. gridcore.criteria.gridcode: grid-code templates as versioned data (grid_code_templates table): voltage ride-through envelopes as (t, Vmin) and (t, Vmax) point lists relative to fault start, frequency band, rotor-angle limit, voltage recovery level and time, reactive current injection checks for inverter plants. Ship one template named 'Example only - not regulatory'. The user supplies the CEA/Grid-India values (open question); never invent regulatory numbers.
4. Plant templates (plant_templates table): inverter plant (REGCA1 + REECA1 + REPCA1) with V1's corrected parameter set (section 8.2: Iolim negative, VDL tables flat at Imax, Kqv etc.), solar, wind type 4, BESS discharging; synchronous plant (GENROU + SEXS + TGOV1 typical). Templates are copied into a scenario with overrides.
5. Golden dynamic traces (section 8.3): IEEE 14 and Kundur events, stored as reference Parquet produced by ANDES at the pinned version, compared point-wise (max |Δ| within tolerance). Where the user provides PSS/E traces, add them as stronger references.
6. UI: event builder with quick starts (as V1), criteria template picker, plots with envelope overlays and event bands drawn and labelled in words, verdict panel with reasons, CSV export. Guided layer (rule 19): enable the "Will the grid stay stable after a fault?" card and add a fault check to the plant-connection study pack; templates for stability verdicts ("After a fault at the connection point, all generators stay in step and voltages recover within 0.4 s"); Learn page 8 updated with a real trace from the practice grid.

Tests: each safeguard; criteria evaluation on synthetic traces; template instantiation; golden traces.
Done when: section 9 Stage 6 checks pass. STOP.
```

### Stage 7: model coverage

```
Stage 7 adds the dynamic models Indian cases need that ANDES 2.0 lacks or approximates. Each model is a custom ANDES model in engine/gridcore/models/, registered in the model registry, which generates docs/MODEL-COVERAGE.md.

Models, in this order:
1. GENSAL (salient-pole machine with quadratic saturation), replacing the GENSAL→GENROU conversion.
2. PSS2A (dual-input stabiliser).
3. GGOV1 (general governor), replacing the GGOV1→TGOV1 conversion.
4. Storage electrical control that allows charging (REEC_C-type: negative active current limit, state-of-charge limits), so BESS plants can be simulated while charging.

For each model:
- Equations from the published model description. Use the PowerSimulationsDynamics.jl / PowerSystems.jl implementation and OpenIPSL's PSS/E-validated Modelica implementation as references, and cite the source file in a comment.
- Initialisation from the load flow, with a flat-start test.
- Cross-validation: a single-machine-infinite-bus case and a multi-machine case run in gridcore and in a reference tool (PowerSimulationsDynamics.jl in a Julia container under tools/crossval/, or OpenModelica with OpenIPSL), traces compared within tolerance. If the user provides PSS/E traces, those win.
- DYR parsing: the record maps to the native model; model_coverage classification updated; a regression test with a DYR snippet.

Tests: per model as above; the registry document regenerates without diff.
Done when: section 9 Stage 7 checks pass. Any model that cannot be validated stays classified 'converted' with its approximation named, and is listed in KNOWN-GAPS.md. STOP.
```

### Stage 8: short circuit, voltage stability, hosting capacity

```
Stage 8 adds the studies a connection pre-study needs beyond load flow and dynamics.

1. gridcore.adapters.pandapower_adapter: convert the gridcore network (after import fixes and scenario changes) to pandapower: buses, lines, 2- and 3-winding transformers (with taps and phase shifts), generators with subtransient reactance from the DYR (or a per-template default, flagged), static generators for inverter plants with their fault-current contribution settings, external grid at the slack. Test: pandapower load flow on the converted network matches the gridcore solution within crosscheck thresholds.
2. gridcore.studies.shortcircuit: IEC 60909 max and min 3-phase (and 1-phase where zero-sequence data exist; otherwise say so) at selected buses or all buses of a voltage level: Ik'', ip, Ith, Sk'', X/R. SCR and weighted SCR at the POI for inverter plants. Validated against a hand-calculated small case and pandapower's own test cases.
3. gridcore.studies.voltage_stability: PV curve by ANDES continuation power flow with a stepped-scaling fallback (load and generation direction chosen in the study settings), nose point and margin; QV curve at a bus with a fictitious condenser sweeping the voltage set point, reactive margin.
4. gridcore.studies.hosting: maximum MW at a POI (load or generation) by bisection, subject to selected checks: base-case limits, N-1 (optionally a chosen subset), minimum SCR, and optionally a dynamic check at the final point. Report the binding constraint for each limit found.
5. API and UI pages for each, with result status and warnings. Guided layer (rule 19): enable "How big a plant can this point take?" (answer: "Up to about 85 MW here. Above that, the Hill Town – River 132 kV line overloads if the parallel line trips."); show connection strength in plain words in wizard step 2 ("strong", "moderate", "weak" from SCR bands configured as content, with the number beside it); Learn page 7 uses the real short-circuit result.

Tests: converter equivalence, SC hand calculation, PV nose on a known small case, hosting bisection on a synthetic case with a known answer.
Done when: section 9 Stage 8 checks pass. STOP.
```

### Stage 9: reports and exports

```
Stage 9 produces what engineers send out.

1. reports/: a Word study report from a jouleWise template: cover, scope, case and scenario description (with import adjustments and model coverage), method and engine versions, results per study (tables, plots rendered server-side with Plotly to PNG, verdicts and warnings), assumptions and limits, appendix of settings. PDF via LibreOffice headless. Generated by a worker job; stored as a result artefact.
2. gridcore.io.raw_writer: export the scenario case (with the new connection and edits) as a PSS/E v33 RAW, and the added dynamic models as a .dyr snippet, so the formal PSS/E study starts from the same data. Round-trip test: export → import → identical solution.
3. PSS/E comparison: upload PSS/E results (bus voltages and branch flows as CSV in a documented format, or a solved RAW) and produce a comparison table against the matching Grid Studio result.
4. Excel export of any results table.

Tests: report generation on a golden scenario (structure checks), RAW round trip, comparison on a synthetic pair.
Done when: section 9 Stage 9 checks pass. Attach a sample report to the stage report. STOP.
```

### Stage 10: assistant access

```
Stage 10 lets assistants and other jouleWise tools use Grid Studio.

1. mcp/: an MCP server (streamable HTTP) authenticated with per-user API keys, exposing tools that call the public API: list_cases, describe_case, create_scenario (with a connection), run_study (loadflow, n1, dynamics with a quick-start event, shortcircuit, hosting), get_study_status, get_result_summary, get_report_link. Every tool returns status and warnings (invariant 4). No tool exposes raw engine access.
2. A study assistant panel in the UI that uses ANTHROPIC_API_KEY through llm/client.py to turn a request ("can bus 13 take a 30 MW solar plant?") into a wizard pre-filled with its answers, shows it for confirmation, runs the study pack, and explains the answer page in conversation, answering follow-up questions such as "why is that line the problem?" from the result and the glossary. It never writes results itself and never states a number that is not in a result.
3. Documentation in USER-GUIDE.md for connecting the MCP server to Claude.

Tests: MCP tool contract tests; assistant plan parsing on recorded model outputs (no live calls in the fast suite); a live smoke test marked slow.
Done when: section 9 Stage 10 checks pass. STOP.
```

### Stage 11: hardening and release

```
Stage 11 makes the system safe to rely on.

1. Performance: profile import, load flow, N-1 and dynamics on the largest available case; record timings in VALIDATION.md.
2. Backups: nightly pg_dump and /data/files sync to GCS_BACKUP_BUCKET with 30-day retention; a restore runbook in deploy/backup/RESTORE.md, tested by restoring into a scratch Compose stack.
3. Monitoring: container health checks, a /status page for admins (queue depth, worker count, disk use, last backup), log retention.
4. Acceptance: run the Indian cases supplied by the user through every study; compare with PSS/E results where provided; record everything in VALIDATION.md and list discrepancies with explanations.
5. Security pass: dependency audit (pip-audit, npm audit), headers, session settings, rate limits on auth and uploads, upload size limits, a check that no secret is in the repo history.
6. USER-GUIDE.md complete and reviewed; KNOWN-GAPS.md current; tag v1.0.0.

Done when: section 9 Stage 11 checks pass. STOP.
```

## 8. Reference data

### 8.1 Open-source landscape and the role of each tool

| Tool | Licence | What it gives us | Role here |
|---|---|---|---|
| ANDES 2.0.0 (CURENT) | GPL-3.0 | NR load flow, implicit-trapezoidal time-domain simulation, eigenvalues, continuation power flow; about 100 dynamic models including WECC second-generation renewables; RAW v32/v33 and DYR parsing; symbolic framework for new models | Primary engine for load flow and dynamics; host for the custom models in Stage 7 |
| pypowsybl / PowSyBl OpenLoadFlow 1.17.x (RTE, LF Energy) | MPL-2.0 | Independent RAW v33/v35 and RAWX import, AC/DC load flow with tap and shunt control and distributed slack, security analysis, sensitivity analysis, network-area and single-line diagrams | Second engine for cross-checking; v35/RAWX import route; diagrams |
| pandapower 3.5.x (Fraunhofer IEE / Kassel) | BSD-3 | IEC 60909 short circuit (max/min; 3-, 2- and 1-phase), load flow, topology tools | Short-circuit studies through a converter |
| PowerSystems.jl / PowerSimulationsDynamics.jl (NREL Sienna) | BSD-3 | RAW and DYR parsing; GENSAL, GENSAE, GENROE, GGOV1 and inverter models | Reference implementation and independent traces for Stage 7 (offline only) |
| OpenIPSL (Modelica) | Open source (see its LICENSE) | Machine, exciter, governor, stabiliser and renewable models re-implemented and validated against PSS/E | Reference equations and traces for Stage 7 (offline only) |
| Dynaωo (RTE) | MPL-2.0 | Industrial C++/Modelica dynamic and steady-state suite, reached through pypowsybl | Candidate second dynamic engine after v1.0 (KNOWN-GAPS) |
| VeraGrid (formerly GridCal) | MPL-2.0 | Planning GUI, PTDF/LODF, net transfer capacity, unbalanced short circuit, continuation power flow | Not used in v1.0; a reference for linear screening methods if needed |
| ParaEMT (NREL) | BSD-3 | Python EMT simulator reading PSS/E RAW | Out of scope (EMT); possible hybrid later |
| power-grid-model (Alliander), OpenDSS | MPL-2.0 / BSD | Fast distribution load flow, state estimation and short circuit; unbalanced distribution | Out of scope (distribution) |

Licence note: ANDES is GPL-3.0. Hosting it as an internal web service is fine. Distributing Grid Studio as installable software would require releasing the combined source under GPL-3.0. Record this in DECISIONS.md and keep it in mind before any commercial packaging.

### 8.2 Known engine behaviours (all found while building V1)

Each line is a behaviour of ANDES 2.0.0 or of real RAW exports that gridcore must handle, with the V1 fix. Every one needs a regression test in Stage 1 or Stage 6.

1. **`****` overflow fields** in RAW exports (PowerFactory → PSS/E), typically ratings of zero-impedance ties and transformer magnetising values. ANDES setup fails with "could not convert string to float". Fix: replace with 0 (unrated); record the adjustment.
2. **Three-winding transformer taps ignore CW/NOMV.** ANDES takes WINDV as the per-unit ratio on the bus base for 3W transformers, whatever the winding code. With CW=3 and NOMV ≠ bus kV (for example 114 kV on a 110 kV bus) the ratio is wrong by several percent. Fix: recompute each winding tap: CW=2 → WINDV/busVn; CW=3 → WINDV × NOMV/busVn (NOMV 0 means bus kV).
3. **Three-winding STAT ignored.** Out-of-service 3W transformers stay in service in ANDES. This collapsed part of the NZ North Island case. Fix: STAT 0 → all windings out; 2/3/4 → winding 2/3/1 out.
4. **IREG (remote voltage regulation) ignored.** ANDES regulates the terminal at VS. 117 of 142 in-service NZ North Island units regulate a remote bus. Fix: outer loop on the terminal set point; units on the same bus act as one plant.
5. **Built-in PV→PQ switching can lock a unit at the wrong limit** and never releases it. Fix: don't use `PV.pv2pq`; use the outer loop with pin-and-release and secant steps on Q.
6. **QT == QB units** (HVDC converter equivalents) cannot regulate voltage; as PV units they make the outer loop diverge. Fix: model as fixed P/Q injections.
7. **Islands without a slack** (PSS/E type-4 buses, stations behind open breakers) make the Jacobian singular. Fix: de-energise every bus with no in-service path to a slack, and the devices on it.
8. **N-1 cascade.** After a failed solve, stale state makes later solves fail. Fix: rebuild and retry cold; then continue from a fresh system.
9. **N-1 needs base-relative violations and islanding detection**; otherwise every outage on a case with base violations is marked high, and radial outages read as solver failures.
10. **Generator outages with a single slack** create false overloads near the slack. Fix: share lost MW over online units by headroom.
11. **REECA1 cannot charge** (Ipmin is fixed at 0). Fix in Stage 7 (storage model); until then dynamics with P < 0 are refused with a clear message.
12. **REGCA1 Iolim must be negative** for a plant that absorbs reactive power, otherwise initialisation fails (Qe stuck at 0, pre-fault drift).
13. **REECA1 VDL tables** must not exceed Imax, or initialisation fails on Iqmax/Ipmax; hold them flat at Imax.
14. **ANDES TDS stability criteria** include tripped machines and stop runs early; turn them off and apply gridcore criteria with tripped units excluded.
15. **Generator trip** must also trip the unit's exciter, governor and stabiliser.
16. **Near-bolted faults next to inverter plants** either fail at clearing or converge to a non-physical solution (bus at 0 V after clearing). Fix: detect, then retry with small fault reactance and flag it.
17. **GENSAL → GENROU and GGOV1 → TGOV1** are converted silently by the ANDES DYR parser; PSS2A is skipped. Surface this in model coverage until Stage 7 replaces them.
18. **RAW versions.** ANDES reads v32/v33 (v34 layout partly); v35 needs the PowSyBl route (Stage 2).
19. **pypowsybl OpenLoadFlow with default parameters** did not converge on the NZ South Island case (max iterations). Investigate parameters in Stage 2.

### 8.3 Golden suite

Inputs are fetched by `tools/golden/fetch.py` into `/data/golden` with checksums in the manifest.

| Case | Source | Reference | Thresholds |
|---|---|---|---|
| IEEE 14, WSCC 9, Kundur, NPCC 140 | ANDES stock cases (`andes.get_case`) | ANDES-published results; power balance; crosscheck with PowSyBl | balance < 1e-4 MW; crosscheck mean \|ΔV\| ≤ 0.002 pu |
| NZ EA 2020: NI peak, NI light, SI peak, SI light (PSS/E v32 from PowerFactory) | `https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Transmission/PowerSystemAnalysis/PSSErawFiles/202008_{NI,SI}_{peakload,lightload}_v32.raw` | Solution stored in the RAW (bus VM, VA) | mean \|ΔV\| ≤ 0.002 pu; max \|ΔV\| ≤ 0.015 pu; max \|Δθ\| ≤ 1.0° (V1 achieved mean 0.0004–0.0013, max 0.003–0.010, angles ≤ 0.67°) |
| NZ EA 2014 sets (v29–v32 variants) | same folder, 201406/201412 files | Stored solution | Same thresholds; a version-coverage test |
| IEEE 14 / Kundur dynamics | ANDES stock + scripted events (fault + trip, generator trip, load step) | Stored reference traces at the pinned version | Max point-wise \|Δ\| ≤ 1e-3 pu (V), 1e-4 pu (speed), 0.5° (angle) |
| Indian cases (Stage 11) | User-supplied RAW + DYR | PSS/E results if supplied | Agreed with the user in Stage 11 |

V1 baselines (to match or beat in Stage 1):

| Case | Mean \|ΔV\| | Max \|ΔV\| | Max \|Δθ\| |
|---|---|---|---|
| NI peak | 0.00039 | 0.0030 | 0.67° |
| NI light | 0.00038 | 0.0099 | 0.64° |
| SI peak | 0.00037 | 0.0052 | 0.33° |
| SI light | 0.00134 | 0.0040 | 0.23° |

### 8.4 V1 inverter plant template (starting values)

REGCA1: Tg 0.1, Rrpwr 999, Brkpt 0.8, Zerox 0.5, Lvplsw 1, Lvpl1 1, Volim 1.2, Lvpnt1 1, Lvpnt0 0.4, **Iolim = −Imax**, Tfltr 0.1, Khv 0.7, Iqrmax 999, Iqrmin −999, Accel 0.
REECA1: PFFLAG 0, VFLAG 0, QFLAG 0, PFLAG 0, PQFLAG 0, Vdip 0.8, Vup 1.1, Trv 0.02, dbd1 −0.02, dbd2 0.02, Kqv 20, Vref0 = Vref1 = set point, **Imax 1.3**, Tp 0.02, Tiq 0.02, Tpord 0.02, **VDL1/VDL2 tables flat at Imax**.
REPCA1: VCFlag 1, RefFlag 1, Fflag per scenario (frequency response on/off), measured branch = the connection line.
Reactive capability default ±0.33 × rating. These are generic values; a scenario uses OEM-validated parameters where available.

## 9. Definition of done

| Stage | Checks before STOP |
|---|---|
| 0 | Compose stack healthy (`docker compose ps` all healthy); `/healthz` 200 over HTTPS (or HTTP with banner if no hostname yet); watcher status file green; CI green on push; golden inputs fetched and checksums verified; V1 baseline numbers recorded; firewall rules listed; open questions asked |
| 1 | Golden load-flow suite green at section 8.3 thresholds and at or better than V1 baselines; every section 8.2 item 1–10 has a passing regression test; balance < 1e-4 MW on all cases; reproducibility test green; N-1 on NZ SI completes with 0 critical and islanding reported; reviewer clean |
| 2 | Crosscheck within thresholds on all golden load-flow cases, or each exception explained and accepted in the report; v35 round trip green; OpenLoadFlow parameter choices recorded; reviewer clean |
| 3 | All triggers tested (immutability, single writer, audit); OIDC sign-in works on the real hostname for an allowlisted email and is refused for another; import job end to end on NZ NI peak with adjustments and coverage stored; reviewer clean |
| 4 | NZ NI peak N-1 under 60 s on 4 vCPU (or measured with a plan); parallel equals serial; cancel and reuse tested; reviewer clean |
| 5 | Playwright e2e green; every page screenshotted; network view usable on NZ NI (545 buses) in focus mode; no electrical computation in the frontend (grep test); reviewer clean |
| 5B | All content tests green; readability check passes; first-time-user e2e green; every wizard e2e green on the practice grid; **hallway test:** the user (or a colleague who is not a power engineer) answers "Can a 30 MW solar plant connect at Hill Town?" on the practice grid without help, in under 5 minutes, and explains the answer back in their own words; findings recorded in the report and fixed or listed; reviewer clean (including checklist item g) |
| 6 | Each V1 safeguard has a regression test; golden dynamic traces within tolerance; example grid-code template clearly marked non-regulatory; reviewer clean |
| 7 | Each new model cross-validated within tolerance against a reference tool, or left as 'converted' with a recorded reason; model coverage document regenerated without diff; reviewer clean |
| 8 | Converter equivalence within crosscheck thresholds; short-circuit hand case within 1%; PV nose and hosting bisection tests green; reviewer clean |
| 9 | Sample Word and PDF report attached; RAW round trip identical; comparison import tested; reviewer clean |
| 10 | MCP tools usable from Claude (manual check by the user, noted in the report); contract tests green; the assistant never states a number absent from a result (test on recorded outputs); reviewer clean |
| 11 | A second hallway test on a real Indian case; Restore from backup tested; acceptance on Indian cases recorded; security pass clean or exceptions listed; USER-GUIDE complete; v1.0.0 tagged; reviewer clean |

Report two figures separately wherever it applies: a success rate over what was attempted, and coverage (what was attempted out of what exists). A study that correctly refuses to produce a number (unsupported model, failed solve reported as failed) counts as correct, never as a failure.
