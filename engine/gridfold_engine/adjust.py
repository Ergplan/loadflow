"""
Automatic adjustment in the load flow, the way PSS/E steps it between Newton
solutions:

* transformer taps with voltage control (RAW COD1 = +-1): the winding-1 ratio
  moves in steps of (RMA - RMI)/(NTP - 1) until the controlled bus sits inside
  [VMI, VMA], or the tap reaches a limit;
* switched shunts with voltage control (MODSW = 1 discrete, 2 continuous):
  blocks are switched until the controlled bus is inside [VSWLO, VSWHI].

Reactive-power (COD 2) and active-power (COD 3, phase shifters) control, and the
controls of three-winding transformers, are not adjusted; they are counted in the notes. The control data is read from the RAW
file, as ANDES keeps only the fixed tap and the initial shunt susceptance.
"""
from __future__ import annotations

import math

from . import core as E


def _section(lines, name):
    up = [l.upper() for l in lines]
    try:
        a = next(i for i, l in enumerate(up) if f"BEGIN {name} DATA" in l)
        b = next(i for i, l in enumerate(up) if f"END OF {name} DATA" in l)
    except StopIteration:
        return None
    return a, b


def _num(x, d=0.0):
    try:
        return float(str(x).strip().strip("'"))
    except ValueError:
        return d


def read_controls(ss, raw_path: str) -> dict:
    """Voltage-controlling transformers and switched shunts from a RAW file (v32+)."""
    with open(raw_path, "r", encoding="latin-1") as f:
        lines = f.read().split("\n")
    try:
        rev = int(_num(lines[0].split("/")[0].split(",")[2], 33))
    except IndexError:
        rev = 33
    uid = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
    vn = [float(v) for v in ss.Bus.Vn.v]
    L = ss.Line
    by_pair: dict = {}
    for k in range(L.n):
        by_pair.setdefault((str(L.bus1.v[k]), str(L.bus2.v[k])), []).append(k)
    used: dict = {}
    taps, other = [], {"Mvar flow (COD 2)": 0, "MW flow / phase shift (COD 3)": 0, "three-winding transformer controls": 0, "other": 0}
    sec = _section(lines, "TRANSFORMER")
    i = sec[0] + 1 if sec else 0
    while sec and i < sec[1]:
        f0 = lines[i].split(",")
        try:
            I, J, K = int(_num(f0[0])), int(_num(f0[1])), int(_num(f0[2]))
            cw = int(_num(f0[4], 1))
        except (ValueError, IndexError):
            i += 1
            continue
        if K != 0:
            try:
                if any(int(_num(lines[i + 2 + w].split(",")[6])) for w in range(3)):
                    other["three-winding transformer controls"] += 1
            except IndexError:
                pass
            i += 5
            continue
        w1 = lines[i + 2].split(",")
        w2 = lines[i + 3].split(",")
        i += 4
        key = (str(I), str(J))
        n_used = used.get(key, 0)
        used[key] = n_used + 1
        cands = by_pair.get(key, [])
        if n_used >= len(cands):
            continue
        k = cands[n_used]
        try:
            windv1, nomv1, cod, cont = _num(w1[0], 1.0), _num(w1[1]), int(_num(w1[6])), int(_num(w1[7]))
            rma, rmi, vma, vmi, ntp = _num(w1[8], 1.1), _num(w1[9], 0.9), _num(w1[10], 1.1), _num(w1[11], 0.9), int(_num(w1[12], 33))
            windv2, nomv2 = _num(w2[0], 1.0), _num(w2[1])
        except IndexError:
            continue
        if abs(cod) != 1:
            if abs(cod) == 2:
                other["Mvar flow (COD 2)"] += 1
            elif abs(cod) == 3:
                other["MW flow / phase shift (COD 3)"] += 1
            elif cod:
                other["other"] += 1
            continue
        if not float(L.u.v[k]) > 0:
            continue
        b1, b2 = uid.get(str(I)), uid.get(str(J))
        if b1 is None or b2 is None:
            continue

        def to_pu(x, b, nomv, cw=cw):
            if cw == 2:
                return x / vn[b] if vn[b] else x
            if cw == 3:
                return x * ((nomv or vn[b]) / vn[b]) if vn[b] else x
            return x
        t1 = to_pu(windv1 or 1.0, b1, nomv1)
        t2 = to_pu(windv2 or 1.0, b2, nomv2)
        tmax, tmin = to_pu(rma, b1, nomv1), to_pu(rmi, b1, nomv1)
        if tmax < tmin:
            tmax, tmin = tmin, tmax
        step = (tmax - tmin) / (ntp - 1) if ntp > 1 else 0.00625
        tgt = abs(cont) or J
        tb = uid.get(str(tgt))
        if tb is None or not float(ss.Bus.u.v[tb]) > 0:
            continue
        # which side of the transformer the controlled bus is on
        side_i = tgt == I or (tgt != J and cont < 0)
        taps.append(dict(line=k, i=I, j=J, target=tb, target_id=tgt, vmax=vma, vmin=vmi, tmin=tmin, tmax=tmax,
                         step=max(step, 1e-5), t1=t1, t2=t2, raise_sign=+1 if side_i else -1))
    shunts = []
    sec = _section(lines, "SWITCHED SHUNT")
    if sec:
        n_fixed = 0
        fs = _section(lines, "FIXED SHUNT")
        if fs:
            n_fixed = sum(1 for l in lines[fs[0] + 1:fs[1]] if l.strip() and not l.strip().startswith("@"))
        for n, ln in enumerate(l for l in lines[sec[0] + 1:sec[1]] if l.strip() and not l.strip().startswith("@")):
            f = [x.strip() for x in ln.split(",")]
            try:
                if rev >= 32:
                    bus, modsw, stat = int(_num(f[0])), int(_num(f[1])), int(_num(f[3]))
                    vhi, vlo, swrem, binit, rest = _num(f[4]), _num(f[5]), int(_num(f[6])), _num(f[9]), f[10:]
                else:
                    bus, modsw, stat = int(_num(f[0])), int(_num(f[1])), 1
                    vhi, vlo, swrem, binit, rest = _num(f[2]), _num(f[3]), int(_num(f[4])), _num(f[7]), f[8:]
            except (ValueError, IndexError):
                continue
            k = n_fixed + n
            if k >= ss.Shunt.n or str(ss.Shunt.bus.v[k]) != str(bus):
                continue
            if modsw not in (1, 2) or not stat or not float(ss.Shunt.u.v[k]) > 0:
                continue
            blocks = []
            for a in range(0, len(rest) - 1, 2):
                nb, bb = int(_num(rest[a])), _num(rest[a + 1])
                if nb > 0 and bb:
                    blocks.append((nb, bb))
            if not blocks:
                continue
            tb = uid.get(str(swrem or bus))
            if tb is None:
                continue
            levels = {0.0}
            for sign in (1, -1):              # capacitors in order, then reactors in order
                tot = 0.0
                for nb, bb in blocks:
                    if (bb > 0) == (sign > 0):
                        for _ in range(nb):
                            tot += bb
                            levels.add(round(tot, 4))
            levels = sorted(levels)
            if modsw == 2:                    # continuous: a fine grid between the extremes
                lo, hi = levels[0], levels[-1]
                levels = sorted(set(levels) | {round(lo + (hi - lo) * q / 40, 4) for q in range(41)})
            shunts.append(dict(shunt=k, bus=bus, target=tb, vmax=vhi, vmin=vlo, levels=levels, binit=binit, mode=modsw))
    return dict(taps=taps, shunts=shunts, other={k: v for k, v in other.items() if v})


def adjust(ss, spec, controls: dict, taps: bool = True, shunts: bool = True, max_iter: int = 40, enforce_q: bool = True) -> dict:
    """Step taps and shunts between solutions. The system must be solved on entry."""
    L, S, V = ss.Line, ss.Shunt, ss.Bus.v
    mva = ss.config.mva
    tc = controls["taps"] if taps else []
    sc = controls["shunts"] if shunts else []
    t0 = {c["line"]: float(L.tap.v[c["line"]]) for c in tc}
    b0 = {c["shunt"]: float(S.b.v[c["shunt"]]) for c in sc}
    flips: dict = {}
    last_dir: dict = {}
    it = 0
    converged = True
    for it in range(1, max_iter + 1):
        moved = False
        for c in tc:
            k = c["line"]
            if flips.get(k, 0) >= 3:
                continue                      # hunting between steps: leave it
            v = float(V.v[c["target"]])
            if c["vmin"] - 1e-4 <= v <= c["vmax"] + 1e-4:
                continue
            want_up = v < c["vmin"]
            dev = (c["vmin"] - v) if want_up else (v - c["vmax"])
            n = max(1, min(8, int(math.ceil(dev / c["step"] - 1e-9))))
            t1 = float(L.tap.v[k]) * c["t2"]          # winding-1 ratio
            d = c["raise_sign"] * (1 if want_up else -1)
            new = t1 + d * n * c["step"]
            new = min(max(new, c["tmin"]), c["tmax"])
            # stay on the tap grid
            new = c["tmin"] + round((new - c["tmin"]) / c["step"]) * c["step"]
            new = min(max(new, c["tmin"]), c["tmax"])
            if abs(new - t1) < 1e-9:
                continue
            if last_dir.get(k) is not None and last_dir[k] != d:
                flips[k] = flips.get(k, 0) + 1
            last_dir[k] = d
            L.tap.v[k] = new / c["t2"]
            c["_v_before"] = v
            moved = True
        stepped = set()                       # one shunt per controlled bus per pass, or they overshoot together
        for c in sc:
            k = c["shunt"]
            if c["target"] in stepped or flips.get(("s", k), 0) >= 2:
                continue
            v = float(V.v[c["target"]])
            if c["vmin"] - 1e-4 <= v <= c["vmax"] + 1e-4:
                continue
            cur = float(S.b.v[k]) * mva
            lv = c["levels"]
            pos = min(range(len(lv)), key=lambda q: abs(lv[q] - cur))
            d = 1 if v < c["vmin"] else -1
            pos += d
            if 0 <= pos < len(lv) and abs(lv[pos] - cur) > 1e-6:
                if last_dir.get(("s", k)) is not None and last_dir[("s", k)] != d:
                    flips[("s", k)] = flips.get(("s", k), 0) + 1
                    if flips[("s", k)] >= 2:
                        continue              # a block is bigger than the band: stay where it is
                last_dir[("s", k)] = d
                S.b.v[k] = lv[pos] / mva
                stepped.add(c["target"])
                moved = True
        if not moved:
            break
        ok = E.solve_pf(ss, enforce_q, spec=spec, warm=True)
        if not ok:
            converged = False
            break
        # a tap that moved the voltage the wrong way has its control side the other way round
        for c in tc:
            if "_v_before" in c:
                vb = c.pop("_v_before")
                va = float(V.v[c["target"]])
                want_up = vb < c["vmin"]
                if (va - vb) * (1 if want_up else -1) < -1e-5:
                    c["raise_sign"] *= -1
    else:
        converged = False
    n_tap = sum(1 for c in tc if abs(float(L.tap.v[c["line"]]) - t0[c["line"]]) > 1e-9)
    n_sh = sum(1 for c in sc if abs(float(S.b.v[c["shunt"]]) - b0[c["shunt"]]) > 1e-9)
    out_band = [c for c in tc if not (c["vmin"] - 1e-3 <= float(V.v[c["target"]]) <= c["vmax"] + 1e-3)]
    at_lim = [c for c in out_band if abs(float(L.tap.v[c["line"]]) * c["t2"] - c["tmin"]) < 1e-6
              or abs(float(L.tap.v[c["line"]]) * c["t2"] - c["tmax"]) < 1e-6]
    sh_out = [c for c in sc if not (c["vmin"] - 1e-3 <= float(V.v[c["target"]]) <= c["vmax"] + 1e-3)]
    return dict(iterations=it, converged=converged, taps_moved=n_tap, shunts_switched=n_sh,
                taps_controlling=len(tc), shunts_controlling=len(sc), taps_at_limit=len(at_lim),
                taps_outside_band=len(out_band), shunts_outside_band=len(sh_out),
                tap_changes=[dict(branch=E._plain(L.idx.v[c["line"]]), from_bus=c["i"], to_bus=c["j"],
                                  controlled_bus=c["target_id"], tap_before=E._f(t0[c["line"]], 5),
                                  tap_after=E._f(float(L.tap.v[c["line"]]), 5),
                                  v=E._f(float(V.v[c["target"]]), 4), band=[round(c["vmin"], 4), round(c["vmax"], 4)])
                             for c in tc if abs(float(L.tap.v[c["line"]]) - t0[c["line"]]) > 1e-9],
                shunt_changes=[dict(bus=c["bus"], b_before_mvar=E._f(b0[c["shunt"]] * mva, 2),
                                    b_after_mvar=E._f(float(S.b.v[c["shunt"]]) * mva, 2),
                                    v=E._f(float(V.v[c["target"]]), 4), band=[round(c["vmin"], 4), round(c["vmax"], 4)])
                               for c in sc if abs(float(S.b.v[c["shunt"]]) - b0[c["shunt"]]) > 1e-9])
