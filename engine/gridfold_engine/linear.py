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

Factors are computed column by column from one sparse factorisation of the
network matrix, in batches, so the studies scale to national cases (tens of
thousands of branches) without ever forming a full PTDF or LODF matrix.
"""
from __future__ import annotations

import math

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from . import core as E

BATCH = 256            # factor columns solved at a time
LARGE = 3000           # branches: above this, studies scope themselves and say so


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
        load = np.zeros(n)
        for k in range(ss.PQ.n):
            if float(ss.PQ.u.v[k]) > 0 and str(ss.PQ.bus.v[k]) in self.pos:
                P[self.pos[str(ss.PQ.bus.v[k])]] -= float(ss.PQ.p0.v[k]) * self.mva
                load[self.pos[str(ss.PQ.bus.v[k])]] += max(float(ss.PQ.p0.v[k]) * self.mva, 0.0)
        for k in range(ss.Shunt.n):
            if float(ss.Shunt.u.v[k]) > 0 and str(ss.Shunt.bus.v[k]) in self.pos:
                P[self.pos[str(ss.Shunt.bus.v[k])]] -= float(ss.Shunt.g.v[k]) * self.mva
        # A DC model has no losses, so the generation the case carries for its losses would all flow
        # into the swing bus. In a large case where that is more than 2% of the load, it is spread
        # over the loads instead, as the AC losses are spread over the network.
        self.notes = []
        surplus, total = float(P.sum()), float(load.sum())
        if len(rows) > LARGE and total > 0 and abs(surplus) > 0.02 * total:
            P -= surplus * load / total
            self.notes.append(f"The case's generation exceeds its load by {surplus:,.0f} MW (its AC losses); in the DC model "
                              f"this is spread over the loads ({surplus / total * 100:.1f}% each) rather than sent to the swing bus.")
        self.P = P
        self._cache: dict = {}

    def solve(self, P: np.ndarray) -> np.ndarray:
        """Angles (rad) for nodal injections P (MW); phase shifters included."""
        pinj = P / self.mva - self.A.T @ (self.b * self.phi)
        th = np.zeros(len(self.bus_ids))
        th[self.nonref] = self._lu.solve(pinj[self.nonref])
        return th

    def flows(self, th: np.ndarray) -> np.ndarray:
        return (self.Bf @ th + self.b * self.phi) * self.mva

    @property
    def large(self) -> bool:
        return len(self.br) > LARGE

    def resp(self, inj: np.ndarray) -> np.ndarray:
        """Branch flow change per MW for injection columns `inj` (bus x c), withdrawn at the swing bus."""
        inj = np.asarray(inj, dtype=float)
        one = inj.ndim == 1
        if one:
            inj = inj[:, None]
        th = np.zeros_like(inj)
        th[self.nonref] = self._lu.solve(np.ascontiguousarray(inj[self.nonref]))
        out = self.Bf @ th
        return out[:, 0] if one else out

    def ptdf_cols(self, cols) -> np.ndarray:
        """PTDF columns (branch x len(cols)) for injections at the given bus positions."""
        cols = np.asarray(cols, dtype=int)
        inj = np.zeros((len(self.bus_ids), len(cols)))
        inj[cols, np.arange(len(cols))] = 1.0
        return self.resp(inj)

    def ptdf_rows(self, rows) -> np.ndarray:
        """PTDF rows (len(rows) x bus): one solve per branch, as the network matrix is symmetric."""
        rows = np.asarray(rows, dtype=int)
        R = self.Bf[rows].T.toarray()
        X = np.zeros_like(R)
        if len(rows):
            X[self.nonref] = self._lu.solve(np.ascontiguousarray(R[self.nonref]))
        return X.T

    def hk_cols(self, ks) -> np.ndarray:
        """Flow on every branch per MW moved from the from-end to the to-end of each branch in ks."""
        ks = np.asarray(ks, dtype=int)
        ar = np.arange(len(ks))
        inj = np.zeros((len(self.bus_ids), len(ks)))
        np.add.at(inj, (self.f[ks], ar), 1.0)
        np.add.at(inj, (self.t[ks], ar), -1.0)
        return self.resp(inj)

    def lodf_cols(self, ks) -> np.ndarray:
        """LODF columns (branch x len(ks)); a NaN column means losing that branch splits the network."""
        ks = np.asarray(ks, dtype=int)
        ar = np.arange(len(ks))
        Hk = self.hk_cols(ks)
        d = 1.0 - Hk[ks, ar]
        with np.errstate(divide="ignore", invalid="ignore"):
            L = Hk / d[None, :]
        L[:, np.abs(d) < 1e-6] = np.nan
        L[ks, ar] = -1.0
        return L

    def lodf_batches(self, ks=None, batch: int = BATCH):
        ks = np.arange(len(self.br)) if ks is None else np.asarray(ks, dtype=int)
        for s in range(0, len(ks), batch):
            kb = ks[s:s + batch]
            yield kb, self.lodf_cols(kb)

    def lodf_sparse(self, cutoff: float = 0.0, ks=None, rows=None):
        """LODFs as (l, k, value) triplets with |value| > cutoff (the outaged branch itself left out),
        for outages ks (default all) on monitored rows (a mask, default all), and a mask of outages
        that split the network. Cached."""
        key = ("lodf", cutoff, None if ks is None else np.asarray(ks).tobytes(),
               None if rows is None else np.asarray(rows).tobytes())
        if key in self._cache:
            return self._cache[key]
        ls, kk, vv = [], [], []
        island = np.zeros(len(self.br), dtype=bool)
        for kb, L in self.lodf_batches(ks):
            bad = np.isnan(L).any(axis=0)
            island[kb[bad]] = True
            L = np.where(bad[None, :], 0.0, L)
            L[kb, np.arange(len(kb))] = 0.0
            if rows is not None:
                L[~rows] = 0.0
            r, c = np.nonzero(np.abs(L) > max(cutoff, 1e-9))
            ls.append(r); kk.append(kb[c]); vv.append(L[r, c])
        out = (np.concatenate(ls), np.concatenate(kk), np.concatenate(vv), island)
        self._cache[key] = out
        return out

    def ptdf(self) -> np.ndarray:
        """Full PTDF (branch x bus). Small networks only: large ones use the column and row methods."""
        if self.large:
            raise E.StudyError("The network is too large for a full PTDF matrix.")
        return self.ptdf_cols(np.arange(len(self.bus_ids)))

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
            r = E.run_loadflow(E.case_start(spec))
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
                     f"{len(over)} branch(es) above Rate A." + (f" Largest difference from the AC flows: {max(errs):.1f} MW." if errs else "")]
                + net.notes)


def distribution(spec: dict, branches: list | None = None, top: int = 15) -> dict:
    """PTDF of chosen branches (default: the 10 most loaded) for injections at each bus."""
    net = _Net(spec)
    fl = net.flows(net.solve(net.P))
    if branches:
        sel = [net.br_idx.index(str(b)) for b in branches if str(b) in net.br_idx]
    else:
        ld = np.where(net.rate > 0, np.abs(fl) / np.where(net.rate > 0, net.rate, 1), np.abs(fl) / 1e3)
        sel = list(np.argsort(-ld)[:10])
    out = []
    Hs = net.ptdf_rows(sel)
    for j, row in zip(sel, Hs, strict=True):
        order = np.argsort(-np.abs(row))[:top]
        out.append(dict(branch=net.br_idx[j], name=net.br_name[net.br_idx[j]],
                        bus1=E._plain(net.ss.Line.bus1.v[net.br[j][0]]), bus2=E._plain(net.ss.Line.bus2.v[net.br[j][0]]),
                        flow=E._f(fl[j], 2), factors=[dict(bus=net.bus_ids[i], ptdf=E._f(row[i], 4)) for i in order]))
    return dict(kind="ptdf", reference_bus=net.bus_ids[net.ref], branches=out,
                note="A factor of 0.25 means 25% of each MW injected at that bus (and taken out at the swing bus) flows on the branch.")


def branch_scope(net: _Net, scope: dict | None) -> np.ndarray:
    """Branches inside a scope: {'kv_min': 220} (either end at or above), {'areas': [...]},
    {'zones': [...]} or {'buses': [...]} (either end in it). None = every branch."""
    if not scope:
        return np.ones(len(net.br), dtype=bool)
    ss = net.ss
    kv = {str(b): float(v) for b, v in zip(ss.Bus.idx.v, ss.Bus.Vn.v, strict=True)}
    sub = _subsystem(net, scope) if any(scope.get(k) for k in ("areas", "zones", "buses")) else None
    kv_min = float(scope.get("kv_min") or 0)
    m = np.zeros(len(net.br), dtype=bool)
    for j, (k, f, t, *_r) in enumerate(net.br):
        a, b = str(ss.Line.bus1.v[k]), str(ss.Line.bus2.v[k])
        ok = max(kv.get(a, 0), kv.get(b, 0)) >= kv_min
        if sub is not None:
            ok = ok and (sub[f] or sub[t])
        m[j] = ok
    return m


def scope_text(scope: dict | None) -> str:
    if not scope:
        return "the whole network"
    parts = []
    if scope.get("kv_min"):
        parts.append(f"branches at {scope['kv_min']:g} kV and above")
    for k, w in (("areas", "area"), ("zones", "zone"), ("buses", "bus")):
        if scope.get(k):
            parts.append(f"{w}{'s' if len(scope[k]) > 1 else ''} " + ", ".join(str(x) for x in scope[k][:8])
                         + ("…" if len(scope[k]) > 8 else ""))
    return " in ".join(parts) if parts else "the whole network"


def dc_contingency(spec: dict, top: int = 200, scope: dict | None = None) -> dict:
    """Every in-service branch outage (or those in `scope`), screened with LODFs against Rate A.
    Every rated branch is monitored."""
    net = _Net(spec)
    fl = net.flows(net.solve(net.P))
    dflt = float((spec.get("limits") or {}).get("default_rating_mva") or 0)
    rate = np.where(net.rate > 0, net.rate, dflt)
    rated = rate > 0
    rr = np.where(rated, rate, 1.0)
    base_ld = np.where(rated, np.abs(fl) / rr * 100, 0.0)
    n_base_over = int((base_ld > 100).sum())
    ks_all = np.where(branch_scope(net, scope))[0]
    res = []
    for kb, L in net.lodf_batches(ks_all):
        ar = np.arange(len(kb))
        bad = np.isnan(L).any(axis=0)
        post = fl[:, None] + np.nan_to_num(L) * fl[kb][None, :]
        post[kb, ar] = 0.0
        ldg = np.where(rated[:, None], np.abs(post) / rr[:, None] * 100, 0.0)
        worst = ldg.argmax(axis=0)
        for c, k in enumerate(kb):
            if bad[c]:
                res.append(dict(outage=net.br_idx[k], name=net.br_name[net.br_idx[k]], islanding=True,
                                note="Opening this branch splits the network (radial branch)."))
                continue
            col = ldg[:, c]
            # an overload this outage causes: new, or at least 5 points worse than with all lines in
            over = np.where((col > 100) & ((base_ld <= 100) | (col > base_ld + 5)))[0]
            over = over[np.argsort(-col[over])]
            w = int(worst[c])
            res.append(dict(outage=net.br_idx[k], name=net.br_name[net.br_idx[k]], islanding=False,
                            max_loading=E._f(col[w], 1) if rated.any() else None, worst_branch=net.br_idx[w],
                            worst_name=net.br_name[net.br_idx[w]],
                            n_over=int(len(over)), max_new=E._f(col[over[0]], 1) if len(over) else None,
                            new_name=net.br_name[net.br_idx[int(over[0])]] if len(over) else None,
                            overloads=[dict(branch=net.br_idx[i], name=net.br_name[net.br_idx[i]], loading=E._f(col[i], 1),
                                            flow=E._f(post[i, c], 1), base=E._f(fl[i], 1)) for i in over[:8]]))
    # outages that cause new overloads first (worst first), then the rest by their worst loading
    res.sort(key=lambda r: (2, 0, 0) if r.get("islanding") else (0 if r.get("n_over") else 1, -(r.get("max_new") or 0),
                                                                  -(r.get("max_loading") or 0)))
    n_over = sum(1 for r in res if r.get("n_over"))
    return dict(kind="dcc", results=res[:top], total=len(res), with_overloads=n_over,
                islanding=sum(1 for r in res if r.get("islanding")), scope=scope_text(scope),
                base_over=n_base_over,
                log=[f"DC contingency: {len(res)} branch outages ({scope_text(scope)}); {n_over} cause a new overload above Rate A "
                     f"(or make one at least 5 points worse); {sum(1 for r in res if r.get('islanding'))} split the network."]
                + ([f"{n_base_over} branch(es) are already above Rate A with all lines in (see the DC load flow); "
                    f"they count only where an outage makes them worse."] if n_base_over else []) + net.notes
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
    tdf = net.resp(ws - wk)                   # branch flow per MW of transfer
    fl = net.flows(net.solve(net.P))
    dflt = float((spec.get("limits") or {}).get("default_rating_mva") or 0)
    rate = np.where(net.rate > 0, net.rate, dflt)
    if not (rate > 0).any():
        raise E.StudyError("None of the branches in this case has a Rate A, so nothing can overload. Set a rating for unrated branches (Solution options, or type 'rating 100').")

    # branches the transfer hardly moves are not monitored (a distribution factor cutoff, as in
    # transfer studies on large networks: 3%; small networks: practically all)
    df_min = 0.03 if net.large else 1e-4

    def limits(F, D, skip=None):
        """Transfer (MW) at which the first branch reaches its rating, per column; and that branch."""
        ok = (rate[:, None] > 0) & (np.abs(D) >= df_min)
        if skip is not None:
            ok[skip, np.arange(F.shape[1])] = False
        with np.errstate(divide="ignore", invalid="ignore"):
            room = np.where(D > 0, (rate[:, None] - F) / D, (-rate[:, None] - F) / D)
        room = np.where(ok, room, np.inf)
        el = room.argmin(axis=0)
        return room[el, np.arange(F.shape[1])], np.where(np.isfinite(room[el, np.arange(F.shape[1])]), el, -1)

    bl, be = limits(fl[:, None], tdf[:, None])
    base_lim, base_el = float(bl[0]), (int(be[0]) if be[0] >= 0 else None)
    rows = []
    if contingencies:
        for kb, L in net.lodf_batches():
            good = ~np.isnan(L).any(axis=0)
            if not good.any():
                continue
            kb, L = kb[good], L[:, good]
            F2 = fl[:, None] + L * fl[kb][None, :]
            D2 = tdf[:, None] + L * tdf[kb][None, :]
            lim, el = limits(F2, D2, skip=kb)
            for c, k in enumerate(kb):
                if el[c] < 0:
                    continue
                e = int(el[c])
                rows.append(dict(contingency=net.br_idx[k], cname=net.br_name[net.br_idx[k]], limit_mw=E._f(lim[c], 1),
                                 limiting=net.br_idx[e], lname=net.br_name[net.br_idx[e]], tdf=E._f(D2[e, c], 4),
                                 pre=E._f(F2[e, c], 1), rating=E._f(rate[e], 1)))
        rows.sort(key=lambda r: r["limit_mw"])
    fcitc = min([base_lim] + [r["limit_mw"] for r in rows]) if (rows or base_el is not None) else None
    worst = rows[0] if rows and rows[0]["limit_mw"] <= base_lim else None
    out = dict(kind="tlti", source=source, sink=sink, base_limit_mw=E._f(base_lim, 1) if base_el is not None else None,
                base_limiting=net.br_idx[base_el] if base_el is not None else None,
                base_lname=net.br_name[net.br_idx[base_el]] if base_el is not None else None,
                fcitc_mw=E._f(fcitc, 1) if fcitc is not None and math.isfinite(fcitc) else None,
                worst=worst, cases=rows[:50],
                log=[f"Transfer limit (DC): all lines in {base_lim:.1f} MW" + (f" (limited by {net.br_name[net.br_idx[base_el]]})" if base_el is not None else "")
                     + ((f"; with the worst single outage {worst['limit_mw']} MW (losing {worst['cname']}, limited by {worst['lname']})."
                         if worst['limit_mw'] >= 0 else
                         f"; losing {worst['cname']} already overloads {worst['lname']} before any transfer, so there is no "
                         f"first-contingency transfer capability ({worst['limit_mw']} MW).") if worst else ".")])
    if net.large:
        out["log"].append("Branches whose flow changes by less than 3% of the transfer are not monitored "
                          "(distribution factor cutoff for large networks).")
    out["log"] += net.notes
    return out
