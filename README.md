# GridFold AI

**gridfoldai.joulewise.tech** · jouleWise's tool for grid connection pre-studies.

Ask a plain question, such as "Can a 30 MW solar plant connect at this substation?", and get an answer in plain English. Behind it run the checks an engineer would do: AC load flow at normal and light load, N-1 outages nearby (with and without the new connection), a fault at the connection point (RMS stability), and a search for the largest size that passes.

```
 Browser ──▶ Vercel (web/)          ──▶ Cloudflare tunnel ──▶ Mac mini (engine/)
            React site + /api/engine     https, token-checked     FastAPI + ANDES, process pool
```

| Folder | What it is | Runs on |
|---|---|---|
| `web/` | The site: guided questions, answers, Grid basics, the Studio (PSS/E-style screens, command bar, agent). Vite + React, in the joulewise.tech design system. `api/engine.ts` forwards calls to the engine with a shared token. | Vercel |
| `engine/` | The calculation engine: the Grid Studio V1 engine (ANDES-based, with the PSS/E import fixes validated on the NZ EA cases), study packs and plain-English explanations. | Mac mini |
| `docs/` | Master build prompt (staged plan for the full product); `FEATURE-MAP.md` (PSS/E functions → status) | — |

## Running it

- **Engine on the Mac mini:** see `engine/README.md`. In short:
  `git clone https://github.com/Ergplan/loadflow ~/apps/loadflow && bash ~/apps/loadflow/engine/scripts/install-macos.sh`
- **Site on Vercel:** the project builds `web/` on every push to `main`. It needs the environment variable `ENGINE_TOKEN` (the same value as on the Mac) and a connected Blob store (for the engine's address).
- **Local development:** start the engine (`cd engine && ENGINE_TOKEN=dev uvicorn gridfold_engine.api:app --port 8070`), then `cd web && npm install && ENGINE_TOKEN=dev npm run dev`.

## Studio and the command bar

The Studio works like a PSS/E session in the browser: open a case, solve, look at the spreadsheet, the single-line diagram and the reports, then run contingency, balanced and unbalanced fault, PV/QV, transfer-limit and dynamics studies, step taps and switch shunts in the load flow, and save the edited case back to RAW, from the menus or by typing a command (`help` lists them). With an API key on the engine, a typed request in plain English starts an agent that runs the studies itself. `docs/FEATURE-MAP.md` maps the PSS/E functions to what is built, the library behind each, and what is planned.

## Large cases and confidential data

National base cases (the Grid-India NR case of 13,417 buses has been tested) open through the Studio's Open dialog: upload the .zip as received. The case stays on the engine (in `~/gridfold-data/cases` on the Mac mini, under an id derived from the file) and is never committed to this repository; planning data from Grid-India, CTU or a utility must not be added to Git. On such cases the studies scope themselves and say how (see "Large cases" in `docs/FEATURE-MAP.md`).

The public site passes requests of at most 4.5 MB: the browser gzips network files over 3 MB before upload, and the engine and the site's proxy gzip large results.

## When the engine is offline

The site still works: example answers and the practice grid come from saved results in `web/public/demo/`, and the header shows "Engine off".

## Honest limits

This is a pre-study tool. Formal connectivity studies for CTU, Grid-India or a state utility are still done in PSS/E. The engine reads PSS/E RAW v32–33 directly, and v34, v35 and .rawx by converting them to v33 on upload (a .zip holding the file is accepted). The conversion merges zero-impedance lines as PSS/E does, turns switching devices into low-impedance branches, and holds two-terminal and VSC HVDC links at their schedules and shunt FACTS devices as voltage-controlling units; multi-terminal HVDC, GNE devices and induction machines are left out. Every assumption is listed in the import notes. It cannot read .sav: save the case as RAW in PSS/E first (see `tools/psse_export.py`). It also reads DYR. GENSAL and GGOV1 are approximated (converted to GENROU and TGOV1), and PSS2A is skipped. The RMS stability results are for screening.

Unbalanced faults need zero-sequence data, which RAW files do not carry. Unless it is entered in the Studio, lines are taken as X0 = 3 X1, transformers between two buses of 66 kV and above as YNyn, other transformers as YNd grounded on the higher-voltage side, and machines on high-voltage buses as including a grounded step-up; every assumption is listed with the results, so treat single-line-to-ground figures as indicative until real sequence data is in. Grid strength is the IEC 60909 maximum short-circuit level (c = 1.1, no correction factors), with machines at their subtransient reactance; where a network has no machine data a 0.25 pu default is used and flagged. The "where to connect" ranking runs normal-running load flows and the SCR rule at each substation, not N-1 or stability: run the full check on the substation you choose.

The engine ships with one real network, the New Zealand South Island at peak load (August 2020, Electricity Authority). It has no dynamic data, so the stability check is skipped there. Its generators are drawn as hydro stations, and its two negative "generators" at Benmore as the HVDC link sending power north. In studies, the new plant holds the voltage its connection point has today, and its power (or a new load's) is shared by all producing generators in proportion to their output. A limit counts as broken by the connection only if the connection moves that voltage by at least 0.005 pu (or a loading by 2 percentage points).
