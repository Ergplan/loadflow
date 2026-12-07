import { useEffect, useMemo, useRef, useState } from "react";
import { health, networkTables, startJob, strength, uploadCase, waitJob, type Source, type Strength } from "../api";
import type { EngineState } from "../App";
import { SingleLine, busLabel, isStar, type Tables } from "../components/SingleLine";
import { fmt, pctOf } from "../components/ui";
import { DynPlots } from "./Answer";
import { AgentPanel, FaultsView, HELP, StudyView, parseCommand, type AgentRun, type Seq } from "./StudioParts";

/*
 * Studio: the workspace engineers use day to day, laid out like a PSS/E
 * session: network tree on the left, single-line diagram and spreadsheets in
 * the middle, results and a progress (output) window, and a toolbar to solve,
 * scan outages, compute fault levels and run dynamics.
 */

type View = "diagram" | "sheet" | "report" | "n1" | "sc" | "dyn" | "study";
const STUDY_NAME: Record<string, string> = { dcpf: "DC load flow", dcc: "DC contingency", ptdf: "Distribution factors", tlti: "Transfer limit", pv: "PV curve", qv: "QV curve", check: "Data check", compare: "Case comparison", faults: "Fault study", redispatch: "Redispatch", n11: "N-1-1" };
type Sheet = "bus" | "load" | "machine" | "branch" | "trafo" | "shunt" | "area";
type Edit = { model: string; param: string; idx: string | number; value: number; shown: number };

const SHEETS: [Sheet, string][] = [["bus", "Bus"], ["load", "Load"], ["machine", "Machine"], ["branch", "Branch"], ["trafo", "2W transformer"], ["shunt", "Fixed shunt"], ["area", "Area / zone"]];
const BUS_TYPE: Record<number, string> = { 1: "1 Load", 2: "2 Gen", 3: "3 Swing", 4: "4 Off" };

export function Studio({ engine }: { engine: EngineState }) {
  const [source, setSource] = useState<Source>({ kind: "stock", key: "practice" });
  const [stock, setStock] = useState<{ key: string; label: string }[]>([]);
  const [t, setT] = useState<Tables | null>(null);
  const [lf, setLf] = useState<any>(null);
  const [n1, setN1] = useState<any>(null);
  const [sc, setSc] = useState<Strength | null>(null);
  const [dyn, setDyn] = useState<any>(null);
  const [view, setView] = useState<View>("diagram");
  const [sheet, setSheet] = useState<Sheet>("bus");
  const [sel, setSel] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ bus: string; depth: number } | null>(null);
  const [ann, setAnn] = useState<"pq" | "mva" | "none">("pq");
  const [vmode, setVmode] = useState<"pu" | "kv">("pu");
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const [opts, setOpts] = useState({ flat_start: false, var_limits: true, tol: 1e-6, max_iter: 25, load_pct: 100, rating: 0, adjust_taps: false, adjust_shunts: false });
  const [showOpts, setShowOpts] = useState(false);
  const [showOpen, setShowOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [log, setLog] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [solvedWith, setSolvedWith] = useState<string>("{}");
  const [ev, setEv] = useState({ type: "fault", bus: "", line: "", gen: "", t: 1, duration: 0.1, tf: 10 });
  const logRef = useRef<HTMLPreElement>(null);
  const [studies, setStudies] = useState<Record<string, any>>({});
  const sol = lf?.converged ? lf : null;            // views that read results need a converged solution
  const [studyKind, setStudyKind] = useState("dcpf");
  const [pinned, setPinned] = useState<any>(null);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [agentOpen, setAgentOpen] = useState(false);
  const [cmd, setCmd] = useState("");
  const [hist, setHist] = useState<string[]>([]);
  const [ai, setAi] = useState<{ on: boolean; model?: string }>({ on: false });
  const [menu, setMenu] = useState<string | null>(null);
  const [tlti, setTlti] = useState({ by: "zones", from: "", to: "" });
  const [seq, setSeq] = useState<Seq>({ trafo: {}, branch: {} });
  const cmdRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    health().then((h) => setAi({ on: !!h.ai, model: h.ai_model })).catch(() => {});
    const key = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); cmdRef.current?.focus(); } if (e.key === "Escape") setMenu(null); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [engine]);

  const say = (...lines: string[]) => {
    const ts = new Date().toLocaleTimeString("en-GB");
    setLog((l) => [...l, ...lines.map((x, i) => (i === 0 ? `${ts}  ${x}` : `          ${x}`))].slice(-600));
  };
  useEffect(() => { logRef.current?.scrollTo(0, 1e9); }, [log]);

  const spec = useMemo(() => ({
    source, load_scale: opts.load_pct / 100, limits: { default_rating_mva: opts.rating },
    solver: { flat_start: opts.flat_start, var_limits: opts.var_limits, tol: opts.tol, max_iter: opts.max_iter, adjust_taps: opts.adjust_taps, adjust_shunts: opts.adjust_shunts },
    edits: Object.values(edits).map(({ model, param, idx, value }) => ({ model, param, idx, value })),
    seq,
  }), [source, opts, edits, seq]);

  useEffect(() => {
    fetch("/api/engine/stock").then((r) => (r.ok ? r.json() : [])).then(setStock).catch(() => setStock([]));
  }, [engine]);

  useEffect(() => {
    setT(null); setLf(null); setN1(null); setSc(null); setDyn(null); setEdits({}); setSel(null); setSolvedWith("{}"); setStudies({}); setPinned(null); setSeq({ trafo: {}, branch: {} });
    say(`Opening ${source.kind === "stock" ? source.key : source.name || "uploaded case"}…`);
    // results views of the last case have nothing to show now
    setView((v) => (v === "study" || v === "n1" || v === "sc" ? "diagram" : v));
    // branch ratings and load level belong to a case: start the new one as it is in its file
    if (opts.rating || opts.load_pct !== 100) {
      say(`Rating for unrated branches and load scaling reset for the new case (were ${opts.rating || 0} MVA, ${opts.load_pct}%).`);
      setOpts((o) => ({ ...o, rating: 0, load_pct: 100 }));
    }
    networkTables({ source }).then((tt) => {
      setT(tt);
      const real = tt.buses.filter((b) => !isStar(b));
      say(`Read ${tt.label}: ${real.length} buses, ${tt.branches.length} branches, ${tt.machines.length} machines, ${tt.loads.length} loads, ${tt.shunts.length} shunts.`, ...tt.topology_notes);
      // big networks open around their most connected highest-voltage bus
      const deg: Record<string, number> = {};
      tt.branches.forEach((b) => { deg[b.bus1] = (deg[b.bus1] || 0) + 1; deg[b.bus2] = (deg[b.bus2] || 0) + 1; });
      const hub = [...real].sort((a, b) => b.Vn - a.Vn || (deg[b.idx] || 0) - (deg[a.idx] || 0))[0];
      setSel(hub ? String(hub.idx) : null);
      setFocus(real.length > 80 && hub ? { bus: String(hub.idx), depth: 1 } : null);
      setEv((e) => ({ ...e, bus: String(hub?.idx ?? ""), line: String(tt.branches[0]?.idx ?? ""), gen: tt.machines.find((m) => m.dyn)?.dyn?.idx || "" }));
    }).catch((e) => say(`ERROR ${e.message}`));
  }, [JSON.stringify(source)]);

  async function job(kind: string, params: any, msg: string) {
    setBusy(msg);
    try {
      const j = await startJob(kind, spec, params);
      const done = await waitJob(j.id, (x) => setBusy(`${msg} · ${Math.round(x.progress * 100)}%`));
      if (done.status === "failed") throw new Error(done.error);
      return done.result;
    } catch (e: any) { say(`ERROR ${e.message}`); return null; } finally { setBusy(null); }
  }

  async function solve() {
    say("Solving the load flow…");
    const used = JSON.stringify(edits);
    const r = await job("loadflow", {}, "Solving");
    if (!r) return;
    setLf(r); setSolvedWith(used);
    say(...(r.log || [r.converged ? "Converged." : "Did not converge."]));
  }
  async function runN1(near?: { near_bus: string; hops: number }) {
    say(near ? `N-1 around bus ${near.near_bus} (${near.hops} levels)…` : "N-1 scan: switching off each branch and machine in turn…");
    const r = await job("contingency", { include_gens: true, ...(near || {}) }, "N-1 scan");
    if (!r) return;
    setN1(r); setView("n1");
    if (r.screen) say(r.screen);
    say(`N-1 done: ${r.results.length} outages · ${r.counts.critical} without solution · ${r.counts.high} with violations · ${r.counts.medium} marginal · ${r.counts.ok} secure.`);
  }
  async function runSc() {
    say("Short circuit: three-phase fault level at every bus (IEC 60909, c = 1.1)…");
    setBusy("Short circuit");
    try {
      const r = await strength(spec);
      setSc(r); setView("sc");
      say(`Fault levels for ${Object.keys(r.buses).length} buses.${r.assumed_machines.length ? ` ${r.assumed_machines.length} machine(s) without dynamic data use an assumed 0.25 pu subtransient reactance.` : ""}`);
    } catch (e: any) { say(`ERROR ${e.message}`); } finally { setBusy(null); }
  }
  async function runDyn() {
    const e: any = ev.type === "fault" ? { type: "fault", bus: ev.bus, t: ev.t, duration: ev.duration }
      : ev.type === "trip_line" ? { type: "trip_line", line: ev.line, t: ev.t } : { type: "trip_gen", gen: ev.gen, t: ev.t };
    say(`Dynamics: ${ev.type === "fault" ? `3-phase fault at bus ${ev.bus} for ${ev.duration} s` : ev.type === "trip_line" ? `trip ${ev.line}` : `trip ${ev.gen}`} at t = ${ev.t} s, run to ${ev.tf} s…`);
    const r = await job("dynamics", { events: [e], tf: ev.tf }, "Simulating");
    if (!r) return;
    setDyn(r);
    say(`Dynamics: ${r.verdict}. ${(r.reasons || []).join(" ")}`);
  }
  async function study(kind: string, params: any = {}) {
    say(`${STUDY_NAME[kind] || kind}…`);
    const r = await job(kind, params, STUDY_NAME[kind] || kind);
    if (!r) return null;
    setStudies((s) => ({ ...s, [kind]: r })); setStudyKind(kind); setView("study");
    say(...(r.log || [`${STUDY_NAME[kind]} done.`]));
    return r;
  }
  async function saveRaw(withSolution = true) {
    say(withSolution ? "Saving the case as RAW, with the solution…" : "Saving the case data as RAW…");
    const r = await job("raw", { with_solution: withSolution }, "Save RAW");
    if (!r) return;
    // the engine reads RAW as latin-1: write the same bytes back, not UTF-8
    const bytes = new Uint8Array(r.text.length);
    for (let i = 0; i < r.text.length; i++) bytes[i] = r.text.charCodeAt(i) & 255;
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    const a = document.createElement("a"); a.href = url; a.download = r.filename; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    say(...r.log, `Downloaded ${r.filename}.`);
  }
  function compare() {
    if (!pinned || !sol) { say(pinned ? "Solve the load flow to compare it with the pinned one." : "Pin a solution first (type 'pin' after solving)."); return; }
    const rows: any[] = [];
    const pv: Record<string, any> = Object.fromEntries(pinned.buses.map((b: any) => [String(b.idx), b]));
    for (const b of lf.buses) { const o = pv[String(b.idx)]; if (o && Math.abs(b.v - o.v) >= 0.001) rows.push({ what: `${busLabel(busById[String(b.idx)])}`, kind: "V (pu)", ref: o.v, now: b.v, diff: b.v - o.v }); }
    const pb: Record<string, any> = Object.fromEntries(pinned.branches.map((b: any) => [String(b.idx), b]));
    for (const b of lf.branches) { const o = pb[String(b.idx)]; if (o && Math.abs(b.p1 - o.p1) >= 0.5) rows.push({ what: `${b.name} ${b.bus1}–${b.bus2}`, kind: "P from (MW)", ref: o.p1, now: b.p1, diff: b.p1 - o.p1 }); }
    rows.sort((a, b) => Math.abs(b.diff) / (b.kind.startsWith("V") ? 0.01 : 10) - Math.abs(a.diff) / (a.kind.startsWith("V") ? 0.01 : 10));
    const r = { rows: rows.slice(0, 400), log: [`Compared with the pinned solution: ${rows.filter((x) => x.kind.startsWith("V")).length} bus voltages moved by 0.001 pu or more, ${rows.filter((x) => !x.kind.startsWith("V")).length} branch flows by 0.5 MW or more.`, `Losses ${fmt(pinned.summary.p_loss, 2)} → ${fmt(lf.summary.p_loss, 2)} MW; lowest voltage ${fmt(pinned.summary.v_min, 4)} → ${fmt(lf.summary.v_min, 4)} pu.`] };
    setStudies((s) => ({ ...s, compare: r })); setStudyKind("compare"); setView("study"); say(...r.log);
  }
  function applyEdits(list: any[]) {
    const mva = t?.mva || 100;
    setEdits((cur) => {
      const m = { ...cur };
      for (const e of list) m[`${e.model}|${e.idx}|${e.param}`] = { ...e, shown: ["p0", "q0", "qmax", "qmin", "b", "g"].includes(e.param) ? e.value * mva : e.param === "phi" ? (e.value * 180) / Math.PI : e.value };
      return m;
    });
  }
  function applyArtifact(a: any, open = false) {
    const mva = t?.mva || 100;
    if (a.type === "lf") setLf(a.data);
    else if (a.type === "n1") { setN1(a.data); if (open) setView("n1"); }
    else if (a.type === "sc") { setSc(a.data); if (open) setView("sc"); }
    else if (a.type === "dyn") { setDyn(a.data); if (open) setView("dyn"); }
    else if (a.type === "select") { setSel(String(a.bus)); if (a.view === "diagram") { setFocus({ bus: String(a.bus), depth: a.depth || 2 }); } setView(a.view); }
    else if (a.type === "edits") {
      const m: Record<string, Edit> = {};
      for (const e of a.edits) m[`${e.model}|${e.idx}|${e.param}`] = { ...e, shown: ["p0", "q0", "qmax", "qmin", "b", "g"].includes(e.param) ? e.value * mva : e.param === "phi" ? (e.value * 180) / Math.PI : e.value };
      setEdits(m); setSolvedWith(JSON.stringify(m));
    } else if (STUDY_NAME[a.type]) { setStudies((s) => ({ ...s, [a.type]: a.data })); if (open) { setStudyKind(a.type); setView("study"); } }
    else if ((a.type === "answer" || a.type === "ranking") && open) {
      const id = `agent-${Date.now()}`;
      sessionStorage.setItem(`gf-req-${id}`, "null");
      sessionStorage.setItem(`gf-agent-${id}`, JSON.stringify(a.data));
      window.open(`#/answer/${id}?agent=1`, "_blank");
    }
  }
  async function agent(prompt: string) {
    if (!ai.on) { say(`"${prompt}" isn't a command, and the AI agent isn't set up on this engine (add ANTHROPIC_API_KEY to the engine settings). Type 'help' for commands.`); return; }
    setAgentOpen(true);
    const idx = runs.length;
    setRuns((r) => [...r, { prompt, status: "running", steps: [] }]);
    say(`Agent: ${prompt}`);
    try {
      const j = await startJob("agent", spec, { prompt, context: { selected_bus: sel } });
      const done = await waitJob(j.id, (x: any) => setRuns((r) => r.map((y, i) => (i === idx ? { ...y, steps: x.steps || y.steps } : y))));
      if (done.status === "failed") throw new Error(done.error);
      const res = done.result;
      for (const a of res.artifacts || []) applyArtifact(a);
      const last = [...(res.artifacts || [])].reverse().find((a: any) => a.type !== "edits" && a.type !== "lf");
      if (last) applyArtifact(last, true);
      setRuns((r) => r.map((y, i) => (i === idx ? { ...y, status: "done", steps: res.steps, answer: res.answer, artifacts: res.artifacts, model: res.model } : y)));
      say(`Agent finished: ${res.steps.filter((s: any) => s.tool).length} study step(s).`);
    } catch (e: any) {
      setRuns((r) => r.map((y, i) => (i === idx ? { ...y, status: "failed", error: e.message } : y)));
      say(`ERROR agent: ${e.message}`);
    }
  }
  async function runCommand(text: string) {
    const s = text.trim();
    if (!s || !t) return;
    setHist((h) => [s, ...h.filter((x) => x !== s)].slice(0, 30));
    setCmd("");
    const c = parseCommand(s);
    if (!c) { await agent(s); return; }
    say(`> ${s}`);
    switch (c.do) {
      case "help": say("Commands:", ...HELP.map(([a, b]) => `  ${a.padEnd(34)} ${b}`)); break;
      case "solve": await solve(); break;
      case "dcpf": await study("dcpf"); break;
      case "report": { const id = resolveBus(c.bus); if (id) { setSel(id); setView("report"); } break; }
      case "limits": setView("report"); break;
      case "n1": { const near = c.bus ? resolveBus(c.bus) : null; if (c.bus && !near) break; await runN1(near ? { near_bus: near, hops: c.hops || 3 } : undefined); break; }
      case "dcc": await study("dcc", c.scope ? { scope: c.scope } : {}); break;
      case "ptdf": await study("ptdf"); break;
      case "tlti": { const by = c.by; setTlti({ by, from: c.from, to: c.to }); const conv = (x: string) => by === "buses" ? x.split(",") : x.split(",").map((y) => (isNaN(+y) ? y : +y)); await study("tlti", { source: { [by]: conv(c.from) }, sink: { [by]: conv(c.to) } }); break; }
      case "sc": await runSc(); break;
      case "faults": { const id = c.bus ? resolveBus(c.bus) : null; if (c.bus && !id) break; await study("faults", id ? { detail_bus: id } : {}); break; }
      case "redispatch": await study("redispatch", { contingencies: !c.base }); break;
      case "n11": await study("n11", c.scope ? { scope: c.scope } : {}); break;
      case "pv": await study("pv"); break;
      case "qv": { const id = c.bus ? resolveBus(c.bus) : sel; if (id) await study("qv", { bus: id }); else say("Select a bus or type 'qv <bus>'."); break; }
      case "check": await study("check"); break;
      case "find": setSearch(c.q); findBus(c.q); break;
      case "adjust": setOpts((o) => ({ ...o, [c.what === "taps" ? "adjust_taps" : "adjust_shunts"]: c.on })); say(`${c.what === "taps" ? "Tap" : "Switched-shunt"} adjustment ${c.on ? "on" : "off"} (applies to the next solve).`); break;
      case "rating": setOpts((o) => ({ ...o, rating: c.mva })); say(`Unrated branches now count as ${c.mva} MVA (applies to the next study).`); break;
      case "scale": setOpts((o) => ({ ...o, load_pct: c.pct })); say(`Loads set to ${c.pct}% (solve to apply).`); break;
      case "open": { const q = c.q.toLowerCase(); const hit = stock.find((x) => x.key.toLowerCase().includes(q) || x.label.toLowerCase().includes(q)); if (hit) setSource({ kind: "stock", key: hit.key }); else say(`No built-in case matches "${c.q}".`); break; }
      case "save": await saveRaw(c.solved); break;
      case "pin": if (sol) { setPinned(lf); say("Pinned this solution. Change data or options, solve, then type 'compare'."); } else say("Solve first, then pin."); break;
      case "compare": compare(); break;
      case "dyn": setView("dyn"); break;
      case "diagram": setView("diagram"); break;
      case "sheet": { const w = c.which.toLowerCase(); const hit = SHEETS.find(([k, l]) => k.startsWith(w) || l.toLowerCase().startsWith(w)); if (hit) { setSheet(hit[0]); setView("sheet"); } break; }
    }
  }
  function resolveBus(q: string): string | null {
    if (!t) return null;
    const s = q.trim().toLowerCase();
    const flat = (x: string) => x.toLowerCase().replace(/\s+/g, "");
    const hit = t.buses.find((b) => String(b.idx) === s) || t.buses.find((b) => `${b.name} ${b.display || ""}`.toLowerCase().includes(s))
      || t.buses.find((b) => flat(`${b.name}${b.display || ""}`).includes(flat(s)));
    if (!hit) { say(`No bus matches "${q}".`); return null; }
    return String(hit.idx);
  }

  async function onUpload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const main = fd.get("main") as File, add = fd.get("add") as File;
    if (!main?.name) return;
    setBusy("Reading the file");
    try {
      const r = await uploadCase(main, add?.name ? add : null);
      say(`Uploaded ${main.name}${add?.name ? ` + ${add.name}` : ""}.`, ...r.import_notes);
      setSource({ kind: "case", id: r.id, name: main.name }); setShowOpen(false);
    } catch (x: any) { say(`ERROR ${x.message}`); } finally { setBusy(null); }
  }

  const busById = useMemo(() => Object.fromEntries((t?.buses || []).map((b) => [String(b.idx), b])), [t]);
  const pick = (id: string) => { setSel(id); };
  const findBus = (qq?: string) => {
    const raw = qq ?? search;
    if (!t || !raw.trim()) return;
    const id = resolveBus(raw);
    if (!id) return;
    setSel(id);
    if (focus || t.buses.length > 80) setFocus({ bus: id, depth: focus?.depth || 1 });
    setView("diagram");
  };
  const nEdits = Object.keys(edits).length;

  return (
    <div className="studio">
      {/* menu bar */}
      <div className="st-bar" onClick={(e) => { if ((e.target as HTMLElement).closest(".mn") == null) setMenu(null); }}>
        <select value={source.kind === "stock" ? source.key : "upload"} onChange={(e) => e.target.value !== "upload" && setSource({ kind: "stock", key: e.target.value })} aria-label="Case">
          {(stock.length ? stock : [{ key: "practice", label: "Practice grid" }]).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
          {source.kind === "case" && <option value="upload">{source.name || "Uploaded case"}</option>}
        </select>
        <button onClick={() => setShowOpen(!showOpen)}>Open…</button>
        <button onClick={() => saveRaw(true)} disabled={!t || !!busy} title="Download the case as PSS/E RAW with your changes and the solution">Save RAW</button>
        <span className="st-sep" />
        <button className="go" onClick={solve} disabled={!t || !!busy} title="AC Newton-Raphson (FNSL)">▶ Solve</button>
        <Menu id="pf" label="Power flow" open={menu} setOpen={setMenu} items={[
          ["Solve AC load flow", "FNSL", solve], ["Solution options…", "", () => setShowOpts(true)], ["DC load flow", "DCPF", () => study("dcpf")],
          ["Limit check report", "VCHK", () => setView("report")], ["Data check", "CHKD", () => study("check")],
          ["Pin this solution", "", () => runCommand("pin")], ["Compare with pinned", "", compare]]} disabled={!t || !!busy} />
        <Menu id="ct" label="Contingency" open={menu} setOpen={setMenu} items={[
          ["AC N-1, whole network", "ACCC", () => runN1()], ["AC N-1 around selected bus", "", () => sel && runN1({ near_bus: sel, hops: 3 })],
          ["DC contingency screening", "DFAX", () => study("dcc")], ["N-1-1 (pairs of outages)", "", () => study("n11")],
          ["Security-constrained redispatch", "", () => study("redispatch", { contingencies: true })], ["Distribution factors", "PTDF", () => study("ptdf")],
          ["Transfer limit…", "TLTI", () => { setShowOpts(false); setView("study"); setStudyKind("tlti"); }]]} disabled={!t || !!busy} />
        <Menu id="ft" label="Fault" open={menu} setOpen={setMenu} items={[
          ["Three-phase fault levels", "ASCC", runSc], ["All fault types at every bus", "SCMU", () => study("faults")],
          ["Faults at selected bus, with contributions", "", () => sel && study("faults", { detail_bus: sel })]]} disabled={!t || !!busy} />
        <Menu id="vs" label="Voltage stability" open={menu} setOpen={setMenu} items={[
          ["PV curve (system loadability)", "PV", () => study("pv")], ["QV curve at selected bus", "QV", () => sel && study("qv", { bus: sel })]]} disabled={!t || !!busy} />
        <Menu id="dy" label="Dynamics" open={menu} setOpen={setMenu} items={[["Simulate an event…", "", () => setView("dyn")]]} disabled={!t} />
        <span className="st-status">
          {busy ? <><i className="spin" /> {busy}</> : lf ? (lf.converged ? <span className="ok" title={`${lf.iterations} Newton iterations in total`}>● Solved · {lf.passes ? `${lf.passes} control pass${lf.passes > 1 ? "es" : ""}, ` : ""}{lf.iterations} iterations</span> : <span className="bad">● Not converged</span>) : t ? "● Not solved" : "Loading…"}
          {nEdits > 0 && (lf && solvedWith === JSON.stringify(edits)
            ? <span> · {nEdits} data change(s) in this solution</span>
            : <span className="warn"> · {nEdits} change(s) not solved yet</span>)}
          {pinned && <span> · pinned</span>}
          {engine === "offline" && <span className="bad"> · engine offline</span>}
        </span>
      </div>
      {/* command bar */}
      <div className="st-cmd">
        <span className="st-cmd-k">{ai.on ? "✦ AI" : "›"}</span>
        <input ref={cmdRef} list="st-hist" value={cmd} onChange={(e) => setCmd(e.target.value)} disabled={!t}
          onKeyDown={(e) => { if (e.key === "Enter") runCommand(cmd); }}
          placeholder={ai.on ? "Ask or command… e.g. “run N-1 around Islington and list the 5 worst outages”, or FNSL, pout 13, transfer zone 5 to zone 1   (Ctrl K)" : "Command… e.g. solve, pout 13, n1, dcc, sc, pv, qv 14, transfer zone 1 to zone 2, find Benmore, help   (Ctrl K)"} />
        <datalist id="st-hist">{hist.map((h) => <option key={h} value={h} />)}</datalist>
        <button onClick={() => runCommand(cmd)} disabled={!t || !cmd.trim()}>Run</button>
        <button onClick={() => setAgentOpen(!agentOpen)} aria-pressed={agentOpen}>{ai.on ? "Agent" : "Agent (off)"}{runs.length ? ` · ${runs.length}` : ""}</button>
        <input className="st-find" placeholder="Find bus" value={search} onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === "Enter" && findBus()} />
      </div>
      {showOpen && (
        <form className="st-panel" onSubmit={onUpload}>
          <label>Network (.raw v32–35, .rawx, or a .zip holding one)<input type="file" name="main" accept=".raw,.rawx,.zip,.m,.xlsx,.json" /></label>
          <label>Dynamic data (.dyr, optional)<input type="file" name="add" accept=".dyr" /></label>
          <button className="go">Open</button>
          <span className="note">A .sav must first be saved as RAW in PSS/E.</span>
        </form>
      )}
      {showOpts && (
        <div className="st-panel">
          <label className="chk"><input type="checkbox" checked={opts.flat_start} onChange={(e) => setOpts({ ...opts, flat_start: e.target.checked })} /> Flat start</label>
          <label className="chk"><input type="checkbox" checked={opts.var_limits} onChange={(e) => setOpts({ ...opts, var_limits: e.target.checked })} /> Apply machine reactive (var) limits</label>
          <label className="chk"><input type="checkbox" checked={opts.adjust_taps} onChange={(e) => setOpts({ ...opts, adjust_taps: e.target.checked })} /> Step transformer taps (voltage control)</label>
          <label className="chk"><input type="checkbox" checked={opts.adjust_shunts} onChange={(e) => setOpts({ ...opts, adjust_shunts: e.target.checked })} /> Switch shunts (voltage control)</label>
          <label>Tolerance (pu)<select value={opts.tol} onChange={(e) => setOpts({ ...opts, tol: +e.target.value })}>{[1e-4, 1e-5, 1e-6, 1e-8].map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
          <label>Max iterations<input type="number" value={opts.max_iter} min={5} max={100} onChange={(e) => setOpts({ ...opts, max_iter: +e.target.value })} /></label>
          <label>Scale loads (%)<input type="number" value={opts.load_pct} min={30} max={200} onChange={(e) => setOpts({ ...opts, load_pct: +e.target.value })} /></label>
          <label>Rating for unrated branches (MVA)<input type="number" value={opts.rating} min={0} onChange={(e) => setOpts({ ...opts, rating: +e.target.value })} /></label>
        </div>
      )}

      <div className={`st-body ${agentOpen ? "with-agent" : ""}`}>
        {/* tree */}
        <nav className="st-tree" aria-label="Network tree">
          <p className="st-h">{t?.label || "Network"}</p>
          {SHEETS.map(([k, l]) => (
            <button key={k} aria-pressed={view === "sheet" && sheet === k} onClick={() => { setSheet(k); setView("sheet"); }}>
              {l}<span>{t ? count(t, k) : ""}</span>
            </button>
          ))}
          <p className="st-h">Views</p>
          <button aria-pressed={view === "diagram"} onClick={() => setView("diagram")}>Single-line diagram</button>
          <button aria-pressed={view === "report"} onClick={() => setView("report")}>Reports{lf ? "" : " ·"}</button>
          <button aria-pressed={view === "n1"} onClick={() => setView("n1")}>N-1 results<span>{n1 ? n1.results.length : ""}</span></button>
          <button aria-pressed={view === "sc"} onClick={() => setView("sc")}>Short circuit</button>
          <button aria-pressed={view === "dyn"} onClick={() => setView("dyn")}>Dynamics plots</button>
          {Object.keys(studies).length > 0 && <p className="st-h">Studies</p>}
          {Object.keys(studies).map((k) => <button key={k} aria-pressed={view === "study" && studyKind === k} onClick={() => { setStudyKind(k); setView("study"); }}>{STUDY_NAME[k] || k}</button>)}
          {sel && busById[sel] && (
            <>
              <p className="st-h">Selected bus</p>
              <div className="st-selbus">
                <b>{busLabel(busById[sel])}</b>
                <span>{busById[sel].display || ""}</span>
                <span>{busById[sel].Vn} kV · area {busById[sel].area} · zone {busById[sel].zone}</span>
                <button className="linkbtn" onClick={() => setView("report")}>Bus report →</button>
                <button className="linkbtn" onClick={() => { setFocus({ bus: sel, depth: 2 }); setView("diagram"); }}>Diagram around it →</button>
              </div>
            </>
          )}
        </nav>

        {/* main */}
        <main className="st-main">
          {!t && <div className="st-empty">{engine === "offline" ? "The engine is offline: the Studio needs it to open a case." : "Opening the case…"}</div>}
          {t && view === "diagram" && (
            <>
              <div className="st-sub">
                <span>Show</span>
                <select value={focus ? String(focus.depth) : "all"} onChange={(e) => setFocus(e.target.value === "all" ? null : { bus: sel || focus?.bus || String(t.buses[0].idx), depth: +e.target.value })}>
                  <option value="all">Whole network</option>
                  <option value="1">Selected bus + 1 level</option>
                  <option value="2">Selected bus + 2 levels</option>
                  <option value="3">Selected bus + 3 levels</option>
                </select>
                <span>Flows</span>
                <select value={ann} onChange={(e) => setAnn(e.target.value as any)}>
                  <option value="pq">MW / Mvar at each end</option>
                  <option value="mva">MVA and % loading</option>
                  <option value="none">None</option>
                </select>
                <span>Voltage</span>
                <select value={vmode} onChange={(e) => setVmode(e.target.value as any)}><option value="pu">pu</option><option value="kv">kV</option></select>
                <span className="note">Click a bus to select · double-click to centre the diagram on it · drag to move · Ctrl + wheel to zoom</span>
              </div>
              <SingleLine t={t} lf={sol} selected={sel} onSelect={pick} focus={focus}
                onFocus={(id) => { setSel(id); setFocus({ bus: id, depth: focus?.depth || 2 }); }} ann={ann} vmode={vmode} height={640} />
              <div className="legend">
                <span><i style={{ background: "var(--power)" }} />V in band</span><span><i style={{ background: "var(--data)" }} />Low</span>
                <span><i style={{ background: "var(--heat)" }} />High / branch over 80%</span><span><i style={{ background: "var(--red)" }} />Over 100%</span>
                <span>Green figures MW, blue Mvar; arrows show active power leaving a bus · dashed = out of service</span>
              </div>
            </>
          )}
          {t && view === "sheet" && (
            <>
              <div className="st-sub st-tabs">
                {SHEETS.map(([k, l]) => <button key={k} aria-pressed={sheet === k} onClick={() => setSheet(k)}>{l}</button>)}
                {nEdits > 0 && <>{solvedWith !== JSON.stringify(edits) && <button className="go" onClick={solve}>Apply {nEdits} change(s) and solve</button>}<button onClick={() => setEdits({})}>Undo all changes</button></>}
              </div>
              <Spreadsheet t={t} lf={sol} sheet={sheet} edits={edits} setEdits={setEdits} sel={sel} onSel={(id) => setSel(id)} />
            </>
          )}
          {t && view === "report" && <Reports t={t} lf={lf} sel={sel} onSel={setSel} solve={solve} />}
          {t && view === "n1" && <N1View n1={n1} run={runN1} onSel={(id) => { setSel(id); setFocus({ bus: id, depth: 2 }); setView("diagram"); }} t={t} />}
          {t && view === "sc" && <ScView sc={sc} run={runSc} t={t} />}
          {t && view === "dyn" && <DynView t={t} ev={ev} setEv={setEv} run={runDyn} dyn={dyn} busy={!!busy} />}
          {t && view === "study" && (
            <>
              <div className="st-sub"><b>{STUDY_NAME[studyKind] || studyKind}</b>
                {studyKind === "tlti" && (
                  <>
                    <select value={tlti.by} onChange={(e) => setTlti({ ...tlti, by: e.target.value })}><option value="zones">Zones</option><option value="areas">Areas</option><option value="buses">Buses</option></select>
                    <span>from</span>
                    {tlti.by === "buses" ? <input value={tlti.from} onChange={(e) => setTlti({ ...tlti, from: e.target.value })} placeholder="e.g. 42060,46260" />
                      : <select value={tlti.from} onChange={(e) => setTlti({ ...tlti, from: e.target.value })}><option value="">choose</option>{groups(t, tlti.by).map((g) => <option key={g} value={g}>{g}</option>)}</select>}
                    <span>to</span>
                    {tlti.by === "buses" ? <input value={tlti.to} onChange={(e) => setTlti({ ...tlti, to: e.target.value })} placeholder="e.g. 44960" />
                      : <select value={tlti.to} onChange={(e) => setTlti({ ...tlti, to: e.target.value })}><option value="">choose</option>{groups(t, tlti.by).map((g) => <option key={g} value={g}>{g}</option>)}</select>}
                    <button className="go" disabled={!tlti.from || !tlti.to || !!busy} onClick={() => {
                      const conv = (x: string) => x.split(",").map((y) => (isNaN(+y) ? y.trim() : +y));
                      study("tlti", { source: { [tlti.by]: conv(tlti.from) }, sink: { [tlti.by]: conv(tlti.to) } });
                    }}>Calculate</button>
                  </>
                )}
              </div>
              {studyKind === "faults" ? (
                <FaultsView r={studies.faults} bus={(id) => busLabel(busById[String(id)] || { idx: id, name: "" })} seq={seq} setSeq={setSeq}
                  onDetail={(b) => { setSel(b); study("faults", { detail_bus: b }); }}
                  onRun={() => study("faults", studies.faults?.detail ? { detail_bus: String(studies.faults.detail.bus) } : {})}
                  branchName={(idx) => { const br = t.branches.find((x) => String(x.idx) === idx); return br ? `${busLabel(busById[String(br.bus1)])} – ${busLabel(busById[String(br.bus2)])}` : idx; }} />
              ) : <StudyView kind={studyKind} r={studies[studyKind]} bus={(id) => busLabel(busById[String(id)] || { idx: id, name: "" })} onBus={(id) => { setSel(id); setFocus({ bus: id, depth: 2 }); setView("diagram"); }}
                onApply={(list) => { applyEdits(list); say(`Applied ${list.length} unit output change(s) as data changes. Solve to check them with the AC load flow.`); }} />}
            </>
          )}
        </main>
        {agentOpen && <AgentPanel runs={runs} onClose={() => setAgentOpen(false)} onOpen={(a) => applyArtifact(a, true)} />}
      </div>

      {/* output window */}
      <div className="st-out">
        <div className="st-out-h"><span>Output</span><button className="linkbtn" onClick={() => setLog([])}>Clear</button></div>
        <pre ref={logRef}>{log.join("\n")}</pre>
      </div>
    </div>
  );
}

function groups(t: Tables, by: string) {
  const key = by === "areas" ? "area" : "zone";
  return [...new Set(t.buses.filter((b) => !isStar(b)).map((b) => String(b[key])))].sort((a, b) => +a - +b);
}

function Menu({ id, label, items, open, setOpen, disabled }: { id: string; label: string; items: [string, string, () => void][]; open: string | null; setOpen: (x: string | null) => void; disabled?: boolean }) {
  return (
    <span className="mn">
      <button onClick={() => setOpen(open === id ? null : id)} aria-expanded={open === id} disabled={disabled}>{label} ▾</button>
      {open === id && (
        <span className="mn-list" role="menu">
          {items.map(([l, code, fn]) => <button key={l} role="menuitem" onClick={() => { setOpen(null); fn(); }}><span>{l}</span>{code && <kbd>{code}</kbd>}</button>)}
        </span>
      )}
    </span>
  );
}

function count(t: Tables, k: Sheet) {
  switch (k) {
    case "bus": return t.buses.filter((b) => !isStar(b)).length;
    case "load": return t.loads.length;
    case "machine": return t.machines.length;
    case "branch": return t.branches.filter((b) => !b.trafo).length;
    case "trafo": return t.branches.filter((b) => b.trafo).length;
    case "shunt": return t.shunts.length;
    case "area": return t.areas.length || 1;
  }
}

// ------------------------------------------------------------------ spreadsheet
type Col = { k: string; label: string; d?: number; edit?: { model: (r: any) => string; param: string; mult: number; bool?: boolean } };

function Spreadsheet({ t, lf, sheet, edits, setEdits, sel, onSel }: { t: Tables; lf: any; sheet: Sheet; edits: Record<string, Edit>; setEdits: (f: (e: Record<string, Edit>) => Record<string, Edit>) => void; sel: string | null; onSel: (id: string) => void }) {
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState<{ k: string; dir: 1 | -1 } | null>(null);
  const mva = t.mva;
  const bres = useMemo(() => Object.fromEntries((lf?.buses || []).map((b: any) => [String(b.idx), b])), [lf]);
  const brres = useMemo(() => Object.fromEntries((lf?.branches || []).map((b: any) => [String(b.idx), b])), [lf]);
  const gres = useMemo(() => Object.fromEntries((lf?.gens || []).map((g: any) => [String(g.idx), g])), [lf]);
  const name = (id: any) => { const b = t.buses.find((x) => String(x.idx) === String(id)); return b ? String(b.name).trim() : ""; };

  let rows: any[] = [];
  let cols: Col[] = [];
  const st = (m: string) => ({ model: () => m, param: "u", mult: 1, bool: true });
  if (sheet === "bus") {
    rows = t.buses.filter((b) => !isStar(b)).map((b) => ({ ...b, key: String(b.idx), typ: BUS_TYPE[b.type], v: bres[String(b.idx)]?.v ?? b.v0, ang: bres[String(b.idx)]?.angle ?? b.a0, kv: bres[String(b.idx)]?.kv }));
    cols = [{ k: "idx", label: "Bus number" }, { k: "name", label: "Bus name" }, { k: "display", label: "Description" }, { k: "Vn", label: "Base kV", d: 1 }, { k: "typ", label: "Code" },
      { k: "area", label: "Area" }, { k: "zone", label: "Zone" }, { k: "v", label: lf ? "Voltage (pu)" : "Voltage (pu, case)", d: 4 }, { k: "kv", label: "Voltage (kV)", d: 2 }, { k: "ang", label: "Angle (deg)", d: 2 }];
  } else if (sheet === "load") {
    rows = t.loads.map((l) => ({ ...l, key: String(l.idx), bname: name(l.bus) }));
    cols = [{ k: "bus", label: "Bus number" }, { k: "bname", label: "Bus name" }, { k: "idx", label: "Id" }, { k: "u", label: "In service", edit: st("PQ") },
      { k: "p_mw", label: "Pload (MW)", d: 2, edit: { model: () => "PQ", param: "p0", mult: 1 / mva } }, { k: "q_mvar", label: "Qload (Mvar)", d: 2, edit: { model: () => "PQ", param: "q0", mult: 1 / mva } }];
  } else if (sheet === "machine") {
    rows = t.machines.map((m) => ({ ...m, key: String(m.idx), bname: name(m.bus), q: gres[String(m.idx)]?.q_mvar, pg: gres[String(m.idx)]?.p_mw, lim: gres[String(m.idx)]?.at_q_limit, dm: m.dyn?.model || "" }));
    cols = [{ k: "bus", label: "Bus number" }, { k: "bname", label: "Bus name" }, { k: "idx", label: "Id" }, { k: "model", label: "Type" },
      { k: "u", label: "In service", edit: { model: (r) => r.model, param: "u", mult: 1, bool: true } },
      { k: "p_mw", label: "Pgen set (MW)", d: 2, edit: { model: (r) => r.model, param: "p0", mult: 1 / mva } }, { k: "pg", label: "Pgen (MW)", d: 2 }, { k: "q", label: "Qgen (Mvar)", d: 2 },
      { k: "qmax", label: "Qmax (Mvar)", d: 2, edit: { model: (r) => r.model, param: "qmax", mult: 1 / mva } }, { k: "qmin", label: "Qmin (Mvar)", d: 2, edit: { model: (r) => r.model, param: "qmin", mult: 1 / mva } },
      { k: "pmax", label: "Pmax (MW)", d: 1 }, { k: "pmin", label: "Pmin (MW)", d: 1 }, { k: "v_set", label: "Vsched (pu)", d: 4, edit: { model: (r) => r.model, param: "v0", mult: 1 } },
      { k: "mbase", label: "Mbase (MVA)", d: 1 }, { k: "lim", label: "At Q limit" }, { k: "dm", label: "Dynamic model" }];
  } else if (sheet === "branch" || sheet === "trafo") {
    rows = t.branches.filter((b) => (sheet === "trafo") === !!b.trafo).map((b) => {
      const r = brres[String(b.idx)];
      return { ...b, key: String(b.idx), n1: name(b.bus1), n2: name(b.bus2), p1: r?.p1, q1: r?.q1, p2: r?.p2, q2: r?.q2, s: r?.s_mva, ld: r?.loading };
    });
    cols = [{ k: "bus1", label: "From bus" }, { k: "n1", label: "From name" }, { k: "bus2", label: "To bus" }, { k: "n2", label: "To name" }, { k: "name", label: "Id" },
      { k: "u", label: "In service", edit: st("Line") },
      { k: "r", label: "R (pu)", d: 5, edit: { model: () => "Line", param: "r", mult: 1 } }, { k: "x", label: "X (pu)", d: 5, edit: { model: () => "Line", param: "x", mult: 1 } }];
    if (sheet === "branch") cols.push({ k: "b", label: "B (pu)", d: 5, edit: { model: () => "Line", param: "b", mult: 1 } });
    else cols.push({ k: "tap", label: "Ratio (pu)", d: 5, edit: { model: () => "Line", param: "tap", mult: 1 } }, { k: "phi", label: "Angle (deg)", d: 2, edit: { model: () => "Line", param: "phi", mult: Math.PI / 180 } });
    cols.push({ k: "rate_a", label: "Rate A (MVA)", d: 1, edit: { model: () => "Line", param: "rate_a", mult: 1 } }, { k: "rate_b", label: "Rate B", d: 1 }, { k: "rate_c", label: "Rate C", d: 1 },
      { k: "p1", label: "P from (MW)", d: 2 }, { k: "q1", label: "Q from (Mvar)", d: 2 }, { k: "p2", label: "P to (MW)", d: 2 }, { k: "q2", label: "Q to (Mvar)", d: 2 }, { k: "s", label: "MVA", d: 1 }, { k: "ld", label: "% Rate A", d: 1 });
  } else if (sheet === "shunt") {
    rows = t.shunts.map((s) => ({ ...s, key: String(s.idx), bname: name(s.bus) }));
    cols = [{ k: "bus", label: "Bus number" }, { k: "bname", label: "Bus name" }, { k: "idx", label: "Id" }, { k: "u", label: "In service", edit: st("Shunt") },
      { k: "g_mw", label: "G (MW)", d: 2, edit: { model: () => "Shunt", param: "g", mult: 1 / mva } }, { k: "b_mvar", label: "B (Mvar)", d: 2, edit: { model: () => "Shunt", param: "b", mult: 1 / mva } }];
  } else {
    rows = areaTotals(t, lf).map((a) => ({ ...a, key: a.key }));
    cols = [{ k: "kind", label: "" }, { k: "id", label: "Number" }, { k: "label", label: "Name" }, { k: "buses", label: "Buses" }, { k: "pg", label: "Gen (MW)", d: 1 }, { k: "qg", label: "Gen (Mvar)", d: 1 },
      { k: "pl", label: "Load (MW)", d: 1 }, { k: "ql", label: "Load (Mvar)", d: 1 }, { k: "loss", label: "Losses (MW)", d: 2 }, { k: "vmin", label: "Min V (pu)", d: 4 }, { k: "vmax", label: "Max V (pu)", d: 4 }];
  }
  const q = filter.trim().toLowerCase();
  let shown = q ? rows.filter((r) => cols.some((c) => String(r[c.k] ?? "").toLowerCase().includes(q))) : rows;
  if (sort) shown = [...shown].sort((a, b) => { const x = a[sort.k], y = b[sort.k]; return (typeof x === "number" && typeof y === "number" ? x - y : String(x ?? "").localeCompare(String(y ?? ""))) * sort.dir; });

  const ek = (c: Col, r: any) => `${c.edit!.model(r)}|${r.idx}|${c.edit!.param}`;
  const commit = (c: Col, r: any, raw: string | boolean) => {
    const shownVal = typeof raw === "boolean" ? (raw ? 1 : 0) : parseFloat(raw);
    if (!Number.isFinite(shownVal)) return;
    const key = ek(c, r);
    const orig = r[c.k];
    setEdits((e) => {
      const n = { ...e };
      if (Math.abs(shownVal - (typeof orig === "number" ? orig : +orig)) < 1e-12) delete n[key];
      else n[key] = { model: c.edit!.model(r), param: c.edit!.param, idx: r.idx, value: shownVal * c.edit!.mult, shown: shownVal };
      return n;
    });
  };

  return (
    <div className="sheet">
      <div className="sheet-tools">
        <input placeholder="Filter rows" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <span className="note">{shown.length} of {rows.length} rows{cols.some((c) => c.edit) ? " · white cells can be edited; changed cells turn amber until you solve" : ""}</span>
        <button className="linkbtn" onClick={() => csv(sheet, cols, shown)}>Export CSV</button>
      </div>
      <div className="sheet-wrap">
        <table>
          <thead><tr>{cols.map((c) => <th key={c.k} onClick={() => setSort((s) => ({ k: c.k, dir: s?.k === c.k && s.dir === 1 ? -1 : 1 }))} className={c.edit ? "ed" : ""}>{c.label}{sort?.k === c.k ? (sort.dir === 1 ? " ▲" : " ▼") : ""}</th>)}</tr></thead>
          <tbody>
            {shown.slice(0, 2000).map((r) => {
              const busId = String(r.bus ?? r.bus1 ?? r.idx);
              return (
                <tr key={r.key} className={sel && (busId === sel || String(r.bus2) === sel) ? "sel" : ""} onClick={() => sheet !== "area" && onSel(busId)}>
                  {cols.map((c) => {
                    const edited = c.edit ? edits[ek(c, r)] : undefined;
                    const val = edited ? edited.shown : r[c.k];
                    if (c.edit?.bool) return <td key={c.k} className={edited ? "chg" : ""}><input type="checkbox" checked={!!val} onChange={(e) => commit(c, r, e.target.checked)} /></td>;
                    if (c.edit) return <td key={c.k} className={`num edit ${edited ? "chg" : ""}`}><input key={`${val}`} defaultValue={val == null ? "" : (c.d != null ? (+val).toFixed(c.d) : val)} onBlur={(e) => commit(c, r, e.target.value)} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} /></td>;
                    const num = typeof val === "number";
                    const cls = c.k === "ld" && val > 100 ? "bad" : c.k === "ld" && val > 80 ? "warn" : c.k === "v" && val != null && (val < 0.95 || val > 1.05) && lf ? "warn" : "";
                    return <td key={c.k} className={`${num ? "num" : ""} ${cls}`}>{val == null || val === "" ? "" : num && c.d != null ? val.toFixed(c.d) : String(val)}</td>;
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function csv(name: string, cols: Col[], rows: any[]) {
  const esc = (v: any) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  const body = [cols.map((c) => esc(c.label)).join(","), ...rows.map((r) => cols.map((c) => esc(r[c.k])).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([body], { type: "text/csv" }));
  a.download = `${name}.csv`;
  a.click();
}

function areaTotals(t: Tables, lf: any) {
  const bres: Record<string, any> = Object.fromEntries((lf?.buses || []).map((b: any) => [String(b.idx), b]));
  const busArea: Record<string, string> = {}, busZone: Record<string, string> = {};
  const out: Record<string, any> = {};
  const add = (kind: string, id: string, label: string) => (out[`${kind}${id}`] ||= { key: `${kind}${id}`, kind, id, label, buses: 0, pg: 0, qg: 0, pl: 0, ql: 0, loss: 0, vmin: null, vmax: null });
  for (const b of t.buses) {
    if (isStar(b)) continue;
    const id = String(b.idx);
    busArea[id] = String(b.area); busZone[id] = String(b.zone);
    for (const [kind, key] of [["Area", String(b.area)], ["Zone", String(b.zone)]]) {
      const a = add(kind, key, kind === "Area" ? (t.areas.find((x) => String(x.idx) === key)?.name || "") : "");
      a.buses += 1;
      const r = bres[id];
      if (r) {
        a.pg += r.pg || 0; a.qg += r.qg || 0; a.pl += r.pl || 0; a.ql += r.ql || 0;
        if (r.v > 0.3) { a.vmin = a.vmin == null ? r.v : Math.min(a.vmin, r.v); a.vmax = a.vmax == null ? r.v : Math.max(a.vmax, r.v); }
      }
    }
  }
  for (const br of lf?.branches || []) {
    for (const [kind, map] of [["Area", busArea], ["Zone", busZone]] as [string, Record<string, string>][]) {
      const a1 = map[String(br.bus1)], a2 = map[String(br.bus2)];
      if (a1 && out[`${kind}${a1}`]) out[`${kind}${a1}`].loss += (br.loss_mw || 0) / 2;
      if (a2 && out[`${kind}${a2}`]) out[`${kind}${a2}`].loss += (br.loss_mw || 0) / 2;
    }
  }
  return Object.values(out).sort((a, b) => (a.kind === b.kind ? +a.id - +b.id : a.kind < b.kind ? -1 : 1));
}

// ------------------------------------------------------------------ reports
function Reports({ t, lf, sel, onSel, solve }: { t: Tables; lf: any; sel: string | null; onSel: (id: string) => void; solve: () => void }) {
  const [rep, setRep] = useState<"bus" | "limits" | "summary">("bus");
  if (!lf) return <div className="st-empty">Solve the load flow first. <button className="btn btn-primary" onClick={solve}>▶ Solve</button></div>;
  if (!lf.converged) return (
    <div style={{ overflow: "auto" }}>
      <div className="banner bad" style={{ margin: 14 }}>The load flow did not converge, so there are no results to report. Check the log below, the data changes and the solution options (a flat start or very high load scaling are the usual causes), then solve again.</div>
      <pre className="rpt">{(lf.log || []).join("\n")}</pre>
    </div>);
  return (
    <>
      <div className="st-sub st-tabs">
        <button aria-pressed={rep === "bus"} onClick={() => setRep("bus")}>Bus report</button>
        <button aria-pressed={rep === "limits"} onClick={() => setRep("limits")}>Limit check</button>
        <button aria-pressed={rep === "summary"} onClick={() => setRep("summary")}>Solution summary</button>
        {rep === "bus" && (
          <select value={sel || ""} onChange={(e) => onSel(e.target.value)}>
            {t.buses.filter((b) => !isStar(b)).map((b) => <option key={String(b.idx)} value={String(b.idx)}>{busLabel(b)} · {b.Vn} kV</option>)}
          </select>
        )}
      </div>
      {rep === "bus" && <pre className="rpt">{sel ? busReport(t, lf, sel) : "Select a bus."}</pre>}
      {rep === "limits" && <pre className="rpt">{limitReport(t, lf)}</pre>}
      {rep === "summary" && <pre className="rpt">{(lf.log || []).join("\n")}</pre>}
      {rep === "summary" && lf.adjustment && (lf.adjustment.tap_changes?.length || lf.adjustment.shunt_changes?.length) ? (
        <div className="sheet-wrap" style={{ flex: "none" }}>
          <table>
            <thead><tr><th>Adjusted</th><th>Element</th><th>Controlled bus</th><th>Before</th><th>After</th><th>V (pu)</th><th>Band</th></tr></thead>
            <tbody>
              {lf.adjustment.tap_changes.map((c: any) => <tr key={c.branch}><td>Tap</td><td>{c.from_bus}–{c.to_bus}</td><td>{c.controlled_bus}</td><td className="num">{c.tap_before}</td><td className="num">{c.tap_after}</td><td className="num">{c.v}</td><td>{c.band.join("–")}</td></tr>)}
              {lf.adjustment.shunt_changes.map((c: any) => <tr key={c.bus}><td>Shunt (Mvar)</td><td>bus {c.bus}</td><td /><td className="num">{c.b_before_mvar}</td><td className="num">{c.b_after_mvar}</td><td className="num">{c.v}</td><td>{c.band.join("–")}</td></tr>)}
            </tbody>
          </table>
        </div>) : null}
    </>
  );
}

const pad = (s: any, n: number, right = false) => { const x = String(s ?? ""); return right ? x.padStart(n) : x.padEnd(n); };
const f = (v: any, d = 1, n = 9) => pad(v == null || !Number.isFinite(+v) ? "" : (+v).toFixed(d), n, true);

function busReport(t: Tables, lf: any, id: string) {
  const b = t.buses.find((x) => String(x.idx) === id);
  const r = lf.buses.find((x: any) => String(x.idx) === id);
  if (!b || !r) return "No result for this bus.";
  const name = (i: any) => String(t.buses.find((x) => String(x.idx) === String(i))?.name ?? "").trim();
  const out: string[] = [];
  out.push(`BUS ${pad(b.idx, 7)} ${pad(String(b.name).trim(), 14)} ${f(b.Vn, 1, 7)} kV   AREA ${pad(b.area, 4)} ZONE ${pad(b.zone, 4)}`);
  out.push(`        V = ${r.v.toFixed(4)} pu   ${r.kv.toFixed(2)} kV   angle ${r.angle.toFixed(2)} deg   ${b.display || ""}`);
  out.push("");
  out.push(`${pad("", 34)}${pad("MW", 9, true)}${pad("Mvar", 9, true)}${pad("MVA", 9, true)}${pad("%I", 7, true)}`);
  for (const g of lf.gens.filter((g: any) => String(g.bus) === id)) {
    out.push(`  FROM GENERATION  ${pad(g.idx, 15)}${f(g.p_mw)}${f(g.q_mvar)}${f(Math.hypot(g.p_mw, g.q_mvar))}${g.at_q_limit ? `   ${g.at_q_limit === "max" ? "Qmax" : "Qmin"}` : ""}`);
  }
  if (Math.abs(r.pl) > 1e-6 || Math.abs(r.ql) > 1e-6) out.push(`  TO LOAD-PQ      ${pad("", 15)}${f(r.pl)}${f(r.ql)}${f(Math.hypot(r.pl, r.ql))}`);
  if (Math.abs(r.qsh) > 1e-6) out.push(`  TO SHUNT        ${pad("", 15)}${f(0)}${f(-r.qsh)}${f(Math.abs(r.qsh))}`);
  for (const br of lf.branches) {
    let p, q, other;
    if (String(br.bus1) === id) { p = br.p1; q = br.q1; other = br.bus2; } else if (String(br.bus2) === id) { p = br.p2; q = br.q2; other = br.bus1; } else continue;
    const tb = t.branches.find((x) => String(x.idx) === String(br.idx));
    out.push(`  TO ${pad(other, 7)} ${pad(name(other), 12)}${pad(tb?.trafo ? "T" : "", 2)}${f(p)}${f(q)}${f(Math.hypot(p, q))}${br.loading != null ? f(br.loading, 0, 7) : pad("", 7)}   ${br.name}${br.u ? "" : " (OUT)"}`);
  }
  return out.join("\n");
}

function limitReport(t: Tables, lf: any) {
  const name = (i: any) => String(t.buses.find((x) => String(x.idx) === String(i))?.name ?? "").trim();
  const v = lf.violations.filter((x: any) => x.kind === "voltage");
  const th = lf.violations.filter((x: any) => x.kind === "thermal");
  const ql = lf.violations.filter((x: any) => x.kind === "q_limit");
  const out = [`VOLTAGES OUTSIDE ${lf.limits?.vmin ?? 0.95}–${lf.limits?.vmax ?? 1.05} PU: ${v.length}`];
  out.push(`  ${pad("BUS", 8)}${pad("NAME", 14)}${pad("V (pu)", 9, true)}  SEVERITY`);
  for (const x of v) out.push(`  ${pad(x.bus, 8)}${pad(name(x.bus), 14)}${f(x.value, 4)}  ${x.severity === "high" ? "emergency" : "normal band"}`);
  out.push("", `BRANCHES ABOVE RATE A: ${th.length}`);
  for (const x of th) out.push(`  ${pad(x.element, 40)}${f(x.value, 1)} %`);
  out.push("", `MACHINES AT A REACTIVE LIMIT: ${ql.length}`);
  for (const x of ql) out.push(`  ${pad(x.element, 40)}${f(x.value, 2)} Mvar  (${x.limit})`);
  return out.join("\n");
}

// ------------------------------------------------------------------ N-1, short circuit, dynamics
function N1View({ n1, run, onSel, t }: { n1: any; run: () => void; onSel: (id: string) => void; t: Tables }) {
  if (!n1) return <div className="st-empty">The N-1 scan switches off each branch and machine in turn and solves each case. <button className="btn btn-primary" onClick={run}>Run N-1 scan</button></div>;
  const name = (i: any) => String(t.buses.find((x) => String(x.idx) === String(i))?.name ?? "").trim();
  return (
    <div className="sheet">
      <div className="sheet-tools">
        {n1.screen && <span className="note">{n1.screen}<br /></span>}
        <span className="note">{n1.results.length} outages · <b className="bad">{n1.counts.critical}</b> no solution · <b className="bad">{n1.counts.high}</b> violations · <b className="warn">{n1.counts.medium}</b> marginal · {n1.counts.ok} secure. Click a row to see the bus with the lowest voltage on the diagram.</span>
      </div>
      <div className="sheet-wrap">
        <table>
          <thead><tr><th>Severity</th><th>Outage</th><th>Min V (pu)</th><th>at bus</th><th title="The worst overload this outage causes; without one, the worst loading anywhere">Max loading %</th><th>on</th><th>ΔV vs base</th><th>Note</th></tr></thead>
          <tbody>
            {n1.results.map((r: any, i: number) => (
              <tr key={i} onClick={() => r.v_min_bus != null && onSel(String(r.v_min_bus))}>
                <td className={r.severity === "high" || r.severity === "critical" ? "bad" : r.severity === "medium" ? "warn" : ""}>{r.severity}</td>
                <td>{r.outage}</td><td className="num">{fmt(r.v_min, 4)}</td><td>{r.v_min_bus} {name(r.v_min_bus)}</td>
                <td className="num">{fmt(r.new_loading ?? r.max_loading, 0)}</td><td>{(r.new_loading != null ? r.new_loading_line : r.max_loading_line) || ""}</td><td className="num">{fmt(r.max_dv, 4)}</td><td>{r.note || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ScView({ sc, run, t }: { sc: Strength | null; run: () => void; t: Tables }) {
  if (!sc) return <div className="st-empty">Three-phase fault level at every bus, by the IEC 60909 method. <button className="btn btn-primary" onClick={run}>Run short circuit</button></div>;
  const rows = Object.values(sc.buses).map((r) => ({ ...r, b: t.buses.find((x) => String(x.idx) === String(r.bus)) })).filter((r) => r.b && !isStar(r.b)).sort((a, b) => b.sk_mva - a.sk_mva);
  return (
    <div className="sheet">
      <div className="sheet-tools"><span className="note">{sc.method}.{sc.assumed_machines.length ? ` ${sc.assumed_machines.length} machine(s) have no dynamic data and use an assumed subtransient reactance of 0.25 pu on their own rating.` : ""}</span></div>
      <div className="sheet-wrap">
        <table>
          <thead><tr><th>Bus</th><th>Name</th><th>Base kV</th><th>Sk'' (MVA)</th><th>Ik'' (kA)</th><th>X/R</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={String(r.bus)}><td>{r.bus}</td><td>{String(r.b.name).trim()} {r.b.display ? `· ${r.b.display}` : ""}</td><td className="num">{fmt(r.kv, 1)}</td><td className="num">{fmt(r.sk_mva, 1)}</td><td className="num">{fmt(r.ik_ka, 2)}</td><td className="num">{fmt(r.x_r, 1)}</td></tr>)}</tbody>
        </table>
      </div>
    </div>
  );
}

function DynView({ t, ev, setEv, run, dyn, busy }: { t: Tables; ev: any; setEv: (e: any) => void; run: () => void; dyn: any; busy: boolean }) {
  return (
    <div style={{ padding: "12px 14px", overflow: "auto" }}>
      {!t.has_dynamics && <div className="banner">This case has no generator models, so dynamics can't run. Open the .raw together with its .dyr file.</div>}
      <div className="row">
        <label className="fld">Event
          <select value={ev.type} onChange={(e) => setEv({ ...ev, type: e.target.value })}>
            <option value="fault">Three-phase bus fault</option><option value="trip_line">Trip a branch</option><option value="trip_gen">Trip a machine</option>
          </select>
        </label>
        {ev.type === "fault" && <label className="fld">Bus<select value={ev.bus} onChange={(e) => setEv({ ...ev, bus: e.target.value })}>{t.buses.filter((b) => !isStar(b)).map((b) => <option key={String(b.idx)} value={String(b.idx)}>{busLabel(b)} · {b.Vn} kV</option>)}</select></label>}
        {ev.type === "fault" && <label className="fld">Clear after (s)<input type="number" step={0.01} value={ev.duration} onChange={(e) => setEv({ ...ev, duration: +e.target.value })} /></label>}
        {ev.type === "trip_line" && <label className="fld">Branch<select value={ev.line} onChange={(e) => setEv({ ...ev, line: e.target.value })}>{t.branches.map((l) => <option key={String(l.idx)} value={String(l.idx)}>{l.name} ({l.bus1}–{l.bus2})</option>)}</select></label>}
        {ev.type === "trip_gen" && <label className="fld">Machine<select value={ev.gen} onChange={(e) => setEv({ ...ev, gen: e.target.value })}>{t.machines.filter((m) => m.dyn).map((m) => <option key={String(m.idx)} value={m.dyn.idx}>{m.dyn.idx} at bus {m.bus} ({fmt(m.p_mw, 0)} MW)</option>)}</select></label>}
        <label className="fld">At t (s)<input type="number" step={0.1} value={ev.t} onChange={(e) => setEv({ ...ev, t: +e.target.value })} /></label>
        <label className="fld">Run to (s)<input type="number" value={ev.tf} onChange={(e) => setEv({ ...ev, tf: +e.target.value })} /></label>
      </div>
      <div className="btn-row" style={{ marginTop: 10 }}><button className="btn btn-primary" disabled={!t.has_dynamics || busy} onClick={run}>Run simulation</button></div>
      {dyn && (
        <>
          <div className={`banner ${dyn.verdict === "stable" ? "info" : dyn.verdict === "warning" ? "" : "bad"}`}><b>{dyn.verdict}.</b> {dyn.reasons.join(" ")} {dyn.notes?.join(" ")}</div>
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
  );
}
