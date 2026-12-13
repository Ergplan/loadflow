# GridFold AI against the PSS/E feature set

A working map of the study functions a PSS/E user expects, what GridFold AI does for each today, which open-source library carries the numbers, and what is still to come. The PSS/E manual was used only to list the functions; nothing in this repository reproduces its text.

Status: **done** = in the engine and the Studio, tested · **partial** = works with stated limits · **planned** = not built yet.

## Power flow

| PSS/E function | GridFold AI | Library | Status |
|---|---|---|---|
| Read RAW v30–35, .rawx | Upload in Studio (a .raw, a .rawx, or a .zip holding one with an optional .dyr); v34, v35 and .rawx converted to v33 first. The conversion lists every assumption: two-terminal and VSC HVDC held at their schedules as load/injection equivalents, shunt FACTS as voltage-controlling units, zero-impedance lines (below THRSHZ) merged as PSS/E does, switching devices as low-impedance branches, NOMV contradicting the bus kV (CW = CZ = 1) set to the bus kV. Line-end shunts (line reactors) are restored after ANDES reads the case | ANDES, own converter (`psse_convert.py`) | done (multi-terminal HVDC, GNE and induction machines left out and reported) |
| National cases (13,000+ buses) | The Grid-India NR base case (v34, 13,417 buses) solves in about 10–20 s; the studies below scale to it (see "Large cases") | own | done |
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
| Data checks (CHKD-style) | `check`: small impedances, missing or placeholder ratings, isolated buses, odd set points | own (`studies.data_checks`) | done |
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

### Checked against stored solutions

`python3 tools/reference_cases.py` downloads public cases whose RAW files carry the solving program's answer and compares every bus (December 2026):

| Case | Buses | Solved by | Median ΔV | 95% of buses within | Max ΔV | Max Δangle |
|---|---|---|---|---|---|---|
| Texas A&M ACTIVSg2000 | 2,007 | PowerWorld | 0.00002 pu | 0.0001 pu | 0.002 pu | 0.01° |
| Texas A&M ACTIVSg10k | 9,700 | PowerWorld | 0.00006 pu | 0.0004 pu | 0.0045 pu | 0.4° |
| NZ North Island peak / light | 506 | PowerFactory (Transpower) | 0.0002 pu | 0.001 pu | 0.003 / 0.010 pu | 0.7° |
| NZ South Island peak / light | 294 | PowerFactory (Transpower) | 0.0002–0.001 pu | 0.003 pu | 0.005 pu | 0.3° |
| Grid-India NR (engine only) | 13,417 | stored in the case | 0.0004 pu | 0.0044 pu | 0.061 pu | — |

Generators at a reactive limit are switched to that limit inside Newton (their voltage equation replaced by Q = limit, as PSS/E switches PV buses to PQ) and switched back when the regulated voltage passes its schedule. Plants regulating one remote bus share its Mvar in proportion to RMPCT; a plant whose share is beyond its range is held at the limit and the rest shared among the others.

Line reactors (branch-end shunts GI/BI, GJ/BJ) are modelled as shunts at their own end that switch with the line: ANDES's line model applies the from-end shunt at both ends, which lost reactors fitted only at the to-end (about 30,000 Mvar of mismatch on NR, and the North-East and Goa sitting 0.03–0.07 pu low).

`python3 tools/stored_check.py <case>` puts a file's stored voltages into the engine's network and lists the buses where power does not balance. On NR what remains is concentrated in Haryana, where pairs of neighbouring buses show large opposite MW mismatches across short lines: the stored voltages there predate later edits to the case, so that area cannot serve as a reference.

### Large cases

Above 3,000 branches the DC studies never form a full PTDF or LODF matrix: factors come column by column (or row by row) from one sparse factorisation, in batches. On such cases:

- the DC model spreads the case's AC losses over the loads instead of sending them all to the swing bus;
- `dcc` and `n-1-1` count only overloads that are new, or at least 5 points worse than the base case;
- `n-1-1` and `redispatch` default to the two highest voltage levels; `dcc 400kv`, `dcc area 1005`, `n-1-1 400kv` set the scope;
- transfer limits ignore branches with a distribution factor below 3%;
- AC N-1 (`n1`) solves the 20 outages a DC screen ranks worst and the 5 largest units; `n1 <bus>` studies one part in full;
- short circuit and fault studies cover the 1,500 highest-voltage buses unless buses are named.

Timings on the NR case (one engine worker): load flow 10–20 s, DC contingency of all 22,643 branches 30 s, N-1-1 at 400 kV and above 100 s (40 s DC screen, three AC checks), redispatch 55 s, AC N-1 of 25 outages 4 min.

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
| Progress window during a study | Connection checks and the substation comparison play on the map as they run: the engine reports each step (what, where, how it is solved, time, finding) and each N-1 outage as it is solved; the camera follows, the switched-off line is drawn, and "Show on map" replays a step later. Every answer lists the engine, solver, server and method of each step | own SVG; engine `packs.Steps`, `run_contingency(live=…)` | done |
