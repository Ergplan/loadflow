"""
PSS/E version 34 and 35 (.raw and .rawx) to version 33 RAW.

ANDES reads RAW versions 32-33 (and early 34 files). PSS/E 34 writes system-wide
data, twelve ratings, switching devices and substations, which it cannot read;
PSS/E 35 and 36 write version 35, either as the
classic comma-separated .raw or as the JSON .rawx. Both are read here into named
records (field names as in the .rawx schema) and written back as a version 33
RAW file with the blocks a load flow needs.

What changes on the way:
- System switching devices (breakers, switches) become very-low-impedance
  branches, keeping their open/closed state.
- Ratings: RATE1-3 become RATEA-C; RATE4-12 are dropped.
- Distributed generation inside load records (DGENP/DGENQ, when on) is netted
  off the load, since version 33 has no such field.
- Switched shunt blocks that are switched off (S = 0) are left out.
- Two-terminal HVDC links become fixed P and Q at their converter buses
  (rectifier load, inverter injection, DC losses from RDC, converter reactive
  demand assumed at 50 % of P). VSC links become units holding P (and AC voltage
  if that is their mode). Shunt FACTS devices (SVC, STATCOM) become voltage-
  controlling units with their Mvar limit. All of this is listed in the notes.
- Blocks a version 33 load flow in ANDES ignores anyway (multi-terminal HVDC,
  series FACTS, GNE, induction machines, impedance correction tables,
  substations) are dropped and counted in the notes.
Field lists follow the PSS/E version 33 and 35 formats as implemented in
PowSyBl (powsybl-core psse-model).
"""
from __future__ import annotations

import json
import re

RATES = [f"rate{k}" for k in range(1, 13)]
OWN = ["o1", "f1", "o2", "f2", "o3", "f3", "o4", "f4"]


def _wdg(k: int, n_rates: int, node: bool, node_last: bool = False) -> list[str]:
    f = [f"windv{k}", f"nomv{k}", f"ang{k}"] + [f"wdg{k}rate{j}" for j in range(1, n_rates + 1)]
    f += [f"cod{k}", f"cont{k}"] + ([f"node{k}"] if node and not node_last else [])
    f += [f"{x}{k}" for x in ("rma", "rmi", "vma", "vmi", "ntp", "tab", "cr", "cx", "cnxa")]
    return f + ([f"node{k}"] if node and node_last else [])


# ---------------------------------------------------------------- v35 layout (classic .raw)
V35 = {
    "bus": ["ibus", "name", "baskv", "ide", "area", "zone", "owner", "vm", "va", "nvhi", "nvlo", "evhi", "evlo"],
    "load": ["ibus", "loadid", "stat", "area", "zone", "pl", "ql", "ip", "iq", "yp", "yq", "owner", "scale",
             "intrpt", "dgenp", "dgenq", "dgenm", "loadtype"],
    "fixshunt": ["ibus", "shntid", "stat", "gl", "bl"],
    "generator": ["ibus", "machid", "pg", "qg", "qt", "qb", "vs", "ireg", "nreg", "mbase", "zr", "zx", "rt", "xt",
                  "gtap", "stat", "rmpct", "pt", "pb", "baslod"] + OWN + ["wmod", "wpf"],
    "acline": ["ibus", "jbus", "ckt", "rpu", "xpu", "bpu", "name"] + RATES +
              ["gi", "bi", "gj", "bj", "stat", "met", "len"] + OWN,
    "sysswd": ["ibus", "jbus", "ckt", "xpu"] + RATES + ["stat", "nstat", "met", "stype", "name"],
    "area": ["iarea", "isw", "pdes", "ptol", "arname"],
    "zone": ["izone", "zoname"],
    "iatransfer": ["arfrom", "arto", "trid", "ptran"],
    "owner": ["iowner", "owname"],
    "swshunt": ["ibus", "shntid", "modsw", "adjm", "stat", "vswhi", "vswlo", "swreg", "nreg", "rmpct", "rmidnt",
                "binit"] + [f"{x}{k}" for k in range(1, 9) for x in ("s", "n", "b")],
}
# version 34 differs from 35 in a few records: generator and switched shunt NREG at the end,
# no BASLOD, switched shunts without ID or block status, winding NODE at the end of the record
V34 = dict(V35)
V34["generator"] = ["ibus", "machid", "pg", "qg", "qt", "qb", "vs", "ireg", "mbase", "zr", "zx", "rt", "xt", "gtap",
                    "stat", "rmpct", "pt", "pb"] + OWN + ["wmod", "wpf", "nreg"]
V34["load"] = ["ibus", "loadid", "stat", "area", "zone", "pl", "ql", "ip", "iq", "yp", "yq", "owner", "scale",
               "intrpt", "dgenp", "dgenq", "dgenf"]
V34["swshunt"] = ["ibus", "modsw", "adjm", "stat", "vswhi", "vswlo", "swreg", "rmpct", "rmidnt", "binit"] + \
    [f"{x}{k}" for k in range(1, 9) for x in ("n", "b")] + ["nreg"]
XF1 = ["ibus", "jbus", "kbus", "ckt", "cw", "cz", "cm", "mag1", "mag2", "nmet", "name", "stat"] + OWN + ["vecgrp", "zcod"]
XF2 = ["r1_2", "x1_2", "sbase1_2", "r2_3", "x2_3", "sbase2_3", "r3_1", "x3_1", "sbase3_1", "vmstar", "anstar"]

# Block order in a version 35 .raw file, after the system-wide data.
ORDER35 = ["bus", "load", "fixshunt", "generator", "acline", "sysswd", "transformer", "area", "twotermdc", "vscdc",
           "impcor", "ntermdc", "msline", "zone", "iatransfer", "owner", "facts", "swshunt", "gne", "indmach", "sub"]

DROPPED = {"twotermdc": "two-terminal HVDC links", "vscdc": "VSC HVDC links", "impcor": "transformer impedance "
           "correction tables", "ntermdc": "multi-terminal HVDC systems", "facts": "FACTS devices",
           "gne": "GNE (user-model) devices", "indmach": "induction machines", "sub": "substation (node-breaker) records"}


# ---------------------------------------------------------------- v33 output layout and defaults
V33 = {
    "bus": ["ibus", "name", "baskv", "ide", "area", "zone", "owner", "vm", "va", "nvhi", "nvlo", "evhi", "evlo"],
    "load": ["ibus", "loadid", "stat", "area", "zone", "pl", "ql", "ip", "iq", "yp", "yq", "owner", "scale", "intrpt"],
    "fixshunt": ["ibus", "shntid", "stat", "gl", "bl"],
    "generator": ["ibus", "machid", "pg", "qg", "qt", "qb", "vs", "ireg", "mbase", "zr", "zx", "rt", "xt", "gtap",
                  "stat", "rmpct", "pt", "pb"] + OWN + ["wmod", "wpf"],
    "acline": ["ibus", "jbus", "ckt", "rpu", "xpu", "bpu", "rate1", "rate2", "rate3", "gi", "bi", "gj", "bj",
               "stat", "met", "len"] + OWN,
    "area": ["iarea", "isw", "pdes", "ptol", "arname"],
    "zone": ["izone", "zoname"],
    "iatransfer": ["arfrom", "arto", "trid", "ptran"],
    "owner": ["iowner", "owname"],
}
STRINGS = {"name", "loadid", "shntid", "machid", "ckt", "arname", "zoname", "trid", "owname", "rmidnt", "vecgrp"}
DEFAULT = {
    "ide": 1, "area": 1, "zone": 1, "owner": 1, "vm": 1.0, "va": 0.0, "nvhi": 1.1, "nvlo": 0.9, "evhi": 1.1,
    "evlo": 0.9, "stat": 1, "scale": 1, "intrpt": 0, "qt": 9999.0, "qb": -9999.0, "vs": 1.0, "ireg": 0,
    "zx": 1.0, "gtap": 1.0, "rmpct": 100.0, "pt": 9999.0, "pb": -9999.0, "o1": 1, "f1": 1.0, "o2": 0, "f2": 1.0,
    "o3": 0, "f3": 1.0, "o4": 0, "f4": 1.0, "wmod": 0, "wpf": 1.0, "met": 1, "cw": 1, "cz": 1, "cm": 1,
    "nmet": 2, "isw": 0, "ptol": 10.0, "modsw": 1, "adjm": 0, "vswhi": 1.0, "vswlo": 1.0, "swreg": 0,
    "rma": 1.1, "rmi": 0.9, "vma": 1.1, "vmi": 0.9, "ntp": 33, "windv": 1.0, "baskv": 0.0,
}


def _default(name: str, sbase: float):
    if name in DEFAULT:
        return DEFAULT[name]
    if name in ("mbase",) or name.startswith("sbase"):
        return sbase
    base = re.sub(r"\d+$", "", name)
    if base in DEFAULT:
        return DEFAULT[base]
    return "" if name in STRINGS else 0


def _fmt(name: str, v, sbase: float) -> str:
    if v is None or v == "":
        v = _default(name, sbase)
    if name in STRINGS or isinstance(v, str):
        return "'" + str(v).strip("'").replace("'", "") + "'"
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e6 else f"{v:.1f}"
    return str(v)


# ---------------------------------------------------------------- reading
def _tokens(line: str) -> list[str]:
    """Split a RAW record on commas (or blanks) outside single/double quotes; drop a trailing / comment."""
    out, cur, q = [], [], None
    for ch in line:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
            cur.append(ch)
        elif ch == "/":
            break
        elif ch == ",":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail or out:
        out.append(tail)
    if len(out) == 1 and " " in out[0] and "'" not in out[0]:
        out = out[0].split()
    return out


def _val(tok: str):
    t = tok.strip()
    if t == "":
        return None
    if t[0] in "'\"":
        return t.strip("'\"")
    try:
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            return t


def _rec(fields: list[str], toks: list[str]) -> dict:
    return {f: _val(t) for f, t in zip(fields, toks)}


def read_raw35(text: str) -> dict:
    """Classic RAW, version 34 or 35 (the revision is read from the header)."""
    lines = text.replace("\r", "").split("\n")
    while lines and lines[0].lstrip().startswith("@!"):
        lines = lines[1:]
    head = _tokens(lines[0])
    rev = _val(head[2]) if len(head) > 2 and isinstance(_val(head[2]), int) else 35
    lay = V34 if rev == 34 else V35
    net = {"caseid": dict(ic=_val(head[0]), sbase=_val(head[1]) or 100.0, rev=rev,
                          xfrrat=_val(head[3]) if len(head) > 3 else 0,
                          nxfrat=_val(head[4]) if len(head) > 4 else 0,
                          basfrq=_val(head[5]) if len(head) > 5 else 60.0,
                          title1=lines[1] if len(lines) > 1 else "", title2=lines[2] if len(lines) > 2 else "")}
    i = 3
    # system-wide data (version 34+): skip to its terminator
    while i < len(lines):
        t = _tokens(lines[i])
        if t and t[0] == "0":
            i += 1
            break
        m = re.search(r"THRSHZ\s*=\s*([0-9.Ee+-]+)", lines[i])
        if m:
            net["caseid"]["thrshz"] = float(m.group(1))
        if t and _val(t[0]) is not None and isinstance(_val(t[0]), int) and not lines[i].lstrip().upper().startswith(
                ("GENERAL", "GAUSS", "NEWTON", "ADJUST", "TYSL", "SOLVER", "RATING")):
            break                       # no system-wide block: bus data starts here
        i += 1
    blk = 0
    xf_buf: list[list[str]] = []
    while i < len(lines) and blk < len(ORDER35):
        raw = lines[i]
        i += 1
        if raw.lstrip().startswith("@!"):
            continue                    # column headings written by PSS/E 34+
        if raw.strip().upper().startswith("Q"):
            break
        t = _tokens(raw)
        if not t:
            continue
        name = ORDER35[blk]
        if t[0] == "0" and len([x for x in t if x != ""]) == 1:
            blk += 1
            continue
        if name == "transformer":
            xf_buf.append(t)
            nrec = 5 if (_val(xf_buf[0][2]) or 0) != 0 else 4
            if len(xf_buf) == nrec:
                net.setdefault("transformer", []).append(_xf35(xf_buf, node_last=rev == 34))
                xf_buf = []
            continue
        if name in lay:
            net.setdefault(name, []).append(_rec(lay[name], t))
        else:
            net.setdefault(name, []).append({"_raw": raw})
    return net


def _xf35(recs: list[list[str]], node_last: bool = False) -> dict:
    d = _rec(XF1, recs[0])
    d.update(_rec(XF2, recs[1]))
    three = len(recs) == 5
    d.update(_rec(_wdg(1, 12, True, node_last), recs[2]))
    if three:
        d.update(_rec(_wdg(2, 12, True, node_last), recs[3]))
        d.update(_rec(_wdg(3, 12, True, node_last), recs[4]))
    else:
        d.update(_rec(["windv2", "nomv2"], recs[3]))
    return d


def read_rawx(text: str) -> dict:
    d = json.loads(text)["network"]
    net: dict = {}
    for k, v in d.items():
        f, data = v.get("fields") or [], v.get("data")
        if k == "caseid":
            net["caseid"] = dict(zip(f, data))
            continue
        if isinstance(data, list) and data and not isinstance(data[0], list):
            data = [data]
        name = {"ntermdcconv": "ntermdc", "ntermdcbus": "ntermdc", "ntermdclink": "ntermdc",
                "subnode": "sub", "subswd": "sub", "subterm": "sub", "substation": "sub"}.get(k, k)
        net.setdefault(name, []).extend(dict(zip(f, r)) for r in (data or []))
    net["caseid"].setdefault("sbase", 100.0)
    return net


# ---------------------------------------------------------------- HVDC and FACTS as load-flow equivalents
HVDC_Q_PER_P = 0.5        # assumed converter reactive demand of an LCC link, Mvar per MW


def _groups(rows: list[dict], n: int) -> list[list[list[str]]]:
    lines = [_tokens(r["_raw"]) for r in rows if "_raw" in r]
    return [lines[k:k + n] for k in range(0, len(lines) - n + 1, n)]


def _num(t, k, d=0.0):
    try:
        v = _val(t[k])
        return float(v) if isinstance(v, (int, float)) else d
    except IndexError:
        return d


def equivalents(net: dict) -> tuple[list[dict], list[dict], list[str], set[str]]:
    """Two-terminal HVDC -> P/Q loads; VSC links and shunt FACTS -> units."""
    bus = {r.get("ibus"): r for r in net.get("bus", [])}
    loads, gens, notes, done = [], [], [], set()

    def load(b, lid, p, q):
        r = bus.get(b) or {}
        loads.append(dict(ibus=b, loadid=lid, stat=1, area=r.get("area"), zone=r.get("zone"), pl=round(p, 3),
                          ql=round(q, 3), ip=0, iq=0, yp=0, yq=0, owner=r.get("owner"), scale=0, intrpt=0))

    def gen(b, gid, p, vs, qt, qb, ireg=0):
        gens.append(dict(ibus=b, machid=gid, pg=round(p, 3), qg=0.0, qt=qt, qb=qb, vs=vs, ireg=ireg, mbase=100.0,
                         zr=0.0, zx=1.0, rt=0.0, xt=0.0, gtap=1.0, stat=1, rmpct=100.0, pt=max(p, 0) + 1, pb=min(p, 0) - 1))

    # two-terminal LCC links: 3 records each
    tt = _groups(net.get("twotermdc", []), 3)
    used, blocked, mw = 0, 0, 0.0
    for k, (l1, l2, l3) in enumerate(tt):
        mdc, rdc, setvl, vschd = int(_num(l1, 1)), _num(l1, 2), _num(l1, 3), _num(l1, 4)
        ipr, ipi = _val(l2[0]), _val(l3[0])
        if mdc == 0 or not setvl or ipr not in bus or ipi not in bus:
            blocked += 1
            continue
        if mdc == 1:                           # power control, MW (positive: at the rectifier)
            i_ka = abs(setvl) / vschd if vschd else 0.0
            loss = i_ka ** 2 * rdc
            pr, pi = (abs(setvl), abs(setvl) - loss) if setvl > 0 else (abs(setvl) + loss, abs(setvl))
        else:                                  # current control, A
            i_ka = abs(setvl) / 1000.0
            pr = vschd * i_ka
            pi = pr - i_ka ** 2 * rdc
        lid = f"D{k % 10}" if k < 10 else f"{k:02d}"[-2:]
        load(ipr, lid, pr, HVDC_Q_PER_P * pr)
        load(ipi, lid, -pi, HVDC_Q_PER_P * pi)
        used += 1
        mw += pr
    if tt:
        done.add("twotermdc")
        notes.append(f"{used} two-terminal HVDC link(s) ({mw:.0f} MW in total) are held at their scheduled power as "
                     f"fixed loads at the rectifier and injections at the inverter, with DC losses from RDC and "
                     f"converter reactive demand assumed at {HVDC_Q_PER_P:.0%} of P (filters stay as the case's shunts)."
                     + (f" {blocked} blocked or incomplete link(s) carry nothing." if blocked else ""))
    # VSC links: 3 records each
    vs_ = _groups(net.get("vscdc", []), 3)
    n_vsc = 0
    for k, (l1, c1, c2) in enumerate(vs_):
        if int(_num(l1, 1)) == 0:
            continue
        ends = []
        for c in (c1, c2):
            b, typ, mode, dcset, acset = _val(c[0]), int(_num(c, 1)), int(_num(c, 2)), _num(c, 3), _num(c, 4, 1.0)
            ends.append((b, typ, mode, dcset, acset, _num(c, 11, 9999.0), _num(c, 12, -9999.0)))
        pw = next((e for e in ends if e[1] == 2), None)
        if pw is None or any(e[0] not in bus for e in ends):
            continue
        p = pw[3]                              # MW taken from the AC side at this converter
        for e in ends:
            pe = -p if e is pw else p
            if e[2] == 1:                      # AC voltage control
                gen(e[0], "V" + str(k % 10), pe, e[4] or 1.0, e[5], e[6])
            else:
                load(e[0], "V" + str(k % 10), -pe, 0.0)
        n_vsc += 1
    if vs_:
        done.add("vscdc")
        notes.append(f"{n_vsc} VSC HVDC link(s) are held at their scheduled power (losses left out); converters in "
                     "AC voltage control are modelled as voltage-controlling units.")
    # FACTS: shunt devices (J = 0) as SVC/STATCOM units
    fx = [_tokens(r["_raw"]) for r in net.get("facts", []) if "_raw" in r]
    n_sh = n_series = 0
    for t in fx:
        i, j, mode, vset, shmx = _val(t[1]), _val(t[2]) or 0, int(_num(t, 3)), _num(t, 6, 1.0), _num(t, 7)
        if mode == 0 or i not in bus:
            continue
        if j:
            n_series += 1
            continue
        fcreg = _val(t[19]) if len(t) > 19 and isinstance(_val(t[19]), int) else 0
        gen(i, "F" + str(n_sh % 10), 0.0, vset or 1.0, shmx or 9999.0, -(shmx or 9999.0), fcreg or 0)
        n_sh += 1
    if fx:
        done.add("facts")
        notes.append(f"{n_sh} shunt FACTS device(s) (SVC/STATCOM) are modelled as voltage-controlling units within "
                     "their Mvar limit." + (f" {n_series} series FACTS device(s) were left out." if n_series else ""))
    return loads, gens, notes, done


# ---------------------------------------------------------------- zero-impedance lines
def _merge_zil(net: dict, branches: list[dict], buses: list[dict], loads: list[dict], gens: list[dict], thr: float):
    """Merge buses joined by in-service branches with |Z| <= thr into one bus, as PSS/E does.
    Rewrites every bus reference; returns the remaining branches and notes."""
    parent: dict = {}

    def find(a):
        while parent.get(a, a) != a:
            parent[a] = parent.get(parent[a], parent[a])
            a = parent[a]
        return a
    ide = {b.get("ibus"): (b.get("ide") or 1) for b in buses}
    zil = []
    for br in branches:
        if (br.get("stat", 1) or 0) != 1:
            continue
        if abs(complex(float(br.get("rpu") or 0), float(br.get("xpu") or 0))) <= thr * 1.0001:
            zil.append(br)
            a, b = find(br.get("ibus")), find(abs(int(br.get("jbus") or 0)))
            if a == b or a not in ide or b not in ide:
                continue
            # keep the swing bus, then a generator bus, then the lower number
            key = lambda x: (-(3 if ide[x] == 3 else 2 if ide[x] == 2 else 1 if ide[x] == 1 else 0), x)
            keep, drop = sorted((a, b), key=key)
            parent[drop] = keep
    if not zil:
        return branches, []
    m = {b: find(b) for b in list(parent)}
    m = {k: v for k, v in m.items() if k != v}
    if not m:
        return [br for br in branches if br not in zil], []

    def r(x):
        try:
            xi = int(x)
        except (TypeError, ValueError):
            return x
        return (m.get(abs(xi), abs(xi)) * (1 if xi >= 0 else -1)) if xi else xi
    # the kept bus takes the highest type of its group
    best: dict = {}
    for b0, b1 in m.items():
        best[b1] = max(best.get(b1, ide.get(b1, 1)), ide.get(b0, 1) if ide.get(b0, 1) != 4 else 1)
    kept = []
    for b in buses:
        if b.get("ibus") in m:
            continue
        if b.get("ibus") in best and best[b["ibus"]] in (2, 3) and (b.get("ide") or 1) == 1:
            b.update(ide=best[b["ibus"]])
        kept.append(b)
    buses[:] = kept
    for rec in loads + list(net.get("fixshunt", [])):
        rec["ibus"] = r(rec.get("ibus"))
    for g in gens:
        g["ibus"] = r(g.get("ibus")); g["ireg"] = r(g.get("ireg"))
    for s_ in net.get("swshunt", []):
        s_["ibus"] = r(s_.get("ibus")); s_["swreg"] = r(s_.get("swreg"))
    for t in net.get("transformer", []):
        for f in ("ibus", "jbus", "kbus", "cont1", "cont2", "cont3"):
            if t.get(f):
                t[f] = r(t[f])
    out = []
    loops = 0
    used: set = set()

    def unique(key_base, ckt):
        ckt = str(ckt or "1").strip("'").strip() or "1"
        k = 0
        while (*key_base, ckt) in used:          # merging can give two circuits the same identity
            k += 1
            ckt = f"Z{k}" if k < 10 else f"{k}"[-2:]
        used.add((*key_base, ckt))
        return ckt
    for br in branches:
        if br in zil:
            continue
        br = dict(br, ibus=r(br.get("ibus")), jbus=r(br.get("jbus")))
        if abs(int(br["ibus"])) == abs(int(br["jbus"] or 0)):
            loops += 1
            continue
        br["ckt"] = unique(("br",) + tuple(sorted((abs(int(br["ibus"])), abs(int(br["jbus"]))))), br.get("ckt"))
        out.append(br)
    for t in net.get("transformer", []):
        key = ("xf",) + tuple(sorted(abs(int(t.get(f) or 0)) for f in ("ibus", "jbus", "kbus")))
        t["ckt"] = unique(key, t.get("ckt"))
    # devices moved onto one bus keep distinct IDs
    for kind, rows, f in (("ld", loads, "loadid"), ("gn", gens, "machid"), ("fs", net.get("fixshunt", []), "shntid")):
        for rec in rows:
            rec[f] = unique((kind, abs(int(rec.get("ibus") or 0))), rec.get(f))
    notes = [f"{len(m)} bus(es) joined to others by zero-impedance lines (|Z| <= {thr:g} pu) were merged into them, "
             f"as PSS/E solves them as one bus; {len(zil)} such line(s) removed"
             + (f", and {loops} branch(es) that then joined a bus to itself" if loops else "") + "."]
    net["_merged"] = m
    return out, notes


# ---------------------------------------------------------------- writing
def write_raw33(net: dict, use_equivalents: bool = True) -> tuple[str, list[str]]:
    c = net["caseid"]
    sb = float(c.get("sbase") or 100.0)
    notes: list[str] = []
    out = [f"{c.get('ic', 0) or 0}, {sb:.6g}, 33, {c.get('xfrrat', 0) or 0}, {c.get('nxfrat', 0) or 0}, "
           f"{float(c.get('basfrq') or 60.0):.2f}     / converted from PSS/E version {c.get('rev', 35)} by GridFold AI",
           str(c.get("title1") or "")[:60], str(c.get("title2") or "")[:60]]

    def line(layout, r):
        return ", ".join(_fmt(f, r.get(f), sb) for f in layout)

    def block(name, rows, end):
        for r in rows:
            out.append(line(V33[name], r) if name in V33 else r)
        out.append(f"0 / END OF {end}")

    # loads: net off distributed generation
    loads = []
    netted = 0
    for r in net.get("load", []):
        r = dict(r)
        if (r.get("dgenm") or 0) == 1 and (r.get("dgenp") or r.get("dgenq")):
            r["pl"] = (r.get("pl") or 0) - (r.get("dgenp") or 0)
            r["ql"] = (r.get("ql") or 0) - (r.get("dgenq") or 0)
            netted += 1
        loads.append(r)
    if netted:
        notes.append(f"{netted} load(s) had distributed generation switched on; it was netted off the load.")

    eq_loads, eq_gens, eq_notes, eq_done = equivalents(net) if use_equivalents else ([], [], [], set())
    notes += eq_notes
    # a bus with a new unit becomes a generator bus
    gbus = {g["ibus"] for g in eq_gens}
    buses = [dict(b, ide=2) if b.get("ibus") in gbus and (b.get("ide") or 1) == 1 else b for b in net.get("bus", [])]
    branches = list(net.get("acline", []))
    swd = net.get("sysswd", [])
    for s in swd:
        x = s.get("xpu")
        branches.append(dict(ibus=s.get("ibus"), jbus=s.get("jbus"), ckt=s.get("ckt"), rpu=0.0,
                             xpu=x if x and x > 0 else 1e-4, bpu=0.0, rate1=s.get("rate1"), rate2=s.get("rate2"),
                             rate3=s.get("rate3"), stat=s.get("stat", 1)))
    if swd:
        closed = sum(1 for s in swd if (s.get("stat", 1) or 0) == 1)
        notes.append(f"{len(swd)} switching device(s) ({closed} closed) were modelled as very-low-impedance branches.")
    # PSS/E solves buses joined by a zero-impedance line (|Z| <= THRSHZ) as one bus; do the same,
    # or Newton faces near-singular ties between units that hold different voltages
    thr = float(c.get("thrshz") or 1e-4)
    gens = list(net.get("generator", [])) + eq_gens
    branches, zil_notes = _merge_zil(net, branches, buses, loads + eq_loads, gens, thr)
    notes += zil_notes
    block("bus", buses, "BUS DATA, BEGIN LOAD DATA")
    block("load", loads + eq_loads, "LOAD DATA, BEGIN FIXED SHUNT DATA")
    block("fixshunt", net.get("fixshunt", []), "FIXED SHUNT DATA, BEGIN GENERATOR DATA")
    block("generator", gens, "GENERATOR DATA, BEGIN BRANCH DATA")

    block("acline", branches, "BRANCH DATA, BEGIN TRANSFORMER DATA")

    # With CW = 1 and CZ = 1, PSS/E does not use the winding nominal voltages (NOMV), but ANDES
    # rescales the impedance by them; a NOMV that disagrees with the bus base kV (e.g. 33 kV on a
    # 0.69 kV bus) would multiply the impedance by thousands. Write the bus base kV instead.
    bkv = {b.get("ibus"): float(b.get("baskv") or 0) for b in buses}
    n_nomv = 0
    for t in net.get("transformer", []):
        if int(t.get("cw") or 1) == 1 and int(t.get("cz") or 1) == 1:
            for k, bf in ((1, "ibus"), (2, "jbus"), (3, "kbus")):
                nv = float(t.get(f"nomv{k}") or 0)
                kv = bkv.get(t.get(bf), 0.0)
                if nv and kv and abs(nv - kv) > 0.01 * kv:
                    n_nomv += 1
                    t[f"nomv{k}"] = kv
    if n_nomv:
        notes.append(f"{n_nomv} transformer winding(s) had a nominal voltage (NOMV) different from their bus's base "
                     "kV; with CW = 1 and CZ = 1 PSS/E ignores it, so it was set to the bus base.")
    for t in net.get("transformer", []):
        three = (t.get("kbus") or 0) != 0
        out.append(", ".join(_fmt(f, t.get(f), sb) for f in XF1[:-1]))
        out.append(", ".join(_fmt(f, t.get(f), sb) for f in (XF2 if three else XF2[:3])))
        for k in ((1, 2, 3) if three else (1,)):
            lay = _wdg(k, 3, False)
            vals = []
            for f in lay:
                v = t.get(f)
                if v is None and f.startswith(f"wdg{k}rate"):
                    v = t.get(f.replace(f"wdg{k}", ""))
                vals.append(_fmt(re.sub(r"\d+$", "", f) if not f.startswith("wdg") else f, v, sb))
            out.append(", ".join(vals))
        if not three:
            out.append(f"{_fmt('windv', t.get('windv2'), sb)}, {_fmt('nomv', t.get('nomv2'), sb)}")
    out.append("0 / END OF TRANSFORMER DATA, BEGIN AREA DATA")
    block("area", net.get("area", []), "AREA DATA, BEGIN TWO-TERMINAL DC DATA")
    for b in ("TWO-TERMINAL DC DATA, BEGIN VSC DC LINE DATA", "VSC DC LINE DATA, BEGIN IMPEDANCE CORRECTION DATA",
              "IMPEDANCE CORRECTION DATA, BEGIN MULTI-TERMINAL DC DATA",
              "MULTI-TERMINAL DC DATA, BEGIN MULTI-SECTION LINE DATA", "MULTI-SECTION LINE DATA, BEGIN ZONE DATA"):
        out.append(f"0 / END OF {b}")
    block("zone", net.get("zone", []), "ZONE DATA, BEGIN INTER-AREA TRANSFER DATA")
    block("iatransfer", net.get("iatransfer", []), "INTER-AREA TRANSFER DATA, BEGIN OWNER DATA")
    block("owner", net.get("owner", []), "OWNER DATA, BEGIN FACTS DEVICE DATA")
    out.append("0 / END OF FACTS DEVICE DATA, BEGIN SWITCHED SHUNT DATA")

    off = 0
    for s in net.get("swshunt", []):
        steps = []
        for k in range(1, 9):
            n, b = s.get(f"n{k}"), s.get(f"b{k}")
            if not n or b is None:
                continue
            if s.get(f"s{k}", 1) == 0:
                off += 1
                continue
            steps += [str(n), _fmt("b", float(b), sb)]
        head = [_fmt(f, s.get(f), sb) for f in
                ("ibus", "modsw", "adjm", "stat", "vswhi", "vswlo", "swreg", "rmpct", "rmidnt", "binit")]
        out.append(", ".join(head + (steps or ["0", "0.0"])))
    if off:
        notes.append(f"{off} switched shunt block(s) were switched off and left out.")
    out.append("0 / END OF SWITCHED SHUNT DATA, BEGIN GNE DEVICE DATA")
    out.append("0 / END OF GNE DEVICE DATA")
    out.append("Q")

    for k, what in DROPPED.items():
        n = len(net.get(k, []))
        if not n or k in eq_done:
            continue
        if k in ("twotermdc", "vscdc", "ntermdc"):
            notes.append(f"{n} record(s) of {what} were left out: the engine does not model HVDC yet, so the power "
                         "they carry is missing and flows near their terminals will not match PSS/E.")
        elif k in ("facts", "gne", "indmach"):
            notes.append(f"{n} record(s) of {what} were left out; results near them may differ from PSS/E.")
        else:
            notes.append(f"{n} record(s) of {what} were left out (not needed for the load flow).")
    return "\n".join(out) + "\n", notes


def raw_version(text: str) -> int | None:
    first = next((l for l in text.replace("\r", "").split("\n") if not l.lstrip().startswith("@!")), "")
    t = _tokens(first)
    try:
        return int(_val(t[2])) if len(t) > 2 else None
    except (TypeError, ValueError):
        return None


def convert_file(path: str, out_path: str, use_equivalents: bool = True) -> list[str]:
    """Convert a version 35 .raw or a .rawx file to a version 33 .raw. Returns notes for the user."""
    text = open(path, encoding="latin-1").read()
    if text.lstrip().startswith("{"):
        net = read_rawx(text)
        kind = ".rawx (PSS/E 35 JSON)"
    else:
        net = read_raw35(text)
        kind = f"PSS/E version {net['caseid'].get('rev', 35)} .raw"
    body, notes = write_raw33(net, use_equivalents)
    with open(out_path, "w", encoding="latin-1") as f:
        f.write(body)
    counts = ", ".join(f"{len(net.get(k, []))} {w}" for k, w in
                       (("bus", "buses"), ("acline", "lines"), ("transformer", "transformers"),
                        ("generator", "generators"), ("load", "loads")))
    return [f"Read as {kind} ({counts}) and converted to version 33 for the engine."] + notes
