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


def connection_spec(spec: dict, conn: dict, p_mw: float | None = None, load_scale: float | None = None) -> dict:
    s = deepcopy(spec)
    c = deepcopy(conn)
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


def connection_check(spec: dict, conn: dict, opts: dict, run: Callable, progress: Callable) -> dict:
    """`run(fn_name, *args)` executes an engine function (in a worker process);
    `progress(step, total, message)` reports progress."""
    case = run("describe", connection_spec(spec, conn))
    namer = X.Namer(case["buses"], case["lines"], case["gens"])
    lim = {**E.DEFAULT_SPEC["limits"], **(spec.get("limits") or {})}
    what = PLANT_TYPES.get(conn.get("type", ""), {}).get("what", "connection")
    light = float(opts.get("light_load", 0.6))
    do_n1 = opts.get("n1", True)
    do_dyn = opts.get("dynamics", True) and case.get("has_dynamics") and not (
        conn.get("kind") == "ibr" and conn.get("p_mw", 0) < 0)
    total = 3 + (2 if do_n1 else 0) + (1 if do_dyn else 0) + 1
    step = 0
    checks: dict[str, dict] = {}
    raw: dict[str, object] = {}

    def tick(msg):
        nonlocal step
        step += 1
        progress(step, total, msg)

    tick("Checking the grid as it is today")
    base = run("run_loadflow", spec)
    raw["lf_base"] = base

    tick("Checking normal running with the new connection")
    peak = run("run_loadflow", connection_spec(spec, conn))
    raw["lf_peak"] = peak
    checks["lf_peak"] = X.explain_loadflow(peak, lim, namer, "normal load")
    newp = X.new_problems(base, peak)
    if peak.get("converged") and not newp and checks["lf_peak"]["status"] != "ok":
        checks["lf_peak"]["status"] = "ok"
        checks["lf_peak"]["sentence"] = ("These limits were already broken before the new connection, and it "
                                         "does not add new problems. " + checks["lf_peak"]["sentence"])

    tick(f"Checking light load ({light * 100:.0f}% of normal demand)")
    base_l = run("run_loadflow", {**spec, "load_scale": light * spec.get("load_scale", 1.0)})
    lt = run("run_loadflow", connection_spec(spec, conn, load_scale=light * spec.get("load_scale", 1.0)))
    raw["lf_light"] = lt
    checks["lf_light"] = X.explain_loadflow(lt, lim, namer, f"light load ({light * 100:.0f}%)")
    if lt.get("converged") and not X.new_problems(base_l, lt) and checks["lf_light"]["status"] != "ok":
        checks["lf_light"]["status"] = "ok"
        checks["lf_light"]["sentence"] = ("These limits were already broken before the new connection, and it "
                                          "does not add new problems. " + checks["lf_light"]["sentence"])

    if do_n1 and peak.get("converged"):
        tick("Switching off nearby lines one at a time (without the connection)")
        hops = int(opts.get("hops", 2))
        n1_without = run("run_contingency", spec, True, 120.0, conn["poi_bus"], hops)
        tick("Switching off nearby lines one at a time (with the connection)")
        n1_with = run("run_contingency", connection_spec(spec, conn), True, 120.0, conn["poi_bus"], hops)
        raw["n1"] = n1_with
        checks["n1"] = X.explain_n1(n1_without, n1_with, namer)
    elif do_n1:
        step += 2
        checks["n1"] = dict(status="skip", title="If something nearby trips (N-1)",
                            sentence="Skipped, because normal running already fails.", figures=[])

    if do_dyn and peak.get("converged"):
        tick("Simulating a short-circuit at the connection point")
        try:
            dyn = run("run_dynamics", connection_spec(spec, conn),
                      [dict(type="fault", bus=conn["poi_bus"], t=1.0, duration=0.1)], 8.0)
            raw["dyn"] = dyn
            checks["dyn"] = X.explain_dynamics(dyn, namer, namer.bus(conn["poi_bus"]))
        except Exception as e:  # noqa: BLE001
            checks["dyn"] = dict(status="unknown", title="Straight after a fault (stability)",
                                 sentence=f"The fault simulation could not run: {e}", figures=[])
    elif not case.get("has_dynamics"):
        checks["dyn"] = dict(status="skip", title="Straight after a fault (stability)",
                             sentence="Skipped: this network file has no generator models for dynamic simulation "
                                      "(it needs a .dyr file).", figures=[])
    elif conn.get("kind") == "ibr" and conn.get("p_mw", 0) < 0:
        checks["dyn"] = dict(status="skip", title="Straight after a fault (stability)",
                             sentence="Skipped: a charging battery can't be simulated dynamically yet.", figures=[])

    verdict = X.overall(list(checks.values()))
    size_ok = None
    if verdict in ("red", "amber") and conn.get("p_mw", 0) > 0 and opts.get("size_search", True):
        tick("Finding the largest size that passes normal running")
        lo, hi = 0.0, float(conn["p_mw"])
        full_ok = not checks["lf_peak"]["status"] in ("fail", "warn") and \
            not checks["lf_light"]["status"] in ("fail", "warn")
        for _ in range(0 if full_ok else 7):
            mid = (lo + hi) / 2
            a = run("run_loadflow", connection_spec(spec, conn, p_mw=mid))
            b = run("run_loadflow", connection_spec(spec, conn, p_mw=mid,
                                                    load_scale=light * spec.get("load_scale", 1.0)))
            ok = (a.get("converged") and b.get("converged")
                  and not X.new_problems(base, a) and not X.new_problems(base_l, b))
            lo, hi = (mid, hi) if ok else (lo, mid)
        size_ok = round(hi if full_ok else lo, 1)
    progress(total, total, "Done")

    order = ["lf_peak", "lf_light", "n1", "dyn"]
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
    )
