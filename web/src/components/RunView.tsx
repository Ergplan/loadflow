import { useEffect, useMemo, useRef, useState } from "react";
import type { Case } from "../api";
import { NetworkMap } from "./NetworkMap";
import type { Callout } from "./IsoMap";

/*
 * The checks, shown as they run. The engine reports each step it works on: what it checks, where on the
 * network (`focus`), how it solves it (`method`), how long it took and what it found. N-1 also reports
 * each outage as it is solved. This view plays those steps on the map: the camera glides to the part of
 * the network being checked, a switched-off line is drawn as switched off, and each step ends with what
 * it found. When the engine is quicker than the eye, the steps are played at reading speed (the times
 * shown are always the engine's own); when it is slower, the view follows it live.
 */

export type Stage = {
  id: string; title: string; status: "running" | "done"; result?: string; summary?: string; method?: string;
  focus?: (string | number)[] | null; seconds?: number; at?: number; volts?: Record<string, number>;
  problems?: (string | number)[] | null; worst_outage?: (string | number)[] | null; live_key?: string;
  outages?: { seq: number; name: string; buses: (string | number)[]; severity: string; v_min?: number; max_loading?: number }[];
  tried?: { bus: string | number; name: string; verdict: string; max_mw: number; full: boolean }[];
};
export type RunInfo = { stages: Stage[]; seconds?: number; engine?: Record<string, any> };
type LiveN1 = { i: number; n: number; t?: number; outage?: string; kind?: string; buses?: (string | number)[]; severity?: string; v_min?: number; max_loading?: number; max_loading_line?: string; note?: string };

type Beat = {
  key: string; stage: number; kind: "start" | "outage" | "site" | "end" | "wait" | "reveal";
  focus: (string | number)[] | null; outage?: (string | number)[] | null; scan?: (string | number)[];
  callout?: Callout | null; title: string; text?: string; how?: string; dur: number;
  volts?: Record<string, number>; problems?: (string | number)[];
};

const WORD: Record<string, string> = { ok: "Passed", warn: "Needs attention", fail: "Failed", unknown: "Couldn't tell", skip: "Skipped" };
const TONE: Record<string, Callout["tone"]> = { ok: "ok", warn: "warn", fail: "fail", unknown: "info", skip: "info" };
const SEV: Record<string, [string, Callout["tone"]]> = {
  ok: ["Fine", "ok"], medium: ["Voltage outside the normal band", "warn"], high: ["A limit is broken", "fail"], critical: ["No steady state", "fail"],
};
const VERD_TONE: Record<string, Callout["tone"]> = { green: "ok", amber: "warn", red: "fail", grey: "info" };

export function busLabel(c: Case | null, id: string | number | null | undefined) {
  if (id == null) return "";
  const b: any = c?.buses.find((x) => String(x.idx) === String(id));
  return b?.site_name || b?.display || (b?.name?.trim() && b.name.trim() !== String(id) ? b.name.trim() : `Bus ${id}`);
}

function outageName(c: Case | null, buses?: (string | number)[], kind?: string) {
  if (!buses?.length) return "an element";
  if (buses.length === 1 || kind === "gen") return `the generator at ${busLabel(c, buses[0])}`;
  const l = c?.lines.find((x) => (String(x.bus1) === String(buses[0]) && String(x.bus2) === String(buses[1])) || (String(x.bus1) === String(buses[1]) && String(x.bus2) === String(buses[0])));
  return `the ${l?.trafo ? "transformer" : "line"} from ${busLabel(c, buses[0])} to ${busLabel(c, buses[1])}`;
}

/** The script the map plays, built from the steps the engine has reported so far. Earlier beats never
 *  change as later steps arrive, so the player's place in it stays valid. */
function buildScript(stages: Stage[], c: Case | null, poi: string | number | null, live: LiveN1 | null, shownLive: Set<string>,
  ending: { verdict: string; text: string; headline?: string } | null): Beat[] {
  const out: Beat[] = [];
  let volts: Record<string, number> | undefined;
  const bad: (string | number)[] = [];
  stages.forEach((s, k) => {
    const focus = s.focus && s.focus.length ? s.focus : null;
    out.push({ key: `${k}s`, stage: k, kind: "start", focus, scan: (focus || []).slice(0, 40), title: s.title, how: s.method, dur: 1700, volts });
    if (s.status === "running") {
      const lv = s.live_key === "n1" && live && live.n ? live : null;
      if (lv && lv.buses) {
        const sev = SEV[lv.severity || "ok"] || SEV.ok;
        out.push({ key: `${k}w${lv.i}`, stage: k, kind: "wait", focus: [...lv.buses, ...(poi != null ? [poi] : [])], outage: lv.buses,
          callout: { bus: lv.buses[0], text: sev[0], tone: sev[1] },
          title: `Switching off ${outageName(c, lv.buses, lv.kind)}`, text: `Outage ${lv.i} of ${lv.n}, solved by the engine ${lv.t?.toFixed(1) ?? ""} s into this step.`,
          how: s.method, dur: Infinity, volts });
      } else if (s.tried?.length) {
        s.tried.forEach((t, j) => out.push(siteBeat(k, j, t, s, volts)));
        out.push({ key: `${k}w`, stage: k, kind: "wait", focus, scan: (focus || []).slice(0, 40), title: s.title, text: `${s.tried.length} tried so far…`, how: s.method, dur: Infinity, volts });
      } else {
        out.push({ key: `${k}w`, stage: k, kind: "wait", focus, scan: (focus || []).slice(0, 40), title: s.title, text: "The engine is working on this step…", how: s.method, dur: Infinity, volts });
      }
      return;
    }
    // done: the outages it went through, then what it found
    if (s.outages?.length && !shownLive.has(s.id)) {
      const cap = s.id === "n1_without" ? 6 : 16;     // the reference run gets a shorter look
      const badOnes = s.outages.filter((o) => o.severity !== "ok").slice(0, Math.min(8, cap));
      const pick = new Set([...badOnes, ...s.outages.slice(0, Math.max(0, cap - badOnes.length))]);
      const list = s.outages.filter((o) => pick.has(o));
      list.forEach((o, j) => {
        const sev = SEV[o.severity] || SEV.ok;
        out.push({ key: `${k}o${j}`, stage: k, kind: "outage", focus: [...o.buses, ...(poi != null ? [poi] : [])], outage: o.buses,
          callout: { bus: o.buses[0], text: sev[0], tone: sev[1] }, title: `Switching off ${outageName(c, o.buses)}`,
          text: `Outage ${o.seq} of ${s.outages!.length}${list.length < s.outages!.length ? ` (showing ${list.length}: every one that mattered, and the first few that were fine)` : ""}.`,
          how: s.method, dur: o.severity === "ok" ? 650 : 1600, volts });
      });
    }
    if (s.tried?.length) s.tried.forEach((t, j) => out.push(siteBeat(k, j, t, s, volts)));
    if (s.volts) volts = s.volts;
    const probs = (s.problems || []).filter((x) => x != null);
    probs.forEach((p) => { if (!bad.some((b) => String(b) === String(p))) bad.push(p); });
    const at = probs[0] ?? (s.worst_outage || [])[0] ?? poi;
    const endFocus = probs.length ? [...probs, ...(s.worst_outage || []), ...(poi != null ? [poi] : [])] : focus;
    out.push({ key: `${k}e`, stage: k, kind: "end", focus: endFocus, outage: s.worst_outage || null,
      callout: at != null && s.result !== "skip" ? { bus: at, text: `${WORD[s.result || "ok"] || "Done"}${s.seconds != null ? ` · ${fmtS(s.seconds)}` : ""}`, tone: TONE[s.result || "ok"] } : null,
      title: s.title, text: s.summary, how: s.method, dur: s.result === "ok" || s.result === "skip" ? 1800 : 2800, volts, problems: probs });
  });
  if (ending) {
    // the result: the problem spots, or else the neighbourhood of the connection (or the substations that take it)
    const around = stages.find((s) => s.id === "lf_peak")?.focus || [...stages].reverse().find((s) => s.focus?.length)?.focus || null;
    // every problem spot stays red on the map; the camera frames the connection and the first few of them
    const focus = [...(around || []), ...(poi != null ? [poi] : []), ...bad.slice(0, 3)];
    const at = poi ?? bad[0] ?? around?.[0];
    out.push({ key: "reveal", stage: stages.length, kind: "reveal", focus: focus.length ? focus : null, problems: bad, volts,
      callout: at != null ? { bus: at, text: ending.text, tone: VERD_TONE[ending.verdict] || "info" } : null,
      title: ending.headline || ending.text, dur: Infinity });
  }
  return out;
}

function siteBeat(k: number, j: number, t: NonNullable<Stage["tried"]>[number], s: Stage, volts?: Record<string, number>): Beat {
  const tone = VERD_TONE[t.verdict] || "info";
  return { key: `${k}t${j}`, stage: k, kind: "site", focus: [t.bus], callout: { bus: t.bus, text: `${t.name}: ${t.full ? "takes it all" : `about ${Math.floor(t.max_mw)} MW`}`, tone },
    title: `Trying ${t.name}`, text: `Substation ${j + 1}: ${t.full ? "takes the full size" : `takes about ${Math.floor(t.max_mw)} MW`}.`, how: s.method, dur: 950, volts };
}

export function fmtS(s: number) { return s < 10 ? `${s.toFixed(s < 1 ? 2 : 1)} s` : s < 90 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`; }

type Props = {
  c: Case | null;
  stages: Stage[];
  live?: LiveN1 | null;
  poi?: string | number | null;
  newKind?: string;
  limits?: { vmin: number; vmax: number };
  /** set when the study is finished: the last beat shows this */
  ending?: { verdict: string; text: string; headline?: string } | null;
  /** start on the result instead of playing (an answer opened later) */
  startAtEnd?: boolean;
  /** called once the playback reaches the result */
  onReveal?: () => void;
  /** show this step's finding on the map (from a "Show on map" button) */
  jump?: { stage: string; n: number } | null;
  engine?: Record<string, any> | null;
  totalSeconds?: number;
  running?: boolean;
  message?: string;
};

export function RunView({ c, stages, live: liveIn = null, poi = null, newKind, limits, ending = null, startAtEnd, onReveal, jump, engine, totalSeconds, running, message }: Props) {
  // each live outage stays on screen at least 1.2 s, so the camera can settle on it
  const [live, setLive] = useState<LiveN1 | null>(null);
  const liveAt = useRef(0);
  useEffect(() => {
    if (!liveIn) { setLive(null); return; }
    const wait = 1200 - (performance.now() - liveAt.current);
    const show = () => { setLive(liveIn); liveAt.current = performance.now(); };
    if (wait <= 0 || !live || liveIn.i < live.i) { show(); return; }
    const t = setTimeout(show, wait);
    return () => clearTimeout(t);
  }, [JSON.stringify(liveIn)]);
  const shownLive = useRef(new Set<string>());
  // a step whose outages were followed live is not replayed outage by outage afterwards
  const liveSeen = useRef<Record<string, number>>({});
  const script = useMemo(() => buildScript(stages, c, poi, live, shownLive.current, ending),
    [JSON.stringify(stages), c, poi, JSON.stringify(live), ending?.verdict, ending?.text]);

  const [i, setI] = useState(0);
  const [hold, setHold] = useState(false);
  const t0 = useRef(performance.now());
  const started = useRef(false);
  useEffect(() => {
    if (!started.current && script.length) {
      started.current = true;
      if (startAtEnd && ending) setI(script.length - 1);
    }
  }, [script.length]);
  useEffect(() => { t0.current = performance.now(); }, [i, script[i]?.key]);
  useEffect(() => {
    const tick = setInterval(() => {
      if (hold) return;
      setI((k) => {
        const b = script[Math.min(k, script.length - 1)];
        if (!b || k >= script.length - 1) return Math.min(k, Math.max(0, script.length - 1));
        // when the engine is ahead of the picture, play a little faster (measured in steps, not beats)
        const stepsAhead = (script[script.length - 1]?.stage ?? 0) - b.stage;
        const speed = running ? (stepsAhead > 3 ? 0.55 : stepsAhead > 1 ? 0.8 : 1) : 1;
        return performance.now() - t0.current >= b.dur * speed ? k + 1 : k;
      });
    }, 90);
    return () => clearInterval(tick);
  }, [script, hold, running]);
  const beat = script[Math.min(i, script.length - 1)];
  // outages the viewer actually watched live are not replayed one by one when the step ends
  useEffect(() => {
    if (beat?.kind !== "wait" || !/w\d+$/.test(beat.key)) return;
    const sid = stages[beat.stage]?.id;
    if (!sid || liveSeen.current[beat.key]) return;
    liveSeen.current[beat.key] = 1;
    liveSeen.current[sid] = (liveSeen.current[sid] || 0) + 1;
    if (liveSeen.current[sid] >= 3) shownLive.current.add(sid);
  }, [beat?.key]);
  const revealed = beat?.kind === "reveal";
  useEffect(() => { if (revealed) onReveal?.(); }, [revealed]);
  useEffect(() => {
    if (!jump) return;
    const k = script.findIndex((b) => b.kind === "end" && stages[b.stage]?.id === jump.stage);
    if (k >= 0) { setI(k); setHold(true); }
  }, [jump?.n]);

  // on wide screens the caption sits over the bottom of the map: keep the camera's subject above it
  const [wide, setWide] = useState(() => typeof matchMedia !== "function" || matchMedia("(min-width: 901px)").matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const mq = matchMedia("(min-width: 901px)");
    const on = () => setWide(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, []);
  const camera = beat ? { focus: beat.focus, key: beat.key, padBottom: wide ? 0.3 : 0 } : null;
  const playing = beat ? beat.stage : -1;
  const atEnd = !beat || i >= script.length - 1;
  return (
    <div className="run">
      <div className="run-map">
        {c ? (
          <NetworkMap c={c} volts={beat?.volts} highlight={poi != null ? [poi] : []} newBus={c.conn_bus} newKind={newKind}
            problems={beat?.problems || []} limits={limits} camera={camera} outage={beat?.outage} scan={beat?.scan} callout={beat?.callout} tall noLegend />
        ) : <div className="net tall run-blank"><span>Loading the network…</span></div>}
        {beat && (
          <div className={`run-caption k-${beat.kind}`} aria-live="polite">
            <span className="run-step">{beat.kind === "reveal" ? "Result" : `Step ${beat.stage + 1}${!running && ending ? ` of ${stages.length}` : ""}`}{beat.kind === "wait" ? " · running now" : ""}</span>
            <b>{beat.title}</b>
            {beat.text && <p>{beat.text}</p>}
            {beat.how && beat.kind !== "reveal" && <p className="run-how"><span>How</span>{beat.how}</p>}
          </div>
        )}
      </div>
      <aside className="run-steps">
        <p className="label">{running ? "The engine is working" : "What the engine did"}</p>
        <ol>
          {stages.map((s, k) => (
            <li key={s.id} className={`${k === playing ? "on" : ""} ${s.status === "running" ? "is-running" : ""}`}>
              <button className="linkbtn" onClick={() => { const j = script.findIndex((b) => b.stage === k && (b.kind === "end" || b.kind === "wait")); if (j >= 0) { setI(j); setHold(true); } }}>
                <i className={`r-${s.status === "running" ? "run" : s.result}`} aria-hidden>{s.status === "running" ? "" : s.result === "ok" ? "✓" : s.result === "fail" ? "✕" : s.result === "warn" ? "!" : "–"}</i>
                <span>{s.title}</span>
                <em>{s.status === "running" ? "running" : s.result === "skip" ? "skipped" : s.seconds != null ? fmtS(s.seconds) : ""}</em>
              </button>
            </li>
          ))}
          {running && <li className="next"><i aria-hidden /><span>{message && !stages.length ? message : "Next steps appear as the engine reaches them"}</span></li>}
        </ol>
        <div className="run-ctl">
          {!running && <button className="btn" onClick={() => { setHold(false); setI(0); }}>↺ Replay the run</button>}
          {!atEnd && ending && <button className="linkbtn" onClick={() => { setHold(false); setI(script.length - 1); }}>Skip to the result →</button>}
          {hold && !atEnd && <button className="linkbtn" onClick={() => setHold(false)}>Continue ▸</button>}
        </div>
        {engine && (
          <p className="run-engine">
            Run by <b>{engine.engine} {engine.version}</b> on <b>{String(engine.solver || "").split(" (")[0]}</b> · {engine.host}
            {engine.workers ? ` · ${engine.workers} worker processes` : ""}{totalSeconds != null ? ` · ${fmtS(totalSeconds)} in all` : ""}
          </p>
        )}
      </aside>
    </div>
  );
}

/** "How the engine ran this": every step with its method and time, and the engine itself. */
export function EngineCard({ run }: { run: RunInfo }) {
  const e = run.engine || {};
  return (
    <div className="engine-card">
      <div className="assume">
        <div><span>Engine</span>{e.engine} {e.version}, running the open-source <b>{e.solver}</b></div>
        <div><span>Server</span>{e.host}{e.workers ? `, ${e.workers} worker processes` : ""}{e.python ? `, Python ${e.python}` : ""}</div>
        <div><span>Total time</span>{run.seconds != null ? fmtS(run.seconds) : "–"}</div>
      </div>
      <div className="tablewrap" style={{ maxHeight: "none", marginTop: 14 }}>
        <table>
          <thead><tr><th>#</th><th>Step</th><th>How the engine did it</th><th>Result</th><th>Time</th></tr></thead>
          <tbody>{run.stages.map((s, k) => (
            <tr key={s.id}>
              <td>{k + 1}</td><td>{s.title}</td><td style={{ whiteSpace: "normal", minWidth: 280 }}>{s.method || "–"}</td>
              <td><span className={`st-${s.result}`}>{WORD[s.result || ""] || "Done"}</span></td><td>{s.seconds != null && s.result !== "skip" ? fmtS(s.seconds) : "–"}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
