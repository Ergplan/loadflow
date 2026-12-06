import { fmt } from "../components/ui";
import { Plot } from "../components/ui";

/* ------------------------------------------------------------------ commands
 * Typed commands. PSS/E activity names work as well as plain words; anything
 * that is not a command goes to the AI agent (when the engine has a key).
 */
export type Cmd =
  | { do: "solve" } | { do: "dcpf" } | { do: "report"; bus: string } | { do: "limits" }
  | { do: "n1"; bus?: string; hops?: number } | { do: "dcc" } | { do: "ptdf" }
  | { do: "tlti"; from: string; to: string; by: "zones" | "areas" | "buses" } | { do: "sc" }
  | { do: "pv" } | { do: "qv"; bus?: string } | { do: "check" } | { do: "find"; q: string }
  | { do: "scale"; pct: number } | { do: "rating"; mva: number } | { do: "open"; q: string } | { do: "pin" } | { do: "compare" }
  | { do: "dyn" } | { do: "help" } | { do: "sheet"; which: string } | { do: "diagram" };

export function parseCommand(raw: string): Cmd | null {
  const s = raw.trim();
  let m: RegExpMatchArray | null;
  if (/^(help|\?|commands)$/i.test(s)) return { do: "help" };
  if (/^(solv|fnsl|fdns|nsol|solve|ac|lf|load ?flow|power ?flow)$/i.test(s)) return { do: "solve" };
  if (/^(dcpf|dclf|dc|dc ?(load|power) ?flow)$/i.test(s)) return { do: "dcpf" };
  if ((m = s.match(/^(pout|lout|bus|report)\s+(\S+)$/i))) return { do: "report", bus: m[2] };
  if (/^(vchk|rate|limits?|check limits|violations)$/i.test(s)) return { do: "limits" };
  if ((m = s.match(/^(accc|n-?1|contingency|ac contingency)(?:\s+(?:at|near|around)?\s*(\S+)(?:\s+(\d))?)?$/i))) return { do: "n1", bus: m[2], hops: m[3] ? +m[3] : undefined };
  if (/^(dfax|dcc|otdf|dc ?contingency|dc ?n-?1)$/i.test(s)) return { do: "dcc" };
  if (/^(ptdf|dist(ribution)?( factors)?)$/i.test(s)) return { do: "ptdf" };
  if ((m = s.match(/^(tlti|tltg|transfer|fcitc)\s+(?:(zone|area|bus)s?\s+)?(\S+)\s+(?:to\s+)?(?:(?:zone|area|bus)s?\s+)?(\S+)$/i)))
    return { do: "tlti", from: m[3], to: m[4], by: m[2]?.toLowerCase() === "area" ? "areas" : m[2]?.toLowerCase() === "bus" ? "buses" : "zones" };
  if (/^(ascc|iecs|sc|fault|faults|short ?circuit|fault levels?)$/i.test(s)) return { do: "sc" };
  if (/^(pv|pv ?curve)$/i.test(s)) return { do: "pv" };
  if ((m = s.match(/^qv(?: ?curve)?(?:\s+(?:at\s+)?(\S+))?$/i))) return { do: "qv", bus: m[1] };
  if (/^(chkd|check|data check|validate)$/i.test(s)) return { do: "check" };
  // short look-ups only: "find Benmore", "go 42060"; a sentence goes to the agent
  if ((m = s.match(/^(find|go|goto|show)\s+(\S+(?:\s+\S+)?)$/i)) && !/^(the|a|an|me|all|which|what|weak|worst|best)\b/i.test(m[2])) return { do: "find", q: m[2] };
  if ((m = s.match(/^(scal|scale)\s+(\d+(?:\.\d+)?)\s*%?$/i))) return { do: "scale", pct: +m[2] };
  if ((m = s.match(/^(rating|rate)\s+(\d+(?:\.\d+)?)\s*(mva)?$/i))) return { do: "rating", mva: +m[2] };
  if ((m = s.match(/^(open|case)\s+(.+)$/i))) return { do: "open", q: m[2] };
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
  ["dcc · DFAX", "DC contingency screening (LODF)"],
  ["ptdf", "Distribution factors of the most loaded branches"],
  ["transfer zone 5 to zone 1 · TLTI", "First-contingency transfer limit"],
  ["sc · ASCC", "Three-phase fault levels"],
  ["pv · qv [bus]", "PV curve · QV curve"],
  ["check · CHKD", "Data check"],
  ["find Benmore · go 42060", "Find a bus and show it on the diagram"],
  ["scale 120", "Scale all loads (generation follows)"],
  ["rating 100", "Rate A for branches the case leaves unrated (MVA)"],
  ["pin · compare", "Keep this solution · compare the next one with it"],
  ["open nz", "Open a built-in case"],
  ["anything else", "Asks the AI agent (it plans and runs the studies)"],
];

/* ------------------------------------------------------------------ study results */
export function StudyView({ kind, r, bus, onBus }: { kind: string; r: any; bus: (id: any) => string; onBus: (id: string) => void }) {
  if (!r) return <div className="st-empty">No result yet.</div>;
  const Log = () => <pre className="rpt" style={{ flex: "none", padding: "10px 14px" }}>{(r.log || []).join("\n")}</pre>;
  if (kind === "dcpf") return (
    <div className="sheet"><Log />
      <Tbl rows={r.branches} cols={[["name", "Branch"], ["bus1", "From"], ["bus2", "To"], ["p_dc", "P DC (MW)", 1], ["p_ac", "P AC (MW)", 1], ["diff", "DC − AC", 1], ["rating", "Rate A", 0], ["loading", "% Rate A", 0]]} hot="loading" />
    </div>);
  if (kind === "dcc") return (
    <div className="sheet"><Log />
      <Tbl rows={r.results.map((x: any) => ({ ...x, over: (x.overloads || []).map((o: any) => `${o.name || o.branch} ${o.loading}%`).join(", "), isl: x.islanding ? "splits network" : "" }))}
        cols={[["name", "Outage"], ["max_loading", "Worst % Rate A", 0], ["worst_name", "on"], ["n_over", "Overloads"], ["over", "Overloaded branches"], ["isl", "Note"]]} hot="max_loading" />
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
  qv_curve: "QV curve", data_checks: "Data check", connection_check: "Connection check", site_ranking: "Site ranking", dynamics: "Dynamics", show_diagram: "Show on diagram",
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
  check: "data check", dyn: "dynamics", answer: "connection check", ranking: "site ranking",
};
