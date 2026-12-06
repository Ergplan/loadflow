"""
Linear (DC) security studies built on linear._Net:

* redispatch(): security-constrained redispatch / economic dispatch. A linear
  programme (scipy HiGHS) moves machine outputs to keep every rated branch within
  Rate A with all lines in and, optionally, after any single branch outage (LODF).
  Objective: the fewest MW moved, or the lowest cost when prices are given.
  Contingency constraints are added in rounds (only those that bind), then the
  result is checked with an AC load flow.
* n_1_1(): every pair of branch outages screened with two-outage LODFs; the pairs
  that overload a branch no single outage overloads are listed, and the worst are
  checked with AC load flows.
"""
from __future__ import annotations

import time

import numpy as np
from scipy.optimize import linprog

from . import core as E
from .linear import _Net

PENALTY = 1e4          # per MW above a rating that redispatch could not remove


def _rates(net: _Net, spec: dict) -> np.ndarray:
    dflt = float((spec.get("limits") or {}).get("default_rating_mva") or 0)
    r = np.where(net.rate > 0, net.rate, dflt)
    if not (r > 0).any():
        raise E.StudyError("None of the branches in this case has a Rate A, so nothing can overload. Set a rating "
                           "for unrated branches (Solution options, or type 'rating 100').")
    return r


def _units(net: _Net):
    ss, mva = net.ss, net.mva
    out = []
    for m in ("PV", "Slack"):
        mdl = ss.models[m]
        for k in range(mdl.n):
            if not float(mdl.u.v[k]) > 0 or str(mdl.bus.v[k]) not in net.pos or str(mdl.idx.v[k]) == "PV_conn":
                continue
            sn = float(mdl.Sn.v[k]) if float(mdl.Sn.v[k]) > 0 else mva
            pmax = float(mdl.pmax.v[k]) * mva
            pmin = float(mdl.pmin.v[k]) * mva
            if pmax >= 9000 or pmax <= 0:            # RAW "9999": no real limit given; use the rating
                pmax = sn
            pmin = max(min(pmin, pmax), 0.0) if pmin > -9000 else 0.0
            out.append(dict(model=m, k=k, idx=E._plain(mdl.idx.v[k]), bus=str(mdl.bus.v[k]), col=net.pos[str(mdl.bus.v[k])],
                            p0=float(mdl.p0.v[k]) * mva, pmax=pmax, pmin=pmin))
    return out


def _slack_p(net: _Net, units) -> float:
    """DC slack output: whatever balances the case (losses ignored)."""
    return -float(net.P.sum())


def redispatch(spec: dict, contingencies: bool = True, costs: dict | None = None, fixed: list | None = None,
               margin_pct: float = 100.0, verify_ac: bool = True, max_rounds: int = 12) -> dict:
    t0 = time.time()
    net = _Net(spec)
    rate = _rates(net, spec) * margin_pct / 100.0
    rated = rate > 0
    units = _units(net)
    fixed = {str(x) for x in (fixed or [])}
    slack_p = _slack_p(net, units)
    for u in units:
        if u["model"] == "Slack":
            u["p0"] = slack_p
            u["pmax"] = max(u["pmax"], slack_p)
            u["pmin"] = min(u["pmin"], slack_p)
    H = net.ptdf()                                   # branch x bus
    f0 = net.flows(net.solve(net.P))
    n = len(units)
    G = np.array([H[:, u["col"]] for u in units]).T  # branch x unit: flow change per MW from the unit
    # variables: up_0..up_n-1, dn_0..dn_n-1 (MW)
    ub_up = np.array([0 if str(u["idx"]) in fixed else max(u["pmax"] - u["p0"], 0) for u in units])
    ub_dn = np.array([0 if str(u["idx"]) in fixed else max(u["p0"] - u["pmin"], 0) for u in units])
    if costs:
        price = np.array([float(costs.get(str(u["idx"]), costs.get("default", 0)) or 0) for u in units])
        c = np.r_[price + 0.01, -price + 0.01]       # pay for more, save on less; a little for every MW moved
        mode = "least cost"
    else:
        c = np.ones(2 * n)
        mode = "fewest MW moved"
    A_eq = np.r_[np.ones(n), -np.ones(n)][None, :]
    rows_A, rows_b, labels = [], [], []

    def add_limit(sens, base, r, label):
        # base + sens.(up - dn) <= r  and  -(base + sens.(up - dn)) <= r, with 0.1 MW in hand so a
        # binding branch does not read as just over its rating once rounded
        r = max(r - 0.1, 0.0)
        rows_A.append(np.r_[sens, -sens]); rows_b.append(r - base); labels.append(label)
        rows_A.append(np.r_[-sens, sens]); rows_b.append(r + base); labels.append(label)

    for l in np.where(rated)[0]:
        add_limit(G[l], f0[l], rate[l], ("base", l, None))
    Lm = net.lodf(H) if contingencies else None
    added = set()
    rounds = 0
    x = np.zeros(2 * n)
    slack = np.zeros(0)
    status = "optimal"
    while True:
        rounds += 1
        # every limit gets a slack, heavily penalised: what redispatch cannot clear is reported, not "infeasible"
        nr = len(rows_A)
        A_ub = np.hstack([np.array(rows_A), -np.eye(nr)]) if nr else None
        cc = np.r_[c, np.full(nr, PENALTY)]
        bounds = list(zip(np.zeros(2 * n), np.r_[ub_up, ub_dn])) + [(0, None)] * nr
        res = linprog(cc, A_ub=A_ub, b_ub=np.array(rows_b) if nr else None,
                      A_eq=np.hstack([A_eq, np.zeros((1, nr))]), b_eq=[0.0], bounds=bounds, method="highs")
        if res.status != 0:
            status = res.message
            break
        x = res.x[:2 * n]
        slack = res.x[2 * n:]
        if Lm is None or rounds >= max_rounds:
            break
        dP = x[:n] - x[n:]
        f = f0 + G @ dP
        new = 0
        for k in range(len(net.br)):
            col = Lm[:, k]
            if np.isnan(col).any():
                continue
            post = f + col * f[k]
            over = np.where(rated & (np.abs(post) > rate + 1e-6))[0]
            for l in over:
                if l == k or (l, k) in added:
                    continue
                added.add((l, k))
                sens = G[l] + col[l] * G[k]
                add_limit(sens, f0[l] + col[l] * f0[k], rate[l], ("n-1", l, k))
                new += 1
        if not new:
            break
    dP = x[:n] - x[n:]
    f = f0 + G @ dP
    changes = []
    for u, d in zip(units, dP, strict=True):
        if abs(d) > 0.05:
            changes.append(dict(model=u["model"], idx=u["idx"], bus=E._plain(u["bus"]), name=str(net.ss.Bus.name.v[[str(b) for b in net.ss.Bus.idx.v].index(u["bus"])]).strip(),
                                p_before=E._f(u["p0"], 1), p_after=E._f(u["p0"] + d, 1), change=E._f(d, 1),
                                pmin=E._f(u["pmin"], 1), pmax=E._f(u["pmax"], 1)))
    changes.sort(key=lambda r: -abs(r["change"]))

    def worst(flows):
        ld = np.where(rated, np.abs(flows) / np.where(rated, rate, 1) * margin_pct, 0)
        j = int(np.argmax(ld))
        return E._f(ld[j], 1), net.br_name[net.br_idx[j]]

    base_before, base_after = worst(f0), worst(f)
    left = {}
    for s_, lab in zip(slack, labels, strict=True):
        if s_ > 0.05:
            kind, l, k = lab
            key = (l, k)
            left[key] = max(left.get(key, 0), s_)
    remaining = sorted(({"branch": net.br_name[net.br_idx[l]], "outage": net.br_name[net.br_idx[k]] if k is not None else None,
                         "over_mw": E._f(v, 1)} for (l, k), v in left.items()), key=lambda r: -r["over_mw"])
    out = dict(kind="redispatch", mode=mode, status=status, rounds=rounds, contingencies=bool(contingencies),
               moved_mw=E._f(float(np.abs(dP).sum()) / 2, 1), changes=changes,
               cost_change=E._f(float(price @ dP), 2) if costs else None,
               worst_before=dict(loading=base_before[0], branch=base_before[1]),
               worst_after=dict(loading=base_after[0], branch=base_after[1]),
               n1_constraints=len([a for a in labels if a[0] == "n-1"]) // 2, remaining=remaining[:50])
    if status != "optimal":
        out["log"] = [f"The redispatch could not be solved: {status}"]
        return out
    # edits a Studio can apply, and an AC check
    mva = net.mva
    out["edits"] = [dict(model=u["model"], idx=u["idx"], param="p0", value=float((u["p0"] + d) / mva))
                    for u, d in zip(units, dP, strict=True) if abs(d) > 0.05 and u["model"] == "PV"]
    if verify_ac:
        s2 = {**spec, "edits": list(spec.get("edits") or []) + out["edits"]}
        ac = E.run_loadflow(s2)
        over = [b for b in ac.get("branches", []) if (b.get("loading") or 0) > 100]
        out["ac"] = dict(converged=ac["converged"], losses=ac["summary"]["p_loss"] if ac["converged"] else None,
                         overloads=len(over), worst=max((b.get("loading") or 0 for b in ac.get("branches", [])), default=None))
    log = [f"Redispatch ({mode}{', secure for every single branch outage' if contingencies else ''}): "
           f"{out['moved_mw']} MW moved across {len(changes)} unit(s) in {rounds} round(s), "
           f"{out['n1_constraints']} outage constraint(s) active. ({time.time() - t0:.1f} s)",
           f"Worst loading with all lines in: {base_before[0]}% → {base_after[0]}% ({base_after[1]})."]
    if costs:
        log.append(f"Cost change: {out['cost_change']:+.2f} per hour at the prices given.")
    if out.get("ac"):
        a = out["ac"]
        log.append("AC check: " + ("did not converge." if not a["converged"] else
                                   f"{a['overloads']} branch(es) above Rate A, worst {a['worst']}%, losses {a['losses']} MW."
                                   + (" The DC model ignores reactive flow and losses, so a few % above the DC result is normal."
                                      if a["overloads"] else "")))
    if remaining:
        log.append(f"{len(remaining)} overload(s) cannot be cleared by moving generation (the units that would help are at "
                   f"their limits or have no effect): worst {remaining[0]['branch']}"
                   + (f" after losing {remaining[0]['outage']}" if remaining[0]["outage"] else " with all lines in")
                   + f", {remaining[0]['over_mw']} MW over. These need reinforcement, switching or load relief.")
    log.append("The swing unit takes up the losses in the AC check; its DC change is shown for balance.")
    out["log"] = log
    return out


def _elements(net: _Net):
    """Outage elements: each branch on its own, except the windings of a three-winding
    transformer (ANDES star bus), which trip together as PSS/E trips the transformer."""
    ss = net.ss
    star = {str(b) for b, nme in zip(ss.Bus.idx.v, ss.Bus.name.v, strict=True) if E.re.fullmatch(r"\d+_\d+_\d+", str(nme).strip())}
    groups: dict = {}
    singles = []
    for j, (k, *_r) in enumerate(net.br):
        a, b = str(ss.Line.bus1.v[k]), str(ss.Line.bus2.v[k])
        s = a if a in star else b if b in star else None
        if s is None:
            singles.append([j])
        else:
            groups.setdefault(s, []).append(j)
    els = singles + list(groups.values())
    names = []
    for e in els:
        if len(e) == 1:
            names.append(net.br_name[net.br_idx[e[0]]])
        else:
            ends = sorted({nm.split(" – ")[0] for nm in (net.br_name[net.br_idx[j]] for j in e)})
            names.append("3-wdg transformer " + " / ".join(ends))
    return els, names


def n_1_1(spec: dict, top: int = 60, verify_ac: int = 8, max_pairs: int = 400_000) -> dict:
    """Two outages at once (a branch, or a whole three-winding transformer), screened by
    multi-outage distribution factors; new overloads only, the worst checked with AC."""
    t0 = time.time()
    net = _Net(spec)
    rate = _rates(net, spec)
    rated = rate > 0
    rr = np.where(rated, rate, 1.0)
    H = net.ptdf()
    f = net.flows(net.solve(net.P))
    m = len(net.br)
    Hk = H[:, net.f] - H[:, net.t]                  # flow on l per MW moved across branch k's ends
    els, names = _elements(net)
    ne = len(els)

    def post_flows(S):
        """S: (n, s) outaged branch sets -> (m, n) post flows, ok mask (False = network splits)."""
        M = np.eye(S.shape[1])[None] - Hk[S[:, :, None], S[:, None, :]]
        det = np.linalg.det(M)
        ok = np.abs(det) > 1e-6
        P = np.zeros((m, len(S)))
        if ok.any():
            F = np.linalg.solve(M[ok], f[S[ok]][..., None])[..., 0]           # (n_ok, s)
            P[:, ok] = f[:, None] + np.einsum("lns,ns->ln", Hk[:, S[ok]], F)
            for c in range(S.shape[1]):
                P[S[ok][:, c], np.where(ok)[0]] = 0.0
        return P, ok

    # worst loading of each branch with all lines in or after any single outage element
    single_worst = np.where(rated, np.abs(f) / rr, 0)
    for size in sorted({len(e) for e in els}):
        idx = [i for i, e in enumerate(els) if len(e) == size]
        P, ok = post_flows(np.array([els[i] for i in idx]))
        if ok.any():
            single_worst = np.maximum(single_worst, (np.abs(P[:, ok]) / rr[:, None] * rated[:, None]).max(axis=1))
    pairs, islanding, checked = [], 0, 0
    sizes = sorted({len(e) for e in els})
    for a in range(ne):
        if checked > max_pairs:
            break
        for size in sizes:
            bs = [b for b in range(a + 1, ne) if len(els[b]) == size]
            if not bs:
                continue
            S = np.array([els[a] + els[b] for b in bs])
            P, ok = post_flows(S)
            islanding += int((~ok).sum())
            checked += int(ok.sum())
            ld = np.abs(P) / rr[:, None] * rated[:, None]
            new = (ld > np.maximum(1.0, single_worst[:, None] + 1e-6)) & ok[None, :]
            for j in np.where(new.any(axis=0))[0]:
                ls = np.where(new[:, j])[0]
                w = int(ls[np.argmax(ld[ls, j])])
                b = bs[j]
                pairs.append(dict(first=[net.br_idx[x] for x in els[a]], second=[net.br_idx[x] for x in els[b]],
                                  name=f"{names[a]}  +  {names[b]}", worst_branch=net.br_name[net.br_idx[w]],
                                  loading=E._f(ld[w, j] * 100, 1), n_over=int(len(ls))))
    pairs.sort(key=lambda p: -p["loading"])
    out = dict(kind="n11", elements=ne, pairs_checked=checked, islanding_pairs=islanding, new_problem_pairs=len(pairs),
               pairs=pairs[:top], truncated=checked > max_pairs)
    acs = []
    for p in pairs[:verify_ac]:
        edits = list(spec.get("edits") or []) + [dict(model="Line", idx=i, param="u", value=0) for i in p["first"] + p["second"]]
        r = E.run_loadflow({**spec, "edits": edits})
        over = [b for b in r.get("branches", []) if (b.get("loading") or 0) > 100]
        acs.append(dict(name=p["name"], converged=r["converged"],
                        worst=max((b.get("loading") or 0 for b in r.get("branches", [])), default=None) if r["converged"] else None,
                        overloads=len(over), v_min=r["summary"]["v_min"] if r["converged"] else None))
        p["ac_worst"] = acs[-1]["worst"]
        p["ac_converged"] = r["converged"]
    out["ac"] = acs
    out["log"] = [f"N-1-1: {checked:,} pairs of outages screened ({ne} outage elements: branches, and three-winding "
                  f"transformers as one) with the DC model in {time.time() - t0:.1f} s"
                  + (" (stopped at the pair limit)" if out["truncated"] else "") + ".",
                  f"{len(pairs)} pair(s) overload a branch beyond anything a single outage does; "
                  f"{islanding} pair(s) disconnect part of the network (radial supplies) and are not screened.",
                  (f"AC check of the worst {len(acs)}: " + "; ".join(
                      f"{a['name']}: " + (f"{a['worst']}% worst loading" if a["converged"] else "no AC solution")
                      for a in acs[:3]) + ("…" if len(acs) > 3 else "")) if acs else "No pair needs an AC check."]
    return out
