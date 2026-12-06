"""
Save the open case back to PSS/E RAW.

The original RAW text is the template: only the fields that changed are
rewritten, so everything ANDES does not model (owners, sequence-free extras,
HVDC, FACTS, comments) comes through untouched. What gets written:

* spreadsheet edits (status, load P/Q, machine P/Qmax/Qmin/Vsched, branch R/X/B/
  Rate A, transformer ratio/angle/Rate A/R/X, shunt G/B);
* load scaling (loads and the generation that follows them);
* optionally the solution: bus voltages and angles, machine P and Q, and taps
  and switched shunts moved by the adjustment.

The output is the same RAW revision as the case on the engine (v32/v33; a v35
upload was converted to v33 on the way in).
"""
from __future__ import annotations

import math
import time

from . import core as E


def split_rec(line: str):
    """Fields of a RAW record (commas outside quotes) and the trailing / comment."""
    toks, cur, q, i = [], [], False, 0
    comment = ""
    while i < len(line):
        ch = line[i]
        if ch == "'" or ch == '"':
            q = not q
            cur.append(ch)
        elif ch == "," and not q:
            toks.append("".join(cur)); cur = []
        elif ch == "/" and not q:
            comment = line[i:]
            break
        else:
            cur.append(ch)
        i += 1
    toks.append("".join(cur))
    return toks, comment


def join_rec(toks, comment):
    s = ",".join(toks)
    return s + (" " + comment if comment and not s.endswith(" ") else comment)


def _num(x, d=0.0):
    try:
        return float(str(x).strip().strip("'"))
    except ValueError:
        return d


def _put(toks, k, val, fmt="{:.5f}"):
    if k >= len(toks):
        return False
    old = toks[k]
    width = len(old)
    new = fmt.format(val) if not isinstance(val, str) else val
    toks[k] = new.rjust(width) if len(new) < width else new
    return _num(old, None) != _num(new, None)


def _sections(lines):
    """name -> (first record line, end marker line). The bus section starts after the 3 header lines."""
    out = {}
    start, name = 3, "BUS"
    for i in range(3, len(lines)):
        s = lines[i].strip()
        if s.startswith("0") and ("END OF" in s.upper() or s in ("0", "0 /")) or s.upper().startswith("Q"):
            up = s.upper()
            if "END OF" in up:
                nm = up.split("END OF", 1)[1].split("DATA", 1)[0].strip()
                out[nm] = (start, i)
                start = i + 1
                if "BEGIN" in up:
                    name = up.split("BEGIN", 1)[1].split("DATA", 1)[0].strip()
            if up.startswith("Q"):
                break
    return out


def export_raw(spec: dict, with_solution: bool = True) -> dict:
    main, _, label = E.source_paths(spec)
    if not str(main).lower().endswith(".raw"):
        raise E.StudyError("Saving to RAW needs a case that was opened from a RAW file.")
    with open(main, "r", encoding="latin-1") as f:
        lines = f.read().split("\n")
    ss = E.build_system(spec)
    mva = ss.config.mva
    notes = []
    solved = False
    if with_solution:
        sol = spec.get("solver") or {}
        solved = E.solve_pf(ss, bool(sol.get("var_limits", True)), spec=spec)
        if solved and (sol.get("adjust_taps") or sol.get("adjust_shunts")):
            E._adjust(ss, spec, bool(sol.get("adjust_taps")), bool(sol.get("adjust_shunts")), bool(sol.get("var_limits", True)))
        if not solved:
            notes.append("The load flow did not converge, so voltages and machine outputs are left as in the original file.")
    edited = {}
    for e in spec.get("edits") or []:
        edited.setdefault((e["model"], str(e["idx"])), set()).add(e["param"])
    scaled = float(spec.get("load_scale", 1.0) or 1.0) != 1.0
    sec = _sections(lines)
    try:
        rev = int(_num(split_rec(lines[0])[0][2], 33))
    except IndexError:
        rev = 33
    n_changed = {"bus": 0, "load": 0, "gen": 0, "branch": 0, "transformer": 0, "shunt": 0}
    uid = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
    v0_case = {}

    # buses
    if "BUS" in sec:
        a, b = sec["BUS"]
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 9:
                continue
            bid = str(int(_num(toks[0])))
            k = uid.get(bid)
            if k is None:
                continue
            v0_case[bid] = _num(toks[7], 1.0)
            ch = False
            if "u" in edited.get(("Bus", bid), ()):
                ch |= _put(toks, 3, "4" if not float(ss.Bus.u.v[k]) > 0 else ("1" if _num(toks[3]) == 4 else toks[3].strip()), "{}")
            if solved and float(ss.Bus.u.v[k]) > 0:
                ch |= _put(toks, 7, float(ss.Bus.v.v[k]), "{:.5f}")
                ch |= _put(toks, 8, math.degrees(float(ss.Bus.a.v[k])), "{:.4f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["bus"] += 1

    # loads: the n-th record is PQ n (ANDES order)
    if "LOAD" in sec:
        a, b = sec["LOAD"]
        n = 0
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 11:
                continue
            if n >= ss.PQ.n or str(ss.PQ.bus.v[n]) != str(int(_num(toks[0]))):
                n += 1
                continue
            idx = str(ss.PQ.idx.v[n])
            ed = edited.get(("PQ", idx), set())
            ch = False
            if "u" in ed:
                ch |= _put(toks, 2, str(int(float(ss.PQ.u.v[n]) > 0)), "{}")
            if ed & {"p0", "q0"} or scaled:
                vb = v0_case.get(str(int(_num(toks[0]))), 1.0)
                ip, iq, yp, yq = _num(toks[7]), _num(toks[8]), _num(toks[9]), _num(toks[10])
                ch |= _put(toks, 5, float(ss.PQ.p0.v[n]) * mva - ip * vb - yp * vb ** 2, "{:.3f}")
                ch |= _put(toks, 6, float(ss.PQ.q0.v[n]) * mva - iq * vb + yq * vb ** 2, "{:.3f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["load"] += 1
            n += 1

    # fixed shunts
    n_fixed = 0
    if "FIXED SHUNT" in sec:
        a, b = sec["FIXED SHUNT"]
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 5:
                continue
            k = n_fixed
            n_fixed += 1
            if k >= ss.Shunt.n:
                continue
            ed = edited.get(("Shunt", str(ss.Shunt.idx.v[k])), set())
            ch = False
            if "u" in ed:
                ch |= _put(toks, 2, str(int(float(ss.Shunt.u.v[k]) > 0)), "{}")
            if "g" in ed:
                ch |= _put(toks, 3, float(ss.Shunt.g.v[k]) * mva, "{:.3f}")
            if "b" in ed:
                ch |= _put(toks, 4, float(ss.Shunt.b.v[k]) * mva, "{:.3f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["shunt"] += 1

    # generators: record n (1-based) is the unit with idx n
    gen_of = {}
    for m in ("PV", "Slack"):
        mdl = ss.models[m]
        for k in range(mdl.n):
            gen_of[str(mdl.idx.v[k])] = (m, k)
    if "GENERATOR" in sec:
        a, b = sec["GENERATOR"]
        n = 0
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 15:
                continue
            n += 1
            hit = gen_of.get(str(n))
            if not hit:
                continue
            m, k = hit
            mdl = ss.models[m]
            ed = edited.get((m, str(n)), set())
            ch = False
            if "u" in ed:
                ch |= _put(toks, 14, str(int(float(mdl.u.v[k]) > 0)), "{}")
            if "p0" in ed or (scaled and m == "PV"):
                ch |= _put(toks, 2, float(mdl.p0.v[k]) * mva, "{:.3f}")
            if "qmax" in ed:
                ch |= _put(toks, 4, float(mdl.qmax.v[k]) * mva, "{:.3f}")
            if "qmin" in ed:
                ch |= _put(toks, 5, float(mdl.qmin.v[k]) * mva, "{:.3f}")
            if "v0" in ed:
                ch |= _put(toks, 6, float(mdl.v0.v[k]), "{:.5f}")
            if solved and float(mdl.u.v[k]) > 0:
                p = float(mdl.p.v[k]) if m == "Slack" else float(mdl.p0.v[k])
                ch |= _put(toks, 2, p * mva, "{:.3f}")
                ch |= _put(toks, 3, float(mdl.q.v[k]) * mva, "{:.3f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["gen"] += 1

    # branches and transformers: by (I, J) occurrence, the order ANDES adds them in
    L = ss.Line
    by_pair: dict = {}
    for k in range(L.n):
        by_pair.setdefault((str(L.bus1.v[k]), str(L.bus2.v[k])), []).append(k)
    used: dict = {}

    def line_of(I, J):
        key = (str(I), str(J))
        n_ = used.get(key, 0)
        used[key] = n_ + 1
        c = by_pair.get(key, [])
        return c[n_] if n_ < len(c) else None

    if "BRANCH" in sec:
        a, b = sec["BRANCH"]
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 14:
                continue
            k = line_of(int(_num(toks[0])), abs(int(_num(toks[1]))))
            if k is None:
                continue
            ed = edited.get(("Line", str(L.idx.v[k])), set())
            if not ed:
                continue
            ch = False
            if "u" in ed:
                ch |= _put(toks, 13, str(int(float(L.u.v[k]) > 0)), "{}")
            if "r" in ed:
                ch |= _put(toks, 3, float(L.r.v[k]), "{:.6f}")
            if "x" in ed:
                ch |= _put(toks, 4, float(L.x.v[k]), "{:.6f}")
            if "b" in ed:
                ch |= _put(toks, 5, float(L.b.v[k]), "{:.6f}")
            if "rate_a" in ed:
                ch |= _put(toks, 6, float(L.rate_a.v[k]), "{:.2f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["branch"] += 1

    adj_taps = set()
    if solved and (spec.get("solver") or {}).get("adjust_taps"):
        adj_taps = {k for k in range(L.n)}          # written only if the value differs
    vn = {str(b): float(v) for b, v in zip(ss.Bus.idx.v, ss.Bus.Vn.v)}
    if "TRANSFORMER" in sec:
        a, b = sec["TRANSFORMER"]
        i = a
        while i < b:
            toks, cm = split_rec(lines[i])
            if len(toks) < 5:
                i += 1
                continue
            I, J, K = int(_num(toks[0])), int(_num(toks[1])), int(_num(toks[2]))
            if K != 0:
                i += 5
                continue
            k = line_of(I, J)
            if k is None:
                i += 4
                continue
            ed = edited.get(("Line", str(L.idx.v[k])), set())
            cw, cz, stat_col = int(_num(toks[4], 1)), int(_num(toks[5], 1)), 11
            r2, cm2 = split_rec(lines[i + 1])
            w1, cmw1 = split_rec(lines[i + 2])
            w2, _ = split_rec(lines[i + 3])
            ch = [False, False, False]
            if "u" in ed:
                ch[0] |= _put(toks, stat_col, str(int(float(L.u.v[k]) > 0)), "{}")
            if ed & {"r", "x"}:
                if cz == 1:
                    if "r" in ed:
                        ch[1] |= _put(r2, 0, float(L.r.v[k]), "{:.6E}")
                    if "x" in ed:
                        ch[1] |= _put(r2, 1, float(L.x.v[k]), "{:.6E}")
                else:
                    notes.append(f"Transformer {I}-{J}: R/X changes not written (impedance given on the winding base, CZ={cz}).")
            if "tap" in ed or k in adj_taps:
                b1, b2 = str(I), str(J)
                nomv1, nomv2 = _num(w1[1]), _num(w2[1])
                w2v = _num(w2[0], 1.0) or 1.0
                if cw == 2:
                    t2 = w2v / vn[b2] if vn.get(b2) else 1.0
                elif cw == 3:
                    t2 = w2v * ((nomv2 or vn[b2]) / vn[b2]) if vn.get(b2) else 1.0
                else:
                    t2 = w2v
                t1 = float(L.tap.v[k]) * t2
                if cw == 2:
                    windv1 = t1 * vn[b1]
                elif cw == 3:
                    windv1 = t1 * vn[b1] / (nomv1 or vn[b1])
                else:
                    windv1 = t1
                if abs(windv1 - _num(w1[0], 1.0)) > 1e-6 * max(1.0, abs(windv1)):
                    ch[2] |= _put(w1, 0, windv1, "{:.5f}" if cw != 2 else "{:.4f}")
            if "phi" in ed:
                ch[2] |= _put(w1, 2, math.degrees(float(L.phi.v[k])), "{:.3f}")
            if "rate_a" in ed:
                ch[2] |= _put(w1, 3, float(L.rate_a.v[k]), "{:.2f}")
            if ch[0]:
                lines[i] = join_rec(toks, cm)
            if ch[1]:
                lines[i + 1] = join_rec(r2, cm2)
            if ch[2]:
                lines[i + 2] = join_rec(w1, cmw1)
            if any(ch):
                n_changed["transformer"] += 1
            i += 4
    star = {k for k in range(ss.Bus.n) if E.re.fullmatch(r"\d+_\d+_\d+", str(ss.Bus.name.v[k]).strip())}
    skipped_3w = sum(1 for k in range(L.n) if ("Line", str(L.idx.v[k])) in edited
                     and (uid.get(str(L.bus1.v[k])) in star or uid.get(str(L.bus2.v[k])) in star))
    if skipped_3w:
        notes.append(f"Changes to {skipped_3w} three-winding transformer winding(s) were not written (not supported yet).")

    # switched shunts: BINIT and status
    if "SWITCHED SHUNT" in sec:
        a, b = sec["SWITCHED SHUNT"]
        n = 0
        for i in range(a, b):
            toks, cm = split_rec(lines[i])
            if len(toks) < 8:
                continue
            k = n_fixed + n
            n += 1
            if k >= ss.Shunt.n:
                continue
            col_b, col_st = (9, 3) if rev >= 32 else (7, None)
            ed = edited.get(("Shunt", str(ss.Shunt.idx.v[k])), set())
            ch = False
            if "u" in ed and col_st is not None:
                ch |= _put(toks, col_st, str(int(float(ss.Shunt.u.v[k]) > 0)), "{}")
            if "b" in ed or (solved and (spec.get("solver") or {}).get("adjust_shunts")):
                ch |= _put(toks, col_b, float(ss.Shunt.b.v[k]) * mva, "{:.2f}")
            if ch:
                lines[i] = join_rec(toks, cm); n_changed["shunt"] += 1

    # heading line 2
    stamp = time.strftime("%Y-%m-%d %H:%M")
    lines[1] = (f"Saved from GridFold AI {stamp}" + (" with solution" if solved else "")
                + (f", {len(spec.get('edits') or [])} change(s)" if spec.get("edits") else "")
                + (f", loads at {float(spec['load_scale']) * 100:.0f}%" if scaled else ""))[:60]
    text = "\n".join(lines)
    base = E.re.sub(r"[^A-Za-z0-9_-]+", "_", str(label)).strip("_")[:40] or "case"
    summary = ", ".join(f"{v} {k} record(s)" for k, v in n_changed.items() if v) or "no records"
    log = [f"Saved as RAW v{rev}: {summary} rewritten." + (" Bus voltages and machine outputs are from the solution." if solved else "")]
    return dict(kind="raw", filename=f"{base}_gridfold.raw", text=text, rev=rev, changed=n_changed, notes=notes, log=log + notes)
