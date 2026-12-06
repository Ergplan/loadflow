import { useEffect, useMemo, useState } from "react";
import { describe, startJob, uploadCase, type Case, type Source } from "../api";
import { go, type EngineState, type Route } from "../App";
import { NetworkMap } from "../components/NetworkMap";
import { T } from "../components/ui";

const PLANTS = [
  { key: "solar", title: "Solar", text: "Solar PV plant" },
  { key: "wind", title: "Wind", text: "Wind farm" },
  { key: "battery", title: "Battery", text: "Battery storage (BESS) discharging" },
  { key: "hybrid", title: "Solar + battery", text: "Hybrid plant" },
];
const LOADS = [
  { key: "factory", title: "Factory", text: "Industrial load, power factor about 0.95" },
  { key: "datacentre", title: "Data centre", text: "Steady load, power factor about 0.97" },
];

// Typical per-km values; an engineer can change them under "Use my own line data".
const LINE_TYPES = [
  { key: "33oh", kv: 33, title: "33 kV overhead line", r: 0.27, x: 0.35, b: 3.3 },
  { key: "33cb", kv: 33, title: "33 kV underground cable", r: 0.13, x: 0.12, b: 60 },
  { key: "66oh", kv: 66, title: "66 kV overhead line", r: 0.17, x: 0.4, b: 2.8 },
  { key: "132oh", kv: 132, title: "132 kV overhead line", r: 0.12, x: 0.4, b: 2.9 },
  { key: "220oh", kv: 220, title: "220 kV overhead line", r: 0.08, x: 0.4, b: 2.85 },
  { key: "400oh", kv: 400, title: "400 kV overhead line", r: 0.03, x: 0.33, b: 3.5 },
];

type Net = { source: Source; label: string };

export function Check({ route, engine }: { route: Route; engine: EngineState }) {
  const isLoad = route.arg === "load";
  const sizeMode = route.query.get("size") === "1";
  const prefill = route.query.get("prefill");
  const [step, setStep] = useState(0);
  const [net, setNet] = useState<Net>({ source: { kind: "stock", key: "practice" }, label: "Practice grid" });
  const [c, setC] = useState<Case | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [poi, setPoi] = useState<string>("");
  const [type, setType] = useState(isLoad ? "factory" : "solar");
  const [name, setName] = useState(isLoad ? "New factory" : "New solar plant");
  const [mw, setMw] = useState(isLoad ? 20 : sizeMode ? 150 : 30);
  const [pf, setPf] = useState(0.95);
  const [lineKey, setLineKey] = useState("");
  const [km, setKm] = useState(5);
  const [own, setOwn] = useState(false);
  const [rx, setRx] = useState({ r: 0.27, x: 0.35, b: 3.3 });
  const [opts, setOpts] = useState({ n1: true, dynamics: true, size_search: true });
  const [running, setRunning] = useState(false);
  const [uploading, setUploading] = useState(false);

  // pre-fill from "Try this size" on an answer page
  useEffect(() => {
    if (!prefill) return;
    try {
      const p = JSON.parse(sessionStorage.getItem("gf-prefill") || "null");
      if (p) {
        setNet(p.net); setPoi(String(p.conn.poi_bus)); setType(p.conn.type); setName(p.conn.name);
        setMw(p.conn.p_mw); setKm(p.km ?? 5); setLineKey(p.lineKey ?? ""); setStep(4);
      }
    } catch { /* ignore */ }
  }, [prefill]);

  useEffect(() => {
    setErr(null);
    describe({ source: net.source }).then((cc) => {
      setC(cc);
      if (!poi || !cc.buses.find((b) => String(b.idx) === poi)) {
        const dflt = net.source.kind === "stock" && net.source.key === "practice" ? (isLoad ? "9" : "13") : String(cc.buses[0]?.idx ?? "");
        setPoi(dflt);
      }
    }).catch((e) => setErr(e.message));
  }, [JSON.stringify(net.source)]);

  const poiBus = c?.buses.find((b) => String(b.idx) === poi);
  const busName = (b: { idx: unknown; display?: string; name?: string }) => b.display || (b.name?.trim() && b.name.trim() !== String(b.idx) ? b.name.trim() : `Bus ${b.idx}`);
  const lineType = useMemo(() => {
    const kv = poiBus?.Vn ?? 33;
    const nearest = [...LINE_TYPES].sort((a, b) => Math.abs(a.kv - kv) - Math.abs(b.kv - kv))[0];
    return LINE_TYPES.find((l) => l.key === lineKey) || nearest;
  }, [lineKey, poiBus?.Vn]);
  useEffect(() => { if (!own) setRx({ r: lineType.r, x: lineType.x, b: lineType.b }); }, [lineType.key, own]);

  const kinds = isLoad ? LOADS : PLANTS;
  const steps = ["Network", "Where", "What and how big", "How it connects", "Checks"];

  async function run() {
    if (!c || !poiBus) return;
    setRunning(true); setErr(null);
    const kv = poiBus.Vn, mva = c.mva, zb = (kv * kv) / mva;
    const conn: any = {
      type, name: name || (isLoad ? "New load" : "New plant"), poi_bus: poiBus.idx, kind: isLoad ? "load" : "ibr", p_mw: mw,
      r: (rx.r * km) / zb, x: (rx.x * km) / zb, b: rx.b * 1e-6 * km * zb,
    };
    if (isLoad) {
      const p = type === "datacentre" ? 0.97 : pf;
      conn.q_mvar = mw * Math.tan(Math.acos(Math.min(Math.max(p, 0.5), 1)));
    } else {
      conn.s_mva = Math.max(mw * 1.1, 1); conn.v_set = 1.0;
    }
    try {
      const job = await startJob("connection_check", { source: net.source }, { connection: conn, options: opts });
      sessionStorage.setItem(`gf-req-${job.id}`, JSON.stringify({ net, conn, km, lineKey: lineType.key, lineTitle: own ? "Own line data" : lineType.title, opts, isLoad }));
      go(`#/answer/${job.id}`);
    } catch (e: any) {
      setErr(e.message); setRunning(false);
    }
  }

  async function onUpload(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    const fd = new FormData(ev.currentTarget);
    const main = fd.get("main") as File, add = fd.get("add") as File;
    if (!main?.name) return;
    setUploading(true); setErr(null);
    try {
      const r = await uploadCase(main, add?.name ? add : null);
      setNet({ source: { kind: "case", id: r.id, name: main.name }, label: main.name });
    } catch (e: any) { setErr(e.message); } finally { setUploading(false); }
  }

  const next = () => { setStep((s) => Math.min(s + 1, 4)); window.scrollTo(0, 0); };
  const back = () => setStep((s) => Math.max(s - 1, 0));

  return (
    <section className="section">
      <div className="wrap">
        <p className="eyebrow">/ {isLoad ? "Can a new load connect here?" : sizeMode ? "How big a plant can this point take?" : "Can a new plant connect here?"}</p>
        <div className="steps">
          {steps.map((s, i) => <span key={s} className={i === step ? "on" : i < step ? "done" : ""}>{i + 1} · {s}</span>)}
        </div>
        {engine === "offline" && <div className="banner"><b>The engine is offline.</b> You can fill in the questions, but the checks will only run when it is back. Example answers are on the home page.</div>}
        {err && <div className="banner bad">{err}</div>}

        {step === 0 && (
          <div>
            <p className="q">Which network?</p>
            <p className="help">Start with the practice grid if you are trying things out. To study a real network, upload its PSS/E <T k="raw">RAW file</T> (and the <T k="dyr">DYR file</T> if you want the stability check).</p>
            <div className="choice">
              <button aria-pressed={net.source.kind === "stock"} onClick={() => setNet({ source: { kind: "stock", key: "practice" }, label: "Practice grid" })}>
                <b>Practice grid</b><span>14 substations with friendly names. Good for learning.</span>
              </button>
              {net.source.kind === "case" && <button aria-pressed><b>{net.label}</b><span>Your uploaded network</span></button>}
            </div>
            <form onSubmit={onUpload} className="card" style={{ marginTop: 16 }}>
              <h4>Upload a real network</h4>
              <div className="row">
                <label className="fld">Network file (.raw)<input type="file" name="main" accept=".raw,.m,.xlsx,.json" /><span className="ex">PSS/E version 32, 33 or 34.</span></label>
                <label className="fld">Dynamic data (.dyr, optional)<input type="file" name="add" accept=".dyr" /><span className="ex">Needed only for the stability check.</span></label>
              </div>
              <div className="btn-row"><button className="btn" disabled={uploading}>{uploading ? "Reading the file…" : "Upload and use this network"}</button></div>
            </form>
            {c && <p className="note">Selected: <b>{c.label}</b> · {c.counts.buses} buses · {c.counts.lines} lines and transformers · {c.has_dynamics ? "has generator models (stability check available)" : "no generator models (stability check will be skipped)"}</p>}
            {c?.topology_notes?.map((n, i) => <p className="note" key={i}>{n}</p>)}
          </div>
        )}

        {step === 1 && c && (
          <div>
            <p className="q">Where does it connect?</p>
            <p className="help">Choose the existing substation (<T k="bus">bus</T>) where the new {isLoad ? "load" : "plant"} would connect: the <T k="poi">point of interconnection</T>. Click it on the picture or pick it from the list. Higher-voltage substations are usually stronger.</p>
            <div className="row">
              <label className="fld">Connection point
                <select value={poi} onChange={(e) => setPoi(e.target.value)}>
                  {[...c.buses].sort((a, b) => b.Vn - a.Vn).map((b) => (
                    <option key={String(b.idx)} value={String(b.idx)}>{busName(b)} · {b.Vn} kV</option>
                  ))}
                </select>
              </label>
            </div>
            <div style={{ marginTop: 18 }}>
              <NetworkMap c={c} highlight={poi ? [poi] : []} onPick={setPoi} />
            </div>
          </div>
        )}

        {step === 2 && (
          <div>
            <p className="q">What is it, and how big?</p>
            <div className="choice">
              {kinds.map((k) => (
                <button key={k.key} aria-pressed={type === k.key} onClick={() => { setType(k.key); if (name.startsWith("New ")) setName("New " + k.title.toLowerCase()); }}>
                  <b>{k.title}</b><span>{k.text}</span>
                </button>
              ))}
            </div>
            <div className="row">
              <label className="fld">Name<input value={name} onChange={(e) => setName(e.target.value)} /><span className="ex">Shown in the answer.</span></label>
              <label className="fld">Size (<T k="mw">MW</T>)<input type="number" min={0.1} step={0.1} value={mw} onChange={(e) => setMw(+e.target.value)} />
                <span className="ex">{isLoad ? "Typical: a large factory 5–50 MW; a data centre 10–100 MW." : sizeMode ? "Start high. If it fails, the answer tells you the largest size that passes." : "Typical: 10–300 MW."}</span></label>
              {isLoad && type === "factory" && (
                <label className="fld"><T k="pf">Power factor</T><input type="number" min={0.7} max={1} step={0.01} value={pf} onChange={(e) => setPf(+e.target.value)} /><span className="ex">Not sure? Keep 0.95.</span></label>
              )}
            </div>
            {!isLoad && <p className="note">The plant is modelled with standard (WECC generic) inverter models. It holds its voltage at 100% and can supply or absorb reactive power up to a third of its rating, a common grid-code requirement.</p>}
          </div>
        )}

        {step === 3 && poiBus && (
          <div>
            <p className="q">How is it connected?</p>
            <p className="help">The new {isLoad ? "load" : "plant"} reaches {busName(poiBus)} ({poiBus.Vn} kV) through a new <T k="line">line</T>. Choose the kind of line and its length.</p>
            <div className="row">
              <label className="fld">Kind of line
                <select value={lineType.key} onChange={(e) => { setLineKey(e.target.value); setOwn(false); }}>
                  {LINE_TYPES.map((l) => <option key={l.key} value={l.key}>{l.title}</option>)}
                </select>
                <span className="ex">We picked the one nearest to {poiBus.Vn} kV.</span>
              </label>
              <label className="fld">Length (km)<input type="number" min={0.1} step={0.1} value={km} onChange={(e) => setKm(+e.target.value)} /><span className="ex">Not sure? 5 km is a common distance.</span></label>
            </div>
            <p className="default-link"><button className="linkbtn" onClick={() => setOwn(!own)}>{own ? "Use typical values" : "Use my own line data (for engineers)"}</button></p>
            {own && (
              <div className="row">
                <label className="fld">R (Ω/km)<input type="number" step={0.001} value={rx.r} onChange={(e) => setRx({ ...rx, r: +e.target.value })} /></label>
                <label className="fld">X (Ω/km)<input type="number" step={0.001} value={rx.x} onChange={(e) => setRx({ ...rx, x: +e.target.value })} /></label>
                <label className="fld">B (µS/km)<input type="number" step={0.01} value={rx.b} onChange={(e) => setRx({ ...rx, b: +e.target.value })} /></label>
              </div>
            )}
          </div>
        )}

        {step === 4 && c && poiBus && (
          <div>
            <p className="q">Which checks?</p>
            <p className="help">All are ticked by default. Leave them as they are unless you are in a hurry.</p>
            <div className="checks" style={{ marginTop: 16 }}>
              <label><input type="checkbox" checked disabled /><div><b>Normal running, busy and quiet times</b><span>A <T k="loadflow">load flow</T> at normal load and at 60% load: voltages within limits, no overloads. About 5 seconds.</span></div></label>
              <label><input type="checkbox" checked={opts.n1} onChange={(e) => setOpts({ ...opts, n1: e.target.checked })} /><div><b>If something nearby trips (<T k="n1">N-1</T>)</b><span>Switch off each nearby line, transformer and generator in turn, with and without the new connection. 5–60 seconds.</span></div></label>
              <label><input type="checkbox" checked={opts.dynamics && c.has_dynamics} disabled={!c.has_dynamics} onChange={(e) => setOpts({ ...opts, dynamics: e.target.checked })} /><div><b>Straight after a fault (<T k="stability">stability</T>)</b><span>{c.has_dynamics ? "A short-circuit at the connection point, cleared in 0.1 s. About 10 seconds." : "Not available: this network has no generator models (no .dyr file)."}</span></div></label>
              <label><input type="checkbox" checked={opts.size_search} onChange={(e) => setOpts({ ...opts, size_search: e.target.checked })} /><div><b>Find the largest size that works</b><span>Only if something fails: we search for the largest size that passes normal running.</span></div></label>
            </div>
            <div className="card" style={{ marginTop: 22 }}>
              <span className="label">Summary</span>
              <p style={{ marginTop: 8, color: "var(--ink)" }}>{name}: a {mw} MW {kinds.find((k) => k.key === type)?.title.toLowerCase()} at {busName(poiBus)} ({poiBus.Vn} kV), {km} km of {own ? "your own line data" : lineType.title.replace(" line", "").replace(" cable", " cable")}, on the {net.label}.</p>
            </div>
          </div>
        )}

        <div className="btn-row">
          {step > 0 && <button className="btn" onClick={back}>← Back</button>}
          {step < 4 && <button className="btn btn-primary" onClick={next} disabled={!c || (step === 1 && !poi)}>Next →</button>}
          {step === 4 && <button className="btn btn-primary" onClick={run} disabled={running || engine === "offline"}>{running ? "Starting…" : "Run the checks →"}</button>}
          {step < 4 && step > 0 && <button className="linkbtn" onClick={() => setStep(4)}>Not sure? Use the defaults and skip ahead</button>}
        </div>
      </div>
    </section>
  );
}
