"""
Check the engine against public PSS/E cases whose files carry a solved state.

A RAW file saved after a load flow holds the solving program's bus voltages and
angles. This script downloads public cases, solves each with the engine from the
case's own starting point, and compares every bus with the stored answer.

    python3 tools/reference_cases.py               # download (once) and check all
    python3 tools/reference_cases.py --only nz     # one family

Files go to ~/gridfold-data/reference (outside the repository). Sources:
  tamu  Texas A&M synthetic grids (ACTIVSg2000, ACTIVSg10k), solved in PowerWorld;
        free for commercial or non-commercial use
  nz    New Zealand Electricity Authority: Transpower's North and South Island
        cases (PSS/E v32, exported from PowerFactory)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
from gridfold_engine import core as E  # noqa: E402

DATA = os.path.expanduser(os.environ.get("GRIDFOLD_REFERENCE", "~/gridfold-data/reference"))
GD = "https://drive.usercontent.google.com/download?id={}&export=download&confirm=t"
NZ = ("https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Transmission/"
      "PowerSystemAnalysis/PSSErawFiles/{}")
CASES = {
    "tamu": [("ACTIVSg2000", GD.format("1tOIK_RVQaZZDo_oIi75bVdPsAlQ7J1l9"), ".RAW"),
             ("ACTIVSg10k", GD.format("1q_xgort7hrUg25DR2T5TvIcai-QXFILd"), "ACTIVSg10k.RAW")],
    "nz": [(n, NZ.format(n + ".raw"), None) for n in
           ("202008_NI_peakload_v32", "202008_NI_lightload_v32", "202008_SI_peakload_v32", "202008_SI_lightload_v32")],
}


def fetch(family: str, name: str, url: str, member: str | None) -> str:
    """The case's RAW file, downloaded once; a sanitised copy is what the engine reads."""
    folder = os.path.join(DATA, family)
    os.makedirs(folder, exist_ok=True)
    raw = os.path.join(folder, name + ".raw")
    if not os.path.exists(raw):
        with urllib.request.urlopen(url, timeout=300) as r:
            blob = r.read()
        if member:
            z = zipfile.ZipFile(io.BytesIO(blob))
            pick = next(i for i in z.namelist() if i.upper().endswith(member.upper()))
            blob = z.read(pick)
        with open(raw, "wb") as f:
            f.write(blob)
    work = os.path.join(folder, "solve", name + ".raw")
    os.makedirs(os.path.dirname(work), exist_ok=True)
    shutil.copyfile(raw, work)
    E.sanitize_raw(work)
    return work


def stored(path: str) -> dict:
    """Bus number -> (type, VM, VA) from the bus block."""
    out = {}
    with open(path, encoding="latin-1") as f:
        lines = f.read().splitlines()
    for ln in lines[3:]:
        s = ln.split("/")[0].strip()
        if not s or s.startswith("@!"):
            continue
        if s == "0" or s.startswith("0 ") or s.startswith("0,"):
            break
        row = [x.strip() for x in next(csv.reader(io.StringIO(s), skipinitialspace=True, quotechar="'"))]
        if len(row) >= 9:
            out[row[0]] = (int(row[3]), float(row[7]), float(row[8]))
    return out


def check(path: str) -> dict:
    st = stored(path)
    t = time.time()
    r = E.run_loadflow({**E.DEFAULT_SPEC, "source": {"kind": "upload", "main": path, "name": os.path.basename(path)}})
    sec = time.time() - t
    v = {str(b["idx"]): (b["v"], b["angle"]) for b in r["buses"]}
    dv, da, worst = [], [], []
    for k, (ide, vm, va) in st.items():
        if ide == 4 or k not in v or v[k][0] < 0.3:
            continue
        dv.append(abs(v[k][0] - vm))
        da.append(v[k][1] - va)
        worst.append((abs(v[k][0] - vm), k, vm, round(v[k][0], 4)))
    dv, da = np.array(dv), np.array(da)
    da = np.abs(da - np.median(da))             # the angle reference may differ
    worst.sort(reverse=True)
    return dict(case=os.path.basename(path), buses=len(st), converged=r["converged"], seconds=round(sec, 1),
                median_dv=round(float(np.median(dv)), 5), p95_dv=round(float(np.percentile(dv, 95)), 4),
                max_dv=round(float(dv.max()), 4), max_dangle_deg=round(float(da.max()), 2),
                over_10mpu=int((dv > 0.01).sum()),
                worst=[dict(bus=w[1], stored=w[2], engine=w[3]) for w in worst[:3] if w[0] > 0.005])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=sorted(CASES))
    a = ap.parse_args()
    rows = []
    for fam, cases in CASES.items():
        if a.only and fam != a.only:
            continue
        for name, url, member in cases:
            try:
                rows.append(check(fetch(fam, name, url, member)))
            except Exception as e:  # noqa: BLE001
                rows.append(dict(case=name, error=str(e)[:200]))
            print(json.dumps(rows[-1]), flush=True)
    print("\n%-28s %7s %5s %9s %8s %8s %8s" % ("case", "buses", "conv", "median dV", "p95 dV", "max dV", "max dA"))
    for r in rows:
        if "error" in r:
            print("%-28s  error: %s" % (r["case"], r["error"]))
        else:
            print("%-28s %7d %5s %9.5f %8.4f %8.4f %8.2f" % (r["case"], r["buses"], "yes" if r["converged"] else "NO",
                                                             r["median_dv"], r["p95_dv"], r["max_dv"], r["max_dangle_deg"]))


if __name__ == "__main__":
    main()
