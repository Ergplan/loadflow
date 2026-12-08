"""
Export PSS/E load-flow results for checking GridFold AI against PSS/E.

Run inside PSS/E (34 or 35): File > Run Automation File > this script.
(Standalone: start PSS/E's Python with psspy on the path and run it; it calls psseinit.)

For each case listed in CASES it reads the RAW file, solves it with full Newton
(FNSL) twice, and writes the results:

  A_locked   taps, phase shifters, DC taps and switched shunts locked; area
             interchange off; reactive limits applied at once. A plain Newton
             solve: the first comparison.
  B_adjust   the same, with transformer taps, phase shifters, DC taps and
             switched shunts free to adjust (as in a normal planning study).

Output, next to this script:  gridfold_reference/<case>/<variant>/
  buses.csv      number, name, base kV, type, area, voltage (pu), angle (deg)
  branches.csv   from bus, to bus, circuit, P and Q at the from end (MW, Mvar),
                 each branch from both ends
  machines.csv   bus, id, P (MW), Q (Mvar)
  summary.txt    PSS/E version, solution options, converged or not, totals
  progress.log   PSS/E's own solution log (iterations and mismatches)

Zip the gridfold_reference folder and send it back. It holds planning data:
keep it within the people who already have the case.

Nothing in the case is changed or saved.
"""
from __future__ import print_function

import csv
import os
import sys

# ---------------------------------------------------------------- edit this
# Full paths to the RAW files, and the PSS/E version they are written in.
CASES = [
    # (r"C:\cases\NR_Latest_Basecase03092024_Ver34.raw", "34"),
    # (r"C:\cases\UP_STU_case.raw", "34"),
]
# ----------------------------------------------------------------------------

try:
    import psspy
except ImportError:                       # standalone: find PSS/E's Python package
    for mod in ("psse35", "psse34"):
        try:
            __import__(mod)
            break
        except ImportError:
            pass
    import psspy

HERE = os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else __file__))
OUT = os.path.join(HERE, "gridfold_reference")

# FNSL options: taps, area interchange, phase shift, DC taps, switched shunts,
# flat start, var limits (0 = apply at once), non-divergent
VARIANTS = [
    ("A_locked", [0, 0, 0, 0, 0, 0, 0, 0]),
    ("B_adjust", [1, 0, 1, 1, 1, 0, 0, 0]),
]


def writer(path):
    f = open(path, "wb" if sys.version_info[0] < 3 else "w", **({} if sys.version_info[0] < 3 else {"newline": ""}))
    return f, csv.writer(f)


def read_case(raw, ver):
    try:
        ierr = psspy.readrawversion(0, str(ver), raw)
    except AttributeError:               # older PSS/E: plain read
        ierr = psspy.read(0, raw)
    if ierr:
        raise RuntimeError("PSS/E could not read %s (error %s)" % (raw, ierr))


def export(folder):
    # buses (flag 2: every bus)
    _, (num, typ, area) = psspy.abusint(-1, 2, ["NUMBER", "TYPE", "AREA"])
    _, (name,) = psspy.abuschar(-1, 2, ["NAME"])
    _, (base, pu, ang) = psspy.abusreal(-1, 2, ["BASE", "PU", "ANGLED"])
    f, w = writer(os.path.join(folder, "buses.csv"))
    w.writerow(["bus", "name", "base_kv", "type", "area", "v_pu", "angle_deg"])
    for r in zip(num, name, base, typ, area, pu, ang):
        w.writerow([r[0], r[1].strip(), r[2], r[3], r[4], "%.6f" % r[5], "%.5f" % r[6]])
    f.close()

    # branch flows: in-service lines and transformers, each from both ends
    _, (fb, tb) = psspy.aflowint(-1, 1, 1, 3, 2, ["FROMNUMBER", "TONUMBER"])
    _, (cid,) = psspy.aflowchar(-1, 1, 1, 3, 2, ["ID"])
    _, (p, q) = psspy.aflowreal(-1, 1, 1, 3, 2, ["P", "Q"])
    f, w = writer(os.path.join(folder, "branches.csv"))
    w.writerow(["from_bus", "to_bus", "ckt", "p_mw", "q_mvar"])
    for r in zip(fb, tb, cid, p, q):
        w.writerow([r[0], r[1], r[2].strip(), "%.4f" % r[3], "%.4f" % r[4]])
    f.close()

    # in-service machines
    _, (mb,) = psspy.amachint(-1, 1, ["NUMBER"])
    _, (mid,) = psspy.amachchar(-1, 1, ["ID"])
    _, (pg, qg) = psspy.amachreal(-1, 1, ["PGEN", "QGEN"])
    f, w = writer(os.path.join(folder, "machines.csv"))
    w.writerow(["bus", "id", "p_mw", "q_mvar"])
    for r in zip(mb, mid, pg, qg):
        w.writerow([r[0], r[1].strip(), "%.4f" % r[2], "%.4f" % r[3]])
    f.close()


def totals():
    out = []
    for what in ("GEN", "LOAD", "LOSS"):
        try:
            ierr, c = psspy.systot(what)
            if not ierr:
                out.append("%s: %.1f MW, %.1f Mvar" % (what.lower(), c.real, c.imag))
        except Exception:                # not in every PSS/E version
            pass
    return out


def version():
    try:
        v = psspy.psseversion()
        return "PSS/E %s.%s.%s" % (v[1], v[2], v[3])
    except Exception:
        return "PSS/E (version not read)"


def main():
    if not CASES:
        print("Edit CASES at the top of this script: the RAW files to export.")
        return
    try:
        psspy.psseinit(200000)           # harmless inside the PSS/E GUI
    except Exception:
        pass
    for raw, ver in CASES:
        tag = os.path.splitext(os.path.basename(raw))[0]
        for vname, opts in VARIANTS:
            folder = os.path.join(OUT, tag, vname)
            if not os.path.isdir(folder):
                os.makedirs(folder)
            psspy.progress_output(2, os.path.join(folder, "progress.log"), [0, 0])
            read_case(raw, ver)
            psspy.fnsl(opts)
            ok = psspy.solved() == 0
            psspy.progress_output(1, "", [0, 0])
            export(folder)
            with open(os.path.join(folder, "summary.txt"), "w") as s:
                s.write("\n".join([version(), "case: " + raw, "RAW version: " + str(ver),
                                   "variant: " + vname, "FNSL options: " + str(opts),
                                   "converged: " + ("yes" if ok else "NO (solved() = %s)" % psspy.solved())]
                                  + totals()) + "\n")
            print("%s %s: %s" % (tag, vname, "converged" if ok else "NOT converged"))
    print("Done. Zip this folder and send it back: " + OUT)


main()
