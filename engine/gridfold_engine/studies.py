"""PV and QV curves, data checks: the voltage-stability and data-validation tools."""
from __future__ import annotations

import re

from . import core as E


def pv_curve(spec: dict, step: float = 0.05, max_scale: float = 3.0, monitor: list | None = None,
             progress=None) -> dict:
    """Raise every load (generation follows in proportion) until the load flow fails: the nose of the PV curve."""
    points, k, s = [], 0, 1.0
    last = None
    while s <= max_scale + 1e-9:
        if progress:
            progress(min(k, 40), 40, f"Load at {s * 100:.0f}% of the case")
        r = E.run_loadflow({**spec, "solver": {**(spec.get("solver") or {}), "flat_start": False}, "const_power": True, "load_scale": s * float(spec.get("load_scale", 1.0) or 1.0)})
        if not r.get("converged"):
            break
        points.append((s, r)); last = r
        s = round(s + step, 6); k += 1
    if not points:
        raise E.StudyError("The base case does not solve, so there is no PV curve.")
    # refine the nose with three halvings of the step
    lo, hi = points[-1][0], points[-1][0] + step
    for _ in range(3):
        mid = (lo + hi) / 2
        r = E.run_loadflow({**spec, "solver": {**(spec.get("solver") or {}), "flat_start": False}, "const_power": True, "load_scale": mid * float(spec.get("load_scale", 1.0) or 1.0)})
        if r.get("converged"):
            points.append((mid, r)); lo = mid
        else:
            hi = mid
    points.sort(key=lambda x: x[0])
    last = points[-1][1]
    real = [b for b in last["buses"] if b["v"] > 0.5 and not b.get("star")]
    mon = [str(m) for m in (monitor or [])]
    mon += [str(b["idx"]) for b in sorted(real, key=lambda b: b["v"])[:6] if str(b["idx"]) not in mon]
    curves = {m: [] for m in mon}
    loads = []
    for sc, r in points:
        loads.append(E._f(r["summary"]["p_load"], 1))
        vb = {str(b["idx"]): b["v"] for b in r["buses"]}
        for m in mon:
            curves[m].append(vb.get(m))
    base = loads[0]
    return dict(kind="pv", load_mw=loads, scale=[E._f(p[0], 4) for p in points], curves=curves,
                nose_load_mw=loads[-1], margin_mw=E._f(loads[-1] - base, 1),
                margin_pct=E._f((loads[-1] / base - 1) * 100 if base else 0, 1),
                log=[f"PV curve: the load flow solves up to {loads[-1]:.0f} MW of load, "
                     f"{(loads[-1] / base - 1) * 100 if base else 0:.0f}% above the case ({base:.0f} MW). "
                     f"Weakest bus at the nose: {mon[0] if mon else '-'}."])


def qv_curve(spec: dict, bus, v_hi: float = 1.10, v_lo: float = 0.70, step: float = 0.02, progress=None) -> dict:
    """Hold the bus at each voltage with a fictitious condenser and record the Mvar it needs."""
    tables = E.network_tables(spec)
    if any(str(m["bus"]) == str(bus) and m["u"] for m in tables["machines"]):
        raise E.StudyError("This bus has a generator. Run the QV curve at a bus without one (for example its high-voltage side).")
    vs, qs = [], []

    def point(v):
        s = {**spec, "const_power": True, "probe": {"bus": bus, "v": v}, "solver": {**(spec.get("solver") or {}), "var_limits": True}}
        ss = E.build_system(s)
        if E.solve_pf(ss, True, spec=s):
            k = list(ss.PV.idx.v).index("PV_probe")
            vs.append(v); qs.append(E._f(float(ss.PV.q.v[k]) * ss.config.mva, 2))

    n = int(round((v_hi - v_lo) / step)) + 1
    for i in range(n):
        v = round(v_hi - i * step, 4)
        if progress:
            progress(i, n + 8, f"Holding {v:.2f} pu")
        point(v)
    # carry on down until the curve turns (its bottom is the reactive margin)
    v = v_lo
    while len(qs) >= 2 and qs[-1] < qs[-2] and v > 0.41:
        v = round(v - 0.05, 4)
        if progress:
            progress(n, n + 8, f"Holding {v:.2f} pu (looking for the bottom)")
        before = len(qs); point(v)
        if len(qs) == before:
            break
    if len(vs) < 3:
        raise E.StudyError("Too few points solved for a QV curve at this bus.")
    j = min(range(len(qs)), key=lambda i: qs[i])
    turned = j < len(qs) - 1
    # the probe injects Q; the bottom of the curve is the reactive margin (negative = margin, positive = deficit)
    if qs[j] >= 0:
        msg = f"The bus needs about {qs[j]:.0f} Mvar of support even at its best: it has no reactive margin."
    elif turned:
        msg = f"The bus has about {-qs[j]:.0f} Mvar of reactive margin (bottom of the curve at {vs[j]:.2f} pu)."
    else:
        msg = (f"The curve has not turned by {vs[j]:.2f} pu, the lowest voltage that solved, so the reactive "
               f"margin is at least {-qs[j]:.0f} Mvar.")
    return dict(kind="qv", bus=E._plain(bus), v=vs, q=qs, v_min_point=vs[j], q_min=qs[j],
                margin_mvar=E._f(-qs[j], 1), turned=turned,
                log=[f"QV curve at bus {bus}: lowest point {qs[j]:.1f} Mvar at {vs[j]:.2f} pu. " + msg])


def data_checks(spec: dict) -> dict:
    """Plain data validation, in the spirit of PSS/E's branch, voltage and adjustment checks."""
    t = E.network_tables(spec)
    out = []

    def add(sev, kind, where, what):
        out.append(dict(severity=sev, kind=kind, where=str(where), what=what))
    for b in t["branches"]:
        w = f"{b['name']} ({b['bus1']}–{b['bus2']})"
        x, r = b["x"] or 0, b["r"] or 0
        if b["u"] and abs(x) < 1e-4 and not b["trafo"]:
            add("info", "branch", w, f"Very small reactance X = {x:g} pu (a bus tie?)")
        if r > abs(x) and abs(x) > 1e-4:
            add("warn", "branch", w, f"R ({r:g}) is larger than X ({x:g})")
        if x < 0:
            add("info", "branch", w, f"Negative reactance {x:g} pu (series capacitor?)")
        if (b["b"] or 0) > 2 and not b["trafo"]:
            add("warn", "branch", w, f"Large charging B = {b['b']:g} pu")
        if b["u"] and not (b["rate_a"] or 0):
            add("info", "rating", w, "No Rate A: overloads can't be checked")
        elif b["u"] and (b["rate_a"] or 0) < 2:
            add("warn", "rating", w, f"Rate A of {b['rate_a']:g} MVA looks like a placeholder: every study will show this branch overloaded")
        if b["trafo"] and b["tap"] and not 0.8 <= b["tap"] <= 1.2:
            add("warn", "transformer", w, f"Off-nominal ratio {b['tap']:g} pu outside 0.8–1.2")
    for m in t["machines"]:
        w = f"machine {m['idx']} at bus {m['bus']}"
        if m["qmax"] is not None and m["qmin"] is not None and m["qmax"] < m["qmin"]:
            add("error", "machine", w, f"Qmax {m['qmax']} below Qmin {m['qmin']}")
        if m["pmax"] and m["p_mw"] > m["pmax"] + 0.01 and m["u"]:
            add("warn", "machine", w, f"P {m['p_mw']} MW above Pmax {m['pmax']} MW")
        if m["v_set"] and not 0.9 <= m["v_set"] <= 1.1:
            add("warn", "machine", w, f"Scheduled voltage {m['v_set']} pu outside 0.9–1.1")
    for l in t["loads"]:
        if l["u"] and l["p_mw"] < 0:
            add("info", "load", f"load {l['idx']} at bus {l['bus']}", f"Negative load {l['p_mw']} MW (embedded generation?)")
    for n in t["topology_notes"]:
        add("info", "topology", "network", n)
    star = re.compile(r"^\d+_\d+_\d+$")
    used = {str(x["bus1"]) for x in t["branches"]} | {str(x["bus2"]) for x in t["branches"]}
    for b in t["buses"]:
        if str(b["idx"]) not in used and not star.match(str(b["name"]).strip()):
            add("warn", "bus", f"bus {b['idx']} {b['name']}", "Not connected to any branch")
    order = {"error": 0, "warn": 1, "info": 2}
    out.sort(key=lambda x: (order[x["severity"]], x["kind"]))
    c = {s: sum(1 for x in out if x["severity"] == s) for s in order}
    return dict(kind="check", items=out, counts=c,
                log=[f"Data check: {c['error']} error(s), {c['warn']} warning(s), {c['info']} note(s)."])
