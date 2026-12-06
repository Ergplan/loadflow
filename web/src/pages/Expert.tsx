import { useEffect, useMemo, useState } from "react";
import { describe, startJob, uploadCase, waitJob, type Case, type Source } from "../api";
import type { EngineState } from "../App";
import { NetworkMap } from "../components/NetworkMap";
import { Busy, T, Table, fmt, pctOf } from "../components/ui";
import { DynPlots } from "./Answer";

type Tab = "network" | "lf" | "n1" | "dyn";

export function Expert({ engine }: { engine: EngineState }) {
  const [source, setSource] = useState<Source>({ kind: "stock", key: "practice" });
  const [c, setC] = useState<Case | null>(null);
  const [tab, setTab] = useState<Tab>("network");
  const [scale, setScale] = useState(100);
  const [rating, setRating] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [lf, setLf] = useState<any>(null);
  const [n1, setN1] = useState<any>(null);
  const [dyn, setDyn] = useState<any>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [stock, setStock] = useState<{ key: string; label: string }[]>([]);
  const [ev, setEv] = useState({ type: "fault", bus: "", line: "", gen: "", t: 1, duration: 0.1, tf: 10 });

  const spec = useMemo(() => ({ source, load_scale: scale / 100, limits: { default_rating_mva: rating } }), [source, scale, rating]);

  useEffect(() => {
    fetch("/api/engine/stock").then((r) => (r.ok ? r.json() : [])).then(setStock).catch(() => setStock([]));
  }, [engine]);
  useEffect(() => {
    setErr(null); setLf(null); setN1(null); setDyn(null);
    describe({ source }).then((cc) => {
      setC(cc);
      setEv((e) => ({ ...e, bus: String(cc.buses[Math.min(3, cc.buses.length - 1)].idx), line: cc.lines[0]?.idx || "", gen: cc.gens.find((g) => g.dyn)?.dyn?.idx || "" }));
    }).catch((e) => setErr(e.message));
  }, [JSON.stringify(source)]);

  async function job(kind: string, params: any, msg: string) {
    setBusy(msg); setErr(null);
    try {
      const j = await startJob(kind, spec, params);
      const done = await waitJob(j.id, (x) => setBusy(`${msg} · ${Math.round(x.progress * 100)}%`));
      if (done.status === "failed") throw new Error(done.error);
      return done.result;
    } catch (e: any) { setErr(e.message); return null; } finally { setBusy(null); }
  }

  async function onUpload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const main = fd.get("main") as File, add = fd.get("add") as File;
    if (!main?.name) return;
    setBusy("Reading the network file"); setErr(null);
    try { const r = await uploadCase(main, add?.name ? add : null); setNotes(r.import_notes); setSource({ kind: "case", id: r.id, name: main.name }); }
    catch (x: any) { setErr(x.message); } finally { setBusy(null); }
  }

  const volts = useMemo(() => { const m: Record<string, number> = {}; lf?.buses?.forEach((b: any) => (m[String(b.idx)] = b.v)); return m; }, [lf]);
  const name = (b: any) => b.display || (b.name?.trim() && b.name.trim() !== String(b.idx) ? b.name.trim() : `Bus ${b.idx}`);

  return (
    <section className="section">
      <Busy msg={busy} />
      <div className="wrap">
        <p className="eyebrow">/ Expert mode <i>· full tables and settings</i></p>
        <h2>Study a network</h2>
        <p className="lede">Pick a network, then run a <T k="loadflow">load flow</T>, a full <T k="n1">N-1</T> scan or a dynamic simulation. Every table can be sorted and exported.</p>
        {engine === "offline" && <div className="banner"><b>The engine is offline.</b> Studies will run when it is back.</div>}
        {err && <div className="banner bad">{err}</div>}

        <div className="grid g-2" style={{ marginTop: 22 }}>
          <div className="card">
            <h4>Network</h4>
            <div className="row" style={{ marginTop: 10 }}>
              <label className="fld">Case
                <select value={source.kind === "stock" ? source.key : "upload"} onChange={(e) => e.target.value !== "upload" && setSource({ kind: "stock", key: e.target.value })}>
                  {(stock.length ? stock : [{ key: "practice", label: "Practice grid" }]).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                  {source.kind === "case" && <option value="upload">{source.name || "Uploaded network"}</option>}
                </select>
              </label>
            </div>
            <form onSubmit={onUpload} className="row">
              <label className="fld">Upload .raw or .rawx<input type="file" name="main" accept=".raw,.rawx,.m,.xlsx,.json" /></label>
              <label className="fld">+ .dyr (optional)<input type="file" name="add" accept=".dyr" /></label>
              <button className="btn" style={{ alignSelf: "end" }}>Upload</button>
            </form>
            {c && <p className="note">{c.counts.buses} buses · {c.counts.lines} branches · {c.counts.gens} generators · {c.counts.loads} loads · base {c.mva} MVA · {c.freq} Hz · dynamic models: {Object.entries(c.dynamic_models).map(([k, v]) => `${k}×${v}`).join(", ") || "none"}</p>}
            {[...notes, ...(c?.topology_notes || [])].map((n, i) => <p className="note" key={i}>{n}</p>)}
          </div>
          <div className="card">
            <h4>Settings</h4>
            <div className="row" style={{ marginTop: 10 }}>
              <label className="fld">Scale all loads (%)<input type="number" value={scale} min={30} max={200} onChange={(e) => setScale(+e.target.value)} /><span className="ex">100 = as in the file; 60 = light load.</span></label>
              <label className="fld">Rating for unrated branches (MVA)<input type="number" value={rating} min={0} onChange={(e) => setRating(+e.target.value)} /><span className="ex">0 = don't check overloads where no rating is given.</span></label>
            </div>
          </div>
        </div>

        <div className="tabs" role="tablist">
          {([["network", "Network"], ["lf", "Load flow"], ["n1", "Contingency (N-1)"], ["dyn", "Dynamics"]] as [Tab, string][]).map(([k, l]) => (
            <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>
          ))}
        </div>

        {tab === "network" && c && (
          <div style={{ marginTop: 16 }}>
            <p className="note" style={{ marginTop: 0 }}>{lf ? "Coloured by the last load flow." : "Run a load flow to colour the buses by voltage."}</p>
            <NetworkMap c={c} volts={volts} tall />
          </div>
        )}

        {tab === "lf" && (
          <div style={{ marginTop: 16 }}>
            <button className="btn btn-primary" onClick={async () => setLf(await job("loadflow", {}, "Solving the load flow"))}>Run load flow</button>
            {lf && !lf.converged && <div className="banner bad">{lf.message}</div>}
            {lf?.converged && (
              <>
                <div className="kpis">
                  <div className="kpi"><b>{fmt(lf.summary.p_gen, 1)}</b><span>Generation MW</span></div>
                  <div className="kpi"><b>{fmt(lf.summary.p_load, 1)}</b><span>Load MW</span></div>
                  <div className="kpi"><b>{fmt(lf.summary.p_loss, 2)}</b><span>Losses MW</span></div>
                  <div className="kpi"><b>{pctOf(lf.summary.v_min)}</b><span>Lowest V (bus {lf.summary.v_min_bus})</span></div>
                  <div className="kpi"><b>{pctOf(lf.summary.v_max)}</b><span>Highest V (bus {lf.summary.v_max_bus})</span></div>
                  <div className="kpi"><b>{lf.summary.n_violations}</b><span>Limit violations</span></div>
                </div>
                <p className="note">Newton-Raphson: {lf.iterations} iterations · power balance check {fmt(lf.summary.balance_check_mw, 4)} MW (should be 0).</p>
                <h4 style={{ marginTop: 20 }}>Buses</h4>
                <Table name="buses" rows={lf.buses} cols={[
                  { k: "idx", label: "Bus" }, { k: "name", label: "Name" }, { k: "Vn", label: "kV", num: 1 },
                  { k: "v", label: "V (pu)", num: 4, cls: (x: any) => (x.status === "emergency" ? "bad" : x.status === "normal" ? "warn" : "") },
                  { k: "kv", label: "V (kV)", num: 2 }, { k: "angle", label: "Angle °", num: 2 }, { k: "pg", label: "Gen MW", num: 1 },
                  { k: "qg", label: "Gen MVAr", num: 1 }, { k: "pl", label: "Load MW", num: 1 }, { k: "ql", label: "Load MVAr", num: 1 }] as any} />
                <h4 style={{ marginTop: 20 }}>Lines and transformers</h4>
                <Table name="branches" rows={lf.branches} cols={[
                  { k: "name", label: "Branch" }, { k: "bus1", label: "From" }, { k: "bus2", label: "To" }, { k: "p1", label: "P from MW", num: 1 },
                  { k: "q1", label: "Q from MVAr", num: 1 }, { k: "s_mva", label: "S MVA", num: 1 }, { k: "loss_mw", label: "Loss MW", num: 3 },
                  { k: "rating", label: "Rating", num: 0 }, { k: "loading", label: "Loading %", num: 1, cls: (x: any) => (x.loading > 100 ? "bad" : "") }] as any} />
                <h4 style={{ marginTop: 20 }}>Generators</h4>
                <Table name="generators" rows={lf.gens} cols={[
                  { k: "idx", label: "Unit" }, { k: "type", label: "Type" }, { k: "bus", label: "Bus" }, { k: "p_mw", label: "P MW", num: 1 },
                  { k: "q_mvar", label: "Q MVAr", num: 1 }, { k: "qmin", label: "Qmin", num: 1 }, { k: "qmax", label: "Qmax", num: 1 }, { k: "at_q_limit", label: "At Q limit" }] as any} />
              </>
            )}
          </div>
        )}

        {tab === "n1" && (
          <div style={{ marginTop: 16 }}>
            <button className="btn btn-primary" onClick={async () => setN1(await job("contingency", { include_gens: true }, "Switching off each line and generator in turn"))}>Run N-1 on the whole network</button>
            <p className="note">Outages are judged against the base case; outages that cut buses off are reported as islanding. Large networks take a few minutes.</p>
            {n1 && (
              <>
                <div className="kpis">
                  <div className="kpi"><b>{n1.counts.critical}</b><span>No solution</span></div>
                  <div className="kpi"><b>{n1.counts.high}</b><span>Violations</span></div>
                  <div className="kpi"><b>{n1.counts.medium}</b><span>Marginal</span></div>
                  <div className="kpi"><b>{n1.counts.ok}</b><span>Secure</span></div>
                </div>
                <Table name="n1" rows={n1.results} cols={[
                  { k: "severity", label: "Severity", cls: (x: any) => (x.severity === "high" || x.severity === "critical" ? "bad" : x.severity === "medium" ? "warn" : "") },
                  { k: "outage", label: "Outage" }, { k: "v_min", label: "Min V", num: 3 }, { k: "v_min_bus", label: "at bus" },
                  { k: "max_dv", label: "ΔV vs base", num: 3 }, { k: "max_loading", label: "Max loading %", num: 0 }, { k: "max_loading_line", label: "on" }, { k: "note", label: "Note" }] as any} />
              </>
            )}
          </div>
        )}

        {tab === "dyn" && c && (
          <div style={{ marginTop: 16 }}>
            {!c.has_dynamics && <div className="banner">This network has no generator models, so dynamics can't run. Upload the .dyr file with the .raw.</div>}
            <div className="row">
              <label className="fld">Event
                <select value={ev.type} onChange={(e) => setEv({ ...ev, type: e.target.value })}>
                  <option value="fault">Three-phase fault at a bus</option>
                  <option value="trip_line">Trip a line or transformer</option>
                  <option value="trip_gen">Trip a generator</option>
                </select>
              </label>
              {ev.type === "fault" && <label className="fld">Bus<select value={ev.bus} onChange={(e) => setEv({ ...ev, bus: e.target.value })}>{c.buses.map((b) => <option key={String(b.idx)} value={String(b.idx)}>{name(b)} · {b.Vn} kV</option>)}</select></label>}
              {ev.type === "fault" && <label className="fld">Cleared after (s)<input type="number" step={0.01} value={ev.duration} onChange={(e) => setEv({ ...ev, duration: +e.target.value })} /></label>}
              {ev.type === "trip_line" && <label className="fld">Line<select value={ev.line} onChange={(e) => setEv({ ...ev, line: e.target.value })}>{c.lines.map((l) => <option key={l.idx} value={l.idx}>{l.name} ({l.bus1}–{l.bus2})</option>)}</select></label>}
              {ev.type === "trip_gen" && <label className="fld">Generator<select value={ev.gen} onChange={(e) => setEv({ ...ev, gen: e.target.value })}>{c.gens.filter((g) => g.dyn).map((g) => <option key={g.idx} value={g.dyn!.idx}>{g.dyn!.idx} at bus {g.bus} ({fmt(g.p_mw, 0)} MW)</option>)}</select></label>}
              <label className="fld">At time (s)<input type="number" step={0.1} value={ev.t} onChange={(e) => setEv({ ...ev, t: +e.target.value })} /></label>
              <label className="fld">Simulate for (s)<input type="number" value={ev.tf} onChange={(e) => setEv({ ...ev, tf: +e.target.value })} /></label>
            </div>
            <div className="btn-row">
              <button className="btn btn-primary" disabled={!c.has_dynamics} onClick={async () => {
                const e: any = ev.type === "fault" ? { type: "fault", bus: ev.bus, t: ev.t, duration: ev.duration }
                  : ev.type === "trip_line" ? { type: "trip_line", line: ev.line, t: ev.t } : { type: "trip_gen", gen: ev.gen, t: ev.t };
                setDyn(await job("dynamics", { events: [e], tf: ev.tf }, "Simulating"));
              }}>Run simulation</button>
            </div>
            {dyn && (
              <>
                <div className={`banner ${dyn.verdict === "stable" ? "info" : dyn.verdict === "warning" ? "" : "bad"}`}>
                  <b>{dyn.verdict === "stable" ? "Stable" : dyn.verdict === "warning" ? "Stable, with criteria not met" : dyn.verdict === "unstable" ? "Unstable" : "Did not complete"}.</b> {dyn.reasons.join(" ")} {dyn.notes?.join(" ")}
                </div>
                <div className="kpis">
                  {dyn.metrics.max_angle_sep != null && <div className="kpi"><b>{fmt(dyn.metrics.max_angle_sep, 0)}°</b><span>Max angle separation</span></div>}
                  {dyn.metrics.f_nadir != null && <div className="kpi"><b>{fmt(dyn.metrics.f_nadir, 3)}</b><span>Frequency low (Hz)</span></div>}
                  {dyn.metrics.v_dip_min != null && <div className="kpi"><b>{pctOf(dyn.metrics.v_dip_min)}</b><span>Deepest voltage dip</span></div>}
                  <div className="kpi"><b>{pctOf(dyn.metrics.v_final_min)}</b><span>Lowest final voltage</span></div>
                </div>
                <DynPlots d={dyn} />
              </>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
