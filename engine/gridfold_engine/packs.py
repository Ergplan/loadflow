"""
Study packs: several studies run together to answer one plain question.

The connection check answers "Can this point take this new plant or load?":
  1. load flow without the connection (the reference)
  2. load flow with it, at normal (peak) load
  3. load flow with it, at light load (high-voltage case)
  4. N-1 on nearby branches and generators, with and without the connection
  5. a fault at the connection point (if the case has machine models)
  6. if anything fails: the largest size that passes the normal-running checks
"""
from __future__ import annotations

import time
from copy import deepcopy
from typing import Callable

from . import core as E
from . import explain as X

PLANT_TYPES = {
    "solar": dict(kind="ibr", what="solar plant"),
    "wind": dict(kind="ibr", what="wind plant"),
    "battery": dict(kind="ibr", what="battery (BESS)"),
    "hybrid": dict(kind="ibr", what="solar + battery plant"),
    "factory": dict(kind="load", what="factory load"),
    "datacentre": dict(kind="load", what="data centre load"),
    "load": dict(kind="load", what="load"),
}


def connection_spec(spec: dict, conn: dict, p_mw: float | None = None, load_scale: float | None = None,
                    redispatch: bool = True) -> dict:
    """The network with the connection added. For load flows the new plant's (or load's) power is
    balanced by all producing generators in proportion to their output, not by the single reference
    machine: otherwise the reference unit's own transformer is what overloads. Stability runs use
    redispatch=False (the RMS initialisation drifts when dispatch is changed)."""
    s = deepcopy(spec)
    c = deepcopy(conn)
    c.setdefault("redispatch", redispatch)
    if p_mw is not None:
        ratio = p_mw / c["p_mw"] if c.get("p_mw") else 1
        c["p_mw"] = p_mw
        if c.get("kind") == "load":
            c["q_mvar"] = c.get("q_mvar", 0) * ratio
        else:
            c["s_mva"] = max(c.get("s_mva", p_mw * 1.1) * ratio, abs(p_mw) * 1.05, 1.0)
    c["enabled"] = True
    s["connection"] = c
    if load_scale is not None:
        s["load_scale"] = load_scale
    return s


def _lf_ok(r: dict) -> bool:
    return bool(r.get("converged")) and not [v for v in r.get("violations", [])
                                             if v["severity"] in ("high", "medium")]


def hold_voltage(conn: dict, base: dict) -> dict:
    """An inverter plant is set to hold the voltage its connection point has today, not a flat 1.00 pu:
    on a grid that runs at 1.03 pu a 1.00 pu set point makes the plant absorb its full reactive power."""
    if conn.get("kind") != "ibr" or conn.get("v_set_fixed"):
        return conn
    v = {str(b["idx"]): b.get("v") for b in base.get("buses", [])}.get(str(conn.get("poi_bus")))
    return {**conn, "v_set": round(float(v), 4)} if v and 0.9 <= float(v) <= 1.1 else conn


class Steps:
    """The steps of a study as the engine works through them. The list is shared with the job, so the
    web page can show each step while it runs: what is being checked, where on the map (`focus`), how
    the engine solves it (`method`), how long it took and what it found."""

    def __init__(self, stages: list | None = None):
        self.stages = stages if stages is not None else []
        self.t0 = time.time()
        self._t = self.t0

    def start(self, sid: str, title: str, focus=None, method: str | None = None, **extra):
        self._t = time.time()
        self.stages.append(dict(id=sid, title=title, status="running", focus=_plain_list(focus), method=method,
                                at=round(self._t - self.t0, 2), **extra))

    def end(self, result: str = "ok", summary: str | None = None, **detail):
        cur = dict(self.stages[-1])           # replaced, never mutated: the page may be reading it
        cur.update(status="done", result=result, summary=summary, seconds=round(time.time() - self._t, 2), **detail)
        if "focus" in detail:
            cur["focus"] = _plain_list(detail["focus"])
        self.stages[-1] = cur

    def update(self, **detail):
        """Add to the running step (for example each substation as it is tried)."""
        cur = dict(self.stages[-1])
        cur.update(detail)
        self.stages[-1] = cur

    def skip(self, sid: str, title: str, summary: str):
        self.stages.append(dict(id=sid, title=title, status="done", result="skip", summary=summary, seconds=0,
                                at=round(time.time() - self.t0, 2)))


def _plain_list(xs):
    if xs is None:
        return None
    out, seen = [], set()
    for x in xs:
        x = x if isinstance(x, (int, float, str)) else str(x)
        if str(x) not in seen:
            seen.add(str(x))
            out.append(x)
    return out


def _outage_log(res: dict, namer, limit: int = 400) -> list[dict]:
    """The outages of an N-1 run in the order they were solved, small enough to send to the page."""
    rows = sorted(res.get("results", []), key=lambda r: r.get("seq", 0))[:limit]
    return [dict(seq=r.get("seq"), name=namer.outage(r), buses=_plain_list(r.get("buses")), severity=r["severity"],
                 v_min=r.get("v_min"), max_loading=r.get("max_loading")) for r in rows]


def hood(case: dict, bus, hops: int) -> list:
    """Bus ids within `hops` in-service branches of `bus`, in the case's own id type."""
    adj: dict[str, set[str]] = {}
    for ln in case["lines"]:
        if ln.get("u", 1) == 0:
            continue
        a, b = str(ln["bus1"]), str(ln["bus2"])
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    seen, frontier = {str(bus)}, {str(bus)}
    for _ in range(hops):
        frontier = {n for f in frontier for n in adj.get(f, ())} - seen
        seen |= frontier
    ids = {str(b["idx"]): b["idx"] for b in case["buses"]}
    return [ids[k] for k in seen if k in ids]


def _volts(res: dict, keep: list | None, small: bool) -> dict:
    """Bus voltages for the map: every bus on small networks, only the studied area on large ones."""
    ks = None if small or keep is None else {str(k) for k in keep}
    return {str(b["idx"]): round(float(b["v"]), 4) for b in res.get("buses", [])
            if b.get("v") is not None and (ks is None or str(b["idx"]) in ks)}


def _problem_buses(viols: list[dict]) -> list:
    out = []
    for v in viols:
        for k in ("bus", "bus1", "bus2"):
            if v.get(k) is not None and v[k] not in out:
                out.append(v[k])
    return out


def _lf_method(res: dict) -> str:
    """How a load flow was solved, from its own log."""
    head = next((x for x in res.get("log", []) if x.startswith("Full Newton-Raphson")), "Full Newton-Raphson load flow.")
    if res.get("converged"):
        return (head.rstrip(".") + f"; converged in {res.get('iterations', '?')} Newton iterations over "
                f"{res.get('passes', 1)} voltage-control pass(es).")
    return head.rstrip(".") + "; did not converge."


def engine_info(workers: int | None = None) -> dict:
    """Which engine ran the study, and where."""
    import os
    import platform
    host = os.environ.get("ENGINE_HOST_LABEL") or f"{platform.system()} server, {os.cpu_count()} CPU cores"
    return dict(engine="GridFold engine", version=os.environ.get("GRIDFOLD_VERSION", "0.2.0"),
                solver=f"ANDES {E.andes.__version__} (open-source power system simulator, Python)",
                python=platform.python_version(), host=host, workers=workers)


def connection_check(spec: dict, conn: dict, opts: dict, run: Callable, progress: Callable,
                     stages: list | None = None, live=None, workers: int | None = None) -> dict:
    """`run(fn_name, *args)` executes an engine function (in a worker process);
    `progress(step, total, message)` reports progress; `stages` (a list) receives each step as it runs;
    `live` (a shared dict) receives each N-1 outage as it is solved."""
    S = Steps(stages)
    case = run("describe", connection_spec(spec, conn))
    namer = X.Namer(case["buses"], case["lines"], case["gens"])
    lim = {**E.DEFAULT_SPEC["limits"], **(spec.get("limits") or {})}
    what = PLANT_TYPES.get(conn.get("type", ""), {}).get("what", "connection")
    light = float(opts.get("light_load", 0.6))
    do_n1 = opts.get("n1", True)
    do_dyn = opts.get("dynamics", True) and case.get("has_dynamics") and not (
        conn.get("kind") == "ibr" and conn.get("p_mw", 0) < 0)
    do_scr = conn.get("kind") == "ibr" and conn.get("p_mw", 0) > 0
    total = 3 + (2 if do_n1 else 0) + (1 if do_dyn else 0) + (1 if do_scr else 0) + 1
    step = 0
    checks: dict[str, dict] = {}
    raw: dict[str, object] = {}
    poi, cbus = conn["poi_bus"], case.get("conn_bus")
    hops = int(opts.get("hops", 2))
    small = len(case["buses"]) <= 400
    near1 = hood(case, poi, 1) + ([cbus] if cbus is not None else [])
    area = hood(case, poi, hops) + ([cbus] if cbus is not None else [])
    show = hood(case, poi, max(hops, 3))
    poi_name = namer.bus(poi)

    def tick(msg):
        nonlocal step
        step += 1
        progress(step, total, msg)

    tick("Checking the grid as it is today")
    S.start("base", "The grid as it is today", None, "AC load flow (full Newton-Raphson) of the network without the "
            "new connection: the reference every later result is compared with.")
    base = run("run_loadflow", spec)
    raw["lf_base"] = base
    conn = hold_voltage(conn, base)
    if base.get("converged"):
        sm = base["summary"]
        n_v = sm.get("n_violations", 0)
        S.end("ok", f"Solves in {base.get('iterations')} Newton iterations. Voltages {X.pct(sm['v_min'])} to "
                    f"{X.pct(sm['v_max'])} of normal; {n_v} limit{'s' if n_v != 1 else ''} already broken before the connection.",
              method=_lf_method(base), volts=_volts(base, show, small))
    else:
        S.end("fail", "The network does not solve as it is, so everything after this is unreliable.", method=_lf_method(base))

    tick("Checking normal running with the new connection")
    S.start("lf_peak", f"Normal load, with the {what} at {poi_name}", near1,
            f"AC load flow with the new {fmt_mw(conn)} and its line added at {poi_name}; other generators "
            "share the change in proportion to their output.")
    peak = run("run_loadflow", connection_spec(spec, conn))
    raw["lf_peak"] = peak
    checks["lf_peak"] = X.explain_loadflow(peak, lim, namer, "normal load")
    newp = X.new_problems(base, peak, poi=conn["poi_bus"])
    if peak.get("converged") and not newp and checks["lf_peak"]["status"] != "ok":
        checks["lf_peak"]["status"] = "ok"
        checks["lf_peak"]["sentence"] = ("These limits were already broken before the new connection, and it "
                                         "does not add new problems. " + checks["lf_peak"]["sentence"])
    S.end(checks["lf_peak"]["status"], checks["lf_peak"]["sentence"], method=_lf_method(peak),
          volts=_volts(peak, show, small), problems=_plain_list(_problem_buses(newp)))

    tick(f"Checking light load ({light * 100:.0f}% of normal demand)")
    S.start("lf_light", f"Light load ({light * 100:.0f}% of demand)", near1,
            f"Two AC load flows at {light * 100:.0f}% of demand, with and without the connection: light load is "
            "when voltages run highest.")
    base_l = run("run_loadflow", {**spec, "load_scale": light * spec.get("load_scale", 1.0)})
    lt = run("run_loadflow", connection_spec(spec, conn, load_scale=light * spec.get("load_scale", 1.0)))
    raw["lf_light"] = lt
    checks["lf_light"] = X.explain_loadflow(lt, lim, namer, f"light load ({light * 100:.0f}%)")
    newl = X.new_problems(base_l, lt, poi=conn["poi_bus"])
    if lt.get("converged") and not newl and checks["lf_light"]["status"] != "ok":
        checks["lf_light"]["status"] = "ok"
        checks["lf_light"]["sentence"] = ("These limits were already broken before the new connection, and it "
                                          "does not add new problems. " + checks["lf_light"]["sentence"])
    S.end(checks["lf_light"]["status"], checks["lf_light"]["sentence"], method=_lf_method(lt),
          volts=_volts(lt, show, small), problems=_plain_list(_problem_buses(newl)))

    if do_scr:
        tick("Measuring grid strength at the connection")
        S.start("scr", "Grid strength at the connection (SCR)", [poi] + ([cbus] if cbus is not None else []),
                "Short-circuit level from the network impedance seen at the connection (sparse factorisation of "
                "the admittance matrix).")
        try:
            cs = connection_spec(spec, conn)
            st = run("grid_strength", cs, [case.get("conn_bus")])
            sk = st["buses"].get(str(case.get("conn_bus")))
            raw["strength"] = st
            checks["scr"] = X.explain_strength(sk, float(conn["p_mw"]), namer, case.get("conn_bus"))
            S.end(checks["scr"]["status"], checks["scr"]["sentence"], method=st.get("method"))
        except Exception as e:  # noqa: BLE001
            checks["scr"] = dict(status="unknown", title="Grid strength at the connection (SCR)",
                                 sentence=f"Could not be calculated: {e}", figures=[])
            S.end("unknown", checks["scr"]["sentence"])

    if do_n1 and peak.get("converged"):
        tick("Switching off nearby lines one at a time (without the connection)")
        S.start("n1_without", "Nearby outages, without the connection", area,
                f"Each line, transformer and generator within {hops} steps of {poi_name} is switched off in turn and "
                "the grid re-solved: the reference for the next step.", live_key="n1")
        n1_without = run("run_contingency", spec, True, 120.0, conn["poi_bus"], hops, live)
        nw = len(n1_without["results"])
        bad_w = sum(1 for r in n1_without["results"] if r["severity"] in ("high", "critical"))
        S.end("ok", f"{nw} outages solved; {bad_w} already cause problems without the new connection.",
              method=n1_without.get("method"), outages=_outage_log(n1_without, namer))
        tick("Switching off nearby lines one at a time (with the connection)")
        S.start("n1", "Nearby outages, with the connection", area,
                "The same outages again with the new connection in place; an outage counts against the connection "
                "only if it gets worse.", live_key="n1")
        n1_with = run("run_contingency", connection_spec(spec, conn), True, 120.0, conn["poi_bus"], hops, live)
        raw["n1"] = n1_with
        checks["n1"] = X.explain_n1(n1_without, n1_with, namer)
        wk = checks["n1"].pop("worst_key", None)
        worst = next((r for r in n1_with["results"] if r["outage"] == wk), None) if wk else None
        prob = list((worst or {}).get("buses") or [])
        if worst and worst.get("v_min_bus") is not None and worst["severity"] != "ok" and not worst.get("n_overloads") \
                and worst["v_min_bus"] not in prob:
            prob.append(worst["v_min_bus"])
        S.end(checks["n1"]["status"], checks["n1"]["sentence"], method=n1_with.get("method"),
              problems=_plain_list(prob), worst_outage=_plain_list((worst or {}).get("buses")),
              outages=_outage_log(n1_with, namer))
    elif do_n1:
        step += 2
        checks["n1"] = dict(status="skip", title="If something nearby trips (N-1)",
                            sentence="Skipped, because normal running already fails.", figures=[])
        S.skip("n1", "Nearby outages (N-1)", checks["n1"]["sentence"])

    if do_dyn and peak.get("converged"):
        tick("Simulating a short-circuit at the connection point")
        S.start("dyn", f"A short-circuit at {poi_name}", near1,
                "Time-domain simulation: a three-phase fault at the connection point at 1.0 s, cleared after 0.1 s, "
                "8 s simulated.")
        try:
            dyn = run("run_dynamics", connection_spec(spec, conn, redispatch=False),
                      [dict(type="fault", bus=conn["poi_bus"], t=1.0, duration=0.1)], 8.0)
            raw["dyn"] = dyn
            checks["dyn"] = X.explain_dynamics(dyn, namer, namer.bus(conn["poi_bus"]))
            S.end(checks["dyn"]["status"], checks["dyn"]["sentence"], method=dyn.get("method"))
        except Exception as e:  # noqa: BLE001
            checks["dyn"] = dict(status="unknown", title="Straight after a fault (stability)",
                                 sentence=f"The fault simulation could not run: {e}", figures=[])
            S.end("unknown", checks["dyn"]["sentence"])
    elif not case.get("has_dynamics"):
        checks["dyn"] = dict(status="skip", title="Straight after a fault (stability)",
                             sentence="Skipped: this network file has no generator models for dynamic simulation "
                                      "(it needs a .dyr file).", figures=[])
        S.skip("dyn", "A short-circuit at the connection (stability)", checks["dyn"]["sentence"])
    elif conn.get("kind") == "ibr" and conn.get("p_mw", 0) < 0:
        checks["dyn"] = dict(status="skip", title="Straight after a fault (stability)",
                             sentence="Skipped: a charging battery can't be simulated dynamically yet.", figures=[])
        S.skip("dyn", "A short-circuit at the connection (stability)", checks["dyn"]["sentence"])

    verdict = X.overall(list(checks.values()))
    size_ok = None
    if verdict in ("red", "amber") and conn.get("p_mw", 0) > 0 and opts.get("size_search", True):
        tick("Finding the largest size that passes normal running")
        full_ok = not checks["lf_peak"]["status"] in ("fail", "warn") and \
            not checks["lf_light"]["status"] in ("fail", "warn")
        n_steps = 0 if full_ok else 7
        S.start("size", "The largest size that passes normal running", [poi] + ([cbus] if cbus is not None else []),
                f"Halving search between 0 and {conn['p_mw']:.0f} MW: {n_steps} steps, each a pair of AC load flows "
                "(normal and light load)." if n_steps else "Normal running already passes at the full size.")
        lo, hi = 0.0, float(conn["p_mw"])
        for _ in range(n_steps):
            mid = (lo + hi) / 2
            a = run("run_loadflow", connection_spec(spec, conn, p_mw=mid))
            b = run("run_loadflow", connection_spec(spec, conn, p_mw=mid,
                                                    load_scale=light * spec.get("load_scale", 1.0)))
            ok = (a.get("converged") and b.get("converged")
                  and not X.new_problems(base, a, poi=conn["poi_bus"]) and not X.new_problems(base_l, b, poi=conn["poi_bus"]))
            lo, hi = (mid, hi) if ok else (lo, mid)
        size_ok = round(hi if full_ok else lo, 1)
        S.end("ok" if full_ok else "warn",
              "Normal running passes at the full size; the limit is elsewhere." if full_ok
              else f"About {size_ok:.0f} MW passes normal running at normal and light load.")
    progress(total, total, "Done")

    order = ["lf_peak", "lf_light", "scr", "n1", "dyn"]
    return dict(
        verdict=verdict,
        verdict_text=X.VERDICT_TEXT[verdict],
        headline=X.headline(verdict, conn, namer, what),
        checks=[dict(id=k, **checks[k]) for k in order if k in checks],
        suggestions=X.suggestions(checks, conn, size_ok, namer),
        size_ok_mw=size_ok,
        connection=conn,
        poi_name=namer.bus(conn["poi_bus"]),
        case_label=case["label"],
        case=dict(label=case["label"], mva=case["mva"], buses=case["buses"], lines=case["lines"], gens=case["gens"],
                  loads=[], dynamic_models=case["dynamic_models"], counts=case["counts"],
                  has_dynamics=case["has_dynamics"], conn_bus=case.get("conn_bus"), freq=case["freq"]),
        limits=lim,
        light_load=light,
        raw=raw,
        run=dict(stages=list(S.stages), seconds=round(time.time() - S.t0, 2), engine=engine_info(workers)),
    )


def fmt_mw(conn: dict) -> str:
    return f"{float(conn.get('p_mw', 0)):.0f} MW {'load' if conn.get('kind') == 'load' else 'plant'}"


# --------------------------------------------------------------------------
# Site ranking: "Where is the best place to connect?"
# --------------------------------------------------------------------------
# Typical per-km values, same table as the web wizard.
LINE_TYPES = [
    dict(key="33oh", kv=33, title="33 kV overhead line", r=0.27, x=0.35, b=3.3),
    dict(key="66oh", kv=66, title="66 kV overhead line", r=0.17, x=0.4, b=2.8),
    dict(key="132oh", kv=132, title="132 kV overhead line", r=0.12, x=0.4, b=2.9),
    dict(key="220oh", kv=220, title="220 kV overhead line", r=0.08, x=0.4, b=2.85),
    dict(key="400oh", kv=400, title="400 kV overhead line", r=0.03, x=0.33, b=3.5),
]


def line_pu(line: dict, kv: float, mva: float) -> dict:
    """Physical line data (km, ohm/km, uS/km) to per unit on the bus kV.
    Without r/x, the typical overhead line nearest to the bus voltage is used."""
    if "r" not in line or "x" not in line:
        t = min(LINE_TYPES, key=lambda t: abs(t["kv"] - kv))
        line = dict(line, r=t["r"], x=t["x"], b=t["b"])
    zb = kv * kv / mva
    km = float(line.get("km", 5))
    return dict(r=float(line["r"]) * km / zb, x=float(line["x"]) * km / zb, b=float(line.get("b", 0)) * 1e-6 * km * zb)


def max_size(spec: dict, conn: dict, base_peak: dict, base_light: dict, light: float, steps: int = 7) -> dict:
    """Largest size (<= conn['p_mw']) that adds no new limit violation at normal or light load.
    Runs inside one worker process."""
    target = float(conn["p_mw"])

    def ok(p):
        a = E.run_loadflow(connection_spec(spec, conn, p_mw=p))
        b = E.run_loadflow(connection_spec(spec, conn, p_mw=p, load_scale=light * spec.get("load_scale", 1.0)))
        good = bool(a.get("converged") and b.get("converged")
                    and not X.new_problems(base_peak, a, poi=conn["poi_bus"]) and not X.new_problems(base_light, b, poi=conn["poi_bus"]))
        why = None
        if not good:
            if not a.get("converged") or not b.get("converged"):
                why = "no steady state"
            else:
                probs = X.new_problems(base_peak, a, poi=conn["poi_bus"]) + X.new_problems(base_light, b, poi=conn["poi_bus"])
                why = "voltage" if any(p_["kind"] == "voltage" for p_ in probs) else "overload"
        return good, why

    full, why_full = ok(target)
    if full:
        return dict(max_mw=round(target, 1), full=True, limit=None)
    lo, hi = 0.0, target
    for _ in range(steps):
        mid = (lo + hi) / 2
        g, _w = ok(mid)
        lo, hi = (mid, hi) if g else (lo, mid)
    return dict(max_mw=round(lo, 1), full=False, limit=why_full)


def site_ranking(spec: dict, conn: dict, opts: dict, run: Callable, progress: Callable,
                 stages: list | None = None, workers: int | None = None) -> dict:
    """Try the same plant or load at many candidate buses; rank by the size each can take."""
    import concurrent.futures as _cf
    S = Steps(stages)
    case = run("describe", spec)
    namer = X.Namer(case["buses"], case["lines"], case["gens"])
    mva = case["mva"]
    light = float(opts.get("light_load", 0.6))
    target = float(conn["p_mw"])
    is_ibr = conn.get("kind") == "ibr"
    progress(0, 4, "Measuring grid strength at every substation")
    S.start("strength", "Grid strength at every substation", None,
            "Short-circuit level at each bus from the network impedance (sparse factorisation of the admittance matrix).")
    st_all = run("grid_strength", spec)
    st = st_all["buses"]
    S.end("ok", f"Measured at {len(st)} buses; the strongest points are tried first.", method=st_all.get("method"))
    min_kv = float(opts.get("min_kv", 0))
    max_kv = float(opts.get("max_kv", 1e9))
    gen_bus = {str(g["bus"]) for g in case["gens"]}
    # realistic points only: no 3-winding midpoints, no generator terminals
    cands = [b for b in case["buses"] if str(b["idx"]) in st and min_kv <= float(b["Vn"]) <= max_kv
             and float(b["Vn"]) >= 2 and not b.get("star") and str(b["idx"]) not in gen_bus]
    cands.sort(key=lambda b: -st[str(b["idx"])]["sk_mva"])
    if not cands:
        raise E.StudyError("No substations match the voltage range you chose.")
    progress(1, 4, "Solving the grid as it is today")
    S.start("base", "The grid as it is today", None, f"Two AC load flows (full Newton-Raphson): normal load and "
            f"{light * 100:.0f}% of demand, the references for every substation.")
    base_peak = run("run_loadflow", spec)
    base_light = run("run_loadflow", {**spec, "load_scale": light * spec.get("load_scale", 1.0)})
    if not base_peak.get("converged"):
        S.end("fail", "The network does not solve as it is.", method=_lf_method(base_peak))
        raise E.StudyError("The network itself does not solve, so connection points can't be compared.")
    sm = base_peak["summary"]
    S.end("ok", f"Solves in {base_peak.get('iterations')} Newton iterations; voltages {X.pct(sm['v_min'])} to "
                f"{X.pct(sm['v_max'])} of normal.", method=_lf_method(base_peak),
          volts=_volts(base_peak, None, len(case["buses"]) <= 400))
    live = {str(x["idx"]) for x in base_peak.get("buses", []) if (x.get("v") or 0) > 0.5}
    cands = [b for b in cands if str(b["idx"]) in live] or cands
    cands = cands[: int(opts.get("candidates", 12))]
    rows = []
    done = 0
    progress(2, 4, f"Trying {len(cands)} substations")
    S.start("sites", f"Trying {len(cands)} substations", [b["idx"] for b in cands],
            f"At each substation: a halving search for the largest size, each step a pair of AC load flows (normal and "
            f"light load), {min(8, len(cands), workers or 8)} at a time on the engine's worker processes.",
            tried=[])

    def one(b):
        c = hold_voltage(dict(conn, poi_bus=b["idx"], **line_pu(conn["line"], float(b["Vn"]), mva)), base_peak)
        r = run("max_size", spec, c, base_peak, base_light, light)
        return b, r

    with _cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(one, b) for b in cands]
        for f in _cf.as_completed(futs):
            try:
                b, r = f.result()
            except Exception:  # noqa: BLE001
                continue
            sk = st[str(b["idx"])]["sk_mva"]
            scr = sk / target if (target > 0 and is_ibr) else None
            fits = r["full"] and (not is_ibr or (scr or 0) >= 3)
            rows.append(dict(bus=b["idx"], name=namer.bus(b["idx"]), short=namer.short(b["idx"]), kv=b["Vn"],
                             sk_mva=sk, scr=round(scr, 1) if scr is not None else None,
                             max_mw=r["max_mw"], full=r["full"], limit=r["limit"],
                             verdict="green" if fits else ("amber" if r["max_mw"] >= 0.5 * target else "red")))
            done += 1
            r_ = rows[-1]
            S.update(tried=S.stages[-1]["tried"] + [dict(bus=r_["bus"], name=r_["short"] or r_["name"], verdict=r_["verdict"],
                                                         max_mw=r_["max_mw"], full=r_["full"])])
            progress(2 + done / max(len(cands), 1), 4, f"Tried {done} of {len(cands)} substations")
    rank = {"green": 0, "amber": 1, "red": 2}
    rows.sort(key=lambda r: (rank[r["verdict"]], -r["max_mw"], -r["sk_mva"]))
    best = rows[0] if rows else None
    what = PLANT_TYPES.get(conn.get("type", ""), {}).get("what", "connection")
    if best and best["verdict"] == "green":
        n_ok = sum(1 for r in rows if r["verdict"] == "green")
        headline = (f"{n_ok} of the {len(rows)} substations we tried can take the full {target:.0f} MW {what}. "
                    f"The strongest is {best['name']}.")
        verdict = "green"
    elif best:
        headline = (f"None of the {len(rows)} substations takes the full {target:.0f} MW comfortably. "
                    f"The best is {best['name']}, which takes about {int(best['max_mw'])} MW in normal running.")
        verdict = "amber" if best["max_mw"] >= 0.5 * target else "red"
    else:
        headline, verdict = "No substation could be checked.", "grey"
    S.end({"green": "ok", "amber": "warn", "red": "fail"}.get(verdict, "unknown"),
          headline, focus=[r["bus"] for r in rows if r["verdict"] == "green"] or ([best["bus"]] if best else None))
    progress(4, 4, "Done")
    return dict(kind="ranking", run=dict(stages=list(S.stages), seconds=round(time.time() - S.t0, 2), engine=engine_info(workers)), verdict=verdict, verdict_text=X.VERDICT_TEXT[verdict], headline=headline,
                rows=rows, connection=conn, case_label=case["label"], light_load=light,
                limits={**E.DEFAULT_SPEC["limits"], **(spec.get("limits") or {})},
                note=("Each substation was tested for normal running at normal and light load, and for grid strength "
                      "(SCR of 3 or more for inverter plants). Outages (N-1) and stability were not run for every "
                      "substation; run the full connection check on the one you prefer."))
