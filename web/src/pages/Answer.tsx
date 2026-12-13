import { useEffect, useMemo, useState } from "react";
import { DEMOS, describe, waitJob, type Case, type Job } from "../api";
import { go, type EngineState, type Route } from "../App";
import { NetworkMap } from "../components/NetworkMap";
import { Plot, T, Table, fmt, pctOf } from "../components/ui";
import { ReportHead, ReportMethods } from "../components/report";
import { EngineCard, RunView, type RunInfo } from "../components/RunView";

type Req = { net: any; conn: any; km: number; lineKey: string; lineTitle: string; opts: any; isLoad: boolean };
const ST: Record<string, string> = { ok: "Passed", warn: "Needs attention", fail: "Failed", unknown: "Couldn't tell", skip: "Skipped" };

export function Answer({ route, example }: { route: Route; engine: EngineState; example?: boolean }) {
  const id = route.arg || "";
  const [job, setJob] = useState<Job | null>(null);
  const [req, setReq] = useState<Req | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [net, setNet] = useState<Case | null>(null);
  const [arrivedDone, setArrivedDone] = useState<boolean | null>(null);
  const [played, setPlayed] = useState(false);
  const [jump, setJump] = useState<{ stage: string; n: number } | null>(null);

  useEffect(() => {
    setJob(null); setErr(null); setNet(null); setArrivedDone(null); setPlayed(false); setJump(null);
    if (example) {
      const d = DEMOS.find((x) => x.id === id);
      if (!d) { setErr("Unknown example."); return; }
      fetch(d.file).then((r) => r.json()).then((j) => { setReq(j.req); setArrivedDone(true); setJob({ id, kind: "connection_check", status: "done", progress: 1, message: "Done", result: j.result }); })
        .catch(() => setErr("Couldn't load the example."));
      return;
    }
    let rq: Req | null = null;
    try { rq = JSON.parse(sessionStorage.getItem(`gf-req-${id}`) || "null"); } catch { /* none */ }
    setReq(rq);
    let alive = true;
    waitJob(id, (j) => { if (!alive) return; setArrivedDone((v) => (v === null ? j.status !== "running" : v)); setJob(j); }, 450)
      .catch((e) => alive && setErr(e.message));
    return () => { alive = false; };
  }, [id, example]);

  // the network to play the run on: the one in the result, or the case with the connection added
  useEffect(() => {
    if (net || !job) return;
    if (job.result?.case) { setNet(job.result.case); return; }
    if (!req?.net) return;
    const spec = job.kind === "site_ranking" || job.result?.kind === "ranking" ? { source: req.net.source }
      : { source: req.net.source, connection: { ...req.conn, enabled: true } };
    describe(spec).then(setNet).catch(() => { /* the step list still shows */ });
  }, [job?.kind, !!job?.result, req]);

  if (err) return <Wrap><div className="banner bad">{err}</div><a className="btn" href="#/">← Back to the questions</a></Wrap>;
  const res = job?.result;
  const run: RunInfo | undefined = res?.run;
  const running = !job || job.status === "running";
  const stages = running ? job?.stages || [] : run?.stages || job?.stages || [];
  const withRun = !example && (running || !!run || (job?.status === "failed" && stages.length > 0));
  const isRanking = res?.kind === "ranking" || job?.kind === "site_ranking";
  const poi = isRanking ? null : res?.connection?.poi_bus ?? req?.conn?.poi_bus ?? null;
  const ending = job?.status === "done" && res ? { verdict: res.verdict, text: res.verdict_text, headline: res.headline }
    : job?.status === "failed" ? { verdict: "red", text: "Stopped", headline: "The engine stopped here: " + (job.error || "") } : null;
  const show = (stage: string) => { setJump({ stage, n: Date.now() }); document.getElementById("run")?.scrollIntoView({ behavior: "smooth", block: "start" }); };

  const runView = withRun && (
    <section className="section" id="run">
      <div className="wrap">
        <p className="eyebrow">/ {running ? "Running the checks" : job?.status === "failed" ? "Where it stopped" : "How the checks ran"} <i>· {req?.net?.label || res?.case_label || ""}</i></p>
        {running && <><h2>Working on it…</h2><p className="lede" style={{ marginBottom: 18 }}>{job?.message || "Sending the question to the engine"}</p>
          <div className="progress" style={{ marginBottom: 18 }}><i style={{ width: `${Math.max(4, (job?.progress ?? 0) * 100)}%` }} /></div></>}
        <RunView c={net} stages={stages} live={running ? job?.live?.n1 ?? null : null} poi={poi} newKind={req?.conn?.type || res?.connection?.type}
          limits={res?.limits} ending={ending} startAtEnd={!!arrivedDone} onReveal={() => setPlayed(true)} jump={jump}
          engine={run?.engine} totalSeconds={run?.seconds} running={running} message={job?.message} />
      </div>
    </section>
  );

  if (running) return runView || null;
  if (job!.status === "failed") {
    return (
      <>
        <Wrap>
          <p className="eyebrow">/ Something went wrong</p>
          <h2>We couldn't finish the checks</h2>
          <div className="banner bad">{job!.error}</div>
          <p className="body">This usually means the network file has a problem the engine could not work around, or the new connection makes the grid unsolvable. Try a smaller size or a different connection point.</p>
          <div className="btn-row"><a className="btn" href="#/">← Back to the questions</a></div>
        </Wrap>
        {runView}
      </>
    );
  }
  const ready = played || arrivedDone || !withRun;
  return (
    <>
      {runView}
      {ready && (res.kind === "ranking"
        ? <Ranking r={res} req={req} example={example} refId={id} hasRun={!!withRun} />
        : <Result r={res} req={req} example={example} refId={id} hasRun={!!withRun} onShow={run ? show : undefined} />)}
    </>
  );
}

const VERD: Record<string, string> = { green: "Takes it", amber: "Partly", red: "No" };
const LIMIT: Record<string, string> = { voltage: "voltage", overload: "overload", "no steady state": "doesn't solve" };

function Ranking({ r, req, example, refId, hasRun }: { r: any; req: Req | null; example?: boolean; refId?: string; hasRun?: boolean }) {
  const [c, setC] = useState<Case | null>(null);
  useEffect(() => {
    if (!req?.net) return;
    import("../api").then(({ describe }) => describe({ source: req.net.source }).then(setC).catch(() => setC(null)));
  }, [req?.net && JSON.stringify(req.net.source)]);
  const conn = r.connection;
  const greens = r.rows.filter((x: any) => x.verdict === "green").map((x: any) => x.bus);
  const checkAt = (row: any) => {
    if (!req) return;
    sessionStorage.setItem("gf-prefill", JSON.stringify({ ...req, conn: { ...req.conn, poi_bus: row.bus, p_mw: row.full ? conn.p_mw : Math.floor(row.max_mw) } }));
    go(`#/check/${req.isLoad ? "load" : "plant"}?prefill=1&t=${Date.now()}`);
  };
  return (
    <section className="section">
      <div className="wrap">
        <ReportHead kind="Where to connect: substation comparison" refId={refId} items={[
          ["Network", r.case_label], ["Connection", `${conn.name}: ${fmt(conn.p_mw, 0)} MW ${conn.kind === "load" ? "load" : "plant"}`],
          ["Line", req ? `${req.km} km, ${req.lineTitle}` : "Typical line for each voltage"]]} />
        <p className="eyebrow">/ Where to connect <i>· {r.case_label}{example ? " · saved example" : ""}</i></p>
        <div className={`verdict v-${r.verdict}`}>
          <span className={`badge v-${r.verdict}`}>{r.verdict_text}</span>
          <div>
            <h2>{r.headline}</h2>
            <p className="body" style={{ marginTop: 10 }}>{conn.name}: {fmt(conn.p_mw, 0)} MW, {req?.km ?? conn.line?.km} km of line to each substation.</p>
          </div>
        </div>
        <h3 style={{ marginTop: 34 }}>The substations we tried</h3>
        <p className="body">Best first. “Takes” is the largest size that keeps voltages and flows within limits at normal and light load.{conn.kind === "ibr" && <> <T k="scr">SCR</T> is grid strength divided by plant size; 3 or more is comfortable.</>}</p>
        <div className="tablewrap" style={{ maxHeight: "none" }}>
          <table>
            <thead><tr><th>#</th><th>Substation</th><th>Voltage</th><th><T k="sclevel">Strength</T></th>{conn.kind === "ibr" && <th>SCR</th>}<th>Takes</th><th>Result</th><th></th></tr></thead>
            <tbody>{r.rows.map((x: any, i: number) => (
              <tr key={String(x.bus)}>
                <td>{i + 1}</td><td>{x.short || x.name}</td><td>{x.kv} kV</td><td>{Math.round(x.sk_mva).toLocaleString()} MVA</td>
                {conn.kind === "ibr" && <td>{x.scr ?? "–"}</td>}
                <td>{x.full ? `all ${fmt(conn.p_mw, 0)} MW` : `about ${Math.floor(x.max_mw)} MW${x.limit ? ` (${LIMIT[x.limit] ?? x.limit})` : ""}`}</td>
                <td><span className={`badge v-${x.verdict}`}>{VERD[x.verdict]}</span></td>
                <td>{!example && req && <button className="linkbtn" onClick={() => checkAt(x)}>Full check here →</button>}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
        <p className="note">{r.note}</p>
        {c && !hasRun && <div style={{ marginTop: 22 }}><NetworkMap c={c} highlight={greens} /></div>}
        {r.run && <><h3 style={{ marginTop: 30 }}>How the engine ran this</h3><EngineCard run={r.run} /></>}
        <div className="btn-row">
          <a className="btn" href="#/">← Back to the questions</a>
          <button className="btn" onClick={() => window.print()}>Print or save as PDF</button>
        </div>
      </div>
      <ReportMethods ranking />
    </section>
  );
}

function Wrap({ children }: { children: React.ReactNode }) {
  return <section className="section"><div className="wrap">{children}</div></section>;
}

function Result({ r, req, example, refId, hasRun, onShow }: { r: any; req: Req | null; example?: boolean; refId?: string; hasRun?: boolean; onShow?: (stage: string) => void }) {
  const c: Case = r.case;
  const conn = r.connection;
  const lim = r.limits;
  const peak = r.raw?.lf_peak;
  const volts = useMemo(() => {
    const m: Record<string, number> = {};
    peak?.buses?.forEach((b: any) => { m[String(b.idx)] = b.v; });
    return m;
  }, [peak]);
  // the case in a result carries no load list: rebuild it from the load flow so the map can draw loads
  const cMap = useMemo(() => {
    if (c.loads?.length || !peak?.buses) return c;
    const loads = peak.buses.filter((b: any) => (b.pl || 0) > 0.05).map((b: any) => ({
      idx: conn.kind === "load" && String(b.idx) === String(c.conn_bus) ? "PQ_conn" : `PQ_${b.idx}`, bus: b.idx, p_mw: b.pl, q_mvar: b.ql,
    }));
    return { ...c, loads };
  }, [c, peak]);
  // red marks only limits the connection breaks: ones already broken before it are left in their voltage colour
  const problems = useMemo(() => {
    const s = new Set<string>();
    const before = new Set((r.raw?.lf_base?.violations || []).map((v: any) => `${v.kind}|${v.element}`));
    for (const key of ["lf_peak"]) {
      r.raw?.[key]?.violations?.forEach((v: any) => {
        if (v.severity === "info" || before.has(`${v.kind}|${v.element}`)) return;
        if (v.bus != null) s.add(String(v.bus));
        if (v.bus1 != null) { s.add(String(v.bus1)); s.add(String(v.bus2)); }
      });
    }
    return [...s];
  }, [r]);

  const trySize = (mw: number) => {
    if (!req) return;
    sessionStorage.setItem("gf-prefill", JSON.stringify({ ...req, conn: { ...req.conn, p_mw: Math.floor(mw) } }));
    go(`#/check/${req.isLoad ? "load" : "plant"}?prefill=1&t=${Date.now()}`);
  };

  return (
    <>
      <section className="section">
        <div className="wrap">
          <ReportHead kind="Connection check" refId={refId} items={[
            ["Network", r.case_label], ["Connection point", r.poi_name],
            ["Connection", `${conn.name}: ${fmt(conn.p_mw, 1)} MW ${conn.kind === "load" ? "load" : "plant"}`]]} />
          <p className="eyebrow">/ The answer <i>· {r.case_label}{example ? " · saved example" : ""}</i></p>
          <div className={`verdict v-${r.verdict}`}>
            <span className={`badge v-${r.verdict}`}>{r.verdict_text}</span>
            <div>
              <h2>{r.headline}</h2>
              <p className="body" style={{ marginTop: 10 }}>
                {conn.name}: {fmt(conn.p_mw, 0)} MW at {r.poi_name}.
              </p>
            </div>
          </div>

          <h3 style={{ marginTop: 34 }}>Why</h3>
          <div style={{ marginTop: 8 }}>
            {r.checks.map((ck: any) => (
              <div className="check" key={ck.id}>
                <span className={`st st-${ck.status}`}>{ck.status === "ok" ? "✓ " : ck.status === "fail" ? "✕ " : ck.status === "warn" ? "! " : "– "}{ST[ck.status]}</span>
                <div>
                  <h4>{ck.title}{onShow && ck.status !== "skip" && r.run?.stages?.some((s: any) => s.id === ck.id) && <button className="linkbtn show-map" onClick={() => onShow(ck.id)}>Show on map ↑</button>}</h4>
                  <p>{ck.sentence}</p>
                  {ck.figures?.length > 0 && (
                    <div className="figs">{ck.figures.map((f: any, i: number) => (
                      <div key={i}><span>{f.label}</span>{f.value}{f.where ? ` at ${f.where}` : ""}</div>
                    ))}</div>
                  )}
                </div>
              </div>
            ))}
          </div>

          {r.suggestions?.length > 0 && (
            <>
              <h3 style={{ marginTop: 30 }}>What you could try</h3>
              <ul className="try">{r.suggestions.map((s: string, i: number) => <li key={i}>{s}</li>)}</ul>
              {r.size_ok_mw != null && r.size_ok_mw > 0.5 && r.size_ok_mw < conn.p_mw - 0.5 && req && (
                <div className="btn-row"><button className="btn btn-primary" onClick={() => trySize(r.size_ok_mw)}>Check again at {Math.floor(r.size_ok_mw)} MW →</button></div>
              )}
            </>
          )}
        </div>
      </section>

      {!hasRun && <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ Where it is</p>
          <p className="body" style={{ maxWidth: "70ch" }}>The new connection is shown in purple. Colours show each bus's voltage at normal load; red marks the spots where a limit is broken.</p>
          <div style={{ marginTop: 14 }}>
            <NetworkMap c={cMap} volts={volts} highlight={[conn.poi_bus]} newBus={c.conn_bus} newKind={conn.type} problems={problems} limits={lim} />
          </div>
        </div>
      </section>}

      {r.run && (
        <section className="section">
          <div className="wrap">
            <p className="eyebrow">/ How the engine ran this</p>
            <p className="body" style={{ maxWidth: "72ch" }}>Every step above was computed by the engine on the server, not estimated. Here is what it ran, how it solved each step, and how long each took.</p>
            <EngineCard run={r.run} />
          </div>
        </section>
      )}

      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ What we assumed</p>
          <div className="assume">
            <div><span>Network</span>{r.case_label}</div>
            <div><span>Connection</span>{fmt(conn.p_mw, 1)} MW {conn.kind === "load" ? `load, ${fmt(conn.q_mvar, 1)} MVAr` : `plant, rating ${fmt(conn.s_mva, 0)} MVA, set to hold ${pctOf(r.connection?.v_set ?? conn.v_set)} of normal voltage (as the connection point today)`}</div>
            <div><span>Line</span>{req ? `${req.km} km, ${req.lineTitle}` : "As specified"}</div>
            <div><span><T k="limits">Voltage limits</T></span>{pctOf(lim.vmin)}–{pctOf(lim.vmax)} normal, {pctOf(lim.vmin_emerg)}–{pctOf(lim.vmax_emerg)} after an outage</div>
            <div><span>Loading conditions</span>Normal load, and {pctOf(r.light_load)} of normal (light load)</div>
            <div><span><T k="fault">Fault</T></span>Three-phase short-circuit at the connection point, cleared in 0.1 s</div>
            <div><span>Other generators</span>Run as in the network file. The new plant or load is balanced by all producing generators in proportion to their output (the <T k="slack">slack</T> machine takes any rest); at light load they are scaled down with the load</div>
          </div>
          <p className="note">This is a pre-study. The formal connectivity study for CTU, Grid-India or a state utility is still done in PSS/E on the utility's latest case.</p>
        </div>
      </section>

      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ Details for engineers</p>
          <Details r={r} />
          <div className="btn-row">
            <a className="btn" href="#/">← Ask another question</a>
            {req && <button className="btn" onClick={() => { sessionStorage.setItem("gf-prefill", JSON.stringify(req)); go(`#/check/${req.isLoad ? "load" : "plant"}?prefill=1&t=${Date.now()}`); }}>Change the inputs</button>}
            <button className="btn" onClick={() => window.print()}>Print or save as PDF</button>
          </div>
        </div>
      </section>
      <ReportMethods />
    </>
  );
}

function Details({ r }: { r: any }) {
  const peak = r.raw?.lf_peak, light = r.raw?.lf_light, n1 = r.raw?.n1, dyn = r.raw?.dyn;
  const busCols = [
    { k: "idx", label: "Bus" }, { k: "name", label: "Name" }, { k: "Vn", label: "kV", num: 1 },
    { k: "v", label: "V (pu)", num: 4, cls: (x: any) => (x.status === "emergency" ? "bad" : x.status === "normal" ? "warn" : "") },
    { k: "angle", label: "Angle °", num: 2 }, { k: "pg", label: "Gen MW", num: 1 }, { k: "qg", label: "Gen MVAr", num: 1 },
    { k: "pl", label: "Load MW", num: 1 }, { k: "ql", label: "Load MVAr", num: 1 },
  ] as any[];
  const brCols = [
    { k: "name", label: "Branch" }, { k: "bus1", label: "From" }, { k: "bus2", label: "To" }, { k: "p1", label: "MW", num: 1 },
    { k: "q1", label: "MVAr", num: 1 }, { k: "s_mva", label: "MVA", num: 1 }, { k: "rating", label: "Rating", num: 0 }, { k: "loading", label: "Loading %", num: 0 },
  ] as any[];
  const n1Cols = [
    { k: "severity", label: "Severity" }, { k: "outage", label: "Outage" }, { k: "v_min", label: "Min V", num: 3 },
    { k: "v_min_bus", label: "at bus" }, { k: "max_loading", label: "Max loading %", num: 0 }, { k: "max_dv", label: "ΔV vs base", num: 3 }, { k: "note", label: "Note" },
  ] as any[];
  return (
    <>
      {peak?.converged && <details className="more"><summary>Load flow at normal load: buses</summary><Table cols={busCols} rows={peak.buses} name="loadflow_peak_buses" /></details>}
      {peak?.converged && <details className="more"><summary>Load flow at normal load: lines and transformers</summary><Table cols={brCols} rows={peak.branches} name="loadflow_peak_branches" /></details>}
      {light?.converged && <details className="more"><summary>Load flow at light load: buses</summary><Table cols={busCols} rows={light.buses} name="loadflow_light_buses" /></details>}
      {n1 && <details className="more"><summary>N-1 outages near the connection ({n1.results.length})</summary><Table cols={n1Cols} rows={n1.results} name="n1_nearby" /></details>}
      {dyn && <details className="more" open={false}><summary>Stability: what happened after the fault</summary><DynPlots d={dyn} /></details>}
    </>
  );
}

export function DynPlots({ d }: { d: any }) {
  const t = d.t;
  const pick = (key: string, n = 6) => {
    const s = d.series[key];
    if (!s) return null;
    let idx = s.names.map((_: any, i: number) => i);
    if (idx.length > n) {
      const dev = idx.map((i: number) => Math.max(...s.data[i]) - Math.min(...s.data[i]));
      idx = idx.sort((a: number, b: number) => dev[b] - dev[a]).slice(0, n);
    }
    return { label: s.label, traces: idx.map((i: number) => ({ x: t, y: s.data[i], name: s.names[i], mode: "lines", line: { width: 1.6 } })) };
  };
  const charts = [pick("bus_v"), pick("coi_freq"), pick("rotor_angle"), pick("ibr_p")].filter(Boolean) as any[];
  const band = (d.events || []).map((e: any) => ({ type: "rect", xref: "x", yref: "paper", x0: e.t, x1: e.t + (e.duration || 0.02), y0: 0, y1: 1, fillcolor: "rgba(224,96,74,.14)", line: { width: 0 } }));
  return (
    <div className="grid g-2" style={{ marginTop: 14 }}>
      {charts.map((ch) => (
        <div key={ch.label}>
          <p className="label" style={{ marginBottom: 6 }}>{ch.label}</p>
          <Plot data={ch.traces} layout={{ shapes: band }} height={300} />
        </div>
      ))}
    </div>
  );
}
