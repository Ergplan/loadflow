"""
Check a PSS/E case against the solution stored in its own file.

    python3 tools/stored_check.py <case.raw | case.zip> [--top 25]

A RAW file saved after a load flow carries the solving program's bus voltages and
generator outputs. This script

1. solves the case with the engine and compares every bus voltage with the stored one,
   by area;
2. puts the stored voltages and generator Mvar into the engine's own network and
   reports where power does not balance. A bus that does not balance points at
   equipment the engine models differently from the program that solved the case.
   Two neighbouring buses with large, opposite MW mismatches across a short branch
   usually mean the stored voltages there are stale (the case was edited after it was
   solved), not a modelling difference.

Units the engine adds as equivalents (HVDC, FACTS) have no stored output: their buses
show their Mvar as mismatch and are marked.
"""
from __future__ import annotations

import argparse
import collections
import csv
import io
import os
import shutil
import sys
import tempfile
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
from gridfold_engine import core as E  # noqa: E402
from gridfold_engine import psse_convert as C  # noqa: E402


def _rows(text: str, start: int, stop_word: str):
    lines = text.splitlines()
    out = []
    for ln in lines[start:]:
        s = ln.split("/")[0].strip()
        if not s or s.startswith("@!"):
            continue
        if s == "0" or s.startswith("0 ") or s.startswith("0,") or stop_word in ln.upper():
            break
        out.append([x.strip() for x in next(csv.reader(io.StringIO(s), skipinitialspace=True, quotechar="'"))])
    return out


def load(path: str, work: str):
    """(file the engine solves, stored buses {id: (vm, va_rad, area, kv, name, type)}, stored gen Mvar per bus)."""
    if path.lower().endswith(".zip"):
        z = zipfile.ZipFile(path)
        name = next(n for n in z.namelist() if n.lower().endswith((".raw", ".rawx")))
        path = os.path.join(work, os.path.basename(name))
        with open(path, "wb") as f:
            f.write(z.read(name))
    text = open(path, encoding="latin-1").read()
    ver = C.raw_version(text[:4000]) or 33
    qg: dict = collections.defaultdict(float)
    if ver >= 34 or text.lstrip().startswith("{"):
        net = C.read_rawx(text) if text.lstrip().startswith("{") else C.read_raw35(text)
        body, _ = C.write_raw33(net)               # moves devices of merged buses onto the kept bus
        out = os.path.join(work, "case33.raw")
        with open(out, "w", encoding="latin-1") as f:
            f.write(body)
        st = {str(b["ibus"]): (float(b["vm"]), np.radians(float(b["va"])), int(b.get("area") or 0),
                               float(b.get("baskv") or 0), str(b.get("name", "")).strip("' "), int(b.get("ide") or 1))
              for b in net["bus"]}
        for g in net.get("generator", []):
            if int(g.get("stat") or 0) == 1:
                qg[str(abs(int(g["ibus"])))] += float(g.get("qg") or 0)
        return out, st, qg
    out = os.path.join(work, os.path.basename(path))
    shutil.copyfile(path, out)
    E.sanitize_raw(out)
    text = open(out, encoding="latin-1").read()
    st = {r[0]: (float(r[7]), np.radians(float(r[8])), int(r[4]), float(r[2]), r[1], int(r[3]))
          for r in _rows(text, 3, "END OF BUS") if len(r) > 8}
    lines = text.splitlines()
    g0 = next(i for i, ln in enumerate(lines) if "BEGIN GENERATOR" in ln.upper())
    for r in _rows(text, g0 + 1, "END OF GENERATOR"):
        if len(r) > 14 and int(float(r[14])) == 1:
            qg[r[0]] += float(r[3])
    return out, st, qg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--top", type=int, default=25)
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="stored_")
    path, st, qg = load(a.case, work)
    spec = {**E.DEFAULT_SPEC, "source": {"kind": "upload", "main": path, "name": os.path.basename(a.case)}}

    # 1. the engine's own solution against the stored voltages
    r = E.run_loadflow(spec)
    print(f"Engine load flow: {'converged' if r['converged'] else 'DID NOT CONVERGE'}")
    by = collections.defaultdict(list)
    dv = []
    for b in r.get("buses", []):
        k = str(b["idx"])
        if k in st and st[k][5] != 4 and b["v"] > 0.3:
            d = b["v"] - st[k][0]
            dv.append(abs(d))
            by[st[k][2]].append(d)
    if dv:
        dv = np.array(dv)
        print(f"  voltage vs stored: median {np.median(dv):.4f} pu, 95% within {np.percentile(dv, 95):.4f}, "
              f"max {dv.max():.3f}; {int((dv > 0.01).sum())} buses beyond 0.01 pu")
        print("  areas furthest from the stored voltages (mean difference):")
        for ar, v in sorted(by.items(), key=lambda x: -abs(np.mean(x[1])))[:8]:
            print(f"    area {ar:6d}  {len(v):5d} buses  {np.mean(v):+.4f} pu")

    # 2. the stored solution in the engine's network
    ss = E.build_system(spec)
    ss.PFlow.init()
    mva = ss.config.mva
    y = ss.dae.y
    ids = [str(b) for b in ss.Bus.idx.v]
    for k, b in enumerate(ids):
        if b in st:
            y[ss.Bus.v.a[k]] = st[b][0]
            y[ss.Bus.a.a[k]] = st[b][1]
    units = collections.Counter(str(b) for b in ss.PV.bus.v)
    no_stored = set()
    for k in range(ss.PV.n):
        b = str(ss.PV.bus.v[k])
        if b in qg:
            y[ss.PV.q.a[k]] = qg[b] / mva / units[b]
        else:
            no_stored.add(b)
    for k in range(ss.Slack.n):
        b = str(ss.Slack.bus.v[k])
        y[ss.Slack.q.a[k]] = qg.get(b, 0.0) / mva
    ss.vars_to_models()
    ss.PFlow.fg_update()
    g = ss.dae.g
    on = np.array(ss.Bus.u.v) > 0
    slack = {str(b) for b in ss.Slack.bus.v}
    dP = np.array([g[ss.Bus.a.a[k]] for k in range(ss.Bus.n)]) * mva
    dQ = np.array([g[ss.Bus.v.a[k]] for k in range(ss.Bus.n)]) * mva
    for k, b in enumerate(ids):
        if b in slack:
            dP[k] = 0.0                      # the swing bus takes whatever is left
    print(f"\nStored solution in the engine's network: |dP| {np.abs(dP[on]).sum():,.0f} MW, "
          f"|dQ| {np.abs(dQ[on]).sum():,.0f} Mvar in total over {int(on.sum()):,} buses")
    area = collections.defaultdict(lambda: [0.0, 0.0, 0])
    for k, b in enumerate(ids):
        if on[k] and b in st:
            area[st[b][2]][0] += abs(dP[k])
            area[st[b][2]][1] += abs(dQ[k])
            area[st[b][2]][2] += 1
    print("  areas with the most mismatch:")
    for ar, (p, q, n) in sorted(area.items(), key=lambda x: -(x[1][0] + x[1][1]))[:8]:
        print(f"    area {ar:6d}  {n:5d} buses  |dP| {p:9.1f} MW  |dQ| {q:9.1f} Mvar")
    print("  buses:")
    for k in np.argsort(-(np.abs(dP) + np.abs(dQ)) * on)[:a.top]:
        b = ids[k]
        s_ = st.get(b, (0, 0, 0, 0, "?", 0))
        mark = "  (equivalent unit, no stored output)" if b in no_stored else ""
        print(f"    {b:>8} {s_[4][:16]:16} {s_[3]:6.1f} kV  area {s_[2]:5d}  V {s_[0]:.4f}  "
              f"dP {dP[k]:9.2f}  dQ {dQ[k]:9.2f}{mark}")


if __name__ == "__main__":
    main()
