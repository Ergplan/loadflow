"""
Export PSS/E cases (.sav, with optional .snp or .dyr) to RAW + DYR files that
GridFold AI can upload.

Runs on a Windows PC with a licensed PSS/E (version 33, 34 or 35), using the
Python that comes with PSS/E. GridFold AI never needs PSS/E itself.

Usage (from a Command Prompt):

    python psse_export.py  C:\\studies\\in  C:\\studies\\out
    python psse_export.py  C:\\studies\\in  C:\\studies\\out  --psse 35 --raw-version 33
    python psse_export.py  C:\\studies\\in  C:\\studies\\out  --watch

For every NAME.sav in the input folder it writes NAME.raw to the output folder.
If NAME.snp is next to it, the dynamic data is written as NAME.dyr; if a
NAME.dyr is next to it, it is copied. --watch keeps running and converts new
or changed files every 30 seconds. A log is written to export_log.txt.

Written for Python 2.7 and 3.x, so it works with every PSS/E version from 33.
"""
from __future__ import print_function

import argparse
import glob
import os
import shutil
import sys
import time

# Where PSS/E is usually installed. Use --psse-path if yours is elsewhere.
DEFAULT_PATHS = {
    "33": [r"C:\Program Files (x86)\PTI\PSSE33\PSSBIN", r"C:\Program Files\PTI\PSSE33\PSSBIN"],
    "34": [r"C:\Program Files\PTI\PSSE34\PSSPY27", r"C:\Program Files\PTI\PSSE34\PSSPY37",
           r"C:\Program Files (x86)\PTI\PSSE34\PSSPY27"],
    "35": [r"C:\Program Files\PTI\PSSE35\35.6\PSSPY39", r"C:\Program Files\PTI\PSSE35\35.5\PSSPY39",
           r"C:\Program Files\PTI\PSSE35\35.4\PSSPY39", r"C:\Program Files\PTI\PSSE35\35.3\PSSPY37"],
}


def log(msg, fh=None):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line)
    if fh:
        fh.write(line + "\n")
        fh.flush()


def start_psse(version, path=None):
    """Put PSS/E's Python folder on the path and start psspy."""
    tried = [path] if path else DEFAULT_PATHS.get(version, [])
    for p in tried:
        if p and os.path.isdir(p):
            sys.path.insert(0, p)
            os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
            bin_dir = os.path.join(os.path.dirname(p), "PSSBIN")
            if os.path.isdir(bin_dir):
                os.environ["PATH"] = bin_dir + os.pathsep + os.environ["PATH"]
            break
    else:
        raise SystemExit("PSS/E {} was not found in: {}. Use --psse-path to point at the folder "
                         "that contains psspy.".format(version, "; ".join(tried)))
    try:
        if version == "35":
            import psse35  # noqa: F401  (sets up the PSS/E 35 environment)
        elif version == "34":
            import psse34  # noqa: F401
    except ImportError:
        pass
    import psspy
    try:
        import redirect
        redirect.psse2py()
    except ImportError:
        pass
    psspy.throwPsseExceptions = False
    ierr = psspy.psseinit(150000)
    if ierr:
        raise SystemExit("psspy.psseinit failed with error {}".format(ierr))
    psspy.progress_output(6, "", [0, 0])   # keep PSS/E quiet
    return psspy


def export_one(psspy, sav, out_dir, raw_version, fh):
    stem = os.path.splitext(os.path.basename(sav))[0]
    raw_out = os.path.join(out_dir, stem + ".raw")
    ierr = psspy.case(sav)
    if ierr:
        log("FAILED  {}: could not open the case (psspy.case error {})".format(sav, ierr), fh)
        return False
    ierr = None
    if hasattr(psspy, "writerawversion"):
        ierr = psspy.writerawversion(str(raw_version), 0, raw_out)
    if ierr is None or ierr:
        # older PSS/E: write RAW in its own version
        ierr = psspy.rawd_2(0, 1, [1, 1, 1, 0, 0, 0, 0], 0, raw_out)
    if ierr:
        log("FAILED  {}: could not write RAW (error {})".format(sav, ierr), fh)
        return False
    msg = "OK      {} -> {}".format(os.path.basename(sav), os.path.basename(raw_out))

    snp = os.path.splitext(sav)[0] + ".snp"
    dyr = os.path.splitext(sav)[0] + ".dyr"
    dyr_out = os.path.join(out_dir, stem + ".dyr")
    if os.path.exists(dyr):
        shutil.copy2(dyr, dyr_out)
        msg += " + " + os.path.basename(dyr_out) + " (copied)"
    elif os.path.exists(snp):
        ierr = psspy.rstr(snp)
        if ierr:
            msg += "; snapshot could not be read (error {})".format(ierr)
        else:
            ierr = psspy.dyda(0, 1, [0, 0], 0, dyr_out)
            msg += " + " + os.path.basename(dyr_out) if not ierr else "; DYR not written (error {})".format(ierr)
    log(msg, fh)
    return True


def run(args):
    if not os.path.isdir(args.input):
        raise SystemExit("Input folder not found: " + args.input)
    if not os.path.isdir(args.output):
        os.makedirs(args.output)
    psspy = start_psse(args.psse, args.psse_path)
    fh = open(os.path.join(args.output, "export_log.txt"), "a")
    done = {}
    while True:
        for sav in sorted(glob.glob(os.path.join(args.input, "*.sav"))):
            stamp = os.path.getmtime(sav)
            if done.get(sav) == stamp:
                continue
            try:
                export_one(psspy, sav, args.output, args.raw_version, fh)
            except Exception as e:  # noqa: BLE001
                log("FAILED  {}: {}".format(sav, e), fh)
            done[sav] = stamp
        if not args.watch:
            break
        time.sleep(30)
    log("Finished. Upload the .raw (and .dyr) files to GridFold AI.", fh)
    fh.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Export PSS/E .sav (+ .snp) to RAW + DYR for GridFold AI")
    ap.add_argument("input", help="folder with .sav files (and optional .snp/.dyr with the same name)")
    ap.add_argument("output", help="folder for the .raw/.dyr files")
    ap.add_argument("--psse", default="35", choices=["33", "34", "35"], help="PSS/E version installed (default 35)")
    ap.add_argument("--psse-path", default=None, help="folder that contains psspy, if not the usual place")
    ap.add_argument("--raw-version", default="33", choices=["33", "34", "35"],
                    help="RAW version to write (default 33, read directly by the engine)")
    ap.add_argument("--watch", action="store_true", help="keep running and convert new or changed files")
    run(ap.parse_args())
