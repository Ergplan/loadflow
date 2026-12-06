"""
Linearised (DC) network studies, built on numpy/scipy:

- dc_loadflow:      DC power flow (lossless, flat voltage, small angles)
- distribution:     power transfer distribution factors (PTDF) for chosen branches
- dc_contingency:   N-1 branch outage screening with line outage distribution factors (LODF)
- transfer_limit:   first-contingency incremental transfer capability between two subsystems

The DC model uses each in-service branch's series reactance and off-nominal tap
(B' = 1/(x * tap)); phase shifters inject their angle. Resistance, charging,
shunts and voltages are ignored, as in any DC study, so results are screening
quality. The reference is the first in-service swing (slack) bus.
"""
from __future__ import annotations

import math

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from . import core as E


class _Net:
    """DC model of the system as built (edits applied)."""

    def __init__(self, spec: dict):
        ss = E.build_system(spec)
        self.ss = ss
        self.mva = ss.config.mva
        live = np.array(ss.Bus.u.v, dtype=float) > 0
        ids = [str(b) for b in ss.Bus.idx.v]
        self.bus_ids = [i for i, on in zip(ids, live) if on]
        self.bus_raw = [E._plain(b) for b, on in zip(ss.Bus.idx.v, live) if on]
        self.pos = {b: k for k, b in enumerate(self.bus_ids)}
        n = len(self.bus_ids)
        L = ss.Line
        rows = []
        for k in range(L.n):
            if not float(L.u.v[k]) > 0:
                continue
            a, b = str(L.bus1.v[k]), str(L.bus2.v[k])
            if a not in self.pos or b not in self.pos:
                continue
            x = float(L.x.v[k]) * (float(L.tap.v[k]) or 1.0)
            if abs(x) < 1e-6:
                x = 1e-6 if x >= 0 else -1e-6
            rows.append((k, self.pos[a], self.pos[b], 1.0 / x, float(L.phi.v[k]), float(L.rate_a.v[k])))
        self.br = rows
        self.br_idx = [str(L.idx.v[k]) for k, *_ in rows]
        # engineers know a branch by its ends: "ISL220-- – BRY220--", numbered when parallel
        bname = {str(i): (("3-wdg " + str(n).strip().replace("_", "/")) if E.re.fullmatch(r"\d+_\d+_\d+", str(n).strip())
                          else str(n).strip() or str(i)) for i, n in zip(ss.Bus.idx.v, ss.Bus.name.v)}
        pair_n: dict = {}
        self.br_name = {}
        for k, *_ in rows:
            a_, b_ = str(L.bus1.v[k]), str(L.bus2.v[k])
            key = tuple(sorted((a_, b_)))
            pair_n[key] = pair_n.get(key, 0) + 1
            tag = "" if pair_n[key] == 1 else f" #{pair_n[key]}"
            self.br_name[str(L.idx.v[k])] = f"{bname.get(a_, a_)} – {bname.get(b_, b_)}{tag}"
        m = len(rows)
        f = np.array([r[1] for r in rows]); t = np.array([r[2] for r in rows])
        bb = np.array([r[3] for r in rows])
        self.f, self.t, self.b = f, t, bb
        self.phi = np.array([r[4] for r in rows])
        self.rate = np.array([r[5] for r in rows])
        A = sp.csr_matrix((np.r_[np.ones(m), -np.ones(m)], (np.r_[np.arange(m), np.arange(m)], np.r_[f, t])), shape=(m, n))
        self.A = A
        self.Bf = sp.diags(bb) @ A
        self.B = (A.T @ self.Bf).tocsc()
        slack = [str(b) for b, u in zip(ss.Slack.bus.v, ss.Slack.u.v) if float(u) > 0 and str(b) in self.pos]
        if not slack:
            raise E.StudyError("The DC model needs an in-service swing bus.")
        self.ref = self.pos[slack[0]]
        self.nonref = np.array([i for i in range(n) if i != self.ref])
        Bred = self.B[self.nonref][:, self.nonref].tocsc()
        try:
            self._lu = spla.splu(Bred)
        except RuntimeError as e:
            raise E.StudyError("The DC network matrix is singular: part of the network has no path to the swing bus.") from e
        # nodal injections (MW) from the case as built
        P = np.zeros(n)
        for m_ in ("PV", "Slack"):
            mdl = ss.models[m_]
            for k in range(mdl.n):
                if float(mdl.u.v[k]) > 0 and str(mdl.bus.v[k]) in self.pos and m_ != "Slack":
                    P[self.pos[str(mdl.bus.v[k])]] += float(mdl.p0.v[k]) * self.mva
        for k in range(ss.PQ.n):
            if float(ss.PQ.u.v[k]) > 0 and str(ss.PQ.bus.v[k]) in self.pos:
                P[self.pos[str(ss.PQ.bus.v[k])]] -= float(ss.PQ.p0.v[k]) * self.mva
        for k in range(ss.Shunt.n):
            if float(ss.Shunt.u.v[k]) > 0 and str(ss.Shunt.bus.v[k]) in self.pos:
                P[self.pos[str(ss.Shunt.bus.v[k])]] -= float(ss.Shunt.g.v[k]) * self.mva
        self.P = P

    def solve(self, P: np.ndarray) -> np.ndarray:
        """Angles (rad) for nodal injections P (MW); phase shifters included."""
        pinj = P / self.mva - self.A.T @ (self.b * self.phi)
        th = np.zeros(len(self.bus_ids))
        th[self.nonref] = self._lu.solve(pinj[self.nonref])
        return th

    def flows(self, th: np.ndarray) -> np.ndarray:
        return (self.Bf @ th + self.b * self.phi) * self.mva

    def ptdf(self) -> np.ndarray:
        """Branch flow change (MW) per MW injected at each bus and withdrawn at the swing bus."""
        n = len(self.bus_ids)
        X = np.zeros((n, n))
        X[np.ix_(self.nonref, self.nonref)] = self._lu.solve(np.eye(len(self.nonref)))
        return (self.Bf @ X)

    def lodf(self, H: np.ndarray) -> np.ndarray:
        """LODF[l, k]: change in flow on l per MW flowing on k before k is lost (NaN = k's loss islands)."""
        Hk = H[:, self.f] - H[:, self.t]          # m x m: PTDF of branch l for a transfer from f_k to t_k
        d = 1.0 - np.diag(Hk)
        with np.errstate(divide="ignore", invalid="ignore"):
            L = Hk / d[None, :]
        L[:, np.abs(d) < 1e-6] = np.nan
        np.fill_diagonal(L, -1.0)
        return L


def _br_rows(net: _Net, flows: np.ndarray, limits: dict, ac: dict | None = None):
    dflt = float((limits or {}).get("default_rating_mva") or 0)
    out = []
    for j, (k, f, t, b, phi, rate) in enumerate(net.br):
        r = rate if rate > 0 else dflt
        row = dict(idx=net.br_idx[j], name=net.br_name[net.br_idx[j]], bus1=E._plain(net.ss.Line.bus1.v[k]),
                   bus2=E._plain(net.ss.Line.bus2.v[k]), p_dc=E._f(flows[j], 2), rating=E._f(r, 1) if r > 0 else None,
                   loading=E._f(abs(flows[j]) / r * 100, 1) if r > 0 else None)
        if ac is not None and net.br_idx[j] in ac:
            row["p_ac"] = ac[net.br_idx[j]]
            row["diff"] = E._f(flows[j] - ac[net.br_idx[j]], 2)
        out.append(row)
    return out


def dc_loadflow(spec: dict, compare_ac: bool = True) -> dict:
    net = _Net(spec)
    th = net.solve(net.P)
    fl = net.flows(th)
    ac = None
    if compare_ac:
        try:
            r = E.run_loadflow(spec)
            if r.get("converged"):
                ac = {str(b["idx"]): b["p1"] for b in r["branches"]}
        except E.StudyError:
            ac = None
    rows = _br_rows(net, fl, spec.get("limits"), ac)
    lim = spec.get("limits") or {}
    over = [r for r in rows if r["loading"] is not None and r["loading"] > 100]
    buses = [dict(idx=net.bus_raw[i], angle=E._f(math.degrees(th[i]), 3), p_inj=E._f(net.P[i], 2))
             for i in range(len(net.bus_ids))]
    slack_p = -float(net.P.sum())
    errs = [abs(r["diff"]) for r in rows if r.get("diff") is not None]
    return dict(kind="dcpf", buses=buses, branches=rows, slack_mw=E._f(slack_p, 2),
                overloads=len(over), max_diff_vs_ac=E._f(max(errs), 2) if errs else None,
                mean_diff_vs_ac=E._f(float(np.mean(errs)), 3) if errs else None, limits=lim,
                log=[f"DC load flow: {len(net.bus_ids)} buses, {len(net.br)} branches, swing bus {net.bus_ids[net.ref]} "
                     f"picks up {slack_p:.1f} MW (no losses in a DC model).",
                     f"{len(over)} branch(es) above Rate A." + (f" Largest difference from the AC flows: {max(errs):.1f} MW." if errs else "")])


def distribution(spec: dict, branches: list | None = None, top: int = 15) -> dict:
    """PTDF of chosen branches (default: the 10 most loaded) for injections at each bus."""
    net = _Net(spec)
    H = net.ptdf()
    fl = net.flows(net.solve(net.P))
    if branches:
        sel = [net.br_idx.index(str(b)) for b in branches if str(b) in net.br_idx]
    else:
        ld = np.where(net.rate > 0, np.abs(fl) / np.where(net.rate > 0, net.rate, 1), np.abs(fl) / 1e3)
        sel = list(np.argsort(-ld)[:10])
    out = []
    for j in sel:
        row = H[j]
        order = np.argsort(-np.abs(row))[:top]
        out.append(dict(branch=net.br_idx[j], name=net.br_name[net.br_idx[j]],
                        bus1=E._plain(net.ss.Line.bus1.v[net.br[j][0]]), bus2=E._plain(net.ss.Line.bus2.v[net.br[j][0]]),
                        flow=E._f(fl[j], 2), factors=[dict(bus=net.bus_ids[i], ptdf=E._f(row[i], 4)) for i in order]))
    return dict(kind="ptdf", reference_bus=net.bus_ids[net.ref], branches=out,
                note="A factor of 0.25 means 25% of each MW injected at that bus (and taken out at the swing bus) flows on the branch.")


def dc_contingency(spec: dict, top: int = 200) -> dict:
    """Every in-service branch outage, screened with LODFs against Rate A."""
    net = _Net(spec)
    fl = net.flows(net.solve(net.P))
    H = net.ptdf()
    Lm = net.lodf(H)
    dflt = float((spec.get("limits") or {}).get("default_rating_mva") or 0)
    rate = np.where(net.rate > 0, net.rate, dflt)
    rated = rate > 0
    res = []
    for k in range(len(net.br)):
        col = Lm[:, k]
        if np.isnan(col).any():
            res.append(dict(outage=net.br_idx[k], name=net.br_name[net.br_idx[k]], islanding=True,
                            note="Opening this branch splits the network (radial branch)."))
            continue
        post = fl + col * fl[k]
        post[k] = 0.0
        with np.errstate(divide="ignore", invalid="ignore"):
            ldg = np.where(rated, np.abs(post) / np.where(rated, rate, 1) * 100, 0)
        worst = int(np.argmax(ldg))
        over = [(int(i), float(ldg[i])) for i in np.where(ldg > 100)[0]]
        over.sort(key=lambda x: -x[1])
        res.append(dict(outage=net.br_idx[k], name=net.br_name[net.br_idx[k]], islanding=False,
                        max_loading=E._f(ldg[worst], 1) if rated.any() else None, worst_branch=net.br_idx[worst],
                        worst_name=net.br_name[net.br_idx[worst]],
                        n_over=len(over),
                        overloads=[dict(branch=net.br_idx[i], name=net.br_name[net.br_idx[i]], loading=E._f(v, 1), flow=E._f(post[i], 1),
                                        base=E._f(fl[i], 1)) for i, v in over[:8]]))
    res.sort(key=lambda r: (1, 0) if r.get("islanding") else (0, -(r.get("max_loading") or 0)))
    n_over = sum(1 for r in res if r.get("n_over"))
    return dict(kind="dcc", results=res[:top], total=len(res), with_overloads=n_over,
                islanding=sum(1 for r in res if r.get("islanding")),
                log=[f"DC contingency: {len(res)} branch outages; {n_over} cause an overload above Rate A; "
                     f"{sum(1 for r in res if r.get('islanding'))} split the network."]
                + ([] if rated.any() else ["None of the branches has a Rate A, so nothing can overload. Set a rating "
                                           "for unrated branches (Solution options, or type 'rating 100')."]))


def _subsystem(net: _Net, sel: dict) -> np.ndarray:
    """Boolean mask of buses in a subsystem: {'areas': [...]} / {'zones': [...]} / {'buses': [...]}."""
    ss = net.ss
    mask = np.zeros(len(net.bus_ids), dtype=bool)
    areas = {str(a) for a in sel.get("areas", [])}
    zones = {str(z) for z in sel.get("zones", [])}
    buses = {str(b) for b in sel.get("buses", [])}
    for k in range(ss.Bus.n):
        b = str(ss.Bus.idx.v[k])
        if b not in net.pos:
            continue
        if b in buses or str(ss.Bus.area.v[k]) in areas or str(ss.Bus.zone.v[k]) in zones:
            mask[net.pos[b]] = True
    return mask


def transfer_limit(spec: dict, source: dict, sink: dict, contingencies: bool = True) -> dict:
    """
    How much more power can move from `source` to `sink` before a branch reaches Rate A,
    with all lines in and with each single branch outage (a DC first-contingency
    incremental transfer capability). Source buses raise generation in proportion to
    their output; sink buses raise load in proportion to theirs.
    """
    net = _Net(spec)
    src, snk = _subsystem(net, source), _subsystem(net, sink)
    if not src.any() or not snk.any():
        raise E.StudyError("Both the sending and the receiving subsystem need at least one bus.")
    ss = net.ss
    gen = np.zeros(len(net.bus_ids)); load = np.zeros(len(net.bus_ids))
    for m_ in ("PV", "Slack"):
        mdl = ss.models[m_]
        for k in range(mdl.n):
            b = str(mdl.bus.v[k])
            if float(mdl.u.v[k]) > 0 and b in net.pos and float(mdl.p0.v[k]) > 0:
                gen[net.pos[b]] += float(mdl.p0.v[k]) * net.mva
    for k in range(ss.PQ.n):
        b = str(ss.PQ.bus.v[k])
        if float(ss.PQ.u.v[k]) > 0 and b in net.pos and float(ss.PQ.p0.v[k]) > 0:
            load[net.pos[b]] += float(ss.PQ.p0.v[k]) * net.mva
    ws = np.where(src, gen, 0); ws = ws / ws.sum() if ws.sum() > 0 else src / src.sum()
    wk = np.where(snk, load, 0); wk = wk / wk.sum() if wk.sum() > 0 else snk / snk.sum()
    H = net.ptdf()
    tdf = H @ (ws - wk)                       # branch flow per MW of transfer
    fl = net.flows(net.solve(net.P))
    dflt = float((spec.get("limits") or {}).get("default_rating_mva") or 0)
    rate = np.where(net.rate > 0, net.rate, dflt)
    if not (rate > 0).any():
        raise E.StudyError("None of the branches in this case has a Rate A, so nothing can overload. Set a rating for unrated branches (Solution options, or type 'rating 100').")

    def limit(f, d, skip=None):
        best = (math.inf, None)
        for i in range(len(f)):
            if i == skip or rate[i] <= 0 or abs(d[i]) < 1e-4:
                continue
            room = (rate[i] - f[i]) / d[i] if d[i] > 0 else (-rate[i] - f[i]) / d[i]
            if room < best[0]:
                best = (room, i)
        return best

    base_lim, base_el = limit(fl, tdf)
    rows = []
    if contingencies:
        Lm = net.lodf(H)
        for k in range(len(net.br)):
            col = Lm[:, k]
            if np.isnan(col).any():
                continue
            f2 = fl + col * fl[k]; d2 = tdf + col * tdf[k]
            lim, el = limit(f2, d2, skip=k)
            if el is not None:
                rows.append(dict(contingency=net.br_idx[k], cname=net.br_name[net.br_idx[k]], limit_mw=E._f(lim, 1),
                                 limiting=net.br_idx[el], lname=net.br_name[net.br_idx[el]], tdf=E._f(d2[el], 4),
                                 pre=E._f(f2[el], 1), rating=E._f(rate[el], 1)))
        rows.sort(key=lambda r: r["limit_mw"])
    fcitc = min([base_lim] + [r["limit_mw"] for r in rows]) if (rows or base_el is not None) else None
    worst = rows[0] if rows and rows[0]["limit_mw"] <= base_lim else None
    return dict(kind="tlti", source=source, sink=sink, base_limit_mw=E._f(base_lim, 1) if base_el is not None else None,
                base_limiting=net.br_idx[base_el] if base_el is not None else None,
                base_lname=net.br_name[net.br_idx[base_el]] if base_el is not None else None,
                fcitc_mw=E._f(fcitc, 1) if fcitc is not None and math.isfinite(fcitc) else None,
                worst=worst, cases=rows[:50],
                log=[f"Transfer limit (DC): all lines in {base_lim:.1f} MW" + (f" (limited by {net.br_name[net.br_idx[base_el]]})" if base_el is not None else "")
                     + ((f"; with the worst single outage {worst['limit_mw']} MW (losing {worst['cname']}, limited by {worst['lname']})."
                         if worst['limit_mw'] >= 0 else
                         f"; losing {worst['cname']} already overloads {worst['lname']} before any transfer, so there is no "
                         f"first-contingency transfer capability ({worst['limit_mw']} MW).") if worst else ".")])
