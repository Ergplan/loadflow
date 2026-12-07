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
import scipy.sparse as sp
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


def _default_scope(net: _Net) -> dict:
    """National cases: branches at the two highest voltage levels (the main transmission grid)."""
    ss = net.ss
    kv = {str(b): float(v) for b, v in zip(ss.Bus.idx.v, ss.Bus.Vn.v, strict=True)}
    lv = sorted({max(kv[str(ss.Line.bus1.v[k])], kv[str(ss.Line.bus2.v[k])]) for k, *_r in net.br}, reverse=True)
    return {"kv_min": lv[1] if len(lv) > 1 else lv[0]}


def redispatch(spec: dict, contingencies: bool = True, costs: dict | None = None, fixed: list | None = None,
               margin_pct: float = 100.0, verify_ac: bool = True, max_rounds: int = 12, scope: dict | None = None) -> dict:
    """`scope` (see linear.branch_scope) limits the branches watched and the outages considered;
    on a large network with no scope, the two highest voltage levels are used."""
    from .linear import branch_scope, scope_text
    t0 = time.time()
    net = _Net(spec)
    if scope is None and net.large:
        scope = _default_scope(net)
    inside = branch_scope(net, scope)
    rate = _rates(net, spec) * margin_pct / 100.0
    rated = (rate > 0) & inside
    units = _units(net)
    fixed = {str(x) for x in (fixed or [])}
    slack_p = _slack_p(net, units)
    for u in units:
        if u["model"] == "Slack":
            u["p0"] = slack_p
            u["pmax"] = max(u["pmax"], slack_p)
            u["pmin"] = min(u["pmin"], slack_p)
    f0 = net.flows(net.solve(net.P))
    n = len(units)
    ucols = np.array([u["col"] for u in units], dtype=int)
    large = net.large
    G_full = None if large else net.ptdf_cols(ucols)       # branch x unit: flow change per MW from the unit
    g_cache: dict = {}

    def G(l):
        """Flow change on branch l per MW from each unit (a PTDF row, solved when first needed)."""
        if G_full is not None:
            return G_full[l]
        if l not in g_cache:
            g_cache[l] = net.ptdf_rows([l])[0][ucols]
        return g_cache[l]

    def flows_after(dP):
        if G_full is not None:
            return f0 + G_full @ dP
        inj = np.zeros(len(net.bus_ids))
        np.add.at(inj, ucols, dP)
        return f0 + net.resp(inj)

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
    cut = 1e-3 if large else 0.0                     # sensitivities below this are dropped on large networks

    def add_limit(sens, base, r, label):
        # base + sens.(up - dn) <= r  and  -(base + sens.(up - dn)) <= r, with 0.1 MW in hand so a
        # binding branch does not read as just over its rating once rounded
        r = max(r - 0.1, 0.0)
        if cut:
            sens = np.where(np.abs(sens) < cut, 0.0, sens)
        row = sp.csr_matrix(np.r_[sens, -sens])
        rows_A.append(row); rows_b.append(r - base); labels.append(label)
        rows_A.append(-row); rows_b.append(r + base); labels.append(label)

    have_base = set()
    near = rated & (np.abs(f0) >= (0.9 if large else 0.0) * rate)
    for l in np.where(near)[0]:
        add_limit(G(l), f0[l], rate[l], ("base", l, None))
        have_base.add(int(l))
    lodf = net.lodf_sparse(0.01 if large else 0.0, ks=np.where(inside)[0] if scope else None,
                           rows=inside if scope else None) if contingencies else None
    max_new = 400 if large else 10 ** 9
    added = set()
    rounds = 0
    x = np.zeros(2 * n)
    slack = np.zeros(0)
    status = "optimal"
    while True:
        rounds += 1
        # every limit gets a slack, heavily penalised: what redispatch cannot clear is reported, not "infeasible"
        nr = len(rows_A)
        A_ub = sp.hstack([sp.vstack(rows_A), -sp.eye(nr)]).tocsr() if nr else None
        cc = np.r_[c, np.full(nr, PENALTY)]
        bounds = list(zip(np.zeros(2 * n), np.r_[ub_up, ub_dn])) + [(0, None)] * nr
        res = linprog(cc, A_ub=A_ub, b_ub=np.array(rows_b) if nr else None,
                      A_eq=sp.hstack([sp.csr_matrix(A_eq), sp.csr_matrix((1, nr))]).tocsr(), b_eq=[0.0],
                      bounds=bounds, method="highs")
        if res.status != 0:
            status = res.message
            break
        x = res.x[:2 * n]
        slack = res.x[2 * n:]
        if rounds >= max_rounds:
            break
        f = flows_after(x[:n] - x[n:])
        new = 0
        # with all lines in: branches the redispatch itself pushed over (large networks start from the loaded ones)
        for l in np.where(rated & (np.abs(f) > rate + 1e-6))[0]:
            if int(l) not in have_base:
                add_limit(G(l), f0[l], rate[l], ("base", l, None))
                have_base.add(int(l))
                new += 1
        if lodf is not None:
            ll, kk, vv, island = lodf
            post = f[ll] + vv * f[kk]
            viol = ~island[kk] & rated[ll] & (np.abs(post) > rate[ll] + 1e-6)
            idx = np.where(viol)[0]
            idx = idx[np.argsort(-(np.abs(post[idx]) - rate[ll[idx]]))]
            for i in idx:
                l, k = int(ll[i]), int(kk[i])
                if (l, k) in added:
                    continue
                if new >= max_new:
                    break
                added.add((l, k))
                sens = G(l) + vv[i] * G(k)
                add_limit(sens, f0[l] + vv[i] * f0[k], rate[l], ("n-1", l, k))
                new += 1
        if not new:
            break
    dP = x[:n] - x[n:]
    f = flows_after(dP)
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
    out = dict(kind="redispatch", mode=mode, status=status, rounds=rounds, contingencies=bool(contingencies), scope=scope_text(scope),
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
        ac = E.run_loadflow(E.case_start(s2))
        over = [b for b in ac.get("branches", []) if (b.get("loading") or 0) > 100]
        out["ac"] = dict(converged=ac["converged"], losses=ac["summary"]["p_loss"] if ac["converged"] else None,
                         overloads=len(over), worst=max((b.get("loading") or 0 for b in ac.get("branches", [])), default=None))
    log = [f"Redispatch ({mode}{', secure for every single branch outage' if contingencies else ''}; {scope_text(scope)}): "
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


def n_1_1(spec: dict, top: int = 60, verify_ac: int = 8, max_pairs: int = 400_000, scope: dict | None = None) -> dict:
    """Two outages at once (a branch, or a whole three-winding transformer), screened by
    multi-outage distribution factors; new overloads only, the worst checked with AC.
    `scope` limits both the outages and the monitored branches (see linear.branch_scope); on a
    large network with no scope, branches at the two highest voltage levels are used."""
    from .linear import branch_scope, scope_text
    t0 = time.time()
    net = _Net(spec)
    rate_all = _rates(net, spec)
    f_all = net.flows(net.solve(net.P))
    if scope is None and net.large:
        scope = _default_scope(net)
    inside = branch_scope(net, scope)
    els_all, names_all = _elements(net)
    keep = [i for i, e in enumerate(els_all) if all(inside[j] for j in e)]
    # heaviest first, so a pair limit cuts off the least loaded elements
    load_of = lambda e: max(abs(f_all[j]) / rate_all[j] if rate_all[j] > 0 else 0 for j in e)
    keep.sort(key=lambda i: -load_of(els_all[i]))
    els_g = [els_all[i] for i in keep]
    names = [names_all[i] for i in keep]
    ne = len(els_g)
    # rows the screen needs: monitored branches (rated, in scope) and the outaged branches themselves
    mon_g = np.where(inside & (rate_all > 0))[0]
    out_g = sorted({j for e in els_g for j in e})
    R = np.array(sorted(set(mon_g.tolist()) | set(out_g)), dtype=int)
    loc = {int(g): i for i, g in enumerate(R)}
    m = len(R)
    f = f_all[R]
    rate = rate_all[R]
    rated = np.isin(R, mon_g)
    rr = np.where(rated, rate, 1.0)
    Hk = np.zeros((m, m))                             # flow on row l per MW moved across row k's ends
    out_l = np.array([loc[j] for j in out_g], dtype=int)
    for s0 in range(0, len(out_g), 256):
        cols = out_g[s0:s0 + 256]
        Hk[:, out_l[s0:s0 + 256]] = net.hk_cols(cols)[R]
    els = [[loc[j] for j in e] for e in els_g]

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
        for s0 in range(0, len(idx), 512):
            P, ok = post_flows(np.array([els[i] for i in idx[s0:s0 + 512]]))
            if ok.any():
                single_worst = np.maximum(single_worst, (np.abs(P[:, ok]) / rr[:, None] * rated[:, None]).max(axis=1))
    pairs, islanding, checked = [], 0, 0
    sizes = sorted({len(e) for e in els})
    for a in range(ne):
        if checked > max_pairs:
            break
        for size in sizes:
            bs_all = [b for b in range(a + 1, ne) if len(els[b]) == size]
            for s0 in range(0, len(bs_all), 1024):
                bs = bs_all[s0:s0 + 1024]
                S = np.array([els[a] + els[b] for b in bs])
                P, ok = post_flows(S)
                islanding += int((~ok).sum())
                checked += int(ok.sum())
                ld = np.abs(P) / rr[:, None] * rated[:, None]
                # new: above Rate A and at least 5 points beyond the worst of the base case and any single outage
                new = (ld > np.maximum(1.0, single_worst[:, None] + 0.05)) & ok[None, :]
                for j in np.where(new.any(axis=0))[0]:
                    ls = np.where(new[:, j])[0]
                    w = int(ls[np.argmax(ld[ls, j])])
                    b = bs[j]
                    pairs.append(dict(first=[net.br_idx[R[x]] for x in els[a]], second=[net.br_idx[R[x]] for x in els[b]],
                                      name=f"{names[a]}  +  {names[b]}", worst_branch=net.br_name[net.br_idx[R[w]]],
                                      worst_idx=net.br_idx[R[w]],
                                      loading=E._f(ld[w, j] * 100, 1), n_over=int(len(ls))))
    pairs.sort(key=lambda p: -p["loading"])
    out = dict(kind="n11", elements=ne, pairs_checked=checked, islanding_pairs=islanding, new_problem_pairs=len(pairs),
               pairs=pairs[:top], truncated=checked > max_pairs, scope=scope_text(scope))
    acs = []
    for p in pairs[:min(verify_ac, 3) if net.large else verify_ac]:
        edits = list(spec.get("edits") or []) + [dict(model="Line", idx=i, param="u", value=0) for i in p["first"] + p["second"]]
        r = E.run_loadflow(E.case_start({**spec, "edits": edits}))
        over = [b for b in r.get("branches", []) if (b.get("loading") or 0) > 100]
        # the AC loading of the branch the DC screen flagged (the case may have unrelated overloads)
        flagged = next((b.get("loading") for b in r.get("branches", []) if str(b.get("idx")) == str(p["worst_idx"])), None)
        acs.append(dict(name=p["name"], converged=r["converged"],
                        worst=flagged if r["converged"] else None, branch=p["worst_branch"],
                        overloads=len(over), v_min=r["summary"]["v_min"] if r["converged"] else None))
        p["ac_worst"] = acs[-1]["worst"]
        p["ac_converged"] = r["converged"]
    out["ac"] = acs
    if net.large and verify_ac > 3:
        out["ac_note"] = "AC checks limited to the worst 3 pairs on a case this size."
    out["log"] = [f"N-1-1: {checked:,} pairs of outages screened ({ne} outage elements: branches, and three-winding "
                  f"transformers as one; {scope_text(scope)}) with the DC model in {time.time() - t0:.1f} s"
                  + (" (stopped at the pair limit)" if out["truncated"] else "") + ".",
                  f"{len(pairs)} pair(s) overload a branch beyond anything a single outage does; "
                  f"{islanding} pair(s) disconnect part of the network (radial supplies) and are not screened.",
                  (f"AC check of the worst {len(acs)}: " + "; ".join(
                      f"{a['name']}: " + (f"{a['branch']} at {a['worst']}% in AC" if a["converged"] else "no AC solution")
                      for a in acs[:3]) + ("…" if len(acs) > 3 else "")) if acs else "No pair needs an AC check."]
    if out.get("ac_note"):
        out["log"].append(out["ac_note"])
    return out
