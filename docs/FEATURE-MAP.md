# GridFold AI against the PSS/E feature set

A working map of the study functions a PSS/E user expects, what GridFold AI does for each today, which open-source library carries the numbers, and what is still to come. The PSS/E manual was used only to list the functions; nothing in this repository reproduces its text.

Status: **done** = in the engine and the Studio, tested · **partial** = works with stated limits · **planned** = not built yet.

## Power flow

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Read RAW v30–35, .rawx | Upload in Studio; v35 and .rawx converted to v33 first | ANDES, own converter (`psse_convert.py`) | done |
| Read .sav / .snp | Not readable outside PSS/E. `tools/psse_export.py` turns them into RAW/DYR on a PSS/E machine | psspy (on the user's PSS/E) | partial (untested script) |
| Full Newton-Raphson (FNSL) | `solve` / ▶ Solve, with tolerance, iteration limit, flat start, var limits | ANDES PFlow | done |
| Remote voltage regulation, Q limits | Outer loop on PV set points, units at one bus pooled | own (`core.solve_pf`) | done |
| Transformer tap adjustment (voltage control, COD 1) | `taps on` or Solution options: winding-1 ratio stepped by (RMA−RMI)/(NTP−1) until the controlled bus is inside VMI–VMA or the tap is at a limit; changes listed in the solution summary | ANDES + own (`adjust.py`) | done (two-winding; Mvar/MW-flow control and three-winding controls held, and counted in the log) |
| Switched-shunt adjustment (MODSW 1, 2) | `shunts on`: blocks switched one at a time per controlled bus, hunting stopped | ANDES + own (`adjust.py`) | done |
| Area interchange control | Not modelled | — | planned |
| DC load flow | `dcpf`, compared branch by branch with AC | numpy / scipy sparse (`linear.py`) | done |
| Spreadsheet view and data changes | Studio sheet: buses, loads, machines, branches, shunts; edits keyed by element and solved on demand | own | done |
| Bus report (POUT), limit check (VCHK, RATE) | `pout <bus>`, `limits`, Reports view | own | done |
| Area and zone totals | Reports → summary | own | done |
| Case compare | `pin` then `compare`: voltage and flow changes, losses | own (client side) | done |
| Data checks (CHKD-style) | `check`: small impedances, bad ratings, isolated buses, odd set points | own (`studies.data_checks`) | done |
| Save the edited case back to RAW | Save RAW / `save`: the original RAW is the template and only changed fields are rewritten (edits, load scaling, and optionally the solution and adjusted taps/shunts); checked by re-reading the file | own (`raw_export.py`) | done (v32/v33; three-winding edits not yet written) |
| Bus split / join, tap a line | — | — | planned |
| Cross-check of results | OpenLoadFlow used in tests to confirm the converter | pypowsybl | done (tests only) |

## Contingency and linear analysis

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| AC contingency (ACCC) | `n1`, whole network or `n1 <bus> <levels>`; branches and machines; new violations only | ANDES + own (`run_contingency`) | done |
| Distribution factors (DFAX, PTDF/OTDF) | `ptdf` for the most loaded branches; LODF inside DC contingency | numpy / scipy | done |
| DC contingency screening | `dcc`: every branch outage by LODF against Rate A; islanding flagged | numpy / scipy | done |
| Transfer limit (TLTG / TLTI style, FCITC) | `transfer zone 5 to zone 1` or the panel; base and first-contingency limits | numpy / scipy | done (DC) |
| Multi-level contingency (N-1-1) | `n-1-1`: every pair of outages (branches; three-winding transformers trip whole) screened with multi-outage distribution factors, new overloads only, worst pairs checked with AC load flows | numpy (`opf.n_1_1`) | done |
| Security-constrained redispatch | `redispatch` (N-1 secure) / `redispatch base`: fewest MW moved, or least cost with prices; overloads generation cannot clear are listed; AC check; result can be applied to the case | scipy `linprog` (HiGHS) (`opf.redispatch`) | done (DC; outage constraints per branch) |

## Faults

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Three-phase fault levels (ASCC / IEC 60909) | `sc`: Sk″, Ik″, X/R per bus; SCR for connection checks | own (IEC 60909 method, `strength`) | done |
| Unbalanced faults (SLG, LL, LLG) with sequence networks | `faults`, `faults <bus>`: currents, earth current, earth-fault factor, X0/X1; with a bus, branch contributions and retained phase voltages. Zero-sequence data is assumed (and listed) unless set in the Zero-sequence data sheet | numpy / scipy sparse (`faults.py`); checked against pandapower in the tests | done |
| Read PSS/E sequence data (.seq) | — | — | planned: needs a sample file to test the reader against |
| Breaker duty | — | — | planned |

## Voltage stability

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| PV analysis | `pv`: loads raised with generation following, held at constant power, nose found by bisection | ANDES + own | done |
| QV analysis | `qv <bus>`: fictitious condenser holds each voltage; the sweep carries on until the curve turns | ANDES + own | done |

## Optimal power flow and dispatch

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Economic dispatch (DC, with network limits) | `redispatch` with prices per unit (agent or API `costs`) | scipy `linprog` (HiGHS) | done (no price entry form in the Studio yet) |
| AC OPF (losses, voltages, reactive limits) | — | pandapower OPF or LTB AMS | planned |

## Equivalents and switching

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Network equivalents | — | — | planned |
| Switching studies | — | — | not planned |

## Dynamics

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Read DYR | With the RAW upload | ANDES | done |
| Time-domain simulation with faults, trips, load steps | Dynamics view: event list, plots of voltage, speed, power | ANDES TDS | done |
| Plant ride-through for a new connection | Connection check → dynamics | ANDES + own criteria | done |
| User-written models | ANDES models only | ANDES | partial |

## Diagrams and automation

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Slider / one-line diagram with flows | Single-line diagram: auto layout, P/Q or % loading, focus on a bus | own SVG | done |
| Geographic or schematic overview | Isometric site map and network graph | own SVG, vis-network | done |
| Response files / Python automation | Command bar with PSS/E-style names; HTTP API on the engine | FastAPI | done |
| Natural-language requests | Command bar sends anything that is not a command to the agent, which plans studies, runs them and explains them; numbers come only from the studies | Anthropic API (`agent.py`) | done (needs a key on the engine) |
