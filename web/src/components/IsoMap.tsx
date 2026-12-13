import { useEffect, useMemo, useRef, useState, type ReactElement } from "react";
import type { Case } from "../api";

/*
 * Isometric picture of a network: substations are raised platforms coloured by
 * voltage, overhead lines run on lattice pylons, and every asset gets its own
 * figure (power station, synchronous condenser, solar, wind, battery,
 * transformer, town, factory, data centre). Pure SVG, no libraries.
 */

export type IsoProps = {
  c: Case;
  volts?: Record<string, number>;
  highlight?: (string | number)[];
  problems?: (string | number)[];
  newBus?: string | number | null;
  newKind?: string;          // solar | wind | battery | hybrid | factory | datacentre | load
  onPick?: (bus: string) => void;
  tall?: boolean;
  /** a still picture: no zoom buttons, no dragging */
  bare?: boolean;
  limits?: { vmin: number; vmax: number };
  /** frame these buses (null: the whole network); a new `key` replays the move */
  camera?: Camera | null;
  /** the switched-off element: both ends of a line, or the bus of a generator */
  outage?: (string | number)[] | null;
  /** buses being looked at right now (a sweeping ring) */
  scan?: (string | number)[];
  /** a short label over one bus */
  callout?: Callout | null;
};

/** `padBottom`: share of the view kept clear at the bottom (for a caption laid over the map) */
export type Camera = { focus: (string | number)[] | null; key: string | number; padBottom?: number };
export type Callout = { bus: string | number; text: string; tone?: "ok" | "warn" | "fail" | "info" };

export const ISO_MAX_BUSES = 250;

// ---------------------------------------------------------------- geometry
const C = Math.cos(Math.PI / 6);   // 0.866
const S = 0.5;
const U = 30;                      // px per ground unit
type Pt = [number, number];
const P = (x: number, y: number, z = 0): Pt => [(x - y) * C * U, (x + y) * S * U - z];
const pts = (a: Pt[]) => a.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");

// ---------------------------------------------------------------- colour
function parse(c: string): [number, number, number] {
  c = c.trim();
  if (c.startsWith("#")) {
    const h = c.length === 4 ? c.slice(1).split("").map((x) => x + x).join("") : c.slice(1, 7);
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }
  const m = c.match(/[\d.]+/g);
  return m ? [+m[0], +m[1], +m[2]] : [128, 128, 128];
}
function shade(c: string, f: number) {
  const [r, g, b] = parse(c);
  const t = f >= 1 ? (v: number) => v + (255 - v) * (f - 1) : (v: number) => v * f;
  return `rgb(${[r, g, b].map((v) => Math.round(Math.max(0, Math.min(255, t(v))))).join(",")})`;
}

// ---------------------------------------------------------------- primitives
function Box({ x, y, w, d, h, z = 0, col, stroke }: { x: number; y: number; w: number; d: number; h: number; z?: number; col: string; stroke?: string }) {
  const x0 = x - w / 2, x1 = x + w / 2, y0 = y - d / 2, y1 = y + d / 2;
  const top = [P(x0, y0, z + h), P(x1, y0, z + h), P(x1, y1, z + h), P(x0, y1, z + h)];
  const fx = [P(x1, y0, z), P(x1, y1, z), P(x1, y1, z + h), P(x1, y0, z + h)];
  const fy = [P(x0, y1, z), P(x1, y1, z), P(x1, y1, z + h), P(x0, y1, z + h)];
  const s = stroke ?? shade(col, 0.55);
  return (
    <g strokeWidth={0.6} stroke={s} strokeLinejoin="round">
      <polygon points={pts(fx)} fill={shade(col, 0.72)} />
      <polygon points={pts(fy)} fill={shade(col, 0.86)} />
      <polygon points={pts(top)} fill={shade(col, 1.08)} />
    </g>
  );
}

function Cyl({ x, y, r, h, z = 0, col, topCol }: { x: number; y: number; r: number; h: number; z?: number; col: string; topCol?: string }) {
  const [cx, cy] = P(x, y, z);
  const rx = r * U * 1.2247, ry = r * U * 0.7071;
  return (
    <g stroke={shade(col, 0.55)} strokeWidth={0.6}>
      <path d={`M${cx - rx},${cy - h} L${cx - rx},${cy} A${rx},${ry} 0 0 0 ${cx + rx},${cy} L${cx + rx},${cy - h} Z`} fill={shade(col, 0.8)} />
      <ellipse cx={cx} cy={cy - h} rx={rx} ry={ry} fill={topCol ?? shade(col, 1.1)} />
    </g>
  );
}

function Pylon({ at, h = 34 }: { at: Pt; h?: number }) {
  const [x, y] = at;
  const legs = `M${x - 5},${y} L${x - 1.2},${y - h} M${x + 5},${y} L${x + 1.2},${y - h}`;
  let braces = "";
  for (let k = 0; k < 4; k++) {
    const y1 = y - (k * h) / 4, y2 = y - ((k + 1) * h) / 4;
    const w1 = 5 - (3.8 * k) / 4, w2 = 5 - (3.8 * (k + 1)) / 4;
    braces += `M${x - w1},${y1} L${x + w2},${y2} M${x + w1},${y1} L${x - w2},${y2} `;
  }
  return (
    <g stroke="var(--iso-steel)" strokeWidth={0.9} fill="none" strokeLinecap="round">
      <path d={legs} />
      <path d={braces} strokeWidth={0.5} />
      <path d={`M${x - 9},${y - h + 5} L${x + 9},${y - h + 5} M${x - 6},${y - h + 11} L${x + 6},${y - h + 11}`} strokeWidth={1.1} />
    </g>
  );
}

// ---------------------------------------------------------------- asset figures
function PowerStation({ x, y, col }: { x: number; y: number; col: string }) {
  const [tx, ty] = P(x + 0.9, y - 0.4);
  const rb = 0.55 * U * 1.22, rt = 0.36 * U * 1.22, rw = 0.3 * U * 1.22, ht = 46;
  return (
    <g>
      <Box x={x - 0.3} y={y + 0.2} w={1.4} d={1.0} h={22} col={col} />
      <Box x={x - 0.75} y={y + 0.55} w={0.5} d={0.5} h={12} col={shade(col, 0.9)} />
      <Cyl x={x - 0.75} y={y - 0.15} r={0.12} h={52} z={0} col="#9aa0a6" topCol="#555" />
      <g stroke="#7c8288" strokeWidth={0.6}>
        <path d={`M${tx - rb},${ty} Q${tx - rw},${ty - ht * 0.6} ${tx - rt},${ty - ht} L${tx + rt},${ty - ht} Q${tx + rw},${ty - ht * 0.6} ${tx + rb},${ty} A${rb},${rb * 0.58} 0 0 1 ${tx - rb},${ty} Z`} fill="#c9cdd1" />
        <ellipse cx={tx} cy={ty - ht} rx={rt} ry={rt * 0.58} fill="#6b7075" />
      </g>
      <g className="iso-steam" fill="#fff" opacity={0.55}>
        <circle cx={tx - 3} cy={ty - ht - 8} r={6} /><circle cx={tx + 5} cy={ty - ht - 14} r={7.5} /><circle cx={tx} cy={ty - ht - 22} r={6} />
      </g>
    </g>
  );
}

function Hydro({ x, y }: { x: number; y: number }) {
  const water = [P(x - 1.0, y - 1.3, 12), P(x + 1.0, y - 1.3, 12), P(x + 1.0, y - 0.35, 12), P(x - 1.0, y - 0.35, 12)];
  const top = P(x - 0.1, y - 0.3, 18), ph = P(x + 0.2, y + 0.45, 8);
  return (
    <g>
      <polygon points={pts(water)} fill="#3d7fbf" opacity={0.85} stroke="#6aa6dc" strokeWidth={0.5} />
      <Box x={x} y={y - 0.22} w={2.0} d={0.22} h={18} col="#cbc6bb" />
      <g stroke="#59606a" strokeWidth={1.4} strokeLinecap="round">
        <line x1={top[0] - 4} y1={top[1]} x2={ph[0] - 4} y2={ph[1]} /><line x1={top[0] + 4} y1={top[1]} x2={ph[0] + 4} y2={ph[1]} />
      </g>
      <Box x={x + 0.2} y={y + 0.55} w={0.9} d={0.5} h={9} col="#d8d2c6" />
      <path d={`M${P(x + 0.9, y + 0.7)[0]},${P(x + 0.9, y + 0.7)[1]} q6,4 12,2`} stroke="#6aa6dc" strokeWidth={1.5} fill="none" />
    </g>
  );
}

function Hvdc({ x, y }: { x: number; y: number }) {
  return (
    <g>
      <Box x={x} y={y} w={1.3} d={0.8} h={16} col="#5d6b7b" stroke="#2f3843" />
      {[-0.35, 0, 0.35].map((d) => <Box key={d} x={x + d} y={y + 0.65} w={0.22} d={0.22} h={10} col="#c9d2dc" />)}
      <text x={P(x, y, 16)[0]} y={P(x, y, 16)[1] - 4} textAnchor="middle" className="iso-sub">HVDC</text>
    </g>
  );
}

function Condenser({ x, y, col }: { x: number; y: number; col: string }) {
  return (
    <g>
      <Box x={x} y={y} w={1.0} d={0.8} h={6} col="#8d939a" />
      <Cyl x={x} y={y} r={0.32} h={16} z={6} col={col} />
    </g>
  );
}

function Solar({ x, y, mw, ghost }: { x: number; y: number; mw: number; ghost?: boolean }) {
  const rows = Math.max(2, Math.min(5, Math.round(mw / 25) + 1)), cols = 3;
  const out = [];
  for (let i = 0; i < rows; i++) {
    for (let j = 0; j < cols; j++) {
      const gx = x - 0.9 + j * 0.62, gy = y - 0.8 + i * 0.42;
      const a = P(gx, gy, 3), b = P(gx + 0.55, gy, 3), c2 = P(gx + 0.55, gy + 0.22, 11), d = P(gx, gy + 0.22, 11);
      out.push(
        <g key={`${i}-${j}`}>
          <line x1={P(gx + 0.27, gy + 0.11)[0]} y1={P(gx + 0.27, gy + 0.11)[1]} x2={P(gx + 0.27, gy + 0.11)[0]} y2={P(gx + 0.27, gy + 0.11)[1] - 7} stroke="#777" strokeWidth={0.8} />
          <polygon points={pts([a, b, c2, d])} fill="#2a5298" stroke="#b5ccff" strokeWidth={0.5} />
          <line x1={(a[0] + d[0]) / 2} y1={(a[1] + d[1]) / 2} x2={(b[0] + c2[0]) / 2} y2={(b[1] + c2[1]) / 2} stroke="#5d7fc2" strokeWidth={0.4} />
        </g>,
      );
    }
  }
  return <g opacity={ghost ? 0.8 : 1}>{out}</g>;
}

function Wind({ x, y, n = 2 }: { x: number; y: number; n?: number }) {
  const out = [];
  for (let k = 0; k < n; k++) {
    const [bx, by] = P(x - 0.5 + k * 0.9, y + (k % 2 ? 0.4 : -0.3));
    const hub: Pt = [bx, by - 58];
    out.push(
      <g key={k}>
        <path d={`M${bx - 2.2},${by} L${hub[0] - 0.9},${hub[1]} L${hub[0] + 0.9},${hub[1]} L${bx + 2.2},${by} Z`} fill="#e8eaed" stroke="#9aa0a6" strokeWidth={0.5} />
        <g className="iso-rotor" style={{ transformOrigin: `${hub[0]}px ${hub[1]}px`, animationDelay: `${-k * 0.7}s` }}>
          {[0, 120, 240].map((a) => (
            <path key={a} transform={`rotate(${a} ${hub[0]} ${hub[1]})`} d={`M${hub[0]},${hub[1]} L${hub[0] - 2},${hub[1] - 4} L${hub[0]},${hub[1] - 24} L${hub[0] + 1.4},${hub[1] - 4} Z`} fill="#f4f5f6" stroke="#9aa0a6" strokeWidth={0.4} />
          ))}
        </g>
        <circle cx={hub[0]} cy={hub[1]} r={2.2} fill="#d0d3d6" stroke="#888" strokeWidth={0.4} />
      </g>,
    );
  }
  return <g>{out}</g>;
}

function Battery({ x, y }: { x: number; y: number }) {
  return (
    <g>
      {[0, 1].map((k) => (
        <g key={k}>
          <Box x={x - 0.3 + k * 0.75} y={y} w={0.6} d={1.3} h={13} col="#e4e7ea" />
          <polygon points={pts([P(x - 0.3 + k * 0.75 + 0.3, y - 0.45, 4), P(x - 0.3 + k * 0.75 + 0.3, y + 0.45, 4), P(x - 0.3 + k * 0.75 + 0.3, y + 0.45, 7), P(x - 0.3 + k * 0.75 + 0.3, y - 0.45, 7)])} fill="var(--power)" />
        </g>
      ))}
    </g>
  );
}

function Town({ x, y, mw }: { x: number; y: number; mw: number }) {
  const n = Math.max(2, Math.min(5, Math.round(mw / 15) + 1));
  const spots: [number, number][] = [[0, 0], [0.75, 0.15], [-0.15, 0.75], [0.6, 0.85], [0.2, -0.7]];
  return (
    <g>
      {spots.slice(0, n).sort((a, b) => a[0] + a[1] - b[0] - b[1]).map(([dx, dy], i) => {
        const gx = x + dx - 0.3, gy = y + dy - 0.3, h = 9 + ((i * 7) % 6);
        const ridgeA = P(gx, gy, h + 7), ridgeB = P(gx + 0.5, gy, h + 7);
        return (
          <g key={i}>
            <Box x={gx + 0.25} y={gy} w={0.5} d={0.5} h={h} col="#e9dcc7" />
            <polygon points={pts([P(gx, gy + 0.25, h), P(gx + 0.5, gy + 0.25, h), ridgeB, ridgeA])} fill="#b5563f" stroke="#7d3b2b" strokeWidth={0.5} />
            <polygon points={pts([P(gx + 0.5, gy - 0.25, h), P(gx + 0.5, gy + 0.25, h), ridgeB])} fill="#8f4432" stroke="#7d3b2b" strokeWidth={0.5} />
          </g>
        );
      })}
    </g>
  );
}

function Factory({ x, y }: { x: number; y: number }) {
  const out = [];
  for (let k = 0; k < 3; k++) {
    const gx = x - 0.6 + k * 0.45;
    out.push(<polygon key={k} points={pts([P(gx, y - 0.5, 16), P(gx, y + 0.5, 16), P(gx + 0.45, y + 0.5, 24), P(gx + 0.45, y - 0.5, 24)])} fill="#9fb8c9" stroke="#5f7686" strokeWidth={0.5} />);
  }
  return (
    <g>
      <Box x={x} y={y} w={1.4} d={1.0} h={16} col="#cfd3d6" />
      {out}
      <Cyl x={x + 0.55} y={y - 0.35} r={0.08} h={40} z={0} col="#b0b5ba" topCol="#555" />
    </g>
  );
}

function DataCentre({ x, y }: { x: number; y: number }) {
  return (
    <g>
      <Box x={x} y={y} w={1.4} d={1.0} h={18} col="#3a3f46" stroke="#22262b" />
      {[5, 9, 13].map((z) => (
        <line key={z} x1={P(x + 0.7, y - 0.45, z)[0]} y1={P(x + 0.7, y - 0.45, z)[1]} x2={P(x + 0.7, y + 0.45, z)[0]} y2={P(x + 0.7, y + 0.45, z)[1]} stroke="var(--accent)" strokeWidth={1.1} />
      ))}
      {[-0.4, 0, 0.4].map((dx) => <Box key={dx} x={x + dx} y={y - 0.15} w={0.25} d={0.25} h={4} z={18} col="#7f868e" />)}
    </g>
  );
}

function Transformer({ at, col }: { at: [number, number]; col: string }) {
  const [x, y] = at;
  const t = P(x, y, 14);
  return (
    <g>
      <Box x={x} y={y} w={0.7} d={0.5} h={14} col="#7a8594" />
      {[0.1, 0.25, 0.4].map((f) => (
        <line key={f} x1={P(x + 0.35, y - 0.25 + f, 2)[0]} y1={P(x + 0.35, y - 0.25 + f, 2)[1]} x2={P(x + 0.35, y - 0.25 + f, 12)[0]} y2={P(x + 0.35, y - 0.25 + f, 12)[1]} stroke="#4c5561" strokeWidth={1} />
      ))}
      {[-6, 0, 6].map((d) => <line key={d} x1={t[0] + d} y1={t[1] - 2} x2={t[0] + d} y2={t[1] - 9} stroke={col} strokeWidth={1.6} strokeLinecap="round" />)}
    </g>
  );
}

// ---------------------------------------------------------------- layout
export function layout(ids: string[], edges: [string, string][]): Record<string, [number, number]> {
  const n = ids.length;
  const idx: Record<string, number> = {};
  ids.forEach((id, i) => (idx[id] = i));
  // deterministic start on a spiral
  const X = new Float64Array(n), Y = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const a = i * 2.399963, r = 3 * Math.sqrt(i + 1);
    X[i] = r * Math.cos(a);
    Y[i] = r * Math.sin(a);
  }
  const E = edges.map(([a, b]) => [idx[a], idx[b]]).filter(([a, b]) => a !== undefined && b !== undefined && a !== b);
  const k = 4.2;
  let temp = 6;
  for (let it = 0; it < 420; it++) {
    const dx = new Float64Array(n), dy = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let ex = X[i] - X[j], ey = Y[i] - Y[j];
        let d2 = ex * ex + ey * ey;
        if (d2 < 1e-4) { ex = 0.01 * (i - j); ey = 0.01; d2 = 1e-4; }
        const f = (k * k) / d2;
        dx[i] += ex * f; dy[i] += ey * f; dx[j] -= ex * f; dy[j] -= ey * f;
      }
    }
    for (const [a, b] of E) {
      const ex = X[a] - X[b], ey = Y[a] - Y[b];
      const d = Math.sqrt(ex * ex + ey * ey) + 1e-9;
      const f = d / k;
      dx[a] -= ex * f; dy[a] -= ey * f; dx[b] += ex * f; dy[b] += ey * f;
    }
    for (let i = 0; i < n; i++) {
      dx[i] -= X[i] * 0.02; dy[i] -= Y[i] * 0.02;            // gentle gravity keeps islands close
      const d = Math.sqrt(dx[i] * dx[i] + dy[i] * dy[i]) + 1e-9;
      const s = Math.min(d, temp) / d;
      X[i] += dx[i] * s; Y[i] += dy[i] * s;
    }
    temp = Math.max(0.05, temp * 0.985);
  }
  // rotate so the longest spread runs along the isometric x axis (reads best on screen)
  let sxx = 0, syy = 0, sxy = 0, mx = 0, my = 0;
  for (let i = 0; i < n; i++) { mx += X[i] / n; my += Y[i] / n; }
  for (let i = 0; i < n; i++) { const a = X[i] - mx, b = Y[i] - my; sxx += a * a; syy += b * b; sxy += a * b; }
  // ground direction (1,-1) is horizontal on screen
  const th = 0.5 * Math.atan2(2 * sxy, sxx - syy) + Math.PI / 4;
  const out: Record<string, [number, number]> = {};
  ids.forEach((id, i) => {
    const a = X[i] - mx, b = Y[i] - my;
    out[id] = [a * Math.cos(-th) - b * Math.sin(-th), a * Math.sin(-th) + b * Math.cos(-th)];
  });
  return out;
}

// ---------------------------------------------------------------- the map
function readColors(): Record<string, string> {
  try {
    const css = getComputedStyle(document.documentElement);
    const g = (n: string, d: string) => css.getPropertyValue(n).trim() || d;
    return { power: g("--power", "#3dd68c"), data: g("--data", "#5aa9ff"), heat: g("--heat", "#ffb347"), red: g("--red", "#e0604a"),
      line: g("--line-2", "#3a3d42"), mute: g("--mute", "#888"), ink: g("--ink", "#fff"), bg: g("--bg", "#141517"), panel: g("--panel", "#1c1d20") };
  } catch {
    return {};
  }
}

type Asset = { kind: string; mw: number; isNew?: boolean; n?: number };

/** Number of figures the 3D view would draw: substations (sites) when the case names them, else buses. */
export function isoNodeCount(c: Case) {
  return c.buses.some((b: any) => b.site) ? new Set(c.buses.map((b: any) => b.site || String(b.idx))).size : c.buses.length;
}

/*
 * Real networks list every voltage level and generator terminal as its own bus.
 * When the case says which site (substation) each bus belongs to, the 3D view
 * draws one platform per site: transformers inside a site sit beside its
 * platform, parallel circuits between two sites share one corridor, and the
 * site takes the worst voltage of its buses.
 */
export function IsoMap(props: IsoProps) {
  const { c, volts, highlight = [], problems = [], newBus, onPick, limits = { vmin: 0.95, vmax: 1.05 } } = props;
  const grouped = useMemo(() => {
    if (!c.buses.some((b: any) => b.site)) return null;
    const nodeOf: Record<string, string> = {};
    const nodes: Record<string, { idx: string; name: string; display: string; Vn: number; buses: string[]; inner: number; best: string; bestKv: number }> = {};
    for (const b of c.buses as any[]) {
      const id = String(b.idx);
      const key = b.site ? `site:${b.site}` : id;
      nodeOf[id] = key;
      const n = (nodes[key] ||= { idx: key, name: b.site_name || b.display || id, display: b.site_name || b.display || id, Vn: 0, buses: [], inner: 0, best: id, bestKv: -1 });
      n.buses.push(id);
      if (!b.star && b.Vn > n.bestKv) { n.bestKv = b.Vn; n.best = id; }
      if (!b.star) n.Vn = Math.max(n.Vn, b.Vn);
    }
    const seen: Record<string, any> = {};
    const lines: any[] = [];
    for (const l of c.lines) {
      const a = nodeOf[String(l.bus1)], b = nodeOf[String(l.bus2)];
      if (!a || !b) continue;
      if (a === b) { if (l.trafo) nodes[a].inner += 1; continue; }
      const k = a < b ? `${a}|${b}` : `${b}|${a}`;
      if (seen[k]) { seen[k].n += 1; if ((l as any).u !== 0) seen[k].u = 1; continue; }
      seen[k] = { ...l, idx: String(l.idx) === "Line_conn" ? "Line_conn" : `corr:${k}`, bus1: a, bus2: b, n: 1, u: (l as any).u === 0 ? 0 : 1,
        name: `${nodes[a].name} – ${nodes[b].name}` };
      lines.push(seen[k]);
    }
    lines.forEach((l) => { if (l.n > 1) l.name += ` (${l.n} circuits)`; });
    const gc: Case = {
      ...c,
      buses: Object.values(nodes).map((n) => ({ idx: n.idx, name: n.name, display: n.display, Vn: n.Vn, inner: n.inner } as any)),
      lines, gens: c.gens.map((g) => ({ ...g, bus: nodeOf[String(g.bus)] ?? g.bus })),
      loads: (c.loads || []).map((l) => ({ ...l, bus: nodeOf[String(l.bus)] ?? l.bus })),
    };
    return { gc, nodes, nodeOf };
  }, [c]);
  if (!grouped) return <IsoCore {...props} />;
  const { gc, nodes, nodeOf } = grouped;
  // a site's voltage is that of its bus furthest outside the band (or its lowest)
  let gv: Record<string, number> | undefined;
  if (volts) {
    gv = {};
    for (const n of Object.values(nodes)) {
      let pick: number | undefined;
      let worst = -1;
      for (const id of n.buses) {
        const v = volts[id];
        if (v === undefined || v < 0.3) continue;      // skip de-energised buses
        const out = v < limits.vmin ? limits.vmin - v : v > limits.vmax ? v - limits.vmax : 0;
        if (out > worst || (out === worst && pick !== undefined && v < pick)) { worst = out; pick = v; }
      }
      if (pick !== undefined) gv[n.idx] = pick;
    }
  }
  const map = (xs: (string | number)[]) => [...new Set(xs.map((x) => nodeOf[String(x)] ?? String(x)))];
  const { camera, outage, scan, callout } = props;
  return (
    <IsoCore
      {...props} c={gc} volts={gv} highlight={map(highlight)} problems={map(problems)}
      camera={camera ? { ...camera, focus: camera.focus ? map(camera.focus) : null } : camera}
      outage={outage ? map(outage) : outage} scan={scan ? map(scan) : scan}
      callout={callout ? { ...callout, bus: nodeOf[String(callout.bus)] ?? String(callout.bus) } : callout}
      newBus={newBus != null ? nodeOf[String(newBus)] ?? newBus : newBus}
      onPick={onPick ? (id) => onPick(nodes[id]?.best ?? id) : undefined}
    />
  );
}

function IsoCore({ c, volts, highlight = [], problems = [], newBus, newKind, onPick, tall, bare, limits = { vmin: 0.95, vmax: 1.05 },
  camera, outage, scan = [], callout }: IsoProps) {
  const [colors, setColors] = useState<Record<string, string>>(readColors);
  useEffect(() => {
    const read = () => setColors(readColors());
    const mo = new MutationObserver(read);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => mo.disconnect();
  }, []);

  const geo = useMemo(() => {
    const ids = c.buses.map((b) => String(b.idx));
    const pos = layout(ids, c.lines.map((l) => [String(l.bus1), String(l.bus2)] as [string, string]));
    const nb: Record<string, string[]> = {};
    c.lines.forEach((l) => {
      (nb[String(l.bus1)] ||= []).push(String(l.bus2));
      (nb[String(l.bus2)] ||= []).push(String(l.bus1));
    });
    const assets: Record<string, Asset[]> = {};
    for (const g of c.gens) {
      const bus = String(g.bus);
      const model = (g as any).dyn?.model || "";
      const isNew = String(g.idx) === "PV_conn";
      const fuel = (g as any).fuel;
      let kind = model === "REGCA1" || isNew ? "solar" : (g.p_mw || 0) < -20 ? "hvdc" : Math.abs(g.p_mw || 0) < 1 ? "condenser"
        : fuel === "hydro" ? "hydro" : fuel === "wind" ? "wind" : "thermal";
      if (isNew && newKind) kind = newKind === "hybrid" ? "solar" : newKind;
      (assets[bus] ||= []).push({ kind, mw: g.p_mw || 0, isNew });
      if (isNew && newKind === "hybrid") assets[bus].push({ kind: "battery", mw: 0, isNew });
    }
    const loadMw: Record<string, number> = {};
    for (const l of c.loads || []) {
      const bus = String(l.bus);
      if (String(l.idx) === "PQ_conn") {
        (assets[bus] ||= []).push({ kind: newKind === "datacentre" ? "datacentre" : "factory", mw: l.p_mw, isNew: true });
      } else loadMw[bus] = (loadMw[bus] || 0) + (l.p_mw || 0);
    }
    for (const [bus, mw] of Object.entries(loadMw)) if (mw > 0.5) (assets[bus] ||= []).push({ kind: "town", mw });
    // one figure per kind at each substation (eight hydro units become one station with their total MW)
    for (const bus of Object.keys(assets)) {
      const merged: Asset[] = [];
      for (const a of assets[bus]) {
        const m = !a.isNew && merged.find((x) => x.kind === a.kind && !x.isNew);
        if (m) { m.mw += a.mw; m.n = (m.n || 1) + 1; } else merged.push({ ...a, n: 1 });
      }
      assets[bus] = merged;
    }
    // place each bus's assets on the side facing away from its neighbours
    const place: Record<string, [number, number][]> = {};
    for (const id of ids) {
      const list = assets[id] || [];
      if (!list.length) continue;
      const [x, y] = pos[id];
      let ax = 0, ay = 0;
      (nb[id] || []).forEach((o) => { ax += pos[o][0] - x; ay += pos[o][1] - y; });
      let ang = Math.atan2(-ay, -ax);
      if (!nb[id]?.length) ang = Math.PI / 4;
      const r = 2.1;
      place[id] = list.map((_, i) => {
        const a = ang + (i - (list.length - 1) / 2) * 0.95;
        return [x + r * Math.cos(a), y + r * Math.sin(a)];
      });
    }
    return { pos, assets, place };
  }, [c, newKind]);

  // view box, pan and zoom
  const bounds = useMemo(() => {
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    const add = (p: Pt) => { x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]); };
    Object.values(geo.pos).forEach(([x, y]) => { add(P(x, y, 0)); add(P(x, y, 70)); });
    Object.values(geo.place).flat().forEach(([x, y]) => { add(P(x - 1.2, y - 1.2, 80)); add(P(x + 1.2, y + 1.2, 0)); });
    const m = 40;
    return { x: x0 - m, y: y0 - m - 20, w: x1 - x0 + 2 * m, h: y1 - y0 + 2 * m + 20 };
  }, [geo]);
  const [view, setView] = useState(bounds);
  useEffect(() => setView(bounds), [bounds]);
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ x: number; y: number; v: typeof view; moved: boolean } | null>(null);
  const viewNow = useRef(view);
  viewNow.current = view;
  const flight = useRef<number | null>(null);
  const stopFlight = () => { if (flight.current) cancelAnimationFrame(flight.current); flight.current = null; };
  const zoom = (f: number) => { stopFlight(); setView((v) => ({ x: v.x + (v.w * (1 - f)) / 2, y: v.y + (v.h * (1 - f)) / 2, w: v.w * f, h: v.h * f })); };

  // camera: glide to frame the buses being checked
  const camKey = camera ? `${camera.key}|${(camera.focus || []).join(",")}` : "";
  useEffect(() => {
    if (!camera) return;
    let target = bounds;
    const ids = (camera.focus || []).map(String).filter((id) => geo.pos[id]);
    if (ids.length) {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (const id of ids) {
        const [x, y] = geo.pos[id];
        for (const p of [P(x - 1.6, y - 1.6, 0), P(x + 1.6, y + 1.6, 0), P(x, y, 85), P(x - 2.4, y + 2.4, 0), P(x + 2.4, y - 2.4, 0)]) {
          x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]);
        }
      }
      const m = 50, pad = Math.min(0.45, Math.max(0, camera.padBottom || 0));
      let w = x1 - x0 + 2 * m, h = (y1 - y0 + 2 * m) / (1 - pad);
      const minW = Math.min(bounds.w, 640);       // a close-up, whatever the size of the network
      const aspect = bounds.w / bounds.h;
      w = Math.max(w, minW, h * aspect); h = Math.max(h, w / aspect);
      // the buses sit in the part of the view the caption leaves clear
      target = { x: (x0 + x1) / 2 - w / 2, y: (y0 + y1) / 2 - (h * (1 - pad)) / 2, w, h };
    }
    stopFlight();
    const from = viewNow.current, t0 = performance.now();
    const reduce = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dur = reduce ? 0 : 1100;
    const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
    const stepFn = (now: number) => {
      const t = dur ? Math.min(1, (now - t0) / dur) : 1, k = ease(t);
      setView({ x: from.x + (target.x - from.x) * k, y: from.y + (target.y - from.y) * k,
        w: from.w + (target.w - from.w) * k, h: from.h + (target.h - from.h) * k });
      flight.current = t < 1 ? requestAnimationFrame(stepFn) : null;
    };
    flight.current = requestAnimationFrame(stepFn);
    return stopFlight;
  }, [camKey, bounds]);

  if (!colors.power) return <div className={`net iso ${tall ? "tall" : ""}`} />;
  const hi = new Set(highlight.map(String));
  const bad = new Set(problems.map(String));
  const busById = Object.fromEntries(c.buses.map((b) => [String(b.idx), b]));
  const topCol = (id: string) => {
    if (newBus != null && String(newBus) === id) return "#9b87f5";
    if (bad.has(id)) return colors.red;
    const v = volts?.[id];
    if (v === undefined) return shade(colors.mute, 1.25);
    return v < limits.vmin ? colors.data : v > limits.vmax ? colors.heat : colors.power;
  };
  const kvs = [...new Set(c.buses.map((b) => b.Vn))].sort((a, b) => a - b);
  const sizeOf = (kv: number) => 1.0 + 0.35 * Math.min(3, kvs.indexOf(kv));

  const outIds = (outage || []).map(String);
  const outPair = outIds.length === 2 && outIds[0] !== outIds[1] ? outIds : null;
  const outBus = outIds.length === 1 || (outIds.length === 2 && outIds[0] === outIds[1]) ? outIds[0] : null;
  const scanSet = new Set(scan.slice(0, 60).map(String));
  let calloutEl: ReactElement | null = null;

  // painter's order: lines first, then everything on the ground sorted by depth
  const lineEls: ReactElement[] = [];
  const items: { depth: number; el: ReactElement }[] = [];
  const labels: ReactElement[] = [];
  c.lines.forEach((l, li) => {
    const a = geo.pos[String(l.bus1)], b = geo.pos[String(l.bus2)];
    if (!a || !b) return;
    const off = (l as any).u === 0;
    const tripped = outPair != null && ((String(l.bus1) === outPair[0] && String(l.bus2) === outPair[1]) || (String(l.bus1) === outPair[1] && String(l.bus2) === outPair[0]));
    if (tripped) {
      const m0 = P((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 40);
      labels.push(
        <g key={`out${li}`} className="iso-out-tag">
          <rect x={m0[0] - 44} y={m0[1] - 13} width={88} height={20} rx={10} />
          <text x={m0[0]} y={m0[1] + 1} textAnchor="middle">Switched off</text>
        </g>,
      );
    }
    if (l.trafo) {
      const pa = P(a[0], a[1], 6), pb = P(b[0], b[1], 6);
      if (tripped) lineEls.push(<line key={`tg${li}`} x1={pa[0]} y1={pa[1]} x2={pb[0]} y2={pb[1]} className="iso-out-glow" />);
      lineEls.push(<line key={`t${li}`} x1={pa[0]} y1={pa[1]} x2={pb[0]} y2={pb[1]} stroke={tripped ? colors.red : "var(--iso-steel)"} strokeWidth={tripped ? 2.2 : 1.3} strokeDasharray={off || tripped ? "3 3" : undefined} />);
      const mid: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      items.push({ depth: mid[0] + mid[1], el: <g key={`tx${li}`}><title>{`${l.name} (transformer)`}</title><Transformer at={mid} col={colors.heat} /></g> });
      return;
    }
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (!Number.isFinite(len)) return;
    const n = Math.min(10, Math.max(2, Math.round(len / 3.2)));
    const tw: Pt[] = [];
    for (let k = 0; k < n; k++) {
      const t = 0.18 + (0.64 * k) / (n - 1);
      const gx = a[0] + (b[0] - a[0]) * t, gy = a[1] + (b[1] - a[1]) * t;
      tw.push(P(gx, gy));
      items.push({ depth: gx + gy - 0.01, el: <Pylon key={`p${li}-${k}`} at={P(gx, gy)} /> });
    }
    const H = 34 - 5;
    const ends: Pt[] = [P(a[0], a[1], 26), ...tw.map((p) => [p[0], p[1] - H] as Pt), P(b[0], b[1], 26)];
    let d = "";
    for (const side of [-9, 9]) {
      for (let k = 0; k < ends.length - 1; k++) {
        const s0 = k === 0 ? 0 : side, s1 = k === ends.length - 2 ? 0 : side;
        const p0: Pt = [ends[k][0] + s0, ends[k][1]], p1: Pt = [ends[k + 1][0] + s1, ends[k + 1][1]];
        const sag = Math.min(14, 3 + Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) * 0.08);
        d += `M${p0[0].toFixed(1)},${p0[1].toFixed(1)} Q${((p0[0] + p1[0]) / 2).toFixed(1)},${((p0[1] + p1[1]) / 2 + sag).toFixed(1)} ${p1[0].toFixed(1)},${p1[1].toFixed(1)} `;
      }
    }
    const conn = String(l.idx) === "Line_conn";
    items.push({
      depth: (a[0] + a[1] + b[0] + b[1]) / 2 + 0.5,
      el: tripped
        ? <g key={`c${li}`}><path d={d} className="iso-out-glow" /><path d={d} fill="none" stroke={colors.red} strokeWidth={1.8} strokeDasharray="5 4" className="iso-out-line"><title>{`${l.name}: switched off`}</title></path></g>
        : <path key={`c${li}`} d={d} fill="none" stroke={conn ? "#9b87f5" : "var(--iso-wire)"} strokeWidth={conn ? 1.3 : 0.9} strokeDasharray={off ? "4 4" : undefined}><title>{l.name}</title></path>,
    });
  });

  for (const b of c.buses) {
    const id = String(b.idx);
    const [x, y] = geo.pos[id];
    const s = sizeOf(b.Vn);
    const col = topCol(id);
    const v = volts?.[id];
    const name = b.display || (b.name && b.name.trim() !== id ? b.name.trim() : `Bus ${id}`);
    const [lx, ly] = P(x, y, 60);
    const top = P(x, y, 8);
    items.push({
      depth: x + y,
      el: (
        <g key={`b${id}`} className={onPick ? "iso-pick" : undefined} onClick={() => { if (!drag.current?.moved && onPick) onPick(id); }}>
          <title>{`${name} · ${b.Vn} kV${v !== undefined ? ` · ${(v * 100).toFixed(1)}% of normal` : ""}`}</title>
          {hi.has(id) && <ellipse cx={top[0]} cy={top[1] + 4} rx={s * U * 1.25} ry={s * U * 0.72} fill="none" stroke={colors.ink} strokeWidth={1.6} strokeDasharray="5 3" className="iso-ring" />}
          {scanSet.has(id) && <ellipse cx={top[0]} cy={top[1] + 4} rx={s * U * 1.5} ry={s * U * 0.86} className="iso-scan" />}
          {outBus === id && <ellipse cx={top[0]} cy={top[1] + 4} rx={s * U * 1.6} ry={s * U * 0.92} fill="none" stroke={colors.red} strokeWidth={2.4} strokeDasharray="4 3" className="iso-ring" />}
          <Box x={x} y={y} w={s} d={s} h={8} col={col} />
          {/* busbar gantry */}
          <g stroke="var(--iso-steel)" strokeWidth={1.2} strokeLinecap="round">
            <line x1={P(x - s * 0.3, y, 8)[0]} y1={P(x - s * 0.3, y, 8)[1]} x2={P(x - s * 0.3, y, 26)[0]} y2={P(x - s * 0.3, y, 26)[1]} />
            <line x1={P(x + s * 0.3, y, 8)[0]} y1={P(x + s * 0.3, y, 8)[1]} x2={P(x + s * 0.3, y, 26)[0]} y2={P(x + s * 0.3, y, 26)[1]} />
            <line x1={P(x - s * 0.38, y, 26)[0]} y1={P(x - s * 0.38, y, 26)[1]} x2={P(x + s * 0.38, y, 26)[0]} y2={P(x + s * 0.38, y, 26)[1]} strokeWidth={1.8} />
          </g>
        </g>
      ),
    });
    const inner = Math.min(3, (b as any).inner || 0);
    for (let k = 0; k < inner; k++) {
      const tx = x + s * 0.5 + 0.55, ty = y - s * 0.35 + k * 0.62;
      items.push({ depth: tx + ty + 0.01, el: <g key={`in${id}-${k}`}><title>{`${(b as any).inner} transformer(s) inside ${name}`}</title><Transformer at={[tx, ty]} col={colors.heat} /></g> });
    }
    if (callout && String(callout.bus) === id) {
      const [cx, cy] = P(x, y, 104);
      const w = Math.min(420, Math.max(90, callout.text.length * 6.4 + 24));
      calloutEl = (
        <g key="callout" className={`iso-callout t-${callout.tone || "info"}`}>
          <rect x={cx - w / 2} y={cy - 16} width={w} height={26} rx={6} />
          <path d={`M${cx - 6},${cy + 10} L${cx},${cy + 18} L${cx + 6},${cy + 10} Z`} />
          <text x={cx} y={cy + 2} textAnchor="middle">{callout.text}</text>
        </g>
      );
    }
    labels.push(
      <g key={`l${id}`} className={onPick ? "iso-pick" : undefined} onClick={() => { if (!drag.current?.moved && onPick) onPick(id); }}>
        <rect x={lx - Math.max(name.length * 3.3, 38) - 6} y={ly - 12} width={Math.max(name.length * 6.6, 76) + 12} height={29} rx={3} className="iso-tag" />
        <text x={lx} y={ly} textAnchor="middle" className="iso-label">{name}</text>
        <text x={lx} y={ly + 12} textAnchor="middle" className="iso-sub">{b.Vn} kV{v !== undefined ? ` · ${(v * 100).toFixed(1)}%` : ""}</text>
      </g>,
    );
    (geo.assets[id] || []).forEach((a, i) => {
      const [ax, ay] = geo.place[id][i];
      const p0 = P(x, y, 4), p1 = P(ax, ay, 4);
      const fig = a.kind === "thermal" ? <PowerStation x={ax} y={ay} col="#d7d2c8" />
        : a.kind === "condenser" ? <Condenser x={ax} y={ay} col="#9fb0c2" />
        : a.kind === "hydro" ? <Hydro x={ax} y={ay} />
        : a.kind === "hvdc" ? <Hvdc x={ax} y={ay} />
        : a.kind === "solar" ? <Solar x={ax} y={ay} mw={a.mw} />
        : a.kind === "wind" ? <Wind x={ax} y={ay} n={a.mw > 60 ? 3 : 2} />
        : a.kind === "battery" ? <Battery x={ax} y={ay} />
        : a.kind === "factory" ? <Factory x={ax} y={ay} />
        : a.kind === "datacentre" ? <DataCentre x={ax} y={ay} />
        : <Town x={ax} y={ay} mw={a.mw} />;
      const label = { hydro: "Hydro station", hvdc: "HVDC converter (power sent away)", thermal: "Power station", condenser: "Synchronous condenser", solar: "Solar plant", wind: "Wind farm", battery: "Battery storage", factory: "Factory", datacentre: "Data centre", town: "Load" }[a.kind] || a.kind;
      items.push({
        depth: ax + ay,
        el: (
          <g key={`a${id}-${i}`}>
            <title>{`${a.isNew ? "New: " : ""}${label}${(a.n || 1) > 1 ? ` (${a.n} units)` : ""}${a.mw ? `, ${Math.abs(a.mw).toFixed(0)} MW` : ""} at ${name}`}</title>
            <line x1={p0[0]} y1={p0[1]} x2={p1[0]} y2={p1[1]} stroke={a.isNew ? "#9b87f5" : "var(--iso-steel)"} strokeWidth={1} strokeDasharray="2 2" />
            {a.isNew && <ellipse cx={P(ax, ay)[0]} cy={P(ax, ay)[1]} rx={1.5 * U * 1.22} ry={1.5 * U * 0.7} fill="#9b87f5" opacity={0.18} />}
            {fig}
          </g>
        ),
      });
    });
  }
  items.sort((p, q) => p.depth - q.depth);

  const toSvg = (e: React.PointerEvent) => {
    const r = svgRef.current!.getBoundingClientRect();
    return { x: (e.clientX - r.left) * (view.w / r.width), y: (e.clientY - r.top) * (view.h / r.height) };
  };
  return (
    <div className={`net iso ${tall ? "tall" : ""} ${bare ? "bare" : ""}`}>
      <svg
        ref={svgRef} viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`} preserveAspectRatio="xMidYMid meet"
        onPointerDown={(e) => { if (bare) return; stopFlight(); const p = toSvg(e); drag.current = { ...p, v: view, moved: false }; }}
        onPointerMove={(e) => {
          if (!drag.current || e.buttons !== 1) return;
          const p = toSvg(e), d = drag.current;
          const dx = p.x - d.x, dy = p.y - d.y;
          if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true;
          if (d.moved) setView({ ...d.v, x: d.v.x - dx, y: d.v.y - dy });
        }}
        onPointerUp={() => setTimeout(() => (drag.current = null), 0)}
        onDoubleClick={() => !bare && zoom(0.7)}
        role="img" aria-label={`Isometric map of ${c.label}`}
      >
        <defs>
          <pattern id="iso-grid" width={C * U * 2} height={U} patternUnits="userSpaceOnUse">
            <path d={`M0,${U / 2} L${C * U},0 L${2 * C * U},${U / 2} L${C * U},${U} Z`} fill="none" stroke="var(--iso-grid)" strokeWidth={0.6} />
          </pattern>
        </defs>
        <rect x={bounds.x - bounds.w} y={bounds.y - bounds.h} width={bounds.w * 3} height={bounds.h * 3} fill="url(#iso-grid)" />
        {lineEls}
        {items.map((i) => i.el)}
        {labels}
        {calloutEl}
      </svg>
      {!bare && <div className="iso-tools">
        <button onClick={() => zoom(0.75)} aria-label="Zoom in">+</button>
        <button onClick={() => zoom(1.33)} aria-label="Zoom out">−</button>
        <button onClick={() => { stopFlight(); setView(bounds); }} aria-label="Fit">Fit</button>
      </div>}
    </div>
  );
}
