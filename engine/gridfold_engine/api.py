"""
GridFold engine API (runs on the Mac mini).

All study state lives in the request: a "spec" says which network (a stock case or
an uploaded case id) and what scenario to apply. Uploaded network files are kept on
disk by content hash. Long studies run as jobs in a process pool; the web app polls.

Run:  uvicorn gridfold_engine.api:app --host 127.0.0.1 --port 8070
"""
from __future__ import annotations

import asyncio
import concurrent.futures as cf
import hashlib
import shutil
import json
import multiprocessing as mp
import os
import re
import threading
import time
import uuid
from copy import deepcopy

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import agent as A
from . import core as E
from . import psse_convert as C
from . import packs as P
from . import worker as W

VERSION = "0.2.0"
TOKEN = os.environ.get("ENGINE_TOKEN", "")
WORKERS = int(os.environ.get("ENGINE_WORKERS", max(2, (os.cpu_count() or 4) - 2)))
JOB_TTL = 3 * 3600
MAX_UPLOAD_MB = float(os.environ.get("GRIDFOLD_MAX_UPLOAD_MB", 60))
MAX_RUNNING = int(os.environ.get("GRIDFOLD_MAX_JOBS", WORKERS * 3))
AI_PER_HOUR = int(os.environ.get("GRIDFOLD_AI_PER_HOUR", 12))       # per visitor
AI_PER_DAY = int(os.environ.get("GRIDFOLD_AI_PER_DAY", 60))         # whole engine
AI_PROMPT_CHARS = 2000
_ai_log: list[tuple[float, str]] = []

app = FastAPI(title="GridFold engine", version=VERSION)
if not TOKEN:
    print("[gridfold] WARNING: ENGINE_TOKEN is not set, so anyone who can reach this port can run studies.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.add_middleware(GZipMiddleware, minimum_size=4096)     # national cases: MB-sized results over the tunnel

_pool: cf.ProcessPoolExecutor | None = None
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
LIVE: dict[str, object] = {}      # job id -> shared dict a worker process writes into while it runs
_mgr = None


def live_dict():
    """A dict worker processes can write into (each N-1 outage as it is solved). None if unavailable:
    the study then runs as before, just without the outage-by-outage view."""
    global _mgr
    try:
        if _mgr is None:
            _mgr = mp.get_context("spawn").Manager()
        return _mgr.dict()
    except Exception as e:  # noqa: BLE001
        print(f"[gridfold] live progress unavailable: {e}")
        return None


def pool() -> cf.ProcessPoolExecutor:
    global _pool
    if _pool is None:
        _pool = cf.ProcessPoolExecutor(max_workers=WORKERS, mp_context=mp.get_context("spawn"),
                                       initializer=W.init_worker)
    return _pool


def auth(x_engine_token: str = Header(default="")):
    if TOKEN and x_engine_token != TOKEN:
        raise HTTPException(401, "Engine token missing or wrong.")


def run_sync(name: str, *args):
    """Run an engine function in a worker process and unwrap the result."""
    out = pool().submit(W.call, name, *args).result()
    if "error" in out:
        raise E.StudyError(out["error"])
    return out["ok"]


@app.on_event("startup")
def _startup():
    # warm every worker so the first study does not pay for ANDES start-up
    for f in [pool().submit(W.warm) for _ in range(WORKERS)]:
        try:
            f.result(timeout=300)
        except Exception as e:  # noqa: BLE001
            print(f"[gridfold] a worker did not warm up: {e}")


@app.on_event("shutdown")
def _shutdown():
    """Stop the worker processes with the server (otherwise each restart leaves them running)."""
    global _pool
    if _pool is not None:
        procs = list(getattr(_pool, "_processes", {}).values())
        _pool.shutdown(wait=False, cancel_futures=True)
        for p in procs:
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass
        _pool = None


@app.get("/health")
def health():
    running = sum(1 for j in JOBS.values() if j["status"] == "running")
    return dict(ok=True, version=VERSION, workers=WORKERS, running_jobs=running, ai=A.available(), ai_model=A.MODEL,
                engine=f"ANDES {E.andes.__version__}", time=time.time())


@app.get("/stock", dependencies=[Depends(auth)])
def stock():
    return [dict(key=k, label=v["label"]) for k, v in E.STOCK_CASES.items()]


class SpecReq(BaseModel):
    spec: dict


CASE_ID = re.compile(r"^[0-9a-f]{16}$")


def check_source(spec: dict) -> None:
    """Requests come from the public website through the proxy: only a built-in case or
    an uploaded case id may be named, never a path on this computer."""
    src = spec.get("source") or {}
    kind = src.get("kind")
    if kind == "stock" and str(src.get("key")) in E.STOCK_CASES:
        return
    if kind == "case" and CASE_ID.match(str(src.get("id", ""))):
        return
    raise HTTPException(400, "Unknown network: choose a built-in case or upload a file.")


def full_spec(s: dict) -> dict:
    check_source(s or {})
    out = deepcopy(E.DEFAULT_SPEC)
    for k, v in (s or {}).items():
        if k == "limits":
            out["limits"] = {**out["limits"], **(v or {})}
        else:
            out[k] = v
    return out


@app.post("/describe", dependencies=[Depends(auth)])
async def describe(req: SpecReq):
    try:
        return await asyncio.to_thread(run_sync, "describe", full_spec(req.spec))
    except E.StudyError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/network", dependencies=[Depends(auth)])
async def network(req: SpecReq):
    """All devices as spreadsheet tables (bus, load, machine, branch, shunt, area)."""
    try:
        return await asyncio.to_thread(run_sync, "network_tables", full_spec(req.spec))
    except E.StudyError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/strength", dependencies=[Depends(auth)])
async def strength(req: SpecReq):
    """Short-circuit level (grid strength) at every bus."""
    try:
        return await asyncio.to_thread(run_sync, "grid_strength", full_spec(req.spec))
    except E.StudyError as e:
        raise HTTPException(400, str(e)) from e


NET_EXT = (".raw", ".rawx", ".xlsx", ".json", ".m")


def _unpack(fname: str, data: bytes, limit: int) -> tuple[str, bytes, str | None, bytes]:
    """A .zip (one network file, and optionally a .dyr) or a .gz is opened in memory; nothing is
    extracted to disk. Returns (network name, bytes, dyr name, dyr bytes)."""
    low = fname.lower()
    if low.endswith(".gz"):
        import gzip
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
            out = g.read(limit + 1)
        if len(out) > limit:
            raise HTTPException(413, f"The unpacked file is over {MAX_UPLOAD_MB:g} MB.")
        return fname[:-3], out, None, b""
    if low.endswith(".zip"):
        import io
        import zipfile
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            raise HTTPException(400, "This .zip file could not be opened.") from e
        files = [i for i in z.infolist() if not i.is_dir() and not os.path.basename(i.filename).startswith(".")
                 and "__MACOSX" not in i.filename]
        nets = [i for i in files if os.path.splitext(i.filename)[1].lower() in NET_EXT]
        dyrs = [i for i in files if i.filename.lower().endswith(".dyr")]
        if len(nets) != 1:
            raise HTTPException(400, "The .zip must hold exactly one network file (.raw or .rawx)"
                                     + (f"; it holds {len(nets)}." if nets else "."))
        if len(dyrs) > 1:
            raise HTTPException(400, "The .zip holds more than one .dyr file; keep one.")
        pick = nets + dyrs
        if any(i.file_size > limit for i in pick):
            raise HTTPException(413, f"A file in the .zip is over {MAX_UPLOAD_MB:g} MB.")
        def read(i):
            with z.open(i) as f:
                b = f.read(limit + 1)
            if len(b) > limit:
                raise HTTPException(413, f"A file in the .zip is over {MAX_UPLOAD_MB:g} MB.")
            return b
        return (os.path.basename(nets[0].filename), read(nets[0]),
                os.path.basename(dyrs[0].filename) if dyrs else None, read(dyrs[0]) if dyrs else b"")
    return fname, data, None, b""


@app.post("/cases", dependencies=[Depends(auth)])
async def upload(main: UploadFile = File(...), add: UploadFile | None = File(None)):
    limit = int(MAX_UPLOAD_MB * 1024 * 1024)
    raw_name = main.filename or ""
    if os.path.splitext(raw_name)[1].lower() not in (".zip", ".gz") + NET_EXT + (".sav",):
        raise HTTPException(400, "The network file must be a PSS/E .raw or .rawx file (or MATPOWER .m / ANDES .xlsx), "
                                 "or a .zip holding one.")
    packed = await main.read(limit + 1)
    if len(packed) > limit:
        raise HTTPException(413, f"Files over {MAX_UPLOAD_MB:g} MB are not accepted.")
    mname, mbytes, zdyr_name, zdyr = _unpack(raw_name, packed, limit)
    ext = os.path.splitext(mname)[1].lower()
    if ext == ".sav":
        raise HTTPException(400, "A .sav file is PSS/E's own binary format, which only PSS/E can open. In PSS/E, save "
                                 "the case as a RAW file (File > Save, version 33, 34 or 35) and upload that.")
    if ext not in NET_EXT:
        raise HTTPException(400, "The network file must be a PSS/E .raw or .rawx file (or MATPOWER .m / ANDES .xlsx).")
    abytes = await add.read(limit + 1) if add is not None and add.filename else b""
    if len(abytes) > limit:
        raise HTTPException(413, f"Files over {MAX_UPLOAD_MB:g} MB are not accepted.")
    if add is not None and add.filename and not add.filename.lower().endswith(".dyr"):
        raise HTTPException(400, "The dynamic data file must be a PSS/E .dyr file.")
    add_name = add.filename if abytes else None
    if not abytes and zdyr:
        abytes, add_name = zdyr, zdyr_name
    cid = hashlib.sha256(mbytes + b"|" + abytes).hexdigest()[:16]
    folder = os.path.join(E.CASE_DIR, cid)
    os.makedirs(folder, exist_ok=True)
    meta_path = os.path.join(folder, "meta.json")
    if not os.path.exists(meta_path):
        with open(os.path.join(folder, "case" + ext), "wb") as f:
            f.write(mbytes)
        if abytes:
            with open(os.path.join(folder, "case.dyr"), "wb") as f:
                f.write(abytes)
        notes = []
        if ext in (".raw", ".rawx"):
            src = os.path.join(folder, "case" + ext)
            ver = C.raw_version(mbytes[:4000].decode("latin-1", "replace"))
            if ext == ".rawx" or (ver or 0) >= 34:
                os.replace(src, os.path.join(folder, "original" + ext))
                if ext == ".raw":       # export defects are repaired before the converter reads the file
                    notes += E.sanitize_raw(os.path.join(folder, "original.raw"))
                try:
                    notes += C.convert_file(os.path.join(folder, "original" + ext), os.path.join(folder, "case.raw"))
                except Exception as e:  # noqa: BLE001
                    shutil.rmtree(folder, ignore_errors=True)
                    raise HTTPException(400, f"Could not read this PSS/E version {ver or 35} file: {e}") from e
                ext = ".raw"
            notes += E.sanitize_raw(os.path.join(folder, "case.raw"))
        name = mname + (f" + {add_name}" if abytes else "")
        json.dump(dict(main="case" + ext, add="case.dyr" if abytes else None, name=name,
                       import_notes=notes, uploaded=time.time()), open(meta_path, "w"))
    meta = json.load(open(meta_path))
    spec = full_spec({"source": {"kind": "case", "id": cid}})
    try:
        case = await asyncio.to_thread(run_sync, "describe", spec)
    except E.StudyError as e:
        raise HTTPException(400, f"The file was saved but could not be read as a network: {e}") from e
    return dict(id=cid, case=case, import_notes=meta.get("import_notes", []))


def _clamp(p: dict) -> dict:
    """Keep study settings inside sensible bounds (the engine is shared)."""
    p = dict(p or {})

    def num(k, lo, hi):
        if p.get(k) is not None:
            try:
                p[k] = min(max(float(p[k]), lo), hi)
            except (TypeError, ValueError):
                p.pop(k)
    num("step", 0.005, 1.0); num("max_scale", 1.0, 5.0); num("v_hi", 0.8, 1.3); num("v_lo", 0.3, 1.2)
    num("top", 1, 500); num("verify_ac", 0, 20)
    for k in ("top", "verify_ac"):
        if k in p:
            p[k] = int(p[k])
    num("max_seconds", 10, 600); num("tf", 0.5, 60); num("hops", 1, 6); num("c", 0.9, 1.1)
    for k in ("buses", "branches", "events"):
        if isinstance(p.get(k), list):
            p[k] = p[k][:2000]
    if "scope" in p:
        sc = p["scope"] if isinstance(p["scope"], dict) else {}
        clean: dict = {}
        try:
            if sc.get("kv_min") is not None:
                clean["kv_min"] = min(max(float(sc["kv_min"]), 0.0), 1200.0)
        except (TypeError, ValueError):
            pass
        for k in ("areas", "zones", "buses"):
            if isinstance(sc.get(k), list):
                clean[k] = [str(x)[:24] for x in sc[k][:500]]
        p["scope"] = clean or None
    return p


def _ai_allowed(who: str) -> str | None:
    now = time.time()
    with LOCK:
        _ai_log[:] = [(t, w) for t, w in _ai_log if now - t < 86400]
        if len(_ai_log) >= AI_PER_DAY:
            return "The AI agent has reached today's limit on this engine. Typed commands still work."
        if sum(1 for t, w in _ai_log if w == who and now - t < 3600) >= AI_PER_HOUR:
            return "Too many agent requests from this browser in the last hour. Typed commands still work."
        _ai_log.append((now, who))
    return None


class JobReq(BaseModel):
    kind: str                 # loadflow | contingency | dynamics | connection_check | site_ranking
    spec: dict
    params: dict = {}


# job kind -> (worker function, (progress message, [(param, default), ...]))
STUDY_FUNCS = {
    "dcpf": ("dc_loadflow", ("DC load flow", [])),
    "ptdf": ("distribution", ("Distribution factors", [("branches", None)])),
    "dcc": ("dc_contingency", ("DC contingency screening", [("scope", None)])),
    "tlti": ("transfer_limit", ("Transfer limit", [("source", {}), ("sink", {}), ("contingencies", True)])),
    "pv": ("pv_curve", ("PV curve", [("step", 0.05), ("max_scale", 3.0), ("monitor", None)])),
    "qv": ("qv_curve", ("QV curve", [("bus", None), ("v_hi", 1.10), ("v_lo", 0.70), ("step", 0.02)])),
    "check": ("data_checks", ("Checking the data", [])),
    "redispatch": ("redispatch", ("Security-constrained redispatch", [("contingencies", True), ("costs", None), ("fixed", None), ("scope", None)])),
    "n11": ("n_1_1", ("N-1-1 screening", [("top", 60), ("verify_ac", 8), ("scope", None)])),
    "raw": ("export_raw", ("Saving the case as RAW", [("with_solution", True)])),
    "faults": ("run_faults", ("Fault study", [("buses", None), ("types", None), ("c", 1.1), ("detail_bus", None)])),
}


def _job_thread(jid: str, req: JobReq):
    job = JOBS[jid]

    def progress(step, total, msg):
        job.update(progress=round(step / max(total, 1), 3), message=msg)

    try:
        spec = full_spec(req.spec)
        p = _clamp(req.params)
        if req.kind == "loadflow":
            progress(0, 1, "Solving the load flow")
            res = run_sync("run_loadflow", spec)
        elif req.kind == "contingency":
            progress(0, 1, "Switching off each line and generator in turn")
            LIVE[jid] = live_dict()
            res = run_sync("run_contingency", spec, p.get("include_gens", True),
                           float(p.get("max_seconds", 240)), p.get("near_bus"), int(p.get("hops", 3)), LIVE[jid])
        elif req.kind == "dynamics":
            progress(0, 1, "Simulating the disturbance")
            res = run_sync("run_dynamics", spec, p.get("events", []), float(p.get("tf", 10)), p.get("criteria"))
        elif req.kind in STUDY_FUNCS:
            fn, args = STUDY_FUNCS[req.kind]
            progress(0, 1, args[0])
            res = run_sync(fn, spec, *[p.get(k, d) for k, d in args[1]])
        elif req.kind == "agent":
            job["steps"] = []
            res = A.run_agent(str(p.get("prompt", ""))[:AI_PROMPT_CHARS], spec, p.get("context") or {}, run_sync, progress, job["steps"])
        elif req.kind == "site_ranking":
            job["stages"] = []
            res = P.site_ranking(spec, p["connection"], p.get("options", {}), run_sync, progress,
                                 stages=job["stages"], workers=WORKERS)
        elif req.kind == "connection_check":
            job["stages"] = []
            LIVE[jid] = live_dict()
            res = P.connection_check(spec, p["connection"], p.get("options", {}), run_sync, progress,
                                     stages=job["stages"], live=LIVE[jid], workers=WORKERS)
        else:
            raise E.StudyError(f"Unknown study type {req.kind!r}")
        job.update(status="done", progress=1.0, message="Done", result=res, finished=time.time())
    except E.StudyError as e:
        job.update(status="failed", error=str(e), finished=time.time())
    except Exception as e:  # noqa: BLE001
        job.update(status="failed", error=f"Unexpected engine error: {type(e).__name__}: {e}",
                   finished=time.time())
    finally:
        LIVE.pop(jid, None)


@app.post("/jobs", dependencies=[Depends(auth)])
def create_job(req: JobReq, x_client: str = Header(default="")):
    now = time.time()
    full_spec(req.spec)                       # reject unknown networks before queueing
    if sum(1 for j in JOBS.values() if j["status"] == "running") >= MAX_RUNNING:
        raise HTTPException(429, "The engine is busy with other studies. Please try again in a minute.")
    if req.kind == "agent":
        if not A.available():
            raise HTTPException(400, "The AI agent is not set up on this engine.")
        why = _ai_allowed(x_client or "anonymous")
        if why:
            raise HTTPException(429, why)
    with LOCK:
        for k in [k for k, j in JOBS.items() if now - j["created"] > JOB_TTL]:
            JOBS.pop(k, None)
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = dict(id=jid, kind=req.kind, status="running", progress=0.0,
                         message="Queued", created=now)
    threading.Thread(target=_job_thread, args=(jid, req), daemon=True).start()
    return dict(id=jid)


@app.get("/jobs/{jid}", dependencies=[Depends(auth)])
def get_job(jid: str):
    j = JOBS.get(jid)
    if not j:
        raise HTTPException(404, "This study is no longer on the engine (it may have restarted). Please run it again.")
    out = dict(j)                       # a copy: the job thread keeps adding to it while we answer
    if "stages" in out:
        out["stages"] = list(out["stages"])
    lv = LIVE.get(jid)
    if lv is not None and out.get("status") == "running":
        try:
            out["live"] = dict(lv)
        except Exception:  # noqa: BLE001
            pass
    return out


@app.exception_handler(HTTPException)
async def _http(_, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
