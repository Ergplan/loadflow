"""
Balanced and unbalanced faults (IEC 60909 equivalent voltage source) with
positive-, negative- and zero-sequence networks.

The positive network is the load-flow branch model with every synchronous machine
at its subtransient reactance (as in core.grid_strength). The negative network is
the same with phase shifts reversed and machines at X2 (= X'' unless given).

Zero-sequence data rarely comes with a RAW file, so it is assumed unless supplied
in spec["seq"] (see `assumptions()`), and every assumption is listed in the
result:
  * lines and cables: R0 = 3 R1, X0 = 3 X1;
  * two-winding transformers between two buses of 66 kV and above: YNyn
    (zero-sequence series path, Z0 = Z1), e.g. autotransformers;
  * other two-winding transformers: YNd, star grounded on the higher-voltage side;
  * three-winding transformers (ANDES star bus): windings to buses of 66 kV and
    above are grounded star, lower-voltage windings are delta (they ground the
    star point through their own impedance);
  * machines on buses below 66 kV: not grounded (behind the delta winding of their step-up);
    machines connected straight to a bus of 66 kV or above stand for unit + step-up: a
    YNd step-up grounded on the network side with X0 = 0.12 pu on the machine rating.

spec["seq"] overrides:
  {"branch":  {idx: {"r0": pu, "x0": pu}},
   "trafo":   {idx: {"conn": "YNyn" | "YNd" | "Dyn" | "Yd" | "Open", "r0": pu, "x0": pu}},
   "machine": {idx: {"x2": pu, "x0": pu, "grounded": bool}}}   (pu on the system base)
"YNd" grounds the bus1 side, "Dyn" the bus2 side.
"""
from __future__ import annotations

import math
import re

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from . import core as E

A = np.exp(2j * math.pi / 3)
TO_PHASE = np.array([[1, 1, 1], [1, A * A, A], [1, A, A * A]])   # [I0, I1, I2] -> [Ia, Ib, Ic]
HV_KV = 66.0
XT_STEPUP = 0.12         # assumed step-up transformer reactance, pu on the machine rating
TYPES = ("3ph", "slg", "ll", "llg")
TYPE_NAME = {"3ph": "three-phase", "slg": "single line to ground", "ll": "line to line", "llg": "double line to ground"}
EPS_GROUND = 1e-9        # keeps a floating zero-sequence island solvable (it then carries no current)


def _is_star(ss, k):
    return bool(re.fullmatch(r"\d+_\d+_\d+", str(ss.Bus.name.v[k]).strip()))


class Networks:
    """Sequence admittance matrices and the primitive of every element, so branch
    contributions can be worked out after the fault."""

    def __init__(self, ss, spec):
        self.ss = ss
        self.mva = ss.config.mva
        seq = spec.get("seq") or {}
        ov_b, ov_t, ov_m = (seq.get("branch") or {}), (seq.get("trafo") or {}), (seq.get("machine") or {})
        ov_b = {str(k): v for k, v in ov_b.items()}
        ov_t = {str(k): v for k, v in ov_t.items()}
        ov_m = {str(k): v for k, v in ov_m.items()}
        B = ss.Bus
        self.ids = [str(b) for b in B.idx.v]
        self.pos = {b: k for k, b in enumerate(self.ids)}
        self.vn = np.array(B.Vn.v, dtype=float)
        self.star = [_is_star(ss, k) for k in range(B.n)]
        self.elems = {1: [], 2: [], 0: []}          # (i, j|None, yii, yij, yji, yjj, kind, idx)
        self.assumed = []                           # what was assumed, for the report
        self.branch_conn = {}                       # idx -> zero-sequence representation used
        n_line_assumed = 0
        L = ss.Line
        for k in range(L.n):
            if not float(L.u.v[k]) > 0:
                continue
            idx = str(L.idx.v[k])
            i, j = self.pos[str(L.bus1.v[k])], self.pos[str(L.bus2.v[k])]
            r, x = float(L.r.v[k]), float(L.x.v[k])
            z = complex(r, x) if abs(complex(r, x)) > 1e-8 else complex(0, 1e-6)
            ys = 1 / z
            tap = float(L.tap.v[k]) or 1.0
            phi = float(L.phi.v[k])
            it, it2 = 1 / tap, 1 / tap ** 2
            e = np.exp(1j * phi)
            self.elems[1].append((i, j, it2 * ys, -it * ys * e, -it * ys / e, ys, "branch", idx))
            self.elems[2].append((i, j, it2 * ys, -it * ys / e, -it * ys * e, ys, "branch", idx))
            trafo = bool(L.trans.v[k]) or abs(tap - 1) > 1e-6 or abs(phi) > 1e-9 or abs(L.Vn1.v[k] - L.Vn2.v[k]) > 1e-3 \
                or self.star[i] or self.star[j]
            if not trafo:
                o = ov_b.get(idx) or {}
                r0 = float(o.get("r0", 3 * r)); x0 = float(o.get("x0", 3 * x))
                if not o:
                    n_line_assumed += 1
                z0 = complex(r0, x0) if abs(complex(r0, x0)) > 1e-8 else complex(0, 1e-6)
                y0 = 1 / z0
                self.elems[0].append((i, j, y0, -y0, -y0, y0, "branch", idx))
                self.branch_conn[idx] = dict(conn="line", r0=E._f(r0, 6), x0=E._f(x0, 6), assumed=not o)
                continue
            o = ov_t.get(idx) or {}
            if "conn" in o:
                conn = o["conn"]
            elif abs(complex(r, x)) < 1e-3:
                conn = "tie"          # a zero-impedance tie between voltage levels, not a real winding
            elif self.star[i] or self.star[j]:
                far = j if self.star[i] else i
                conn = "leg-Y" if self.vn[far] >= HV_KV else "leg-D"
            elif self.vn[i] >= HV_KV and self.vn[j] >= HV_KV:
                conn = "YNyn"
            else:
                conn = "YNd" if self.vn[i] >= self.vn[j] else "Dyn"
            r0 = float(o.get("r0", r)); x0 = float(o.get("x0", x))
            z0 = complex(r0, x0) if abs(complex(r0, x0)) > 1e-8 else complex(0, 1e-6)
            y0 = 1 / z0
            if conn in ("YNyn", "leg-Y", "tie"):
                self.elems[0].append((i, j, it2 * y0, -it * y0, -it * y0, y0, "branch", idx))
            elif conn == "YNd":
                self.elems[0].append((i, None, it2 * y0, 0, 0, 0, "branch", idx))
            elif conn == "Dyn":
                self.elems[0].append((j, None, y0, 0, 0, 0, "branch", idx))
            elif conn == "leg-D":          # a delta winding grounds the star point
                s_ = i if self.star[i] else j
                self.elems[0].append((s_, None, y0, 0, 0, 0, "branch", idx))
            # "Yd", "Dd", "Open": no zero-sequence path
            self.branch_conn[idx] = dict(conn=conn, r0=E._f(r0, 6), x0=E._f(x0, 6), assumed="conn" not in o)
        if n_line_assumed:
            self.assumed.append(f"{n_line_assumed} line(s) with R0 = 3 R1 and X0 = 3 X1 (no zero-sequence data given).")
        nt = sum(1 for v in self.branch_conn.values() if v["conn"] != "line" and v["assumed"])
        if nt:
            kinds = {}
            for v in self.branch_conn.values():
                if v["conn"] != "line" and v["assumed"]:
                    kinds[v["conn"]] = kinds.get(v["conn"], 0) + 1
            words = {"YNyn": "YNyn (both sides 66 kV or above)", "YNd": "YNd, grounded on the higher-voltage side",
                     "Dyn": "YNd, grounded on the higher-voltage side", "leg-Y": "three-winding, grounded-star winding",
                     "leg-D": "three-winding, delta winding below 66 kV",
                     "tie": "near-zero impedance ties, passing zero sequence"}
            parts = {}
            for c, n in kinds.items():
                parts[words.get(c, c)] = parts.get(words.get(c, c), 0) + n
            self.assumed.append(f"{nt} transformer winding connection(s) assumed: "
                                + "; ".join(f"{n} {w}" for w, n in parts.items()) + ".")
        # machines
        machine_x = {}
        for m, xname in (("GENROU", "xd2"), ("GENCLS", "xd1")):
            mdl = ss.models.get(m)
            if mdl is not None and mdl.n:
                for k in range(mdl.n):
                    if mdl.u.v[k]:
                        machine_x[str(mdl.gen.v[k])] = float(getattr(mdl, xname).v[k])
        self.machines_assumed = []
        n_grounded = n_implicit = 0
        for mname in ("Slack", "PV"):
            mdl = ss.models[mname]
            for k in range(mdl.n):
                if not mdl.u.v[k]:
                    continue
                gid = str(mdl.idx.v[k])
                if gid == "PV_conn":
                    continue
                b = self.pos[str(mdl.bus.v[k])]
                x1 = machine_x.get(gid)
                if x1 is None or x1 <= 0:
                    sn = float(mdl.Sn.v[k]) if float(mdl.Sn.v[k]) > 0 else self.mva
                    x1 = 0.25 * self.mva / sn
                    self.machines_assumed.append(gid)
                o = ov_m.get(gid) or {}
                x2 = float(o.get("x2", x1))
                self.elems[1].append((b, None, 1 / complex(0, x1), 0, 0, 0, "machine", gid))
                self.elems[2].append((b, None, 1 / complex(0, x2), 0, 0, 0, "machine", gid))
                if o.get("grounded") and float(o.get("x0", 0)) > 0:
                    self.elems[0].append((b, None, 1 / complex(0, float(o["x0"])), 0, 0, 0, "machine", gid))
                    n_grounded += 1
                elif "grounded" not in o and self.vn[b] >= HV_KV:
                    # a unit connected straight to a high-voltage bus stands for a unit and its
                    # step-up: the step-up's grounded star is on the network side
                    sn = float(mdl.Sn.v[k]) if float(mdl.Sn.v[k]) > 0 else self.mva
                    x0 = XT_STEPUP * self.mva / sn
                    self.elems[0].append((b, None, 1 / complex(0, x0), 0, 0, 0, "machine", gid))
                    n_implicit += 1
        if self.machines_assumed:
            self.assumed.append(f"{len(self.machines_assumed)} machine(s) without dynamic data use X'' = 0.25 pu on their own rating.")
        self.assumed.append("Negative-sequence reactance of machines taken equal to X''." if not ov_m else
                            "Machine negative- and zero-sequence data as given.")
        if n_implicit:
            self.assumed.append(f"{n_implicit} machine(s) connected straight to a bus of 66 kV or above include their step-up "
                                f"transformer: YNd, grounded on the network side, X0 = {XT_STEPUP:g} pu on the machine rating.")
        n_low = sum(1 for e in self.elems[1] if e[6] == "machine" and self.vn[e[0]] < HV_KV)
        if n_low and not n_grounded:
            self.assumed.append(f"{n_low} machine(s) on buses below 66 kV are not grounded (behind the delta winding of their step-up).")
        self.live = np.array([float(B.u.v[k]) > 0 for k in range(B.n)])
        self.Y = {s: self._matrix(s) for s in (1, 2, 0)}
        self.lu = {}

    def _matrix(self, s):
        n = len(self.ids)
        rows, cols, vals = [], [], []
        for i, j, yii, yij, yji, yjj, *_ in self.elems[s]:
            rows.append(i); cols.append(i); vals.append(yii)
            if j is not None:
                rows += [i, j, j]; cols += [j, i, j]; vals += [yij, yji, yjj]
        # a tiny path to ground everywhere: dead or floating parts stay solvable and carry ~no current
        rows += list(range(n)); cols += list(range(n)); vals += [EPS_GROUND] * n
        return sp.csc_matrix((vals, (rows, cols)), shape=(n, n), dtype=complex)

    def zcol(self, s, f):
        if s not in self.lu:
            self.lu[s] = spla.splu(self.Y[s])
        e = np.zeros(len(self.ids), dtype=complex); e[f] = 1
        return self.lu[s].solve(e)

    def zdiag(self, s, buses):
        if s not in self.lu:
            self.lu[s] = spla.splu(self.Y[s])
        out = {}
        buses = list(buses)
        for s0 in range(0, len(buses), 256):
            part = buses[s0:s0 + 256]
            rhs = np.zeros((len(self.ids), len(part)), dtype=complex)
            rhs[part, np.arange(len(part))] = 1.0
            z = self.lu[s].solve(rhs)
            for c, f in enumerate(part):
                out[f] = z[f, c]
        return out


def _seq_currents(kind, z1, z2, z0, c):
    if kind == "3ph":
        return np.array([0, c / z1, 0])
    if kind == "slg":
        i = c / (z1 + z2 + z0)
        return np.array([i, i, i])
    if kind == "ll":
        i1 = c / (z1 + z2)
        return np.array([0, i1, -i1])
    if kind == "llg":
        i1 = c / (z1 + z2 * z0 / (z2 + z0))
        return np.array([-i1 * z2 / (z2 + z0), i1, -i1 * z0 / (z2 + z0)])
    raise E.StudyError(f"Unknown fault type {kind!r}")


def run_faults(spec: dict, buses: list | None = None, types: list | None = None, c: float = 1.1,
               detail_bus=None, top_branches: int = 12) -> dict:
    """Fault currents at the given buses (all real buses if none). `detail_bus` adds
    branch contributions and retained voltages for a fault at that bus."""
    types = [t for t in (types or list(TYPES)) if t in TYPES] or list(TYPES)
    ss = E.build_system(spec)
    E.solve_pf(ss, True, spec=spec)
    net = Networks(ss, spec)
    mva = net.mva
    want = None if not buses else {str(b) for b in buses}
    cand = [k for k, b in enumerate(net.ids) if net.live[k] and not net.star[k] and (want is None or b in want)]
    if want and not cand:
        raise E.StudyError("None of those buses is energised in this case.")
    capped = 0
    if len(cand) > 1500:
        # national cases: the 1500 buses at the highest voltages, unless buses are named
        cand.sort(key=lambda k: -net.vn[k])
        capped, cand = len(cand) - 1500, cand[:1500]
    z = {s: net.zdiag(s, cand) for s in (1, 2, 0)}
    rows = []
    for f in cand:
        z1, z2, z0 = z[1][f], z[2][f], z[0][f]
        if abs(z1) > 1e5:
            continue                      # no source reaches this bus
        vn = net.vn[f]
        ib = mva / (math.sqrt(3) * vn) if vn > 0 else None       # kA per pu
        row = dict(bus=E._plain(ss.Bus.idx.v[f]), name=str(ss.Bus.name.v[f]).strip(), kv=E._f(vn, 1),
                   z1=[E._f(z1.real, 5), E._f(z1.imag, 5)], z2=[E._f(z2.real, 5), E._f(z2.imag, 5)],
                   z0=None if abs(z0) > 1e5 else [E._f(z0.real, 5), E._f(z0.imag, 5)],
                   x0_x1=E._f(z0.imag / z1.imag, 2) if abs(z0) < 1e5 and abs(z1.imag) > 1e-9 else None,
                   x_r=E._f(z1.imag / z1.real, 1) if abs(z1.real) > 1e-9 else None)
        for t in types:
            iseq = _seq_currents(t, z1, z2, z0, c)
            iph = TO_PHASE @ iseq
            imax = float(np.max(np.abs(iph)))
            d = dict(i_pu=E._f(imax, 4), i_ka=E._f(imax * ib, 3) if ib else None)
            if t in ("slg", "llg"):
                d["ie_ka"] = E._f(abs(3 * iseq[0]) * ib, 3) if ib else None
            if t == "slg":
                v = TO_PHASE @ np.array([-z0 * iseq[0], c - z1 * iseq[1], -z2 * iseq[2]])
                d["earth_fault_factor"] = E._f(max(abs(v[1]), abs(v[2])) / c, 3)
            if t == "3ph":
                d["sk_mva"] = E._f(c * mva / abs(z1), 1)
            row[t] = d
        rows.append(row)
    rows.sort(key=lambda r: -(r.get("3ph", r.get(types[0])) or {}).get("i_pu", 0))
    out = dict(kind="faults", c=c, types=types, buses=rows, assumptions=net.assumed,
               branch_conn={k: v for k, v in net.branch_conn.items()},
               method=f"IEC 60909 equivalent voltage source (c = {c:g}), sequence networks, no correction factors; "
                      "loads, line charging and shunts left out.")
    if detail_bus is not None:
        out["detail"] = _detail(ss, net, str(detail_bus), types, c, top_branches)
    worst = rows[0] if rows else None
    log = [f"Fault study ({', '.join(TYPE_NAME[t] for t in types)}) at {len(rows)} bus(es); c = {c:g}."
           + (f" The case has {capped} more energised buses at lower voltages: name buses to study them." if capped else "")]
    if worst and "slg" in types and "3ph" in types:
        hi = max(rows, key=lambda r: (r["slg"]["i_pu"] / r["3ph"]["i_pu"]) if r["3ph"]["i_pu"] else 0)
        if hi["3ph"]["i_pu"] and hi["slg"]["i_pu"] > hi["3ph"]["i_pu"]:
            log.append(f"Single-line-to-ground current exceeds three-phase at {sum(1 for r in rows if r['3ph']['i_pu'] and r['slg']['i_pu'] > r['3ph']['i_pu'])} bus(es) "
                       f"(highest ratio at {hi['bus']} {hi['name']}: {hi['slg']['i_ka']} kA against {hi['3ph']['i_ka']} kA).")
    log += [f"Assumed: {a}" for a in net.assumed]
    out["log"] = log
    return out


def _detail(ss, net, bus, types, c, top):
    f = net.pos.get(bus)
    if f is None:
        raise E.StudyError(f"Bus {bus} is not in the case.")
    zc = {s: net.zcol(s, f) for s in (1, 2, 0)}
    vn_f = net.vn[f]
    res = {}
    for t in types:
        iseq = _seq_currents(t, zc[1][f], zc[2][f], zc[0][f], c)
        # superposition: the branch currents caused by the fault come from the voltage
        # change alone (a flat pre-fault voltage is not a solution where taps and phase
        # shifters are off nominal, so it must not drive the contributions)
        dV = {1: -zc[1] * iseq[1], 2: -zc[2] * iseq[2], 0: -zc[0] * iseq[0]}
        V = {1: c + dV[1], 2: dV[2], 0: dV[0]}
        # branch contributions flowing towards the fault, at the end nearest to it
        contrib = []
        per = {}
        for s in (1, 2, 0):
            for i, j, yii, yij, yji, yjj, kind, idx in net.elems[s]:
                if j is None:
                    continue
                key = (kind, idx)
                cur_i = yii * dV[s][i] + yij * dV[s][j]     # leaving bus i into the element
                cur_j = yji * dV[s][i] + yjj * dV[s][j]
                per.setdefault(key, {"i": i, "j": j, 1: (0, 0), 2: (0, 0), 0: (0, 0)})[s] = (cur_i, cur_j)
        for (kind, idx), d in per.items():
            i, j = d["i"], d["j"]
            ia = TO_PHASE @ np.array([d[0][0], d[1][0], d[2][0]])
            ja = TO_PHASE @ np.array([d[0][1], d[1][1], d[2][1]])
            # current arriving at end j from i is -ja; report the larger end, in kA at that end
            mi, mj = float(np.max(np.abs(ia))), float(np.max(np.abs(ja)))
            end = i if abs(V[1][i]) <= abs(V[1][j]) else j      # the end nearer the fault
            m = mi if end == i else mj
            ib = net.mva / (math.sqrt(3) * net.vn[end]) if net.vn[end] > 0 else 0
            contrib.append(dict(branch=E._plain(idx), bus1=E._plain(ss.Bus.idx.v[i]), bus2=E._plain(ss.Bus.idx.v[j]),
                                adjacent=f in (i, j),
                                at=E._plain(ss.Bus.idx.v[end]), i_pu=E._f(m, 4), i_ka=E._f(m * ib, 3),
                                i0_ka=E._f(abs((d[0][0] if end == i else d[0][1])) * 3 * ib, 3)))
        contrib.sort(key=lambda r: (not r["adjacent"], -r["i_pu"]))      # the branches feeding the fault first
        volts = []
        for k in np.argsort(np.abs(V[1]))[: max(top, 12)]:
            if not net.live[k] or net.star[k]:
                continue
            vp = TO_PHASE @ np.array([V[0][k], V[1][k], V[2][k]])
            volts.append(dict(bus=E._plain(ss.Bus.idx.v[k]), name=str(ss.Bus.name.v[k]).strip(),
                              va=E._f(abs(vp[0]), 3), vb=E._f(abs(vp[1]), 3), vc=E._f(abs(vp[2]), 3)))
        iph = TO_PHASE @ iseq
        ib = net.mva / (math.sqrt(3) * vn_f) if vn_f > 0 else 0
        res[t] = dict(i_phase_ka=[E._f(abs(x) * ib, 3) for x in iph], i_seq_pu=[E._f(abs(x), 4) for x in iseq],
                      branches=contrib[:top], voltages=volts[:top])
    return dict(bus=E._plain(ss.Bus.idx.v[f]), name=str(ss.Bus.name.v[f]).strip(), kv=E._f(vn_f, 1), by_type=res)
