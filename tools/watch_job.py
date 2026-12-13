"""Start a study on a running engine and print its steps and live outages as they arrive.

    python tools/watch_job.py [--url http://localhost:8070] [--kind connection_check] [--poi 13] [--mw 60]

Used to check that the web page gets a step-by-step view of a run.
"""
import argparse
import json
import time
import urllib.request


def call(url, path, body=None):
    req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body else None,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8070")
    ap.add_argument("--kind", default="connection_check")
    ap.add_argument("--case", default="practice")
    ap.add_argument("--poi", default="13")
    ap.add_argument("--mw", type=float, default=60)
    a = ap.parse_args()
    poi = int(a.poi) if a.poi.isdigit() else a.poi
    if a.kind == "connection_check":
        conn = dict(type="solar", name="New solar plant", poi_bus=poi, kind="ibr", p_mw=a.mw, s_mva=a.mw * 1.1,
                    v_set=1.0, r=0.01, x=0.02, b=0.0)
        params = dict(connection=conn, options={})
    else:
        params = dict(connection=dict(type="solar", name="New solar plant", kind="ibr", p_mw=a.mw, s_mva=a.mw * 1.1,
                                      v_set=1.0, line=dict(km=5)), options=dict(candidates=6))
    job = call(a.url, "/jobs", dict(kind=a.kind, spec={"source": {"kind": "stock", "key": a.case}}, params=params))
    t0, last, n_live = time.time(), None, 0
    while True:
        j = call(a.url, "/jobs/" + job["id"])
        st = [(s["id"], s["status"], len(s.get("tried", []) or [])) for s in j.get("stages", [])]
        lv = (j.get("live") or {}).get("n1")
        key = (json.dumps(st), json.dumps(lv))
        if key != last:
            if lv:
                n_live += 1
            print(f"{time.time() - t0:6.1f}s  {st[-1] if st else '-'}  live={lv and (lv.get('i'), lv.get('n'), lv.get('buses'), lv.get('severity'))}")
            last = key
        if j["status"] != "running":
            break
        time.sleep(0.25)
    print("status", j["status"], j.get("error", ""), f"live updates seen: {n_live}")
    if j["status"] == "done":
        run = j["result"].get("run", {})
        for s in run.get("stages", []):
            print(f"- {s['id']:10s} {s.get('result', ''):7s} {s.get('seconds', 0):6.2f}s  focus={(s.get('focus') or [])[:8]}"
                  f"  problems={s.get('problems')}  worst={s.get('worst_outage')}")
            print("     how:", s.get("method"))
            print("     found:", s.get("summary"))
        print(json.dumps(run.get("engine")), "total", run.get("seconds"))


if __name__ == "__main__":
    main()
