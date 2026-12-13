"""
Grid Studio engine: a thin, well-checked layer over ANDES.

Every study rebuilds the power system from a "case spec" (source files +
user modifications). Building takes well under a second for typical cases,
so studies stay independent and repeatable: nothing from one run leaks into
the next.
"""
from __future__ import annotations

import math
import re
import time
import os
import warnings
from typing import Any

import numpy as np

warnings.filterwarnings("ignore")
import andes  # noqa: E402

andes.config_logger(stream_level=50)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("GRIDFOLD_DATA", os.path.join(os.path.expanduser("~"), "gridfold-data"))
CASE_DIR = os.path.join(DATA_DIR, "cases")
os.makedirs(CASE_DIR, exist_ok=True)

# --------------------------------------------------------------------------
# Stock cases shipped with ANDES (benchmarks with published results)
# --------------------------------------------------------------------------
STOCK_CASES: dict[str, dict[str, Any]] = {
    "practice": dict(
        label="Practice grid (14 substations, with machine models)",
        main="ieee14/ieee14_full.xlsx", add=None),
    "ieee14": dict(
        label="IEEE 14-bus (synchronous machines, exciters, governors)",
        main="ieee14/ieee14_full.xlsx", add=None),
    "ieee14_solar": dict(
        label="IEEE 14-bus with a solar plant (WECC REGCA1/REECA1/REPCA1)",
        main="ieee14/ieee14_solar.xlsx", add=None),
    "wscc9": dict(
        label="WSCC 9-bus (Anderson & Fouad)",
        main="wscc9/wscc9.xlsx", add=None),
    "kundur": dict(
        label="Kundur two-area system (PSS/E RAW + DYR)",
        main="kundur/kundur.raw", add="kundur/kundur_full.dyr"),
    "npcc": dict(
        label="NPCC 140-bus (PSS/E RAW + DYR)",
        main="npcc/npcc.raw", add="npcc/npcc_full.dyr"),
    # Real network shipped with GridFold AI (gridfold_engine/cases)
    "nz_si_peak": dict(
        label="New Zealand South Island, peak load (Aug 2020)",
        main="nz_si_peak_2020.raw", add=None, local=True),
}
LOCAL_CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases")

EVENT_MODELS = ("Toggle", "Fault", "Alter")
SYNC_GEN_MODELS = ("GENROU", "GENCLS")
IBR_MODELS = ("REGCA1", "REGCV1", "REGCV2", "REGF1", "REGF2", "REGF3")

DEFAULT_SPEC: dict[str, Any] = {
    "source": {"kind": "stock", "key": "ieee14"},
    "load_scale": 1.0,
    "edits": [],            # [{model, idx, param, value}] value in per unit
    "connection": None,     # see add_connection()
    "pv2pq": True,          # enforce generator reactive limits in load flow
    "limits": {"vmin": 0.95, "vmax": 1.05, "vmin_emerg": 0.90,
               "vmax_emerg": 1.10, "loading": 100.0,
               "default_rating_mva": 0.0},
}


class StudyError(Exception):
    pass


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _f(x, nd=4):
    """JSON-safe rounded float."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, nd)


def _plain(x):
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    return x


def source_paths(spec: dict) -> tuple[str, str | None, str]:
    src = spec["source"]
    if src["kind"] == "stock":
        c = STOCK_CASES.get(src["key"])
        if not c:
            raise StudyError(f"Unknown stock case {src['key']!r}")
        if c.get("local"):
            return (os.path.join(LOCAL_CASES, c["main"]),
                    os.path.join(LOCAL_CASES, c["add"]) if c["add"] else None, c["label"])
        main = andes.get_case(c["main"])
        add = andes.get_case(c["add"]) if c["add"] else None
        return main, add, c["label"]
    if src["kind"] == "case":
        if not re.fullmatch(r"[0-9a-f]{16}", str(src.get("id", ""))):
            raise StudyError("Unknown uploaded case.")
        folder = os.path.join(CASE_DIR, str(src["id"]))
        meta = os.path.join(folder, "meta.json")
        if not os.path.exists(meta):
            raise StudyError("This network file is no longer on the engine. Please upload it again.")
        import json as _json
        m = _json.load(open(meta))
        return (os.path.join(folder, m["main"]),
                os.path.join(folder, m["add"]) if m.get("add") else None, m["name"])
    main = src["main"]
    add = src.get("add")
    if not os.path.exists(main):
        raise StudyError("Uploaded case file is missing; please upload it again.")
    return main, add, src.get("name", os.path.basename(main))


def _fix_nomv33(lines: list[str]) -> int:
    """Version 32/33 files (read directly, not converted): set NOMV to the bus kV where it
    contradicts it on a winding with CW = CZ = 1 (the v34/35 converter does the same)."""
    import re
    try:
        rev = int(float(lines[0].split("/")[0].split(",")[2]))
    except (ValueError, IndexError):
        return 0
    if rev > 33:
        return 0
    kv, i = {}, 3
    while i < len(lines) and not re.match(r"\s*0\s*(/|$)", lines[i]):
        f = lines[i].split(",")
        if len(f) > 2:
            try:
                kv[int(float(f[0]))] = float(f[2])
            except ValueError:
                pass
        i += 1
    a = next((j for j, l in enumerate(lines) if "BEGIN TRANSFORMER DATA" in l.upper()), None)
    if a is None:
        return 0
    n, j = 0, a + 1
    while j < len(lines) and not re.match(r"\s*0\s*(/|$)", lines[j]):
        f = lines[j].split(",")
        try:
            buses = [int(float(f[0])), int(float(f[1])), int(float(f[2]))]
            cw, cz = int(float(f[4])), int(float(f[5]))
        except (ValueError, IndexError):
            return n
        nw = 3 if buses[2] else 2
        if cw == 1 and cz == 1:
            for w in range(nw):
                ln = j + 2 + w
                g = lines[ln].split(",")
                try:
                    nomv, bkv = float(g[1]), kv.get(buses[w], 0.0)
                except (ValueError, IndexError):
                    continue
                if nomv and bkv and abs(nomv - bkv) > 0.01 * bkv:
                    g[1] = f"{bkv:.3f}"
                    lines[ln] = ",".join(g)
                    n += 1
        j += 2 + nw
    return n


def sanitize_raw(path: str) -> list[str]:
    """
    Clean common export defects in PSS/E RAW files in place (the original is
    kept as *.orig). PowerFactory and some PSS/E exports print '********' when a
    number overflows its field, typically ratings of zero-impedance bus ties.
    Those fields are set to 0 (= unrated) and reported back to the user.
    """
    import re
    with open(path, "r", encoding="latin-1") as f:
        lines = f.read().split("\n")
    notes, section = [], "bus"
    fixed = 0
    quotes = 0
    # an apostrophe inside a quoted name ('O'Donnell') ends the name early for every reader
    inner = re.compile(r"'([^',/]*?[A-Za-z])'([A-Za-z][^',]*)'")
    for i, ln in enumerate(lines):
        m = re.search(r"BEGIN (.+?) DATA", ln)
        if ln.strip().startswith("0 /") and m:
            section = m.group(1).lower()
            continue
        if i > 2 and "'" in ln:
            new = inner.sub(lambda mm: f"'{mm.group(1)}`{mm.group(2)}'", ln)
            if new != ln:
                lines[i] = ln = new
                quotes += 1
        if "*" in ln and i > 2:
            fields = ln.split(",")
            hit = [j for j, fv in enumerate(fields) if re.fullmatch(r"\s*\*+\s*", fv)]
            if hit:
                for j in hit:
                    fields[j] = " 0.0"
                lines[i] = ",".join(fields)
                fixed += 1
                if len(notes) < 8:
                    notes.append(f"Line {i + 1} ({section} data, '{fields[0].strip()}–{fields[1].strip() if len(fields) > 1 else ''}'): "
                                 f"{len(hit)} overflowed field(s) '****' set to 0")
    n_nomv = _fix_nomv33(lines)
    if n_nomv:
        notes.append(f"{n_nomv} transformer winding(s) gave a nominal voltage (NOMV) that contradicts the kV of the "
                     f"bus they connect to, with ratios and impedances in per unit (CW = CZ = 1). NOMV was set to the "
                     f"bus kV, as PSS/E reads such data; otherwise the impedance would be scaled by the wrong base.")
    if quotes:
        notes.append(f"{quotes} name(s) contained an apostrophe (such as O'Donnell), which ends a quoted name "
                     f"in a RAW file; it was replaced by ` so the record reads correctly.")
    if fixed or quotes or n_nomv:
        os.replace(path, path + ".orig")
        with open(path, "w", encoding="latin-1") as f:
            f.write("\n".join(lines))
        if fixed:
            notes.insert(0, f"{fixed} record(s) had overflowed numeric fields ('****', usually branch "
                            f"ratings of zero-impedance bus ties). They were set to 0, i.e. unrated.")
    return notes


def build_system(spec: dict, events: list[dict] | None = None,
                 keep_case_events: bool = False):
    """Load the case, apply modifications and events, run setup()."""
    main, add, _ = source_paths(spec)
    kw = dict(setup=False, no_output=True, default_config=True)
    if add:
        kw["addfile"] = add
    try:
        ss = andes.load(main, **kw)
    except Exception as e:  # noqa: BLE001
        raise StudyError(f"Could not read the case file: {e}") from e
    if ss is None:
        raise StudyError("Could not read the case file (unsupported or malformed).")

    # switch off events stored in the case so studies start clean
    if not keep_case_events:
        for m in EVENT_MODELS:
            mdl = ss.models[m]
            if mdl.n:
                mdl.u.v = [0] * mdl.n

    # ANDES turns PQ loads into constant impedance below 0.8 pu; voltage-stability
    # studies need them held at constant power, as PSS/E does with PQBRAK lowered
    if spec.get("const_power") and ss.PQ.n:
        # (the limiter took the pq2z flag when the model was built, so lower its threshold)
        ss.PQ.vmin.v = [0.05] * ss.PQ.n

    # load scaling (constant-power loads)
    k = float(spec.get("load_scale", 1.0) or 1.0)
    if ss.PQ.n and k != 1.0:
        live = [float(u) > 0 for u in ss.PQ.u.v]
        delta = (1.0 - k) * sum(p for p, on in zip(ss.PQ.p0.v, live) if on)
        ss.PQ.p0.v = [v * k for v in ss.PQ.p0.v]
        ss.PQ.q0.v = [v * k for v in ss.PQ.q0.v]
        # scale the generators that are producing in proportion, so the slack does not
        # absorb the whole change (a 40% load drop on a large grid would not solve otherwise)
        if spec.get("scale_gen", True) and ss.PV.n:
            gp = [float(p) if float(u) > 0 and float(p) > 0 else 0.0 for p, u in zip(ss.PV.p0.v, ss.PV.u.v)]
            tot = sum(gp)
            if tot > 1e-6:
                f = max(0.0, (tot - delta) / tot)
                pmax = list(ss.PV.pmax.v)
                ss.PV.p0.v = [(min(p * f, pm) if pm > 0 and f > 1 else p * f) if g > 0 else p
                              for p, g, pm in zip(ss.PV.p0.v, gp, pmax)]

    # element edits
    for ed in spec.get("edits", []):
        mdl = ss.models.get(ed["model"])
        if mdl is None or ed["param"] not in mdl.params:
            continue
        try:
            uid = mdl.idx2uid(_coerce_idx(mdl, ed["idx"]))
        except Exception:  # noqa: BLE001
            continue
        vals = list(mdl.params[ed["param"]].v)
        vals[uid] = float(ed["value"])
        mdl.params[ed["param"]].v = vals

    probe = spec.get("probe")
    if probe:   # fictitious synchronous condenser for QV curves
        uid = ss.Bus.idx2uid(_bus_idx(ss, probe["bus"]))
        ss.add("PV", dict(idx="PV_probe", name="QV probe", bus=ss.Bus.idx.v[uid], Vn=ss.Bus.Vn.v[uid],
                          Sn=ss.config.mva, p0=0.0, q0=0.0, v0=float(probe["v"]), qmax=99.0, qmin=-99.0,
                          pmax=1e-4, pmin=-1e-4))

    # a flat start is a load-flow option; other studies (N-1, faults, curves) start from the case
    # voltages, as PSS/E's ACCC starts from the base solution
    if (spec.get("solver") or {}).get("flat_start") and spec.get("_flat_ok"):
        ss._case_va = (list(ss.Bus.v0.v), list(ss.Bus.a0.v))      # to fall back to if the flat start fails
        _set(ss.Bus.v0, [1.0] * ss.Bus.n)
        _set(ss.Bus.a0, [0.0] * ss.Bus.n)

    conn = spec.get("connection")
    if conn and conn.get("enabled"):
        add_connection(ss, conn)

    tnotes = (fix_three_winding_taps(ss, main) + fix_two_winding_windv2(ss, main) + fix_line_shunts(ss, main)) \
        if str(main).lower().endswith(".raw") else []
    ss._topology_notes = tnotes + fixed_q_units_to_loads(ss) + deenergise_islands(ss)

    for i, ev in enumerate(events or []):
        add_event(ss, ev, i)

    try:
        ok = ss.setup()
    except Exception as e:  # noqa: BLE001
        raise StudyError(f"Case setup failed: {e}") from e
    if ok is False:
        raise StudyError("Case setup failed: check the data for missing or inconsistent devices.")
    return ss


def _coerce_idx(mdl, idx):
    """Match the type of idx used by the model (ints vs strings)."""
    for e in mdl.idx.v:
        if str(e) == str(idx):
            return e
    return idx


def _bus_idx(ss, bus):
    return _coerce_idx(ss.Bus, bus)


def fix_three_winding_taps(ss, raw_path: str) -> list[str]:
    """
    ANDES 2.0 takes WINDV of three-winding transformers as a per-unit ratio on
    the bus base whatever the winding code CW. For CW=2 (kV) and CW=3 (pu of
    NOMV) that gives wrong ratios, e.g. a 114 kV winding on a 110 kV bus is
    off by 3.6%. Recompute each winding's tap from the RAW record.
    """
    try:
        with open(raw_path, "r", encoding="latin-1") as f:
            lines = f.read().split("\n")
        a = next(i for i, l in enumerate(lines) if "BEGIN TRANSFORMER DATA" in l.upper())
        b = next(i for i, l in enumerate(lines) if "END OF TRANSFORMER DATA" in l.upper())
    except (OSError, StopIteration):
        return []
    bus_vn = {str(i): float(v) for i, v in zip(ss.Bus.idx.v, ss.Bus.Vn.v)}
    name2idx = {str(n).strip(): i for i, n in zip(ss.Bus.idx.v, ss.Bus.name.v)}
    line_of = {}
    for j in range(ss.Line.n):
        line_of[(str(ss.Line.bus1.v[j]), str(ss.Line.bus2.v[j]))] = j
    taps = list(ss.Line.tap.v)
    lu = list(ss.Line.u.v)
    n_off = 0
    fixed, i = 0, a + 1
    while i < b:
        f0 = lines[i].split(",")
        try:
            I, J, K, cw = (int(float(f0[0])), int(float(f0[1])), int(float(f0[2])), int(float(f0[4])))
        except (ValueError, IndexError):
            i += 1
            continue
        if K == 0:
            i += 4
            continue
        star = name2idx.get(f"{I}_{J}_{K}")
        # STAT: 0 all windings out, 1 in, 2 winding 2 out, 3 winding 3 out, 4 winding 1 out
        try:
            stat = int(float(f0[11]))
        except (ValueError, IndexError):
            stat = 1
        if star is not None and stat != 1:
            out_w = {0: (0, 1, 2), 2: (1,), 3: (2,), 4: (0,)}.get(stat, ())
            for w in out_w:
                j = line_of.get((str((I, J, K)[w]), str(star)))
                if j is not None and float(lu[j]) > 0:
                    lu[j] = 0
                    n_off += 1
        if star is not None and cw in (2, 3):
            for w, bus in enumerate((I, J, K)):
                rec = lines[i + 2 + w].split(",")
                windv, nomv = float(rec[0]), float(rec[1])
                vb = bus_vn.get(str(bus), 0.0)
                j = line_of.get((str(bus), str(star)))
                if j is None or vb <= 0:
                    continue
                if cw == 2:
                    t = windv / vb if windv else 1.0
                else:
                    t = (windv or 1.0) * ((nomv or vb) / vb)
                if abs(t - taps[j]) > 1e-6:
                    taps[j] = t
                    fixed += 1
        i += 5
    notes = []
    if n_off:
        ss.Line.u.v = lu
        notes.append(f"Switched off {n_off} three-winding transformer winding(s) marked out of "
                     "service (STAT) in the RAW file.")
    if not fixed:
        return notes
    ss.Line.tap.v = taps
    return notes + [f"Corrected the turns ratio of {fixed} three-winding transformer winding(s) "
            "(RAW winding code CW=2/3 with a winding nominal voltage different from the bus kV)."]


def fix_line_shunts(ss, raw_path: str) -> list[str]:
    """ANDES 2.0 reads no line-end shunts (GI, BI, GJ, BJ) from RAW branch records, so
    line reactors on long EHV lines go missing and voltages rise. Put them back, as shunt
    devices at each end that switch with their line: ANDES's own line-end parameters cannot
    be used, as its line equations apply the from-end shunt at both ends (a reactor at the
    to-end only would vanish, one at the from-end would count twice)."""
    try:
        with open(raw_path, "r", encoding="latin-1") as f:
            lines = f.read().split("\n")
        head = lines[0].split("/")[0].split(",")
        rev = int(float(head[2])) if len(head) > 2 else 33
        a = next(i for i, l in enumerate(lines) if "END OF GENERATOR DATA" in l.upper())
        b = next(i for i, l in enumerate(lines) if "END OF BRANCH DATA" in l.upper())
    except (OSError, StopIteration, ValueError):
        return []
    if rev >= 34:
        return []                      # converted to version 33 before this point
    by_pair: dict = {}
    for j in range(ss.Line.n):
        by_pair.setdefault((str(ss.Line.bus1.v[j]), str(ss.Line.bus2.v[j])), []).append(j)
    used: dict = {}
    n = 0
    mva = float(ss.config.mva)
    vn = {str(b): float(v) for b, v in zip(ss.Bus.idx.v, ss.Bus.Vn.v)}
    ss._line_shunts = {}
    for l in lines[a + 1:b]:
        t = l.split("/")[0].split(",")
        if len(t) < 13:
            continue
        try:
            I, J = str(int(float(t[0]))), str(abs(int(float(t[1]))))
            gi, bi, gj, bj = (float(t[k]) for k in (9, 10, 11, 12))
        except ValueError:
            continue
        key = (I, J)
        k = used.get(key, 0)
        used[key] = k + 1
        c = by_pair.get(key, [])
        if k >= len(c) or not (gi or bi or gj or bj):
            continue
        j = c[k]
        lid = ss.Line.idx.v[j]
        made = []
        for end, (g, b) in enumerate(((gi, bi), (gj, bj))):
            if not (g or b):
                continue
            bus = ss.Line.bus1.v[j] if end == 0 else ss.Line.bus2.v[j]
            sid = f"LS_{lid}_{end + 1}"
            ss.add("Shunt", dict(idx=sid, name=f"Line shunt {lid} end {end + 1}", bus=bus, Sn=mva,
                                 Vn=vn.get(str(bus), 1.0), g=g, b=b, u=float(ss.Line.u.v[j])))
            made.append(sid)
        ss._line_shunts[lid] = made
        n += 1
    if not n:
        return []
    return [f"Added the line-end shunts (line reactors) of {n} branch(es), which the reader leaves out; "
            f"they switch with their line."]


def fix_two_winding_windv2(ss, raw_path: str) -> list[str]:
    """ANDES 2.0 leaves out WINDV2 for two-winding transformers with CW=1 or 3
    (it uses it only for CW=2). Divide it back in where it is not 1."""
    try:
        with open(raw_path, "r", encoding="latin-1") as f:
            lines = f.read().split("\n")
        a = next(i for i, l in enumerate(lines) if "BEGIN TRANSFORMER DATA" in l.upper())
        b = next(i for i, l in enumerate(lines) if "END OF TRANSFORMER DATA" in l.upper())
    except (OSError, StopIteration):
        return []
    by_pair: dict = {}
    for j in range(ss.Line.n):
        by_pair.setdefault((str(ss.Line.bus1.v[j]), str(ss.Line.bus2.v[j])), []).append(j)
    used: dict = {}
    taps = list(ss.Line.tap.v)
    fixed, i = 0, a + 1
    while i < b:
        f0 = lines[i].split(",")
        try:
            I, J, K, cw = int(float(f0[0])), int(float(f0[1])), int(float(f0[2])), int(float(f0[4]))
        except (ValueError, IndexError):
            i += 1
            continue
        if K != 0:
            i += 5
            continue
        key = (str(I), str(J))
        n = used.get(key, 0)
        used[key] = n + 1
        try:
            w2 = float(lines[i + 3].split(",")[0])
        except (ValueError, IndexError):
            w2 = 1.0
        i += 4
        cands = by_pair.get(key, [])
        if cw in (1, 3) and w2 not in (0.0, 1.0) and n < len(cands):
            taps[cands[n]] = taps[cands[n]] / w2
            fixed += 1
    if not fixed:
        return []
    ss.Line.tap.v = taps
    return [f"Corrected the turns ratio of {fixed} two-winding transformer(s) whose winding-2 ratio (WINDV2) is not 1."]


def fixed_q_units_to_loads(ss) -> list[str]:
    """
    A PSS/E generator with QT == QB cannot regulate voltage: it injects fixed P
    and Q (HVDC converter equivalents, fixed-Q units). Model it as a negative
    constant-power load, which is what PSS/E effectively does.
    """
    if not ss.PV.n:
        return []
    u = list(ss.PV.u.v)
    conv = []
    for k in range(ss.PV.n):
        if float(u[k]) > 0 and abs(float(ss.PV.qmax.v[k]) - float(ss.PV.qmin.v[k])) < 1e-5:
            u[k] = 0
            ss.add("PQ", dict(idx=f"PQ_fixq_{ss.PV.idx.v[k]}", name=f"FixQ {ss.PV.idx.v[k]}",
                              bus=ss.PV.bus.v[k], Vn=ss.PV.Vn.v[k],
                              p0=-float(ss.PV.p0.v[k]), q0=-float(ss.PV.qmax.v[k])))
            conv.append(str(ss.PV.idx.v[k]))
    if not conv:
        return []
    ss.PV.u.v = u
    off = set(conv)
    for m in SYNC_GEN_MODELS + IBR_MODELS:
        mdl = ss.models.get(m)
        if mdl is not None and mdl.n and "gen" in mdl.params:
            uu = list(mdl.u.v)
            for j in range(mdl.n):
                if str(mdl.gen.v[j]) in off:
                    uu[j] = 0
            mdl.u.v = uu
    return [f"{len(conv)} generator(s) with fixed reactive output (QT = QB) were modelled as fixed "
            f"P/Q injections, as PSS/E treats them: units {', '.join(conv[:10])}"
            + (" …" if len(conv) > 10 else "") + "."]


def deenergise_islands(ss) -> list[str]:
    """
    Switch off every bus that has no in-service path to the slack bus
    (PSS/E type-4 buses, stations isolated by open breakers, out-of-service
    feeders), together with the devices on them. Real exported cases nearly
    always contain some; left energised they make the Jacobian singular.
    Runs before setup(), so it works on the raw parameter lists.
    """
    nb = ss.Bus.n
    if not nb or not ss.Slack.n:
        return []
    pos = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
    parent = list(range(nb))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    busu = [float(u) for u in ss.Bus.u.v]
    for k in range(ss.Line.n):
        if float(ss.Line.u.v[k]) > 0:
            a, b = pos.get(str(ss.Line.bus1.v[k])), pos.get(str(ss.Line.bus2.v[k]))
            if a is not None and b is not None and busu[a] > 0 and busu[b] > 0:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb
    live_roots = {find(pos[str(b)]) for b, u in zip(ss.Slack.bus.v, ss.Slack.u.v)
                  if float(u) > 0 and str(b) in pos}
    dead = [k for k in range(nb) if find(k) not in live_roots or busu[k] <= 0]
    if not dead:
        return []
    dead_ids = {str(ss.Bus.idx.v[k]) for k in dead}
    u = list(ss.Bus.u.v)
    for k in dead:
        u[k] = 0
    ss.Bus.u.v = u
    off = {}
    for m in ("PQ", "PV", "Shunt", "Line") + tuple(
            n for n in ss.models if n not in ("Bus", "Slack", "Line", "PQ", "PV", "Shunt")):
        mdl = ss.models[m]
        if not mdl.n or m in EVENT_MODELS:
            continue
        cols = [c for c in ("bus", "bus1", "bus2") if c in mdl.params]
        if not cols:
            continue
        uu = list(mdl.u.v)
        n_off = 0
        for k in range(mdl.n):
            if float(uu[k]) > 0 and any(len(mdl.params[c].v) == mdl.n and str(mdl.params[c].v[k]) in dead_ids
                                        for c in cols):
                uu[k] = 0
                n_off += 1
        if n_off:
            mdl.u.v = uu
            off[m] = n_off
    # dynamic models of generators that are now off
    pv_off = {str(i) for i, uu in zip(ss.PV.idx.v, ss.PV.u.v) if float(uu) <= 0}
    for m in SYNC_GEN_MODELS + IBR_MODELS:
        mdl = ss.models.get(m)
        if mdl is not None and mdl.n and "gen" in mdl.params:
            uu = list(mdl.u.v)
            for k in range(mdl.n):
                if str(mdl.gen.v[k]) in pv_off:
                    uu[k] = 0
            mdl.u.v = uu
    names = [f"{ss.Bus.idx.v[k]} {str(ss.Bus.name.v[k]).strip()}" for k in dead[:12]]
    detail = ", ".join(f"{v} {k}" for k, v in off.items())
    return [f"{len(dead)} bus(es) have no in-service path to the slack bus and were de-energised "
            f"(isolated, open-breaker or out-of-service parts of the case): "
            + "; ".join(names) + (" …" if len(dead) > 12 else "")
            + (f". Devices switched off with them: {detail}." if detail else ".")]


def add_connection(ss, c: dict):
    """
    Add a new connection (the thing being studied) at a point of
    interconnection (POI):

      POI bus --[ new line ]-- NEW bus -- load  (kind = "load")
                                        -- inverter plant, e.g. solar or BESS
                                           (kind = "ibr"; WECC REGCA1/REECA1/REPCA1)
    Line impedance is given in per unit on the system MVA base.
    """
    mva = ss.config.mva
    poi = _bus_idx(ss, c["poi_bus"])
    puid = ss.Bus.idx2uid(poi)
    vn = ss.Bus.Vn.v[puid]
    area = ss.Bus.area.v[puid] if ss.Area.n else None
    # bus numbers are usually integers, but ANDES names 3-winding transformer midpoints 'Bus_303'
    nums = [int(i) for i in ss.Bus.idx.v if isinstance(i, (int, np.integer))]
    newbus = (max(nums) + 1) if nums else "BUS_CONN"
    v0 = float(c.get("v_set", 1.0))
    bus_data = dict(idx=newbus, name=(c.get("name") or "New connection")[:24],
                    Vn=vn, v0=v0, a0=ss.Bus.a0.v[puid])
    if area is not None:
        bus_data["area"] = area
    ss.add("Bus", bus_data)
    ss._conn_bus = newbus
    ss.add("Line", dict(idx="Line_conn", name="Connection line", bus1=poi, bus2=newbus,
                        Vn1=vn, Vn2=vn, Sn=mva,
                        r=float(c.get("r", 0.002)), x=float(c.get("x", 0.02)),
                        b=float(c.get("b", 0.0)),
                        rate_a=float(c.get("rating_mva", 0) or 0)))
    P = float(c.get("p_mw", 0)) / mva
    Q = float(c.get("q_mvar", 0)) / mva
    # Redispatch: the new MW is balanced by the existing generators in proportion to
    # their output (bounded by their limits), as in a connection study, instead of
    # loading it all onto the slack machine.
    if c.get("redispatch", False) and ss.PV.n and abs(P) > 0:
        delta = P if c.get("kind", "load") != "load" else -P   # MW the others must give up
        p0 = list(ss.PV.p0.v)
        on = [k for k in range(ss.PV.n) if float(ss.PV.u.v[k]) > 0 and float(p0[k]) > 0]
        tot = sum(float(p0[k]) for k in on)
        if tot > 0:
            for k in on:
                share = float(p0[k]) / tot * delta
                lo = max(float(ss.PV.pmin.v[k]), 0.0)
                hi = float(ss.PV.pmax.v[k]) if float(ss.PV.pmax.v[k]) > 0 else float(p0[k]) * 1.5
                p0[k] = min(max(float(p0[k]) - share, lo), max(hi, float(p0[k])))
            ss.PV.p0.v = p0
            ss._redispatch_note = ("The new connection's output is balanced by the existing generators in "
                                   "proportion to their output; the reference (slack) machine takes the rest.")
    if c.get("kind", "load") == "load":
        ss.add("PQ", dict(idx="PQ_conn", name="New load", bus=newbus, Vn=vn,
                          p0=P, q0=Q))
    else:
        s_mva = float(c.get("s_mva") or max(abs(c.get("p_mw", 0)) * 1.1, 1.0))
        qmax = float(c.get("qmax_mvar", 0.33 * s_mva)) / mva
        qmin = float(c.get("qmin_mvar", -0.33 * s_mva)) / mva
        ss.add("PV", dict(idx="PV_conn", name="New plant", bus=newbus, Vn=vn,
                          Sn=s_mva, p0=P, q0=0, v0=v0, qmax=qmax, qmin=qmin,
                          pmax=max(P, 0) * 1.2 + 1e-3, pmin=min(P, 0) * 1.2 - 1e-3))
        imax = float(c.get("imax", 1.3))
        # WECC generic inverter plant; parameters follow the ANDES stock solar case
        ss.add("REGCA1", dict(idx="REGCA1_conn", bus=newbus, gen="PV_conn", Sn=s_mva,
                              Tg=0.1, Rrpwr=999, Brkpt=0.8, Zerox=0.5, Lvplsw=1,
                              Lvpl1=1, Volim=1.2, Lvpnt1=1, Lvpnt0=0.4, Iolim=-imax,
                              Tfltr=0.1, Khv=0.7, Iqrmax=999, Iqrmin=-999, Accel=0))
        ss.add("REECA1", dict(idx="REECA1_conn", reg="REGCA1_conn",
                              PFFLAG=0, VFLAG=0, QFLAG=0, PFLAG=0, PQFLAG=0,
                              Vdip=0.8, Vup=1.1, Trv=0.02, dbd1=-0.02, dbd2=0.02,
                              Kqv=20, Vref0=v0, Vref1=v0, Imax=imax,
                              Tp=0.02, Tiq=0.02, Tpord=0.02,
                              # voltage-dependent current limits held flat at Imax
                              Vq1=0.2, Iq1=imax, Vq2=0.4, Iq2=imax, Vq3=0.8, Iq3=imax,
                              Vq4=1.0, Iq4=imax, Vp1=0.2, Ip1=imax, Vp2=0.4, Ip2=imax,
                              Vp3=0.8, Ip3=imax, Vp4=1.0, Ip4=imax))
        ss.add("REPCA1", dict(idx="REPCA1_conn", ree="REECA1_conn", line="Line_conn",
                              VCFlag=1, RefFlag=1, Fflag=int(c.get("freq_response", 0))))


def add_event(ss, ev: dict, i: int):
    t = float(ev.get("t", 1.0))
    kind = ev.get("type")
    if kind == "fault":
        ss.add("Fault", dict(idx=f"Fault_ev{i}", bus=_bus_idx(ss, ev["bus"]),
                             tf=t, tc=t + float(ev.get("duration", 0.1)),
                             rf=float(ev.get("rf", 0.0)),
                             xf=float(ev.get("xf", 1e-4))))
        if ev.get("trip_line"):
            ss.add("Toggle", dict(idx=f"Tog_ev{i}", model="Line",
                                  dev=_coerce_idx(ss.Line, ev["trip_line"]),
                                  t=t + float(ev.get("duration", 0.1))))
    elif kind == "trip_line":
        ss.add("Toggle", dict(idx=f"Tog_ev{i}", model="Line",
                              dev=_coerce_idx(ss.Line, ev["line"]), t=t))
    elif kind == "trip_gen":
        model, dev = _find_dyn_gen(ss, ev["gen"])
        ss.add("Toggle", dict(idx=f"Tog_ev{i}", model=model, dev=dev, t=t))
        # take the machine's controls (exciter, governor, stabiliser) out with it
        ctrls = []
        for name, mdl in ss.models.items():
            if mdl.n and "syn" in mdl.params and name not in EVENT_MODELS:
                for j, s_ in enumerate(mdl.syn.v):
                    if str(s_) == str(dev):
                        ctrls.append((name, mdl.idx.v[j]))
        avrs = {str(d) for _, d in ctrls}
        for name, mdl in ss.models.items():
            if mdl.n and "avr" in mdl.params and name not in EVENT_MODELS:
                for j, a_ in enumerate(mdl.avr.v):
                    if str(a_) in avrs:
                        ctrls.append((name, mdl.idx.v[j]))
        for j, (name, d) in enumerate(ctrls):
            ss.add("Toggle", dict(idx=f"Tog_ev{i}_{j}", model=name, dev=d, t=t))
    elif kind == "load_step":
        # step change in a constant-power load (applied with Alter on p0/q0)
        pq = _coerce_idx(ss.PQ, ev["load"])
        uid = ss.PQ.idx2uid(pq)
        k = 1 + float(ev.get("percent", 10)) / 100.0
        ss.add("Alter", dict(idx=f"Alt_evp{i}", t=t, model="PQ", dev=pq,
                             src="Ppf", attr="v", method="*", amount=k))
        ss.add("Alter", dict(idx=f"Alt_evq{i}", t=t, model="PQ", dev=pq,
                             src="Qpf", attr="v", method="*", amount=k))
        _ = uid
    else:
        raise StudyError(f"Unknown event type {kind!r}")


def _find_dyn_gen(ss, gen):
    """gen may be a dynamic model idx (e.g. GENROU_2) or a static gen idx."""
    for m in SYNC_GEN_MODELS + IBR_MODELS:
        mdl = ss.models.get(m)
        if mdl is not None and mdl.n:
            if str(gen) in map(str, mdl.idx.v):
                return m, _coerce_idx(mdl, gen)
            if "gen" in mdl.params and str(gen) in map(str, mdl.gen.v):
                j = list(map(str, mdl.gen.v)).index(str(gen))
                return m, mdl.idx.v[j]
    # no dynamic model: trip the static generator itself
    for m in ("PV", "Slack"):
        mdl = ss.models[m]
        if str(gen) in map(str, mdl.idx.v):
            return m, _coerce_idx(mdl, gen)
    raise StudyError(f"Generator {gen!r} not found")


# --------------------------------------------------------------------------
# Case description (for the network view and pickers)
# --------------------------------------------------------------------------
def describe(spec: dict) -> dict:
    ss = build_system(spec)
    mva = ss.config.mva
    _, _, label = source_paths(spec)
    buses = [dict(idx=_plain(i), name=str(n), Vn=_f(vn, 2), area=_plain(a))
             for i, n, vn, a in zip(ss.Bus.idx.v, ss.Bus.name.v, ss.Bus.Vn.v, ss.Bus.area.v)]
    lines = []
    for k in range(ss.Line.n):
        lines.append(dict(idx=_plain(ss.Line.idx.v[k]), name=str(ss.Line.name.v[k]),
                          bus1=_plain(ss.Line.bus1.v[k]), bus2=_plain(ss.Line.bus2.v[k]),
                          r=_f(ss.Line.r.v[k], 5), x=_f(ss.Line.x.v[k], 5),
                          b=_f(ss.Line.b.v[k], 5),
                          trafo=bool(bool(ss.Line.trans.v[k]) or abs(ss.Line.tap.v[k] - 1) > 1e-6
                                     or abs(ss.Line.Vn1.v[k] - ss.Line.Vn2.v[k]) > 1e-3),
                          rate=_f(ss.Line.rate_a.v[k], 1),
                          u=int(ss.Line.u.v[k])))
    gens = []
    for m in ("Slack", "PV"):
        mdl = ss.models[m]
        for k in range(mdl.n):
            gens.append(dict(idx=_plain(mdl.idx.v[k]), name=str(mdl.name.v[k]), type=m,
                             bus=_plain(mdl.bus.v[k]), p_mw=_f(mdl.p0.v[k] * mva, 2),
                             v_set=_f(mdl.v0.v[k], 4),
                             qmax=_f(mdl.qmax.v[k] * mva, 2), qmin=_f(mdl.qmin.v[k] * mva, 2),
                             dyn=_dyn_of(ss, mdl.idx.v[k])))
    loads = [dict(idx=_plain(ss.PQ.idx.v[k]), name=str(ss.PQ.name.v[k]),
                  bus=_plain(ss.PQ.bus.v[k]),
                  p_mw=_f(ss.PQ.p0.v[k] * mva, 2), q_mvar=_f(ss.PQ.q0.v[k] * mva, 2))
             for k in range(ss.PQ.n)]
    dyn = {m: int(v.n) for m, v in ss.models.items()
           if v.n and m not in ("Bus", "PQ", "PV", "Slack", "Line", "Area", "Shunt")
           and m not in EVENT_MODELS}
    return dict(label=label, mva=mva, freq=ss.config.freq, buses=buses, lines=lines,
                conn_bus=_plain(getattr(ss, "_conn_bus", None)),
                gens=gens, loads=loads, dynamic_models=dyn,
                counts=dict(buses=ss.Bus.n, lines=ss.Line.n, gens=ss.PV.n + ss.Slack.n,
                            loads=ss.PQ.n, shunts=ss.Shunt.n),
                # the network's own machine models (the new plant's inverter models don't count)
                has_dynamics=any(ss.models[m].n for m in SYNC_GEN_MODELS) or any(
                    any(not str(i).endswith("_conn") for i in ss.models[m].idx.v)
                    for m in IBR_MODELS if ss.models.get(m) is not None and ss.models[m].n),
                topology_notes=getattr(ss, "_topology_notes", []))


def _dyn_of(ss, static_idx):
    for m in SYNC_GEN_MODELS + IBR_MODELS:
        mdl = ss.models.get(m)
        if mdl is not None and mdl.n and str(static_idx) in map(str, mdl.gen.v):
            j = list(map(str, mdl.gen.v)).index(str(static_idx))
            return dict(model=m, idx=_plain(mdl.idx.v[j]))
    return None


# --------------------------------------------------------------------------
# Load flow
# --------------------------------------------------------------------------
def _read_raw_gen_regulation(path: str) -> list[tuple[int, int, float]]:
    """(terminal bus, regulated bus IREG, RMPCT) for each generator record, in file order."""
    out = []
    try:
        with open(path, "r", encoding="latin-1") as f:
            lines = f.read().split("\n")
        a = next(i for i, l in enumerate(lines) if "BEGIN GENERATOR DATA" in l.upper())
        b = next(i for i, l in enumerate(lines) if "END OF GENERATOR DATA" in l.upper())
        for ln in lines[a + 1:b]:
            f_ = ln.split(",")
            if len(f_) > 7:
                try:
                    rm = float(f_[15]) if len(f_) > 15 else 100.0
                except ValueError:
                    rm = 100.0
                out.append((int(float(f_[0])), int(float(f_[7])), rm if rm > 0 else 100.0))
    except Exception:  # noqa: BLE001
        return []
    return out


def _setup_regulation(ss, spec):
    """Map each PV unit to the bus whose voltage it regulates (PSS/E IREG)."""
    ss._reg_bus = {}
    ss._rmpct = {}
    # every source kind (built-in, uploaded case, file): the RAW file holds IREG
    try:
        main, _, _ = source_paths(spec)
    except StudyError:
        main = None
    if not main or not str(main).lower().endswith(".raw"):
        return
    recs = _read_raw_gen_regulation(main)
    if not recs:
        return
    bus_uid = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
    n_remote = 0
    for k in range(ss.PV.n):
        try:
            term, ireg, rm = recs[int(ss.PV.idx.v[k]) - 1]
        except (ValueError, IndexError):
            continue
        if str(term) != str(ss.PV.bus.v[k]):
            continue  # mapping not trustworthy for this unit
        ss._rmpct[k] = rm
        if ireg not in (0, term) and str(ireg) in bus_uid and ss.Bus.u.v[bus_uid[str(ireg)]] > 0:
            ss._reg_bus[k] = bus_uid[str(ireg)]
            n_remote += 1
    ss._n_remote = n_remote


def _set(param, values):
    """Set a parameter's values: in place once ANDES has set the system up (it keeps references
    to the arrays), as a plain list before that."""
    if isinstance(param.v, np.ndarray):
        param.v[:] = np.asarray(values, dtype=float)
    else:
        param.v = [float(x) for x in values]


def _flat_trial(ss, spec):
    """Try the flat start on a separate copy of the system, so a diverging attempt
    (which can leave loads switched to constant impedance) does not touch `ss`.
    Converged: start `ss` from that solution. Failed: start from the stored
    voltages, as PSS/E users then would, and record it."""
    case_va, ss._case_va = ss._case_va, None
    trial = build_system({**spec, "_flat_ok": True, "solver": {**(spec.get("solver") or {}), "flat_start": True}})
    trial._case_va = None
    _dc_angles(trial, spec)
    trial.PFlow.config.max_iter = ss.PFlow.config.max_iter
    trial.PFlow.run()
    ss._dc_start = True
    ss._topology_notes = list(getattr(ss, "_topology_notes", [])) + ["Flat start: voltages 1 pu, angles from a DC load flow."]
    if trial.PFlow.converged:
        _set(ss.Bus.v0, trial.Bus.v.v)
        _set(ss.Bus.a0, trial.Bus.a.v)
    else:
        ss._flat_failed = int(trial.PFlow.niter or 0)
        _set(ss.Bus.v0, case_va[0])
        _set(ss.Bus.a0, case_va[1])


def _dc_angles(ss, spec):
    """Flat start the way large cases need it: 1 pu voltages, angles from a DC load flow.
    Newton from zero angles often fails on a long, heavily loaded network."""
    ss._dc_start = True
    try:
        from .linear import _Net
        net = _Net({**spec, "solver": {**(spec.get("solver") or {}), "flat_start": False}})
        th = net.solve(net.P)
    except Exception:  # noqa: BLE001 - fall back to zero angles
        return
    pos = {b: k for k, b in enumerate(net.bus_ids)}
    a0 = list(ss.Bus.a0.v)
    for k, b in enumerate(ss.Bus.idx.v):
        j = pos.get(str(b))
        if j is not None:
            a0[k] = float(th[j])
    _set(ss.Bus.a0, a0)
    _set(ss.Bus.v0, [1.0] * ss.Bus.n)


def _damped_newton(ss, max_iter: int = 80, dv_max: float = 0.1, da_max: float = 0.35, init: bool = True) -> bool:
    """Newton-Raphson with each step limited (voltage magnitudes by dv_max pu, angles by
    da_max rad), as PSS/E's non-divergent option does. Used when the plain solve fails,
    typically on a large case whose stored voltages are not a solution of its data."""
    import numpy as np
    from andes.shared import sparse
    pf, dae = ss.PFlow, ss.dae
    if init:
        pf.init()
    else:                                   # carry on from the current solution (set points changed)
        pf.converged = False
        pf.niter = 0
        pf.mis = [1]
        ss.vars_to_models()
    iv, ia = np.array(ss.Bus.v.a, dtype=int), np.array(ss.Bus.a.a, dtype=int)
    pf.fg_update()
    best = None
    while True:
        f2 = float(np.dot(dae.f, dae.f) + np.dot(dae.g, dae.g))
        mis = pf._max_mis()
        if pf.niter == 0:
            pf.mis[0] = mis
        else:
            pf.mis.append(mis)
        if mis < pf.config.tol:
            pf.converged = True
            ss.vars_to_models()
            break
        if pf.niter >= max_iter or not np.isfinite(mis):
            break
        ss.j_update(pf.models)
        pf.solver.worker.new_A = True
        pf.res[:dae.n] = -dae.f[:]
        pf.res[dae.n:] = -dae.g[:]
        pf.A = sparse([[dae.fx, dae.gx], [dae.fy, dae.gy]])
        inc = pf.solver.solve(pf.A, pf.res)
        ix, iy = np.ravel(inc[:dae.n]), np.ravel(inc[dae.n:])
        # clip each bus's step (PSS/E DVLIM style), so one ill-conditioned pocket neither
        # throws its own voltages to a collapsed solution nor freezes the rest of the network
        if len(iv):
            iy[iv] = np.clip(iy[iv], -dv_max, dv_max)
        if len(ia):
            iy[ia] = np.clip(iy[ia], -da_max, da_max)
        x0, y0 = dae.x.copy(), dae.y.copy()
        alpha = 1.0
        for _ in range(6):                    # backtrack while the mismatch grows
            dae.x[:] = x0 + alpha * ix
            dae.y[:] = y0 + alpha * iy
            ss.vars_to_models()
            pf.fg_update()
            if float(np.dot(dae.f, dae.f) + np.dot(dae.g, dae.g)) < f2 or alpha < 0.05:
                break
            alpha *= 0.5
        pf.niter += 1
        best = mis
    if pf.converged:
        pf.x_sol, pf.y_sol = dae.x.copy(), dae.y.copy()
        ss.b_update(pf.models)
    return bool(pf.converged)


def _plant_groups(ss, term_uid, z_tie: float = 1e-3) -> dict:
    pv = ss.PV
    L = ss.Line
    parent: dict = {}

    def find(a):
        while parent.get(a, a) != a:
            a = parent[a]
        return a
    terms = {term_uid[k] for k in range(pv.n) if pv.u.v[k]}
    uid = ss.Bus.idx2uid
    for i in range(L.n):
        if not L.u.v[i] or abs(complex(float(L.r.v[i]), float(L.x.v[i]))) >= z_tie:
            continue
        a, b = uid(L.bus1.v[i]), uid(L.bus2.v[i])
        if a in terms and b in terms:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[int]] = {}
    for k in range(pv.n):
        if pv.u.v[k]:
            groups.setdefault(find(term_uid[k]), []).append(k)
    # tied units start from one set point
    for ks in groups.values():
        if len({term_uid[k] for k in ks}) > 1:
            v = float(np.mean([pv.v0.v[k] for k in ks]))
            for k in ks:
                pv.v0.v[k] = v
    return groups


def _collapsed(ss) -> bool:
    """A converged answer with energised buses near zero volts is a spurious solution
    (loads turned into impedances on the way), not the operating point."""
    v = np.array(ss.Bus.v.v, dtype=float)
    u = np.array(ss.Bus.u.v, dtype=float) > 0
    return bool(u.any() and np.min(v[u]) < 0.3)


def _run_pflow(ss) -> bool:
    """ANDES Newton, and the step-limited Newton if that fails. A converged solution
    becomes the starting point of the next solve (ANDES starts from Bus v0/a0)."""
    ss.PFlow.run()
    if ss.PFlow.converged and _collapsed(ss):
        ss.PFlow.converged = False
    if not ss.PFlow.converged:
        ss._damped = True
        _damped_newton(ss, max_iter=max(60, int(ss.PFlow.config.max_iter) * 3))
        if ss.PFlow.converged and _collapsed(ss):
            ss.PFlow.converged = False
    if ss.PFlow.converged:
        ss.Bus.v0.v[:] = np.array(ss.Bus.v.v, dtype=float)
        ss.Bus.a0.v[:] = np.array(ss.Bus.a.v, dtype=float)
    return bool(ss.PFlow.converged)


def solve_pf(ss, enforce_q: bool = True, tol_mvar: float = 0.05, max_outer: int = 150,
             spec: dict | None = None, warm: bool = False) -> bool:
    """
    Newton-Raphson load flow with generator voltage control done the PSS/E way.

    Each PV unit holds its scheduled voltage VS either at its own terminal or,
    when the RAW file gives a regulated bus (IREG), at that remote bus. Within
    reactive limits the unit's terminal set point is adjusted in an outer loop
    until the regulated bus sits at VS. A unit that would exceed Qmax/Qmin is
    switched to its limit inside Newton (its voltage equation replaced by Q =
    limit, as PSS/E switches PV buses to PQ), and switched back when the
    regulated voltage passes its schedule. The units stay PV generators, so
    machine models initialise from this solution.
    """
    pv = ss.PV
    if not warm and spec is not None and getattr(ss, "_case_va", None) is not None:
        _flat_trial(ss, spec)            # before the set points below read the starting voltages
    if not hasattr(ss, "_v0_sched"):
        ss._v0_sched = np.array(pv.v0.v, dtype=float).copy()
        if spec is not None and not hasattr(ss, "_reg_bus"):
            _setup_regulation(ss, spec)
        # every unit starts from the terminal voltage stored in the case, so the first Newton
        # solve starts at the case's own solution; the outer loop below then moves each
        # plant to its schedule or its reactive limit (large cases diverge otherwise)
        ss._v0_start = ss._v0_sched.copy()
        bus_uid = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
        for k in range(pv.n):
            tb = bus_uid.get(str(pv.bus.v[k]))
            if tb is not None and 0.5 < ss.Bus.v0.v[tb] < 1.5:
                ss._v0_start[k] = ss.Bus.v0.v[tb]
    sched = ss._v0_sched
    # set points may move between 0.85 and 1.15 pu, or as far as the case itself already has them
    v_lo = np.minimum(0.85, ss._v0_start)
    v_hi = np.maximum(1.15, ss._v0_start)
    reg = getattr(ss, "_reg_bus", {})
    w = getattr(ss, "_warm", None) if warm else None
    pv.v0.v[:] = w[0] if w is not None else ss._v0_start
    term_uid = [ss.Bus.idx2uid(b) for b in pv.bus.v]
    # units on the same terminal bus act as one plant: one set point, pooled Q range;
    # so do units on buses joined by a near-zero impedance, or their set points fight
    groups = _plant_groups(ss, term_uid) if pv.n else {}
    zi, zl, zu = pv.qlim.zi, pv.qlim.zl, pv.qlim.zu

    def pin(ks, where):
        """Hold units at a reactive limit ('max'/'min') or give them back voltage control (None)."""
        for k in ks:
            zi[k] = 0.0 if where else 1.0
            zu[k] = 1.0 if where == "max" else 0.0
            zl[k] = 1.0 if where == "min" else 0.0

    pin(range(pv.n), None)
    state: dict[int, str] = {}
    if w is not None:                    # a contingency starts from the base case's limits
        for tb, st in w[1].items():
            if tb in groups:
                state[tb] = st
                pin(groups[tb], st)
    ss._q_limited = {}
    # a contingency carries on from the base solution held in the system (only the outage changed);
    # a fresh start re-initialises from the set points
    if not (w is not None and _damped_newton(ss, max_iter=40, init=False) and not _collapsed(ss)):
        _run_pflow(ss)
    ss._nr_iters = int(ss.PFlow.niter or 0)
    ss._passes = 1
    if not pv.n or not ss.PFlow.converged or (not enforce_q and not reg):
        return bool(ss.PFlow.converged)
    tol = tol_mvar / ss.config.mva
    # plants on different buses regulating the same remote bus share its reactive power in
    # proportion to their RMPCT, as PSS/E does (otherwise the split between them is arbitrary)
    rmpct = getattr(ss, "_rmpct", {})
    share: dict[int, list] = {}
    for tb, ks in groups.items():
        cb = reg.get(ks[0], tb)
        if cb != tb:
            share.setdefault(cb, []).append(tb)
    share = {cb: tbs for cb, tbs in share.items() if len(tbs) > 1}
    # RMPCT is a plant's share (every unit at the bus repeats it), so it counts once per terminal bus
    def _plant_weight(ks):
        per_bus: dict = {}
        for k in ks:
            per_bus[term_uid[k]] = max(per_bus.get(term_uid[k], 0.0), rmpct.get(k, 100.0))
        return max(sum(per_bus.values()), 1e-6)
    weight = {tb: _plant_weight(groups[tb]) for tbs in share.values() for tb in tbs}
    shared = set(weight)
    released: dict = {}                  # times a plant came off a limit (PSS/E-style hunting guard)
    step_max = 0.02
    gstep: dict = {}
    gdir: dict = {}
    grev: dict = {}
    quiet = 0                            # passes in a row in which no set point moved more than `still`
    # national cases have hundreds of plants sitting on a reactive limit that creep by fractions of a
    # mV for many passes; settle there once no set point moves by 1 mpu for three passes in a row
    big_case = ss.Bus.n > AC_SCREEN_BUSES
    still, n_quiet, min_pass = (1e-3, 3, 10) if big_case else (2e-4, 5, 20)
    for n_pass in range(max_outer):
        biggest = 0.0
        q = np.array(pv.q.v, dtype=float)
        V = np.array(ss.Bus.v.v, dtype=float)
        v0 = pv.v0.v
        moved = False
        corr: dict = {}                  # Q (pu) each sharing plant is short of its RMPCT share
        for cb, tbs in share.items():
            # PSS/E's rule for plants regulating one bus: the total Mvar is shared in proportion
            # to RMPCT; a plant whose share is beyond its range is held at that limit and the rest
            # is shared among the others. Decided afresh every pass, so a plant comes off its
            # limit as soon as its share fits again.
            qs = {tb: float(sum(q[k] for k in groups[tb])) for tb in tbs}
            hi = {tb: float(sum(pv.qmax.v[k] for k in groups[tb])) for tb in tbs}
            lo = {tb: float(sum(pv.qmin.v[k] for k in groups[tb])) for tb in tbs}
            err_c = sched[groups[tbs[0]][0]] - V[cb]
            if all(tb in state for tb in tbs) and len({state[tb] for tb in tbs}) == 1:
                st0 = state[tbs[0]]
                if (st0 == "max" and err_c < -1e-5) or (st0 == "min" and err_c > 1e-5):
                    for tb in tbs:               # the whole set back to control
                        state.pop(tb)
                        pin(groups[tb], None)
                        for k in groups[tb]:
                            v0[k] = float(V[tb])
                    moved, biggest = True, max(biggest, 1.0)
                continue
            free, qtot, at = list(tbs), sum(qs.values()), {}
            while free and enforce_q:
                wsum = sum(weight[tb] for tb in free)
                over = next(((tb, "max" if qtot * weight[tb] / wsum > hi[tb] else "min") for tb in free
                             if not lo[tb] - tol <= qtot * weight[tb] / wsum <= hi[tb] + tol), None)
                if over is None:
                    break
                at[over[0]] = over[1]
                free.remove(over[0])
                qtot -= hi[over[0]] if over[1] == "max" else lo[over[0]]
            for tb in tbs:
                want = at.get(tb)
                if want and state.get(tb) != want:
                    state[tb] = want
                    pin(groups[tb], want)
                    moved, biggest = True, max(biggest, 1.0)
                elif not want and tb in state and free:
                    state.pop(tb)
                    pin(groups[tb], None)
                    for k in groups[tb]:
                        v0[k] = float(V[tb])
                    moved, biggest = True, max(biggest, 1.0)
            if len(free) > 1:
                wsum = sum(weight[tb] for tb in free)
                for tb in free:
                    corr[tb] = qtot * weight[tb] / wsum - qs[tb]
        for tb, ks in groups.items():
            k0 = ks[0]
            qg = float(sum(q[k] for k in ks))
            qmax = float(sum(pv.qmax.v[k] for k in ks))
            qmin = float(sum(pv.qmin.v[k] for k in ks))
            ctrl_bus = reg.get(k0, tb)
            err = sched[k0] - V[ctrl_bus]          # >0: regulated voltage too low
            st = state.get(tb)
            if st and tb in shared:
                continue                           # its limit is decided with the plants it shares with
            if st:
                # at a limit: back to voltage control once the regulated voltage passes its
                # schedule (above it at Qmax, below it at Qmin); a plant that keeps coming off
                # and back stays at its limit after the third time
                if ((st == "max" and err < -1e-5) or (st == "min" and err > 1e-5)) and released.get(tb, 0) < 3:
                    released[tb] = released.get(tb, 0) + 1
                    state.pop(tb)
                    pin(ks, None)
                    nv = float(V[tb])          # carry on from the terminal voltage it reached at the limit
                    for k in ks:
                        v0[k] = min(max(nv, float(v_lo[k])), float(v_hi[k]))
                    moved, biggest = True, max(biggest, 1.0)
                continue
            # past a limit while the regulated voltage still asks for more in that direction: pin it.
            # (Past a limit with the voltage already beyond its schedule, the set point step below
            # brings the plant back inside; pinning it there is how remote plants got stuck.)
            # far past a limit once the loop has settled: pin it whatever the voltage says
            far = 0.2 * max(qmax - qmin, tol) if n_pass >= 10 else np.inf
            if enforce_q and tb not in shared and ((qg > qmax + tol and (err > -1e-4 or qg > qmax + far))
                              or (qg < qmin - tol and (err < 1e-4 or qg < qmin - far))):
                state[tb] = "max" if qg > qmax + tol else "min"
                pin(ks, state[tb])
                moved, biggest = True, max(biggest, 1.0)
                continue
            cur = v0[k0]
            c = corr.get(tb, 0.0)
            if abs(err) < 2e-5 and abs(c) <= tol and all(abs(v0[k] - cur) < 1e-9 for k in ks):
                continue
            nv = cur + (err if ctrl_bus == tb else 0.8 * err) + 0.05 * c
            lim = gstep.get(tb, step_max)
            step = max(-lim, min(lim, nv - cur))     # damped: plants interact
            if step and tb in gdir and gdir[tb] * step < 0:
                grev[tb] = grev.get(tb, 0) + 1
                if grev[tb] >= 3:                    # reversed again and again: hunting, halve its steps
                    gstep[tb] = max(lim * 0.5, 2e-5)
                    step = max(-gstep[tb], min(gstep[tb], step))
            elif step and tb in gdir and lim < step_max and grev.get(tb, 0) < 3:
                gstep[tb] = min(lim * 2.0, step_max)  # same way again: let a throttled plant speed back up
            if step:
                gdir[tb] = 1 if step > 0 else -1
            nv = min(max(cur + step, float(v_lo[k0])), float(v_hi[k0]))
            if any(abs(nv - v0[k]) > 1e-7 for k in ks):
                d = abs(nv - v0[k0])
                biggest = max(biggest, d if grev.get(tb, 0) >= 3 else 10 * d)   # steady plants: 0.02 mpu
                for k in ks:
                    v0[k] = nv
                moved = True
        quiet = quiet + 1 if biggest < still else 0
        if not moved or (n_pass > min_pass and quiet >= n_quiet):
            break                               # settled, or plants only creep by fractions of a mV
        # continue Newton from the last solution: only the set points moved
        if not (_damped_newton(ss, max_iter=30, init=False) and not _collapsed(ss)):
            _run_pflow(ss)
        elif ss.PFlow.converged:
            ss.Bus.v0.v[:] = np.array(ss.Bus.v.v, dtype=float)
            ss.Bus.a0.v[:] = np.array(ss.Bus.a.v, dtype=float)
        ss._nr_iters += int(ss.PFlow.niter or 0)
        ss._passes += 1
        if not ss.PFlow.converged:
            return False
    # a unit held at a limit keeps the terminal voltage it reached as its set point: ANDES starts
    # every later solve (a contingency, a re-solve) from the PV set points
    Vend = np.array(ss.Bus.v.v, dtype=float)
    for tb in state:
        for k in groups.get(tb, []):
            pv.v0.v[k] = float(Vend[term_uid[k]])
    ss._q_limited = {k: st for tb, st in state.items() for k in groups.get(tb, [])}
    ss._last_solution = (np.array(pv.v0.v, dtype=float).copy(), dict(state))
    return bool(ss.PFlow.converged)


def _line_flows(ss):
    L = ss.Line
    v1, v2 = np.array(L.v1.v), np.array(L.v2.v)
    a1, a2 = np.array(L.a1.v), np.array(L.a2.v)
    u = np.array(L.u.v, dtype=float)
    gh, bh = np.array(L.gh.v), np.array(L.bh.v)
    ghk, bhk = np.array(L.ghk.v), np.array(L.bhk.v)
    it, it2, phi = np.array(L.itap.v), np.array(L.itap2.v), np.array(L.phi.v)
    d = a1 - a2 - phi
    P1 = u * (v1**2 * (gh + ghk) * it2 - v1 * v2 * (ghk * np.cos(d) + bhk * np.sin(d)) * it)
    Q1 = u * (-v1**2 * (bh + bhk) * it2 - v1 * v2 * (ghk * np.sin(d) - bhk * np.cos(d)) * it)
    P2 = u * (v2**2 * (gh + ghk) - v1 * v2 * (ghk * np.cos(d) - bhk * np.sin(d)) * it)
    Q2 = u * (-v2**2 * (bh + bhk) + v1 * v2 * (ghk * np.sin(d) + bhk * np.cos(d)) * it)
    # a line's reactors are part of its flow at each end, as PSS/E reports branch flows
    ls = getattr(ss, "_line_shunts", None)
    if ls:
        P1, Q1, P2, Q2 = P1.copy(), Q1.copy(), P2.copy(), Q2.copy()
        for lid, sids in ls.items():
            j = L.idx2uid(lid)
            for sid in sids:
                m = ss.Shunt.idx2uid(sid)
                if not ss.Shunt.u.v[m]:
                    continue
                g, b = float(ss.Shunt.g.v[m]), float(ss.Shunt.b.v[m])
                if sid.endswith("_1"):
                    P1[j] += v1[j] ** 2 * g
                    Q1[j] += -v1[j] ** 2 * b
                else:
                    P2[j] += v2[j] ** 2 * g
                    Q2[j] += -v2[j] ** 2 * b
    return P1, Q1, P2, Q2


def _ratings(ss, limits):
    r = np.array(ss.Line.rate_a.v, dtype=float)  # MVA (ANDES does not convert it)
    dflt = float(limits.get("default_rating_mva") or 0)
    if dflt > 0:
        r = np.where(r > 0, r, dflt)
    return r


def pf_results(ss, spec) -> dict:
    mva = ss.config.mva
    lim = {**DEFAULT_SPEC["limits"], **(spec.get("limits") or {})}
    conv = bool(ss.PFlow.converged)
    out: dict[str, Any] = dict(converged=conv, iterations=int(getattr(ss, "_nr_iters", ss.PFlow.niter or 0)),
                          passes=int(getattr(ss, "_passes", 1)),
                               mva=mva)
    if not conv:
        return out
    v, a = np.array(ss.Bus.v.v), np.array(ss.Bus.a.v)
    bus_uid = {str(i): k for k, i in enumerate(ss.Bus.idx.v)}
    nb = ss.Bus.n
    Pg, Qg, Pl, Ql = np.zeros(nb), np.zeros(nb), np.zeros(nb), np.zeros(nb)
    gens = []
    for m in ("Slack", "PV"):
        mdl = ss.models[m]
        for k in range(mdl.n):
            if not mdl.u.v[k]:
                continue
            p = mdl.p.v[k] if m == "Slack" else mdl.p0.v[k]
            q = mdl.q.v[k]
            b = bus_uid[str(mdl.bus.v[k])]
            Pg[b] += p
            Qg[b] += q
            qmax, qmin = mdl.qmax.v[k], mdl.qmin.v[k]
            at = getattr(ss, "_q_limited", {}).get(k, "") if m == "PV" else ""
            gens.append(dict(idx=_plain(mdl.idx.v[k]), name=str(mdl.name.v[k]), type=m,
                             bus=_plain(mdl.bus.v[k]), p_mw=_f(p * mva, 2),
                             q_mvar=_f(q * mva, 2), qmax=_f(qmax * mva, 2),
                             qmin=_f(qmin * mva, 2), v=_f(v[b]), at_q_limit=at))
    for k in range(ss.PQ.n):
        if not ss.PQ.u.v[k]:
            continue
        b = bus_uid[str(ss.PQ.bus.v[k])]
        Pl[b] += ss.PQ.p0.v[k]
        Ql[b] += ss.PQ.q0.v[k]
    Qsh = np.zeros(nb)
    for k in range(ss.Shunt.n):
        if ss.Shunt.u.v[k]:
            b = bus_uid[str(ss.Shunt.bus.v[k])]
            Qsh[b] += ss.Shunt.b.v[k] * v[b] ** 2

    buses = []
    viol = []
    for k in range(nb):
        vk = v[k]
        st = "ok"
        if vk < lim["vmin_emerg"] or vk > lim["vmax_emerg"]:
            st = "emergency"
        elif vk < lim["vmin"] or vk > lim["vmax"]:
            st = "normal"
        buses.append(dict(idx=_plain(ss.Bus.idx.v[k]), name=str(ss.Bus.name.v[k]),
                          Vn=_f(ss.Bus.Vn.v[k], 2), v=_f(vk), kv=_f(vk * ss.Bus.Vn.v[k], 2),
                          angle=_f(math.degrees(a[k]), 3),
                          pg=_f(Pg[k] * mva, 2), qg=_f(Qg[k] * mva, 2),
                          pl=_f(Pl[k] * mva, 2), ql=_f(Ql[k] * mva, 2),
                          qsh=_f(Qsh[k] * mva, 2), status=st))
        # midpoints ANDES adds inside 3-winding transformers (named 'I_J_K') are not real buses
        star = bool(re.fullmatch(r"\d+_\d+_\d+", str(ss.Bus.name.v[k]).strip()))
        if star:
            buses[-1]["star"] = True
        if st != "ok" and not star:
            viol.append(dict(kind="voltage", bus=_plain(ss.Bus.idx.v[k]), element=f"Bus {ss.Bus.idx.v[k]} ({ss.Bus.name.v[k]})",
                             value=_f(vk), limit=f"{lim['vmin']}–{lim['vmax']} pu",
                             severity="high" if st == "emergency" else "medium"))

    P1, Q1, P2, Q2 = _line_flows(ss)
    rat = _ratings(ss, lim)
    branches = []
    for k in range(ss.Line.n):
        s1 = math.hypot(P1[k], Q1[k]) * mva
        s2 = math.hypot(P2[k], Q2[k]) * mva
        smax = max(s1, s2)
        load_pct = smax / rat[k] * 100 if rat[k] > 0 else None
        branches.append(dict(idx=_plain(ss.Line.idx.v[k]), name=str(ss.Line.name.v[k]),
                             bus1=_plain(ss.Line.bus1.v[k]), bus2=_plain(ss.Line.bus2.v[k]),
                             u=int(ss.Line.u.v[k]),
                             p1=_f(P1[k] * mva, 2), q1=_f(Q1[k] * mva, 2),
                             p2=_f(P2[k] * mva, 2), q2=_f(Q2[k] * mva, 2),
                             s_mva=_f(smax, 2), loss_mw=_f((P1[k] + P2[k]) * mva, 3),
                             rating=_f(rat[k], 1) if rat[k] > 0 else None,
                             loading=_f(load_pct, 1)))
        if load_pct is not None and load_pct > lim["loading"]:
            viol.append(dict(kind="thermal", bus1=_plain(ss.Line.bus1.v[k]), bus2=_plain(ss.Line.bus2.v[k]), element=f"{ss.Line.name.v[k]} ({ss.Line.bus1.v[k]}–{ss.Line.bus2.v[k]})",
                             value=_f(load_pct, 1), limit=f"{lim['loading']}%",
                             severity="high" if load_pct > 120 else "medium"))
    for g in gens:
        if g["at_q_limit"]:
            viol.append(dict(kind="q_limit", element=f"{g['type']} {g['idx']} at bus {g['bus']}",
                             value=g["q_mvar"], limit=f"Q{g['at_q_limit']}",
                             severity="info"))

    tot_pg, tot_pl = Pg.sum() * mva, Pl.sum() * mva
    out.update(
        buses=buses, branches=branches, gens=gens, violations=viol,
        summary=dict(p_gen=_f(tot_pg, 2), q_gen=_f(Qg.sum() * mva, 2),
                     p_load=_f(tot_pl, 2), q_load=_f(Ql.sum() * mva, 2),
                     p_loss=_f(float(np.sum(P1 + P2)) * mva, 3),
                     balance_check_mw=_f(tot_pg - tot_pl - float(np.sum(P1 + P2)) * mva
                                         - _shunt_p(ss, v) * mva, 4),
                     v_min=_f(v.min()), v_max=_f(v.max()),
                     v_min_bus=_plain(ss.Bus.idx.v[int(v.argmin())]),
                     v_max_bus=_plain(ss.Bus.idx.v[int(v.argmax())]),
                     n_violations=len([x for x in viol if x["severity"] != "info"])),
    )
    return out


def _shunt_p(ss, v):
    bus_uid = {str(i): k for k, i in enumerate(ss.Bus.idx.v)}
    p = 0.0
    for k in range(ss.Shunt.n):
        if ss.Shunt.u.v[k] and not str(ss.Shunt.idx.v[k]).startswith("LS_"):   # line shunts are in line flows
            p += ss.Shunt.g.v[k] * v[bus_uid[str(ss.Shunt.bus.v[k])]] ** 2
    return p


def case_start(spec: dict) -> dict:
    """The spec for a check solve inside another study: from the case voltages, never a flat start."""
    return {**spec, "solver": {**(spec.get("solver") or {}), "flat_start": False}}


def run_loadflow(spec: dict) -> dict:
    t0 = time.time()
    sol = spec.get("solver") or {}
    # the system itself is always built from the case voltages; a flat start is tried on a separate
    # copy, and only its solution (if it converges) is carried over (a system built flat behaves
    # differently afterwards, even with the case voltages put back)
    ss = build_system({**spec, "solver": {**sol, "flat_start": False}})
    if sol.get("tol"):
        ss.PFlow.config.tol = float(sol["tol"])
    if sol.get("max_iter"):
        ss.PFlow.config.max_iter = int(sol["max_iter"])
    if sol.get("flat_start"):
        ss._case_va = (list(ss.Bus.v0.v), list(ss.Bus.a0.v))
        _flat_trial(ss, spec)
    var_limits = bool(sol.get("var_limits", spec.get("pv2pq", True)))
    ok = solve_pf(ss, var_limits, spec=spec)
    flat_failed = getattr(ss, "_flat_failed", None)
    adj = None
    if ok and (sol.get("adjust_taps") or sol.get("adjust_shunts")):
        adj = _adjust(ss, spec, bool(sol.get("adjust_taps")), bool(sol.get("adjust_shunts")), var_limits)
    res = pf_results(ss, spec)
    if adj is not None:
        res["adjustment"] = adj
    res["log"] = _solution_log(ss, spec, res, var_limits, time.time() - t0)
    if flat_failed is not None:
        res["flat_start_failed"] = True
        res["log"].insert(1, f"Flat start (1 pu, DC angles) did not converge after {flat_failed} iterations, so the "
                             "case was solved from its stored voltages instead.")
    if not res["converged"]:
        res["message"] = ("Load flow did not converge. Common causes: too much load or "
                          "generation for the network, an islanded bus, or a very long "
                          "connection line. Try reducing the load scale or the new plant size.")
    return res


def _adjust(ss, spec, taps, shunts, var_limits):
    from . import adjust as AJ
    main, _, _ = source_paths(spec)
    if not str(main).lower().endswith(".raw"):
        return dict(note="Tap and shunt control data comes from a RAW file; this case has none.", taps_controlling=0,
                    shunts_controlling=0, taps_moved=0, shunts_switched=0, iterations=0, converged=True)
    ctl = AJ.read_controls(ss, main)
    out = AJ.adjust(ss, spec, ctl, taps, shunts, enforce_q=var_limits)
    out["not_adjusted"] = ctl["other"]
    return out


def _solution_log(ss, spec, res, var_limits, secs) -> list[str]:
    """Plain progress output, in the spirit of a PSS/E progress window."""
    sol = spec.get("solver") or {}
    _, _, label = source_paths(spec)
    log = [f"Case: {label} ({ss.Bus.n} buses, {ss.Line.n} branches, {ss.PV.n + ss.Slack.n} machines, {ss.PQ.n} loads)"]
    if spec.get("edits"):
        log.append(f"Applied {len(spec['edits'])} data change(s) from the spreadsheet.")
    if float(spec.get("load_scale", 1.0) or 1.0) != 1.0:
        log.append(f"Loads scaled to {float(spec['load_scale']) * 100:.0f}% (producing generators scaled with them).")
    log += list(getattr(ss, "_topology_notes", []))
    log.append(f"Full Newton-Raphson: tolerance {ss.PFlow.config.tol:g} pu, max {ss.PFlow.config.max_iter} iterations, "
               f"{'flat start' if sol.get('flat_start') else 'start from case voltages'}, "
               f"generator reactive limits {'applied' if var_limits else 'ignored'}.")
    mis = [float(m) for m in (getattr(ss.PFlow, "mis", None) or [])]
    if mis:
        log.append("Final Newton solve (after the generator voltage and reactive-limit passes):")
    for i, m in enumerate(mis):
        log.append(f"  iter {i:2d}   largest mismatch {m * ss.config.mva:12.4f} MW/Mvar")
    if res["converged"]:
        log.append(f"Converged after {res['iterations']} Newton iterations in total over {res.get('passes', 1)} "
                   f"voltage-control pass(es) ({secs:.2f} s).")
        adj = res.get("adjustment")
        if adj:
            if adj.get("note"):
                log.append(adj["note"])
            else:
                log.append(f"Adjustment: {adj['taps_moved']} of {adj['taps_controlling']} voltage-controlling tap(s) moved, "
                           f"{adj['shunts_switched']} of {adj['shunts_controlling']} switched shunt(s) changed, "
                           f"in {adj['iterations']} pass(es)"
                           + (f"; {adj['taps_outside_band']} controlled bus(es) still outside their band "
                              f"({adj['taps_at_limit']} with the tap at its limit)" if adj['taps_outside_band'] else "")
                           + (f"; {adj['shunts_outside_band']} shunt-controlled bus(es) outside their band" if adj['shunts_outside_band'] else "")
                           + ("." if adj["converged"] else "; the adjustment stopped before settling."))
                if adj.get("not_adjusted"):
                    log.append("Not adjusted (held at case values): " + ", ".join(f"{v} {k}" for k, v in adj["not_adjusted"].items()) + ".")
        held = len(getattr(ss, "_q_limited", {}) or {})
        if held:
            log.append(f"{held} machine(s) held at a reactive limit.")
        s = res["summary"]
        log.append(f"Generation {s['p_gen']:.1f} MW / {s['q_gen']:.1f} Mvar; load {s['p_load']:.1f} MW / "
                   f"{s['q_load']:.1f} Mvar; losses {s['p_loss']:.2f} MW.")
        log.append(f"Voltages {s['v_min']:.4f} pu (bus {s['v_min_bus']}) to {s['v_max']:.4f} pu (bus {s['v_max_bus']}); "
                   f"{s['n_violations']} limit violation(s).")
    else:
        log.append("Did not converge.")
    return log


def network_tables(spec: dict) -> dict:
    """Every device with the fields a PSS/E spreadsheet shows, plus the ids edits refer to."""
    ss = build_system(spec)
    mva = ss.config.mva
    slack = {str(b) for b, u in zip(ss.Slack.bus.v, ss.Slack.u.v) if float(u) > 0}
    pvb = {str(b) for b, u in zip(ss.PV.bus.v, ss.PV.u.v) if float(u) > 0}
    buses = []
    for k in range(ss.Bus.n):
        i = str(ss.Bus.idx.v[k])
        code = 4 if float(ss.Bus.u.v[k]) <= 0 else 3 if i in slack else 2 if i in pvb else 1
        buses.append(dict(idx=_plain(ss.Bus.idx.v[k]), name=str(ss.Bus.name.v[k]), Vn=_f(ss.Bus.Vn.v[k], 3),
                          type=code, area=_plain(ss.Bus.area.v[k]), zone=_plain(ss.Bus.zone.v[k]),
                          v0=_f(ss.Bus.v0.v[k], 5), a0=_f(math.degrees(ss.Bus.a0.v[k]), 3)))
    loads = [dict(idx=_plain(ss.PQ.idx.v[k]), bus=_plain(ss.PQ.bus.v[k]), u=int(ss.PQ.u.v[k]),
                  p_mw=_f(ss.PQ.p0.v[k] * mva, 3), q_mvar=_f(ss.PQ.q0.v[k] * mva, 3)) for k in range(ss.PQ.n)]
    machines = []
    for m in ("Slack", "PV"):
        mdl = ss.models[m]
        for k in range(mdl.n):
            machines.append(dict(idx=_plain(mdl.idx.v[k]), model=m, bus=_plain(mdl.bus.v[k]), u=int(mdl.u.v[k]),
                                 p_mw=_f(mdl.p0.v[k] * mva, 3), v_set=_f(mdl.v0.v[k], 5),
                                 qmax=_f(mdl.qmax.v[k] * mva, 3), qmin=_f(mdl.qmin.v[k] * mva, 3),
                                 pmax=_f(mdl.pmax.v[k] * mva, 3), pmin=_f(mdl.pmin.v[k] * mva, 3),
                                 mbase=_f(mdl.Sn.v[k], 2), dyn=_dyn_of(ss, mdl.idx.v[k])))
    branches = []
    for k in range(ss.Line.n):
        trafo = bool(ss.Line.trans.v[k]) or abs(ss.Line.tap.v[k] - 1) > 1e-6 or abs(ss.Line.phi.v[k]) > 1e-9 \
            or abs(ss.Line.Vn1.v[k] - ss.Line.Vn2.v[k]) > 1e-3
        branches.append(dict(idx=_plain(ss.Line.idx.v[k]), name=str(ss.Line.name.v[k]),
                             bus1=_plain(ss.Line.bus1.v[k]), bus2=_plain(ss.Line.bus2.v[k]), u=int(ss.Line.u.v[k]),
                             r=_f(ss.Line.r.v[k], 6), x=_f(ss.Line.x.v[k], 6), b=_f(ss.Line.b.v[k], 6),
                             rate_a=_f(ss.Line.rate_a.v[k], 2), rate_b=_f(ss.Line.rate_b.v[k], 2),
                             rate_c=_f(ss.Line.rate_c.v[k], 2), trafo=bool(trafo),
                             tap=_f(ss.Line.tap.v[k], 5), phi=_f(math.degrees(ss.Line.phi.v[k]), 3)))
    shunts = [dict(idx=_plain(ss.Shunt.idx.v[k]), bus=_plain(ss.Shunt.bus.v[k]), u=int(ss.Shunt.u.v[k]),
                   g_mw=_f(ss.Shunt.g.v[k] * mva, 3), b_mvar=_f(ss.Shunt.b.v[k] * mva, 3)) for k in range(ss.Shunt.n)]
    areas = [dict(idx=_plain(ss.Area.idx.v[k]), name=str(ss.Area.name.v[k])) for k in range(ss.Area.n)]
    _, _, label = source_paths(spec)
    return dict(label=label, mva=mva, freq=ss.config.freq, buses=buses, loads=loads, machines=machines,
                branches=branches, shunts=shunts, areas=areas,
                has_dynamics=bool(any(ss.models[m].n for m in SYNC_GEN_MODELS)),
                topology_notes=getattr(ss, "_topology_notes", []))


# --------------------------------------------------------------------------
# N-1 contingency screening (AC)
# --------------------------------------------------------------------------
def _trip(ss, model, idx):
    """
    Take a device out. For a generator, its output is picked up by the other
    online units in proportion to their headroom (Pmax - P), as governors would
    share it, rather than all by the slack.
    """
    saved = None
    if model == "PV":
        k = ss.PV.idx2uid(idx)
        lost = float(ss.PV.p0.v[k])
        p0 = ss.PV.p0.v
        saved = np.array(p0, dtype=float).copy()
        others = [j for j in range(ss.PV.n) if j != k and ss.PV.u.v[j]]
        head = np.array([max(float(ss.PV.pmax.v[j]) - float(p0[j]), 0.0) for j in others])
        if lost > 0 and head.sum() > 1e-6:
            share = head / head.sum() * min(lost, head.sum())
            for j, d in zip(others, share):
                p0[j] = p0[j] + d
    ss.models[model].set_status(idx, 0)
    if model == "Line":                  # its line reactors go out with it
        for sid in getattr(ss, "_line_shunts", {}).get(idx, []):
            ss.Shunt.set_status(sid, 0)
    return saved


def _restore(ss, model, idx, saved):
    ss.models[model].set_status(idx, 1)
    if model == "Line":
        for sid in getattr(ss, "_line_shunts", {}).get(idx, []):
            ss.Shunt.set_status(sid, 1)
    if saved is not None:
        ss.PV.p0.v[:] = saved


def _reach(adj, roots, skip_line):
    seen = [False] * len(adj)
    stack = list(roots)
    for r in roots:
        seen[r] = True
    while stack:
        a = stack.pop()
        for b, j in adj[a]:
            if j != skip_line and not seen[b]:
                seen[b] = True
                stack.append(b)
    return seen


def near_buses(ss, bus, hops: int) -> set[str]:
    """Buses within `hops` in-service branches of `bus` (as strings)."""
    adj: dict[str, set[str]] = {}
    for k in range(ss.Line.n):
        if ss.Line.u.v[k]:
            a, b = str(ss.Line.bus1.v[k]), str(ss.Line.bus2.v[k])
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
    seen, frontier = {str(bus)}, {str(bus)}
    for _ in range(hops):
        frontier = {n for f in frontier for n in adj.get(f, ())} - seen
        seen |= frontier
    return seen


AC_SCREEN_BUSES = 2000      # above this, AC N-1 runs the outages a DC screen ranks worst


def run_contingency(spec: dict, include_gens: bool = True, max_seconds: float = 240.0,
                    near_bus=None, hops: int = 3, n_screen: int = 20, live=None) -> dict:
    """`live`, if given, is a shared dict (a multiprocessing Manager proxy) that receives each
    outage's result as soon as it is solved, so a web page can follow the study as it runs."""
    t_all = time.time()
    feed = live          # (the name `live` is reused below for the in-service bus mask)
    lim = {**DEFAULT_SPEC["limits"], **(spec.get("limits") or {})}
    ss = build_system(spec)
    # real buses only: midpoints ANDES adds inside 3-winding transformers ('I_J_K') are left out
    real_b = np.array([not re.fullmatch(r"\d+_\d+_\d+", str(nm).strip()) for nm in ss.Bus.name.v])
    solve_pf(ss, spec.get("pv2pq", True), spec=spec)
    if not ss.PFlow.converged:
        raise StudyError("The base case load flow does not converge, so N-1 cannot run.")
    base = pf_results(ss, spec)
    mva = ss.config.mva
    rat = _ratings(ss, lim)
    results = []

    v_base = np.array(ss.Bus.v.v, dtype=float).copy()
    P1b, Q1b, P2b, Q2b = _line_flows(ss)
    s_base = np.maximum(np.hypot(P1b, Q1b), np.hypot(P2b, Q2b)) * mva
    ld_base = np.where(rat > 0, s_base / np.where(rat > 0, rat, 1) * 100, np.nan)

    def _out_of(v, lo, hi):
        return (v < lo) | (v > hi)

    def _worse(v, lo, hi):
        """In violation after the outage, and either new or at least 0.005 pu worse than base."""
        bad = _out_of(v, lo, hi)
        base_bad = _out_of(v_base, lo, hi)
        dev = np.maximum(lo - v, v - hi)
        dev_b = np.maximum(lo - v_base, v_base - hi)
        return bad & (~base_bad | (dev > dev_b + 0.005))

    def snapshot(label, kind, elem, buses):
        conv = bool(ss.PFlow.converged)
        row = dict(outage=label, kind=kind, element=_plain(elem), converged=conv, buses=buses,
                   iterations=int(getattr(ss, "_nr_iters", ss.PFlow.niter or 0)))
        if conv:
            v = np.array(ss.Bus.v.v)
            live_b = (np.array(ss.Bus.u.v, dtype=float) > 0) & real_b
            P1, Q1, P2, Q2 = _line_flows(ss)
            s_ = np.maximum(np.hypot(P1, Q1), np.hypot(P2, Q2)) * mva
            ld = np.where(rat > 0, s_ / np.where(rat > 0, rat, 1) * 100, np.nan)
            dv = np.where(live_b, v - v_base, 0.0)
            jdv = int(np.argmax(np.abs(dv)))
            row.update(v_min=_f(v[live_b].min()), v_min_bus=_plain(ss.Bus.idx.v[int(np.where(live_b, v, 9).argmin())]),
                       v_max=_f(v[live_b].max()), v_max_bus=_plain(ss.Bus.idx.v[int(np.where(live_b, v, -9).argmax())]),
                       max_dv=_f(dv[jdv]), max_dv_bus=_plain(ss.Bus.idx.v[jdv]))
            emerg = _worse(v, lim["vmin_emerg"], lim["vmax_emerg"]) & live_b
            normal = _worse(v, lim["vmin"], lim["vmax"]) & live_b
            n_v = int(emerg.sum())
            if np.all(np.isnan(ld)):
                row.update(max_loading=None, max_loading_line=None, n_overloads=0)
                n_o = 0
            else:
                j = int(np.nanargmax(ld))
                over = (ld > lim["loading"]) & ~((ld_base > lim["loading"]) & (ld <= ld_base + 5))
                n_o = int(np.nansum(over))
                row.update(max_loading=_f(ld[j], 1), max_loading_line=str(ss.Line.name.v[j]),
                           n_overloads=n_o)
                if n_o:      # the worst overload this outage causes (the case's own overloads aside)
                    jn = int(np.nanargmax(np.where(over, ld, -1)))
                    row.update(new_loading=_f(ld[jn], 1), new_loading_line=str(ss.Line.name.v[jn]))
            row["n_voltage_viol"] = n_v
            row["severity"] = "high" if (n_o or n_v) else ("medium" if normal.any() else "ok")
        else:
            row["severity"] = "critical"
            row["note"] = "No solution: voltage collapse or a solver failure"
        results.append(row)

    # Outages run on one shared system for speed. A failed solve can leave
    # stale solver state behind, so on failure the system is rebuilt and the
    # outage retried from a clean start before it is reported.
    outages = []
    near = near_buses(ss, near_bus, hops) if near_bus is not None else None
    screened = None
    big = None
    if near is None and ss.Bus.n > AC_SCREEN_BUSES:
        # national cases: a DC screen of every branch outage picks the ones worth an AC solve,
        # as a contingency list built from distribution factors would in PSS/E
        from . import linear
        dcc = linear.dc_contingency({**spec, "limits": lim}, top=10 ** 9)
        screened = [r["outage"] for r in dcc["results"] if not r.get("islanding")][:n_screen]
        keep_lines = set(screened)
    for k in range(ss.Line.n):
        if near is not None and not (str(ss.Line.bus1.v[k]) in near or str(ss.Line.bus2.v[k]) in near):
            continue
        if screened is not None and str(ss.Line.idx.v[k]) not in keep_lines:
            continue
        if str(ss.Line.idx.v[k]) == "Line_conn":
            continue  # losing the new radial connection only disconnects the new plant/load
        if ss.Line.u.v[k]:
            outages.append(("Line", ss.Line.idx.v[k],
                            f"{ss.Line.name.v[k]} ({ss.Line.bus1.v[k]}–{ss.Line.bus2.v[k]})", "line",
                            [_plain(ss.Line.bus1.v[k]), _plain(ss.Line.bus2.v[k])]))
    if include_gens:
        if screened is not None:     # the largest units only
            big = set(sorted(range(ss.PV.n), key=lambda k: -float(ss.PV.p0.v[k]) * float(ss.PV.u.v[k]))[:max(n_screen // 4, 5)])
        for k in range(ss.PV.n):
            if near is not None and str(ss.PV.bus.v[k]) not in near:
                continue
            if big is not None and k not in big:
                continue
            if str(ss.PV.idx.v[k]) == "PV_conn":
                continue
            if ss.PV.u.v[k]:
                outages.append(("PV", ss.PV.idx.v[k],
                                f"Generator {ss.PV.idx.v[k]} at bus {ss.PV.bus.v[k]} "
                                f"({ss.PV.p0.v[k]*mva:.0f} MW)", "gen", [_plain(ss.PV.bus.v[k])]))
    # --- islanding screen: an outage that cuts buses off from the slack is
    # reported as loss of supply/generation instead of being solved
    nb = ss.Bus.n
    bus_uid = {str(bb): k for k, bb in enumerate(ss.Bus.idx.v)}
    live = np.array(ss.Bus.u.v, dtype=float) > 0
    adj: list[list[tuple[int, int]]] = [[] for _ in range(nb)]
    for j in range(ss.Line.n):
        if ss.Line.u.v[j]:
            a_, b_ = bus_uid[str(ss.Line.bus1.v[j])], bus_uid[str(ss.Line.bus2.v[j])]
            if live[a_] and live[b_]:
                adj[a_].append((b_, j))
                adj[b_].append((a_, j))
    roots = [bus_uid[str(bb)] for bb, uu in zip(ss.Slack.bus.v, ss.Slack.u.v) if uu]
    base_reach = _reach(adj, roots, -1)
    load_at = np.zeros(nb)
    gen_at = np.zeros(nb)
    for k in range(ss.PQ.n):
        if ss.PQ.u.v[k]:
            load_at[bus_uid[str(ss.PQ.bus.v[k])]] += ss.PQ.p0.v[k] * mva
    for k in range(ss.PV.n):
        if ss.PV.u.v[k]:
            gen_at[bus_uid[str(ss.PV.bus.v[k])]] += ss.PV.p0.v[k] * mva

    ss._warm = ss._last_solution
    holder = {"ss": ss}
    t_start = time.time()
    skipped = 0

    def tell(done, row=None):
        if row is not None:
            row["seq"] = done
        if feed is None:
            return
        try:
            msg = dict(i=done, n=len(outages), t=round(time.time() - t_start, 2))
            if row:
                msg.update(outage=row["outage"], kind=row["kind"], buses=row.get("buses"), severity=row["severity"],
                           v_min=row.get("v_min"), v_min_bus=row.get("v_min_bus"), max_loading=row.get("max_loading"),
                           max_loading_line=row.get("max_loading_line"), note=row.get("note"))
            feed["n1"] = msg
        except Exception as e:  # noqa: BLE001 - following along is optional; the study goes on
            import sys
            print(f"[gridfold] live progress: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    tell(0)
    for n_done, (model, idx, label, kind, obuses) in enumerate(outages, 1):
        if time.time() - t_start > max_seconds:
            skipped += 1
            continue
        if model == "Line":
            reach = _reach(adj, roots, ss.Line.idx2uid(idx))
            cut = [k for k in range(nb) if base_reach[k] and not reach[k]]
            if cut:
                ll, lg = float(load_at[cut].sum()), float(gen_at[cut].sum())
                sev = "high" if ll > 0.5 else ("medium" if lg > 0.5 else "ok")
                results.append(dict(outage=label, kind=kind, element=_plain(idx), converged=None,
                                    severity=sev, islanded=len(cut), buses=obuses,
                                    note=f"Islands {len(cut)} bus(es): {ll:.1f} MW load and "
                                         f"{lg:.1f} MW generation disconnected"))
                tell(n_done, results[-1])
                continue
        cur = holder["ss"]
        p_saved = _trip(cur, model, idx)
        # national cases: 30 voltage/reactive passes from the base solution (within ~1 mpu of a full settle)
        solve_pf(cur, spec.get("pv2pq", True), spec=spec, warm=True, max_outer=30 if nb > AC_SCREEN_BUSES else 150)
        if not cur.PFlow.converged:
            _restore(cur, model, idx, p_saved)
            cur = build_system(spec)
            solve_pf(cur, spec.get("pv2pq", True), spec=spec)
            cur._warm = cur._last_solution
            holder["ss"] = cur
            p_saved = _trip(cur, model, idx)
            solve_pf(cur, spec.get("pv2pq", True), spec=spec)
        ss = cur
        snapshot(label, kind, idx, obuses)
        tell(n_done, results[-1])
        _restore(cur, model, idx, p_saved)
        if not cur.PFlow.converged:
            nxt = build_system(spec)
            solve_pf(nxt, spec.get("pv2pq", True), spec=spec)
            nxt._warm = nxt._last_solution
            holder["ss"] = nxt
    order = {"critical": 0, "high": 1, "medium": 2, "ok": 3}
    results.sort(key=lambda r: (order[r["severity"]], -(r.get("max_loading") or 0),
                                r.get("v_min") or 0))
    counts = {s: sum(1 for r in results if r["severity"] == s) for s in order}
    out = dict(base=base["summary"], results=results, counts=counts, skipped=skipped,
               rated=bool(np.any(rat > 0)), seconds=round(time.time() - t_all, 2),
               method=(f"AC Newton-Raphson load flow for each of {len(outages)} outages, started from the base "
                       f"solution (tolerance {ss.PFlow.config.tol:g} pu, generator reactive limits applied); "
                       "outages that cut buses off are reported as islands without a solve"))
    if screened is not None:
        out["screen"] = (f"This case has {ss.Bus.n:,} buses, so the {len(screened)} branch outages that a DC screen of all "
                         f"{dcc['total']:,} ranks worst, and the {len(big or [])} largest units, were solved with AC. "
                         f"Name a bus ('n-1 near <bus>') to study one part of the network in full.")
    return out


# --------------------------------------------------------------------------
# Dynamic (RMS) simulation
# --------------------------------------------------------------------------
def run_dynamics(spec: dict, events: list[dict], tf: float = 10.0,
                 criteria: dict | None = None) -> dict:
    """
    Run the simulation. Near-bolted faults close to inverter plants can defeat
    the RMS solver at fault clearing (a known limit of RMS inverter models);
    in that case we retry with a small fault reactance and say so plainly.
    """
    res = _simulate(spec, events, tf, criteria)
    faults = [e for e in events if e.get("type") == "fault"]
    if res["verdict"] == "failed" and faults and res.get("has_ibr"):
        for xf in (0.01, 0.02, 0.05):
            if all(float(e.get("xf", 1e-4)) >= xf for e in faults):
                continue
            ev2 = [dict(e, xf=max(float(e.get("xf", 1e-4)), xf)) if e.get("type") == "fault"
                   else e for e in events]
            r2 = _simulate(spec, ev2, tf, criteria)
            if r2["verdict"] != "failed":
                r2["notes"] = [f"The solver could not get past clearing of a near-bolted fault "
                               f"next to an inverter plant, so the fault was re-run with a fault "
                               f"reactance of {xf} pu (lowest voltage {r2['metrics'].get('v_dip_min')} pu). "
                               f"Treat this as a slightly milder fault than requested."]
                r2["events"] = events
                return r2
    return res


def _simulate(spec: dict, events: list[dict], tf: float = 10.0,
              criteria: dict | None = None) -> dict:
    crit = {"v_recover": 0.9, "t_recover": 2.0, "angle_limit": 180.0,
            "f_min": None, "f_max": None, **(criteria or {})}
    conn = spec.get("connection") or {}
    if conn.get("enabled") and conn.get("kind") == "ibr" and float(conn.get("p_mw", 0)) < 0:
        raise StudyError("The inverter model used here (WECC REGCA1/REECA1) cannot represent a "
                         "battery that is charging. Run dynamics with the plant discharging or "
                         "idle (P ≥ 0); the load flow handles charging.")
    ss = build_system(spec, events=events)
    if not any(ss.models[m].n for m in SYNC_GEN_MODELS + IBR_MODELS):
        raise StudyError("This case has no dynamic models. Load a case with a DYR file "
                         "or an ANDES case that includes machine models.")
    solve_pf(ss, spec.get("pv2pq", True), spec=spec)
    if not ss.PFlow.converged:
        raise StudyError("The initial load flow does not converge; fix the static case first.")
    ss.TDS.config.tf = float(tf)
    ss.TDS.config.no_tqdm = 1
    ss.TDS.config.criteria = 0  # we apply our own criteria (tripped units excluded)
    init_mismatch = None
    try:
        ss.TDS.init()
        init_mismatch = float(np.abs(ss.dae.f).max()) if len(ss.dae.f) else 0.0
    except Exception:  # noqa: BLE001
        init_mismatch = None
    try:
        ss.TDS.run()
    except Exception as e:  # noqa: BLE001
        raise StudyError(f"Simulation failed: {e}") from e
    ok = bool(ss.TDS.converged) and ss.exit_code == 0
    ts = ss.dae.ts
    t = np.array(ts.t)
    if len(t) < 2:
        raise StudyError("Simulation produced no output (initialisation failed). "
                         "Check the dynamic data, e.g. machine limits versus the load flow.")
    # keep payload light
    step = max(1, len(t) // 1500)
    sl = slice(None, None, step)
    tt = t[sl]
    fn = ss.config.freq
    X, Y = ts.x, ts.y
    series: dict[str, Any] = {}

    # synchronous machines
    gen_names, omega, delta, pe = [], [], [], []
    M, online = [], []
    for m in SYNC_GEN_MODELS:
        mdl = ss.models[m]
        if not mdl.n:
            continue
        for k in range(mdl.n):
            gen_names.append(f"{mdl.idx.v[k]} @ bus {mdl.bus.v[k]}")
            omega.append(X[:, mdl.omega.a[k]])
            delta.append(X[:, mdl.delta.a[k]])
            pe.append(Y[:, mdl.Pe.a[k]] * ss.config.mva)
            M.append(mdl.M.v[k] if hasattr(mdl, "M") else 1.0)
            online.append(bool(mdl.u.v[k]))
    metrics: dict[str, Any] = {}
    if gen_names:
        omega_a, delta_a = np.array(omega), np.array(delta)
        on = np.array(online)
        if not on.any():
            on[:] = True
        Mv = np.array(M).reshape(-1, 1) * on.reshape(-1, 1)
        coi = (Mv * delta_a).sum(0) / Mv.sum()
        rel = np.degrees(delta_a - coi)
        rel_on = rel[on]
        series["gen_speed_hz"] = dict(label="Generator speed (Hz)", names=gen_names,
                                      data=[(w * fn)[sl].round(5).tolist() for w in omega_a])
        series["rotor_angle"] = dict(label="Rotor angle relative to centre of inertia (deg)",
                                     names=gen_names, data=[r[sl].round(3).tolist() for r in rel])
        series["gen_pe"] = dict(label="Generator electrical power (MW)", names=gen_names,
                                data=[p[sl].round(3).tolist() for p in pe])
        sep = rel_on.max(0) - rel_on.min(0)
        if not on.all():
            metrics["tripped_units"] = [n for n, o in zip(gen_names, on) if not o]
        metrics["max_angle_sep"] = _f(sep.max(), 1)
        metrics["angle_stable"] = bool(sep.max() < crit["angle_limit"])
        fcoi = (Mv * omega_a).sum(0) / Mv.sum() * fn
        metrics["f_nadir"] = _f(fcoi.min(), 4)
        metrics["f_zenith"] = _f(fcoi.max(), 4)
        metrics["f_final"] = _f(fcoi[-1], 4)
        series["coi_freq"] = dict(label="System frequency, centre of inertia (Hz)",
                                  names=["COI frequency"], data=[fcoi[sl].round(5).tolist()])

    # inverter-based resources
    ibr_names, ibr_p, ibr_q = [], [], []
    for m in IBR_MODELS:
        mdl = ss.models.get(m)
        if mdl is None or not mdl.n or not hasattr(mdl, "Pe"):
            continue
        for k in range(mdl.n):
            ibr_names.append(f"{mdl.idx.v[k]} @ bus {mdl.bus.v[k]}")
            ibr_p.append(Y[:, mdl.Pe.a[k]] * ss.config.mva)
            ibr_q.append(Y[:, mdl.Qe.a[k]] * ss.config.mva)
    if ibr_names:
        series["ibr_p"] = dict(label="Inverter plant active power (MW)", names=ibr_names,
                               data=[p[sl].round(3).tolist() for p in ibr_p])
        series["ibr_q"] = dict(label="Inverter plant reactive power (MVAr)", names=ibr_names,
                               data=[q[sl].round(3).tolist() for q in ibr_q])

    # bus voltages
    V = Y[:, ss.Bus.v.a]
    bnames = [f"Bus {i} {n}".strip() for i, n in zip(ss.Bus.idx.v, ss.Bus.name.v)]
    series["bus_v"] = dict(label="Bus voltage (pu)", names=bnames,
                           data=[V[:, k][sl].round(4).tolist() for k in range(ss.Bus.n)])
    if ss.BusFreq.n:
        F = Y[:, ss.BusFreq.f.a] * fn
        series["bus_f"] = dict(label="Bus frequency (Hz)",
                               names=[f"Bus {b}" for b in ss.BusFreq.bus.v],
                               data=[F[:, k][sl].round(5).tolist() for k in range(ss.BusFreq.n)])

    # voltage recovery check after the last disturbance clears
    t_clear = 0.0
    for ev in events:
        te = float(ev.get("t", 1.0)) + (float(ev.get("duration", 0.1)) if ev.get("type") == "fault" else 0)
        t_clear = max(t_clear, te)
    recov = []
    if events:
        win = t >= t_clear + crit["t_recover"]
        for k in range(ss.Bus.n):
            vmin_after = float(V[win, k].min()) if win.any() else float(V[-1, k])
            if vmin_after < crit["v_recover"]:
                recov.append(dict(bus=_plain(ss.Bus.idx.v[k]), v=_f(vmin_after)))
        metrics["v_recovery_ok"] = len(recov) == 0
        metrics["v_recovery_fail"] = recov
        sel = t >= min(float(e.get("t", 1)) for e in events)
        metrics["v_dip_min"] = _f(V[sel].min()) if sel.any() else None
    # flat-start check: nothing should move before the first event
    if events:
        t_first = min(float(e.get("t", 1.0)) for e in events)
        pre = t < t_first - 1e-6
        if pre.sum() > 2:
            dv = float(np.abs(V[pre] - V[0]).max())
            df = 0.0
            if "coi_freq" in series:
                fpre = (np.array(omega) * fn)[:, pre] if gen_names else None
                df = float(np.abs(fpre - fpre[:, :1]).max()) if fpre is not None else 0.0
            metrics["flat_start_ok"] = dv < 0.002 and df < 0.005
            metrics["pre_event_drift"] = dict(v=_f(dv, 5), f=_f(df, 5))
    metrics["v_final_min"] = _f(V[-1].min())
    metrics["v_final_max"] = _f(V[-1].max())
    metrics["sim_completed"] = ok
    metrics["t_end"] = _f(t[-1], 3)

    verdict = "stable"
    reasons = []
    if not ok or t[-1] < tf - 1e-3:
        verdict = "failed"
        reasons.append("The simulation stopped early, usually a sign of instability or numerical collapse.")
    if events and float(V[-1].min()) < 0.05 and (not gen_names or metrics.get("angle_stable", True)):
        verdict = "failed"
        reasons.append("A bus voltage stayed near zero after every fault had cleared. The RMS solver "
                       "has landed on a non-physical solution, so this run can't be trusted.")
    if gen_names and not metrics["angle_stable"]:
        verdict = "unstable"
        reasons.append(f"Rotor angles separated by more than {crit['angle_limit']}°: loss of synchronism.")
    if events and not metrics.get("v_recovery_ok", True):
        if verdict == "stable":
            verdict = "warning"
        reasons.append(f"{len(recov)} bus(es) stayed below {crit['v_recover']} pu "
                       f"{crit['t_recover']} s after the event cleared.")
    for key, cmp_, msg in (("f_min", lambda a, b: a < b, "below"), ("f_max", lambda a, b: a > b, "above")):
        if crit.get(key) and metrics.get("f_nadir") is not None:
            val = metrics["f_nadir"] if key == "f_min" else metrics["f_zenith"]
            if cmp_(val, float(crit[key])):
                if verdict == "stable":
                    verdict = "warning"
                reasons.append(f"Frequency went {msg} {crit[key]} Hz.")
    metrics["init_mismatch"] = _f(init_mismatch, 6)
    if metrics.get("flat_start_ok") is False:
        if init_mismatch is not None and init_mismatch < 1e-3:
            # started in balance, then moved on its own: a growing oscillation
            verdict = "unstable"
            reasons.insert(0, "The grid with this connection is unstable on its own: it started in balance, "
                              "but oscillations grew before any fault happened "
                              f"({metrics['pre_event_drift']['f']} Hz drift). This often means the point is too "
                              "weak for an inverter plant of this size, or controls are poorly tuned.")
        else:
            if verdict == "stable":
                verdict = "warning"
            reasons.append("The system was not at steady state before the first event "
                           f"(drift {metrics['pre_event_drift']['v']} pu, {metrics['pre_event_drift']['f']} Hz). "
                           "Dynamic data probably don't match the load flow; results are unreliable.")
    if verdict == "stable":
        reasons.append("Machines stayed in synchronism and voltages recovered within the criteria.")

    n_dyn = sum(ss.models[m].n for m in SYNC_GEN_MODELS + IBR_MODELS if m in ss.models)
    method = (f"ANDES time-domain (RMS) simulation: implicit {ss.TDS.config.method} integration, "
              f"step {float(ss.TDS.config.tstep) * 1000:.0f} ms (shortened around switching events), "
              f"{float(tf):g} s simulated, {n_dyn} machine and inverter models")
    return dict(t=tt.round(4).tolist(), series=series, metrics=metrics,
                verdict=verdict, reasons=reasons, freq=fn, events=events, tf=tf,
                has_ibr=bool(ibr_names), notes=[], method=method)


# --------------------------------------------------------------------------
# Grid strength: short-circuit level and SCR (IEC 60909 equivalent source)
# --------------------------------------------------------------------------
def _ybus(ss, include_shunts: bool = False):
    """Positive-sequence bus admittance matrix from the same branch model ANDES
    uses in the load flow. For short circuits (IEC 60909) line charging and
    shunts are left out (include_shunts=False)."""
    import scipy.sparse as sp
    nb = ss.Bus.n
    pos = {str(b): k for k, b in enumerate(ss.Bus.idx.v)}
    rows, cols, vals = [], [], []
    L = ss.Line
    for k in range(L.n):
        if not L.u.v[k]:
            continue
        i, j = pos[str(L.bus1.v[k])], pos[str(L.bus2.v[k])]
        ys = complex(L.ghk.v[k], L.bhk.v[k])               # series admittance (ANDES sign convention)
        ysh = complex(L.gh.v[k], L.bh.v[k]) if include_shunts else 0
        it, it2, phi = L.itap.v[k], L.itap2.v[k], L.phi.v[k]
        rows += [i, j, i, j]
        cols += [i, j, j, i]
        vals += [it2 * (ys + ysh), ys + ysh, -it * ys * np.exp(1j * phi), -it * ys * np.exp(-1j * phi)]
    if include_shunts:
        for k in range(ss.Shunt.n):
            if ss.Shunt.u.v[k]:
                b = pos[str(ss.Shunt.bus.v[k])]
                rows.append(b); cols.append(b); vals.append(complex(ss.Shunt.g.v[k], ss.Shunt.b.v[k]))
    Y = sp.csc_matrix((vals, (rows, cols)), shape=(nb, nb), dtype=complex)   # duplicates are summed
    return Y.tolil(), pos


def grid_strength(spec: dict, buses: list | None = None, c_max: float = 1.1) -> dict:
    """
    Three-phase short-circuit level at each bus by the IEC 60909 equivalent
    voltage source: Sk'' = c * Sbase / |Zth|, where Zth is the Thevenin impedance
    of the network with every synchronous machine represented by its subtransient
    reactance. Loads, line charging and inverter plants are left out, as the
    standard does for the maximum case without correction factors.
    """
    ss = build_system(spec)
    solve_pf(ss, spec.get("pv2pq", True), spec=spec)   # also completes the branch services
    mva = ss.config.mva
    Y, pos = _ybus(ss, include_shunts=False)
    assumed = []
    machine = {}
    for m, xname in (("GENROU", "xd2"), ("GENCLS", "xd1")):
        mdl = ss.models.get(m)
        if mdl is not None and mdl.n:
            for k in range(mdl.n):
                if mdl.u.v[k]:
                    machine[str(mdl.gen.v[k])] = float(getattr(mdl, xname).v[k])
    for mdl_name in ("Slack", "PV"):
        mdl = ss.models[mdl_name]
        for k in range(mdl.n):
            if not mdl.u.v[k]:
                continue
            gid = str(mdl.idx.v[k])
            if gid == "PV_conn":
                continue          # the new inverter plant is not part of the existing grid's strength
            x = machine.get(gid)
            if x is None or x <= 0:
                sn = float(mdl.Sn.v[k]) if float(mdl.Sn.v[k]) > 0 else mva
                x = 0.25 * mva / sn
                assumed.append(gid)
            Y[pos[str(mdl.bus.v[k])], pos[str(mdl.bus.v[k])]] += 1 / complex(0, x)
    import scipy.sparse.linalg as spla
    Y = Y.tocsc()
    diag = Y.diagonal()
    live = [k for k in range(ss.Bus.n) if float(ss.Bus.u.v[k]) > 0 and abs(diag[k]) > 1e-9]
    Yl = Y[live][:, live].tocsc()
    try:
        lu = spla.splu(Yl)
    except RuntimeError as e:
        raise StudyError("Could not compute short-circuit levels: part of the network has no source.") from e
    want = None if not buses else {str(b) for b in buses}
    sel = [n for n, k in enumerate(live) if want is None or str(ss.Bus.idx.v[k]) in want]
    capped = 0
    if want is None and len(sel) > 1500:
        # national cases: the 1500 buses at the highest voltages (the transmission grid)
        sel.sort(key=lambda n: -float(ss.Bus.Vn.v[live[n]]))
        capped, sel = len(sel) - 1500, sel[:1500]
    zdiag = {}
    for s0 in range(0, len(sel), 256):
        part = sel[s0:s0 + 256]
        rhs = np.zeros((len(live), len(part)), dtype=complex)
        rhs[part, np.arange(len(part))] = 1.0
        zc = lu.solve(rhs)
        for c, n in enumerate(part):
            zdiag[n] = zc[n, c]
    out = {}
    for n in sel:
        k = live[n]
        bid = str(ss.Bus.idx.v[k])
        z = zdiag[n]
        if not np.isfinite(z) or abs(z) > 1e5:
            continue
        sk = c_max * mva / abs(z)
        vn = float(ss.Bus.Vn.v[k])
        out[bid] = dict(bus=_plain(ss.Bus.idx.v[k]), sk_mva=_f(sk, 1),
                        ik_ka=_f(sk / (math.sqrt(3) * vn), 2) if vn > 0 else None,
                        x_r=_f(z.imag / z.real, 1) if abs(z.real) > 1e-9 else None, kv=_f(vn, 1))
    return dict(buses=out, c=c_max, assumed_machines=assumed, not_computed=capped,
                method="IEC 60909 equivalent voltage source, maximum case (c = 1.1), no correction factors"
                + (f"; {capped} lower-voltage buses not computed (name the buses to include them)" if capped else ""))
