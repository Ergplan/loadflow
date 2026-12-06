"""
PSS/E version 35 (.raw and .rawx) to version 33 RAW.

ANDES reads RAW versions 32-34. PSS/E 35 and 36 write version 35, either as the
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
- Blocks a version 33 load flow in ANDES ignores anyway (HVDC, VSC, FACTS,
  GNE, induction machines, impedance correction tables, substations) are
  dropped and counted in the notes.
Field lists follow the PSS/E version 33 and 35 formats as implemented in
PowSyBl (powsybl-core psse-model).
"""
from __future__ import annotations

import json
import re

RATES = [f"rate{k}" for k in range(1, 13)]
OWN = ["o1", "f1", "o2", "f2", "o3", "f3", "o4", "f4"]


def _wdg(k: int, n_rates: int, node: bool) -> list[str]:
    f = [f"windv{k}", f"nomv{k}", f"ang{k}"] + [f"wdg{k}rate{j}" for j in range(1, n_rates + 1)]
    f += [f"cod{k}", f"cont{k}"] + ([f"node{k}"] if node else [])
    return f + [f"{x}{k}" for x in ("rma", "rmi", "vma", "vmi", "ntp", "tab", "cr", "cx", "cnxa")]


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
    lines = text.replace("\r", "").split("\n")
    head = _tokens(lines[0])
    net = {"caseid": dict(ic=_val(head[0]), sbase=_val(head[1]) or 100.0, rev=35,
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
        if t and _val(t[0]) is not None and isinstance(_val(t[0]), int) and not lines[i].lstrip().upper().startswith(
                ("GENERAL", "GAUSS", "NEWTON", "ADJUST", "TYSL", "SOLVER", "RATING")):
            break                       # no system-wide block: bus data starts here
        i += 1
    blk = 0
    xf_buf: list[list[str]] = []
    while i < len(lines) and blk < len(ORDER35):
        raw = lines[i]
        i += 1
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
                net.setdefault("transformer", []).append(_xf35(xf_buf))
                xf_buf = []
            continue
        if name in V35:
            net.setdefault(name, []).append(_rec(V35[name], t))
        else:
            net.setdefault(name, []).append({"_raw": raw})
    return net


def _xf35(recs: list[list[str]]) -> dict:
    d = _rec(XF1, recs[0])
    d.update(_rec(XF2, recs[1]))
    three = len(recs) == 5
    d.update(_rec(_wdg(1, 12, True), recs[2]))
    if three:
        d.update(_rec(_wdg(2, 12, True), recs[3]))
        d.update(_rec(_wdg(3, 12, True), recs[4]))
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


# ---------------------------------------------------------------- writing
def write_raw33(net: dict) -> tuple[str, list[str]]:
    c = net["caseid"]
    sb = float(c.get("sbase") or 100.0)
    notes: list[str] = []
    out = [f"{c.get('ic', 0) or 0}, {sb:.6g}, 33, {c.get('xfrrat', 0) or 0}, {c.get('nxfrat', 0) or 0}, "
           f"{float(c.get('basfrq') or 60.0):.2f}     / converted from PSS/E version 35 by GridFold AI",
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

    block("bus", net.get("bus", []), "BUS DATA, BEGIN LOAD DATA")
    block("load", loads, "LOAD DATA, BEGIN FIXED SHUNT DATA")
    block("fixshunt", net.get("fixshunt", []), "FIXED SHUNT DATA, BEGIN GENERATOR DATA")
    block("generator", net.get("generator", []), "GENERATOR DATA, BEGIN BRANCH DATA")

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
    block("acline", branches, "BRANCH DATA, BEGIN TRANSFORMER DATA")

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
        if not n:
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
    t = _tokens(text.split("\n", 1)[0])
    try:
        return int(_val(t[2])) if len(t) > 2 else None
    except (TypeError, ValueError):
        return None


def convert_file(path: str, out_path: str) -> list[str]:
    """Convert a version 35 .raw or a .rawx file to a version 33 .raw. Returns notes for the user."""
    text = open(path, encoding="latin-1").read()
    if text.lstrip().startswith("{"):
        net = read_rawx(text)
        kind = ".rawx (PSS/E 35 JSON)"
    else:
        net = read_raw35(text)
        kind = "PSS/E version 35 .raw"
    body, notes = write_raw33(net)
    with open(out_path, "w", encoding="latin-1") as f:
        f.write(body)
    counts = ", ".join(f"{len(net.get(k, []))} {w}" for k, w in
                       (("bus", "buses"), ("acline", "lines"), ("transformer", "transformers"),
                        ("generator", "generators"), ("load", "loads")))
    return [f"Read as {kind} ({counts}) and converted to version 33 for the engine."] + notes
