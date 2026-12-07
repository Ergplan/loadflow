import { useEffect, useState } from "react";
import { fmt } from "../components/ui";
import { Plot } from "../components/ui";

/* ------------------------------------------------------------------ commands
 * Typed commands. PSS/E activity names work as well as plain words; anything
 * that is not a command goes to the AI agent (when the engine has a key).
 */
export type Cmd =
  | { do: "solve" } | { do: "dcpf" } | { do: "report"; bus: string } | { do: "limits" }
  | { do: "n1"; bus?: string; hops?: number } | { do: "dcc"; scope?: Scope } | { do: "ptdf" }
  | { do: "tlti"; from: string; to: string; by: "zones" | "areas" | "buses" } | { do: "sc" }
  | { do: "faults"; bus?: string } | { do: "redispatch"; base: boolean } | { do: "n11"; scope?: Scope } | { do: "pv" } | { do: "qv"; bus?: string } | { do: "check" } | { do: "find"; q: string }
  | { do: "adjust"; what: "taps" | "shunts"; on: boolean } | { do: "scale"; pct: number } | { do: "rating"; mva: number } | { do: "open"; q: string } | { do: "save"; solved: boolean } | { do: "pin" } | { do: "compare" }
  | { do: "dyn" } | { do: "help" } | { do: "sheet"; which: string } | { do: "diagram" };

/** Part of the network a screen covers: "400kv", "area 5", "zones 2,3", "area 5 220kv". */
export type Scope = { kv_min?: number; areas?: string[]; zones?: string[] };
function parseScope(rest: string | undefined): Scope | undefined | null {
  if (!rest || !rest.trim()) return undefined;
  const sc: Scope = {};
  let t = rest.trim().toLowerCase();
  const kv = t.match(/(?:^|\s)(?:>=?\s*)?(\d+(?:\.\d+)?)\s*kv(?:\s+and\s+(?:above|up))?\b/);
  if (kv) { sc.kv_min = +kv[1]; t = t.replace(kv[0], " ").trim(); }
  const ar = t.match(/^(?:in\s+)?(area|zone)s?\s+([\w,\s-]+)$/);
  if (ar) { sc[ar[1] === "area" ? "areas" : "zones"] = ar[2].split(/[\s,]+/).filter(Boolean); t = ""; }
  return t ? null : sc;
}

export function parseCommand(raw: string): Cmd | null {
  const s = raw.trim();
  let m: RegExpMatchArray | null;
  if (/^(help|\?|commands)$/i.test(s)) return { do: "help" };
  if (/^(solv|fnsl|fdns|nsol|solve|ac|lf|load ?flow|power ?flow)$/i.test(s)) return { do: "solve" };
  if (/^(dcpf|dclf|dc|dc ?(load|power) ?flow)$/i.test(s)) return { do: "dcpf" };
  if ((m = s.match(/^(pout|lout|bus|report)\s+(\S+)$/i))) return { do: "report", bus: m[2] };
  if (/^(vchk|rate|limits?|check limits|violations)$/i.test(s)) return { do: "limits" };
  if ((m = s.match(/^(accc|n-?1|contingency|ac contingency)(?:\s+(?:at|near|around)?\s*(\S+)(?:\s+(\d))?)?$/i))) return { do: "n1", bus: m[2], hops: m[3] ? +m[3] : undefined };
  if ((m = s.match(/^(dfax|dcc|otdf|dc ?contingency|dc ?n-?1)(?:\s+(.+))?$/i))) { const sc = parseScope(m[2]); if (sc !== null) return { do: "dcc", scope: sc }; }
  if (/^(ptdf|dist(ribution)?( factors)?)$/i.test(s)) return { do: "ptdf" };
  if ((m = s.match(/^(tlti|tltg|transfer|fcitc)\s+(?:(zone|area|bus)s?\s+)?(\S+)\s+(?:to\s+)?(?:(?:zone|area|bus)s?\s+)?(\S+)$/i)))
    return { do: "tlti", from: m[3], to: m[4], by: m[2]?.toLowerCase() === "area" ? "areas" : m[2]?.toLowerCase() === "bus" ? "buses" : "zones" };
  if (/^(ascc|iecs|sc|fault|short ?circuit|fault levels?)$/i.test(s)) return { do: "sc" };
  if ((m = s.match(/^(scmu|faults|unbalanced|slg|fault at|faults at)(?:\s+(\S+))?$/i))) return { do: "faults", bus: m[2] };
  if ((m = s.match(/^(redispatch|scrd|scopf|sced|dc ?opf)(\s+base)?$/i))) return { do: "redispatch", base: !!m[2] };
  if ((m = s.match(/^(n-?1-?1|n11|n-2|double contingency)(?:\s+(.+))?$/i))) { const sc = parseScope(m[2]); if (sc !== null) return { do: "n11", scope: sc }; }
  if (/^(pv|pv ?curve)$/i.test(s)) return { do: "pv" };
  if ((m = s.match(/^qv(?: ?curve)?(?:\s+(?:at\s+)?(\S+))?$/i))) return { do: "qv", bus: m[1] };
  if (/^(chkd|check|data check|validate)$/i.test(s)) return { do: "check" };
  // short look-ups only: "find Benmore", "go 42060"; a sentence goes to the agent
  if ((m = s.match(/^(find|go|goto|show)\s+(\S+(?:\s+\S+)?)$/i)) && !/^(the|a|an|me|all|which|what|weak|worst|best)\b/i.test(m[2])) return { do: "find", q: m[2] };
  if ((m = s.match(/^(scal|scale)\s+(\d+(?:\.\d+)?)\s*%?$/i))) return { do: "scale", pct: +m[2] };
  if ((m = s.match(/^(taps?|shunts?|swsh)\s+(on|off)$/i))) return { do: "adjust", what: /^t/i.test(m[1]) ? "taps" : "shunts", on: m[2].toLowerCase() === "on" };
  if ((m = s.match(/^(rating|rate)\s+(\d+(?:\.\d+)?)\s*(mva)?$/i))) return { do: "rating", mva: +m[2] };
  if ((m = s.match(/^(open|case)\s+(.+)$/i))) return { do: "open", q: m[2] };
  if ((m = s.match(/^(save|save raw|save case|svrw)(\s+(data|unsolved))?$/i))) return { do: "save", solved: !m[2] };
  if (/^pin$/i.test(s)) return { do: "pin" };
  if (/^(compare|diff)$/i.test(s)) return { do: "compare" };
  if (/^(dyn|dynamics|simulate|strt)$/i.test(s)) return { do: "dyn" };
  if (/^(diagram|sld|one-?line)$/i.test(s)) return { do: "diagram" };
  if ((m = s.match(/^(spreadsheet|sheet|table)\s+(\w+)/i))) return { do: "sheet", which: m[2] };
  return null;
}

export const HELP: [string, string][] = [
  ["solve · FNSL", "AC Newton-Raphson load flow"],
  ["dcpf", "DC load flow, compared with the AC flows"],
  ["pout 44960 · bus 44960", "Bus report"],
  ["limits · VCHK", "Voltage and loading limit check"],
  ["n1 · ACCC [bus] [hops]", "AC N-1, whole network or around a bus"],
  ["dcc · DFAX [400kv | area 5]", "DC contingency screening (LODF), whole network or a part"],
  ["ptdf", "Distribution factors of the most loaded branches"],
  ["transfer zone 5 to zone 1 · TLTI", "First-contingency transfer limit"],
  ["sc · ASCC", "Three-phase fault levels"],
  ["redispatch · redispatch base", "Least generation change that clears overloads (N-1 secure / base only)"],
  ["n-1-1 [400kv | area 5]", "Every pair of branch outages (DC screen, AC check of the worst)"],
  ["faults [bus] · SCMU", "SLG, LL, LLG and 3-phase faults; with a bus, its contributions"],
  ["pv · qv [bus]", "PV curve · QV curve"],
  ["check · CHKD", "Data check"],
  ["find Benmore · go 42060", "Find a bus and show it on the diagram"],
  ["scale 120", "Scale all loads (generation follows)"],
  ["taps on · shunts on", "Step taps / switch shunts to control voltage in the load flow"],
  ["rating 100", "Rate A for branches the case leaves unrated (MVA)"],
  ["save · save data", "Download the case as RAW (with the solution / data only)"],
  ["pin · compare", "Keep this solution · compare the next one with it"],
  ["open nz", "Open a built-in case"],
  ["anything else", "Asks the AI agent (it plans and runs the studies)"],
];

/* ------------------------------------------------------------------ study results */
export function StudyView({ kind, r, bus, onBus, onApply }: { kind: string; r: any; bus: (id: any) => string; onBus: (id: string) => void; onApply?: (edits: any[]) => void }) {
  if (!r) return <div className="st-empty">No result yet.</div>;
  const Log = () => <pre className="rpt" style={{ flex: "none", padding: "10px 14px" }}>{(r.log || []).join("\n")}</pre>;
  if (kind === "dcpf") return (
    <div className="sheet"><Log />
      <Tbl rows={r.branches} cols={[["name", "Branch"], ["bus1", "From"], ["bus2", "To"], ["p_dc", "P DC (MW)", 1], ["p_ac", "P AC (MW)", 1], ["diff", "DC − AC", 1], ["rating", "Rate A", 0], ["loading", "% Rate A", 0]]} hot="loading" />
    </div>);
  if (kind === "dcc") return (
    <div className="sheet"><Log />
      <Tbl rows={r.results.map((x: any) => ({ ...x, over: (x.overloads || []).map((o: any) => `${o.name || o.branch} ${o.loading}%`).join(", "), isl: x.islanding ? "splits network" : "" }))}
        cols={[["name", "Outage"], ["max_new", "Worst new % Rate A", 0], ["new_name", "on"], ["n_over", "New overloads"], ["over", "Overloaded branches"], ["max_loading", "Worst % (any)", 0], ["isl", "Note"]]} hot="max_new" />
    </div>);
  if (kind === "ptdf") return (
    <div className="sheet" style={{ overflow: "auto" }}>
      <p className="note" style={{ padding: "8px 14px", margin: 0 }}>{r.note} Reference (swing) bus: {r.reference_bus}.</p>
      {r.branches.map((b: any) => (
        <div key={b.branch} style={{ padding: "6px 14px" }}>
          <b>{b.name}</b> <span className="note">{bus(b.bus1)} → {bus(b.bus2)} · flow {fmt(b.flow, 1)} MW</span>
          <div className="figs">{b.factors.map((f: any) => <div key={f.bus} onClick={() => onBus(String(f.bus))} style={{ cursor: "pointer" }}><span>{bus(f.bus)}</span>{fmt(f.ptdf, 3)}</div>)}</div>
        </div>))}
    </div>);
  if (kind === "tlti") return (
    <div className="sheet"><Log />
      <div className="kpis" style={{ padding: "0 14px" }}>
        <div className="kpi"><b>{fmt(r.base_limit_mw, 0)}</b><span>MW, all lines in</span></div>
        <div className="kpi"><b>{fmt(r.fcitc_mw, 0)}</b><span>MW, first contingency</span></div>
      </div>
      <Tbl rows={r.cases} cols={[["cname", "Contingency"], ["limit_mw", "Transfer limit (MW)", 1], ["lname", "Limiting branch"], ["pre", "Flow before (MW)", 1], ["rating", "Rate A", 0], ["tdf", "TDF", 3]]} />
    </div>);
  if (kind === "pv") return (
    <div className="sheet" style={{ overflow: "auto" }}><Log />
      <div style={{ padding: "0 14px" }}>
        <Plot height={380} data={Object.entries(r.curves).map(([b, v]) => ({ x: r.load_mw, y: v, name: bus(b), mode: "lines+markers", marker: { size: 4 } }))}
          layout={{ xaxis: { title: { text: "Total load (MW)" } }, yaxis: { title: { text: "Voltage (pu)" } }, hovermode: "closest" }} />
      </div>
    </div>);
  if (kind === "qv") return (
    <div className="sheet" style={{ overflow: "auto" }}><Log />
      <div style={{ padding: "0 14px" }}>
        <Plot height={380} data={[{ x: r.v, y: r.q, name: `QV at ${bus(r.bus)}`, mode: "lines+markers" }]}
          layout={{ xaxis: { title: { text: "Voltage (pu)" }, autorange: "reversed" }, yaxis: { title: { text: "Mvar injected to hold the voltage" } }, hovermode: "closest" }} />
      </div>
    </div>);
  if (kind === "check") return (
    <div className="sheet"><Log />
      <Tbl rows={r.items} cols={[["severity", "Severity"], ["kind", "What"], ["where", "Where"], ["what", "Finding"]]} sev />
    </div>);
  if (kind === "redispatch") return (
    <div className="sheet"><Log />
      <div className="sheet-tools">
        {r.edits?.length ? <button className="go" onClick={() => onApply?.(r.edits)}>Apply to the case ({r.edits.length} unit change{r.edits.length > 1 ? "s" : ""})</button> : <span className="note">Nothing to apply.</span>}
        <span className="note">Applying adds the new outputs as data changes; solve to see the AC result.</span>
      </div>
      <Tbl rows={r.changes.map((c: any) => ({ ...c, b: bus(c.bus) }))} cols={[["b", "Unit at bus"], ["idx", "Unit"], ["p_before", "P before (MW)", 1], ["p_after", "P after (MW)", 1], ["change", "Change (MW)", 1], ["pmin", "Pmin", 0], ["pmax", "Pmax", 0]]} />
      {r.remaining?.length > 0 && (<>
        <h4 style={{ padding: "0 14px" }}>Overloads redispatch cannot clear</h4>
        <Tbl rows={r.remaining.map((x: any) => ({ ...x, o: x.outage || "all lines in" }))} cols={[["branch", "Branch"], ["o", "Case"], ["over_mw", "MW over Rate A", 1]]} />
      </>)}
    </div>);
  if (kind === "n11") return (
    <div className="sheet"><Log />
      <Tbl rows={r.pairs.map((p: any) => ({ ...p, ac: p.ac_converged === false ? "no AC solution" : p.ac_worst != null ? `${p.ac_worst}%` : "" }))}
        cols={[["name", "Outage pair"], ["worst_branch", "Worst branch"], ["loading", "DC % Rate A", 0], ["n_over", "Overloads"], ["ac", "AC % (same branch)"]]} hot="loading" />
    </div>);
  if (kind === "compare") return (
    <div className="sheet"><Log />
      <Tbl rows={r.rows} cols={[["what", "Element"], ["kind", "Quantity"], ["ref", "Pinned", 4], ["now", "Now", 4], ["diff", "Change", 4]]} />
    </div>);
  return <pre className="rpt">{JSON.stringify(r, null, 2)}</pre>;
}

function Tbl({ rows, cols, hot, sev }: { rows: any[]; cols: [string, string, number?][]; hot?: string; sev?: boolean }) {
  return (
    <div className="sheet-wrap">
      <table>
        <thead><tr>{cols.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
        <tbody>{(rows || []).slice(0, 2000).map((r, i) => (
          <tr key={i}>{cols.map(([k, , d]) => {
            const v = r[k];
            const cls = hot === k && v > 100 ? "bad" : hot === k && v > 80 ? "warn" : sev && k === "severity" ? (v === "error" ? "bad" : v === "warn" ? "warn" : "") : "";
            return <td key={k} className={`${typeof v === "number" ? "num" : ""} ${cls}`}>{v == null ? "" : typeof v === "number" && d != null ? v.toFixed(d) : String(v)}</td>;
          })}</tr>))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ agent panel */
export type AgentRun = { prompt: string; status: "running" | "done" | "failed"; steps: any[]; answer?: string; error?: string; artifacts?: any[]; model?: string };

const TOOL_LABEL: Record<string, string> = {
  find_buses: "Find buses", solve_loadflow: "Solve load flow", bus_report: "Bus report", set_data: "Change data", list_devices: "List devices",
  run_n1: "AC N-1", dc_contingency: "DC contingency", short_circuit: "Short circuit", transfer_limit: "Transfer limit", pv_curve: "PV curve",
  qv_curve: "QV curve", redispatch: "Redispatch", n_1_1: "N-1-1", unbalanced_faults: "Unbalanced faults", data_checks: "Data check", connection_check: "Connection check", site_ranking: "Site ranking", dynamics: "Dynamics", show_diagram: "Show on diagram",
};

export function AgentPanel({ runs, onClose, onOpen }: { runs: AgentRun[]; onClose: () => void; onOpen: (a: any) => void }) {
  return (
    <aside className="st-agent" aria-label="AI agent">
      <div className="st-out-h"><span>Agent</span><button className="linkbtn" onClick={onClose}>Close</button></div>
      <div className="ag-body">
        {runs.length === 0 && <p className="note">Type a request in the command bar, for example “find the weakest 220 kV bus and run a QV curve there”. The agent plans the studies, runs them on the engine and explains the result.</p>}
        {runs.map((r, i) => (
          <div key={i} className="ag-run">
            <p className="ag-q">{r.prompt}</p>
            <ol className="ag-steps">
              {r.steps.map((s, j) => (
                <li key={j} className={s.tool ? (String(s.summary).includes("failed") ? "bad" : "tool") : "think"}>
                  {s.tool ? <b>{TOOL_LABEL[s.tool] || s.tool}</b> : null}
                  {s.tool && s.input && Object.keys(s.input).length ? <code>{Object.entries(s.input).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" ")}</code> : null}
                  <span>{s.summary}</span>
                </li>
              ))}
              {r.status === "running" && <li className="think"><i className="spin" /> working…</li>}
            </ol>
            {r.error && <div className="banner bad">{r.error}</div>}
            {r.answer && <div className="ag-answer">{r.answer}</div>}
            {r.artifacts && r.artifacts.filter((a) => !["select", "edits"].includes(a.type)).length > 0 && (
              <div className="ag-arts">{r.artifacts.filter((a) => !["select", "edits"].includes(a.type)).map((a, j) => (
                <button key={j} onClick={() => onOpen(a)}>Open {ARTIFACT_LABEL[a.type] || a.type}</button>
              ))}</div>
            )}
            {r.model && r.status === "done" && <p className="note" style={{ marginTop: 6 }}>Model: {r.model}. Every figure above comes from a study the agent ran.</p>}
          </div>
        ))}
      </div>
    </aside>
  );
}

const ARTIFACT_LABEL: Record<string, string> = {
  lf: "load flow", n1: "N-1 results", dcc: "DC contingency", sc: "short circuit", tlti: "transfer limit", pv: "PV curve", qv: "QV curve",
  check: "data check", dyn: "dynamics", faults: "fault study", redispatch: "redispatch", n11: "N-1-1 results", answer: "connection check", ranking: "site ranking",
};

/* ------------------------------------------------------------------ faults */
export type Seq = { trafo: Record<string, { conn: string }>; branch: Record<string, { r0: number; x0: number }> };
const CONN_LABEL: Record<string, string> = {
  line: "Line", YNyn: "YNyn (passes zero sequence)", YNd: "YNd, grounded at the from side", Dyn: "Dyn, grounded at the to side",
  "leg-Y": "3-winding: grounded star", "leg-D": "3-winding: delta", tie: "Zero-impedance tie", Yd: "Yd / Dd (open)", Open: "Open",
};
const FT = [["3ph", "Three-phase"], ["slg", "Single line to ground"], ["ll", "Line to line"], ["llg", "Double line to ground"]] as const;

export function FaultsView({ r, bus, seq, setSeq, onDetail, onRun, branchName }: {
  r: any; bus: (id: any) => string; seq: Seq; setSeq: (s: Seq) => void; onDetail: (bus: string) => void; onRun: () => void; branchName: (idx: string) => string;
}) {
  const [tab, setTab] = useState<"table" | "detail" | "seq">(r?.detail ? "detail" : "table");
  const [ft, setFt] = useState<string>("slg");
  useEffect(() => { if (r?.detail) setTab("detail"); }, [r?.detail?.bus, r]);
  if (!r) return <div className="st-empty">No result yet.</div>;
  const d = r.detail;
  const nOver = Object.keys(seq.trafo).length + Object.keys(seq.branch).length;
  return (
    <div className="sheet" style={{ overflow: "auto" }}>
      <div className="sheet-tools">
        <button aria-pressed={tab === "table"} onClick={() => setTab("table")}>Fault currents</button>
        <button aria-pressed={tab === "detail"} onClick={() => setTab("detail")} disabled={!d}>Fault at {d ? bus(d.bus) : "a bus"}</button>
        <button aria-pressed={tab === "seq"} onClick={() => setTab("seq")}>Zero-sequence data{nOver ? ` (${nOver} set)` : ""}</button>
        {tab === "seq" && <button className="go" onClick={onRun}>Run again with this data</button>}
        {tab === "seq" && nOver > 0 && <button onClick={() => setSeq({ trafo: {}, branch: {} })}>Back to assumptions</button>}
        <span className="note">{r.method}</span>
      </div>
      <div className="banner" style={{ margin: "8px 14px" }}>
        <b>Assumed data.</b> {r.assumptions.join(" ")} Change the transformer connections and line data under Zero-sequence data, then run again.
      </div>
      {tab === "table" && (
        <div className="sheet-wrap">
          <table>
            <thead><tr><th>Bus</th><th>kV</th><th>3-ph kA</th><th>Sk″ MVA</th><th>SLG kA</th><th>Earth-fault factor</th><th>LL kA</th><th>LLG kA</th><th>LLG earth kA</th><th>X0/X1</th><th>X/R</th><th /></tr></thead>
            <tbody>{r.buses.map((b: any) => (
              <tr key={b.bus}>
                <td>{bus(b.bus)}</td><td className="num">{b.kv}</td>
                <td className="num">{b["3ph"]?.i_ka?.toFixed(2)}</td><td className="num">{b["3ph"]?.sk_mva?.toFixed(0)}</td>
                <td className={`num ${b.slg && b["3ph"] && b.slg.i_ka > b["3ph"].i_ka ? "warn" : ""}`}>{b.slg?.i_ka?.toFixed(2)}</td>
                <td className="num">{b.slg?.earth_fault_factor?.toFixed(2)}</td>
                <td className="num">{b.ll?.i_ka?.toFixed(2)}</td><td className="num">{b.llg?.i_ka?.toFixed(2)}</td><td className="num">{b.llg?.ie_ka?.toFixed(2)}</td>
                <td className="num">{b.x0_x1 ?? "∞"}</td><td className="num">{b.x_r ?? ""}</td>
                <td><button className="linkbtn" onClick={() => onDetail(String(b.bus))}>detail</button></td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
      {tab === "detail" && d && (
        <div style={{ padding: "0 14px 14px" }}>
          <div className="sheet-tools" style={{ padding: "8px 0" }}>
            {FT.filter(([k]) => d.by_type[k]).map(([k, l]) => <button key={k} aria-pressed={ft === k} onClick={() => setFt(k)}>{l}</button>)}
          </div>
          {d.by_type[ft] && (
            <>
              <div className="kpis">
                {["A", "B", "C"].map((p, i) => <div className="kpi" key={p}><b>{d.by_type[ft].i_phase_ka[i]?.toFixed(2)}</b><span>kA, phase {p}</span></div>)}
              </div>
              <h4>Branch contributions (at the end nearer the fault)</h4>
              <Tbl rows={d.by_type[ft].branches.map((x: any) => ({ ...x, n: branchName(String(x.branch)), at_: bus(x.at), w: x.adjacent ? "feeds the fault" : "further away" }))}
                cols={[["n", "Branch"], ["w", ""], ["at_", "At"], ["i_ka", "Phase kA (max)", 3], ["i0_ka", "3I0 kA", 3]]} />
              <h4>Retained phase voltages (pu of nominal)</h4>
              <Tbl rows={d.by_type[ft].voltages.map((x: any) => ({ ...x, b: bus(x.bus) }))}
                cols={[["b", "Bus"], ["va", "Va", 3], ["vb", "Vb", 3], ["vc", "Vc", 3]]} />
            </>
          )}
        </div>
      )}
      {tab === "seq" && (
        <div className="sheet-wrap">
          <table>
            <thead><tr><th>Branch</th><th>Zero-sequence representation</th><th>R0 (pu)</th><th>X0 (pu)</th><th>Source</th></tr></thead>
            <tbody>{Object.entries(r.branch_conn as Record<string, any>).sort((a, b) => (a[1].conn === "line" ? 1 : 0) - (b[1].conn === "line" ? 1 : 0)).map(([idx, c]) => {
              const line = c.conn === "line";
              const set = line ? seq.branch[idx] : seq.trafo[idx];
              return (
                <tr key={idx}>
                  <td>{branchName(idx)}</td>
                  <td>{line ? "Line or cable" : (
                    <select value={seq.trafo[idx]?.conn ?? c.conn} onChange={(e) => setSeq({ ...seq, trafo: { ...seq.trafo, [idx]: { conn: e.target.value } } })}>
                      {["YNyn", "YNd", "Dyn", "Yd", "leg-Y", "leg-D", "tie"].map((k) => <option key={k} value={k}>{CONN_LABEL[k]}</option>)}
                    </select>)}
                  </td>
                  <td>{line ? <input type="number" step="0.001" value={seq.branch[idx]?.r0 ?? c.r0} onChange={(e) => setSeq({ ...seq, branch: { ...seq.branch, [idx]: { r0: +e.target.value, x0: seq.branch[idx]?.x0 ?? c.x0 } } })} /> : c.r0?.toFixed(4)}</td>
                  <td>{line ? <input type="number" step="0.001" value={seq.branch[idx]?.x0 ?? c.x0} onChange={(e) => setSeq({ ...seq, branch: { ...seq.branch, [idx]: { x0: +e.target.value, r0: seq.branch[idx]?.r0 ?? c.r0 } } })} /> : c.x0?.toFixed(4)}</td>
                  <td className={set ? "warn" : ""}>{set ? "set by you" : c.assumed ? "assumed" : "case data"}</td>
                </tr>);
            })}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}
