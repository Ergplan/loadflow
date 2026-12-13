// Talks to the engine through /api/engine (a Vercel function that adds the token).
// When the engine is offline, the practice grid and the example answers still work
// from saved results in /demo, so the site always has something to show.

export type Bus = { idx: number | string; name: string; display?: string; Vn: number; area?: unknown };
export type Line = { idx: string; name: string; bus1: number | string; bus2: number | string; trafo: boolean; rate: number | null; x: number; r: number; b: number; u?: number };
export type Gen = { idx: string; name: string; type: string; bus: number | string; p_mw: number; dyn: { model: string; idx: string } | null };
export type Case = {
  label: string; mva: number; freq: number; buses: Bus[]; lines: Line[]; gens: Gen[];
  loads: { idx: string; bus: number | string; p_mw: number; q_mvar: number }[];
  dynamic_models: Record<string, number>; counts: Record<string, number>; has_dynamics: boolean;
  conn_bus?: number | string | null; topology_notes?: string[];
};
export type Source = { kind: "stock"; key: string } | { kind: "case"; id: string; name?: string };
export type Job = { id: string; status: "running" | "done" | "failed"; progress: number; message: string; result?: any; error?: string; kind: string;
  /** steps reported so far (connection check, substation comparison) */
  stages?: any[];
  /** the N-1 outage being solved right now */
  live?: { n1?: any };
};

export class EngineError extends Error {
  offline: boolean;
  constructor(msg: string, offline = false) { super(msg); this.offline = offline; }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api/engine" + path, init);
  } catch {
    throw new EngineError("Can't reach the server. Check your internet connection.", true);
  }
  let data: any = null;
  try { data = await r.json(); } catch { /* not json */ }
  if (!r.ok) throw new EngineError(data?.error || `The engine returned an error (${r.status}).`, !!data?.offline || r.status === 503);
  return data as T;
}

export const health = () => call<{ ok: boolean; version: string; workers: number; engine: string; ai?: boolean; ai_model?: string }>("/health");

export async function describe(spec: any): Promise<Case> {
  try {
    return await call<Case>("/describe", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ spec }) });
  } catch (e) {
    const saved: Record<string, string> = { practice: "/demo/practice-case.json", nz_si_peak: "/demo/nz-si-case.json" };
    if (e instanceof EngineError && e.offline && spec?.source?.kind === "stock" && saved[spec.source.key] && !spec.connection) {
      const r = await fetch(saved[spec.source.key]);
      if (r.ok) return (await r.json()) as Case;
    }
    throw e;
  }
}

export type Strength = { buses: Record<string, { bus: number | string; sk_mva: number; ik_ka: number | null; x_r: number | null; kv: number }>; method: string; assumed_machines: string[] };

export async function strength(spec: any): Promise<Strength> {
  try {
    return await call<Strength>("/strength", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ spec }) });
  } catch (e) {
    if (e instanceof EngineError && e.offline && spec?.source?.kind === "stock" && spec.source.key === "practice") {
      const r = await fetch("/demo/practice-strength.json");
      if (r.ok) return (await r.json()) as Strength;
    }
    throw e;
  }
}

export const networkTables = (spec: any) =>
  call<import("./components/SingleLine").Tables>("/network", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ spec }) });

/** A network file over 3 MB is gzipped in the browser first (the site passes at most 4.5 MB). */
async function packed(f: File): Promise<File> {
  if (f.size < 3 * 1024 * 1024 || !/\.(raw|rawx|m|json)$/i.test(f.name) || typeof CompressionStream === "undefined") return f;
  const blob = await new Response(f.stream().pipeThrough(new CompressionStream("gzip"))).blob();
  return new File([blob], f.name + ".gz", { type: "application/gzip" });
}

export const uploadCase = async (main: File, add?: File | null) => {
  const fd = new FormData();
  fd.append("main", await packed(main));
  if (add) fd.append("add", add);
  return call<{ id: string; case: Case; import_notes: string[] }>("/cases", { method: "POST", body: fd });
};

export const startJob = (kind: string, spec: any, params: any = {}) =>
  call<{ id: string }>("/jobs", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind, spec, params }) });

export const getJob = (id: string) => call<Job>("/jobs/" + id);

export async function waitJob(id: string, onTick?: (j: Job) => void, every = 700): Promise<Job> {
  for (;;) {
    const j = await getJob(id);
    onTick?.(j);
    if (j.status !== "running") return j;
    await new Promise((r) => setTimeout(r, every));
  }
}

export const DEMOS = [
  { id: "solar30", title: "30 MW solar plant at Solar Park", file: "/demo/answer-solar30.json" },
  { id: "solar120", title: "120 MW solar plant at Solar Park", file: "/demo/answer-solar120.json" },
  { id: "dc40", title: "40 MW data centre at Market Square", file: "/demo/answer-dc40.json" },
  { id: "where-dc60", title: "Where should a 60 MW data centre go?", file: "/demo/answer-where-dc60.json" },
  { id: "nz-solar200", title: "200 MW solar at Islington 220 kV (New Zealand)", file: "/demo/answer-nz-solar200.json" },
  { id: "nz-where-dc100", title: "Where could a 100 MW data centre go in the South Island?", file: "/demo/answer-nz-where-dc100.json" },
];
