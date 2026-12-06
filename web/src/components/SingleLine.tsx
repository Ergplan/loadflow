import { useEffect, useMemo, useRef, useState, type ReactElement } from "react";
import { layout } from "./IsoMap";

/*
 * 2D single-line diagram. Buses are horizontal busbars on a grid, branches run
 * as orthogonal lines between them, transformers are two linked circles,
 * machines a circle with a sine, loads an arrow, shunts a capacitor. After a
 * load flow each branch end shows P and Q (or MVA and loading) with an arrow in
 * the direction of active power, and each bus its voltage and angle.
 */

export type Tables = {
  label: string; mva: number; freq: number;
  buses: any[]; loads: any[]; machines: any[]; branches: any[]; shunts: any[]; areas: any[];
  has_dynamics: boolean; topology_notes: string[];
};

type Props = {
  t: Tables;
  lf?: any | null;
  selected?: string | null;
  onSelect?: (bus: string) => void;
  focus?: { bus: string; depth: number } | null;
  onFocus?: (bus: string) => void;
  ann?: "pq" | "mva" | "none";
  vmode?: "pu" | "kv";
  limits?: { vmin: number; vmax: number };
  height?: number;
};

const CW = 300, CH = 190, SLOT = 26;

export function SingleLine({ t, lf, selected, onSelect, focus, onFocus, ann = "pq", vmode = "pu", limits = { vmin: 0.95, vmax: 1.05 }, height = 620 }: Props) {
  // ---------------------------------------------------------------- which buses
  const shown = useMemo(() => {
    const all = t.buses.map((b) => String(b.idx));
    if (!focus) return new Set(all);
    const adj: Record<string, string[]> = {};
    for (const br of t.branches) {
      const a = String(br.bus1), b = String(br.bus2);
      (adj[a] ||= []).push(b); (adj[b] ||= []).push(a);
    }
    const seen = new Set([focus.bus]);
    let front = [focus.bus];
    for (let d = 0; d < focus.depth; d++) {
      const nxt: string[] = [];
      for (const x of front) for (const y of adj[x] || []) if (!seen.has(y)) { seen.add(y); nxt.push(y); }
      front = nxt;
    }
    // a 3-winding midpoint pulls in its other windings, so the transformer is drawn whole
    for (const x of [...seen]) {
      if (isStar(t.buses.find((b) => String(b.idx) === x))) for (const y of adj[x] || []) seen.add(y);
    }
    return seen;
  }, [t, focus?.bus, focus?.depth]);

  // ---------------------------------------------------------------- geometry
  const geo = useMemo(() => {
    const ids = [...shown];
    const busById = Object.fromEntries(t.buses.map((b) => [String(b.idx), b]));
    const inner = t.branches.filter((br) => shown.has(String(br.bus1)) && shown.has(String(br.bus2)));
    const pos = layout(ids, inner.map((br) => [String(br.bus1), String(br.bus2)] as [string, string]));
    // snap to a grid, strongest-connected buses first
    const deg: Record<string, number> = {};
    inner.forEach((br) => { deg[br.bus1] = (deg[br.bus1] || 0) + 1; deg[br.bus2] = (deg[br.bus2] || 0) + 1; });
    const taken = new Set<string>();
    const cell: Record<string, [number, number]> = {};
    for (const id of [...ids].sort((a, b) => (deg[b] || 0) - (deg[a] || 0))) {
      const [x, y] = pos[id];
      const gx = Math.round(x / 3.6), gy = Math.round(y / 3.6);
      let best: [number, number] = [gx, gy];
      outer: for (let r = 0; r < 40; r++) {
        for (let dx = -r; dx <= r; dx++) for (let dy = -r; dy <= r; dy++) {
          if (Math.max(Math.abs(dx), Math.abs(dy)) !== r) continue;
          const k = `${gx + dx},${gy + dy}`;
          if (!taken.has(k)) { best = [gx + dx, gy + dy]; break outer; }
        }
      }
      taken.add(`${best[0]},${best[1]}`);
      cell[id] = best;
    }
    // close up empty grid columns and rows
    const xsU = [...new Set(ids.map((id) => cell[id][0]))].sort((a, b) => a - b);
    const ysU = [...new Set(ids.map((id) => cell[id][1]))].sort((a, b) => a - b);
    const P: Record<string, { x: number; y: number }> = {};
    for (const id of ids) P[id] = { x: xsU.indexOf(cell[id][0]) * CW, y: ysU.indexOf(cell[id][1]) * CH };

    // equipment per bus
    const eq: Record<string, { kind: string; id: string; on: boolean }[]> = {};
    for (const m of t.machines) if (shown.has(String(m.bus))) (eq[m.bus] ||= []).push({ kind: m.p_mw < -20 ? "hvdc" : "gen", id: String(m.idx), on: !!m.u });
    for (const l of t.loads) if (shown.has(String(l.bus)) && (Math.abs(l.p_mw) > 0.01 || Math.abs(l.q_mvar) > 0.01)) (eq[l.bus] ||= []).push({ kind: "load", id: String(l.idx), on: !!l.u });
    for (const s of t.shunts) if (shown.has(String(s.bus))) (eq[s.bus] ||= []).push({ kind: "shunt", id: String(s.idx), on: !!s.u });

    // branch ends: top if the other bus is above, else bottom; sorted by the other bus's x
    type End = { br: any; other: string; side: "top" | "bot"; x?: number; y?: number; stub?: boolean };
    const ends: Record<string, End[]> = {};
    const stubs: any[] = [];
    for (const br of t.branches) {
      const a = String(br.bus1), b = String(br.bus2);
      const ia = shown.has(a), ib = shown.has(b);
      if (!ia && !ib) continue;
      if (ia && ib) {
        const pa = P[a], pb = P[b];
        const sideA = pb.y < pa.y ? "top" : pb.y > pa.y ? "bot" : "top";
        const sideB = pa.y < pb.y ? "top" : pa.y > pb.y ? "bot" : "top";
        (ends[a] ||= []).push({ br, other: b, side: sideA });
        (ends[b] ||= []).push({ br, other: a, side: sideB });
      } else {
        const here = ia ? a : b, there = ia ? b : a;
        const e: End = { br, other: there, side: "top", stub: true };
        (ends[here] ||= []).push(e);
        stubs.push({ e, here, there });
      }
    }
    const bar: Record<string, { x0: number; x1: number; y: number }> = {};
    for (const id of ids) {
      const list = ends[id] || [];
      const top = list.filter((e) => e.side === "top").sort((p, q) => (P[p.other]?.x ?? 1e9) - (P[q.other]?.x ?? 1e9));
      const bot = list.filter((e) => e.side === "bot").sort((p, q) => (P[p.other]?.x ?? 1e9) - (P[q.other]?.x ?? 1e9));
      const nEq = (eq[id] || []).length;
      const slots = Math.max(top.length, bot.length + nEq, 2);
      const star = isStar(geo_busById(t, id));
      const LBL = star ? 0 : 92;              // left part of the top edge is kept for the bus name and voltage
      const w = star ? 24 : Math.min(CW - 30, Math.max(150, slots * SLOT + 20, top.length * 42 + LBL + 10));
      const { x, y } = P[id];
      bar[id] = { x0: x - w / 2, x1: x + w / 2, y };
      const place = (arr: End[], sideY: number, n: number, left = 0) => arr.forEach((e, i) => {
        e.x = x - w / 2 + 10 + left + ((i + 0.5) * (w - 20 - left)) / Math.max(n, 1);
        e.y = sideY;
      });
      place(top, y, Math.max(top.length, 1), LBL);
      place(bot, y, Math.max(bot.length + nEq, 1));
    }
    return { P, bar, ends, eq, stubs, busById };
  }, [t, shown]);

  // ---------------------------------------------------------------- results lookup
  const res = useMemo(() => {
    const bv: Record<string, any> = {}, br: Record<string, any> = {}, gq: Record<string, any> = {};
    lf?.buses?.forEach((b: any) => (bv[String(b.idx)] = b));
    lf?.branches?.forEach((b: any) => (br[String(b.idx)] = b));
    lf?.gens?.forEach((g: any) => (gq[String(g.idx)] = g));
    return { bv, br, gq };
  }, [lf]);

  // ---------------------------------------------------------------- view box
  const bounds = useMemo(() => {
    const xs = Object.values(geo.bar).flatMap((b) => [b.x0, b.x1]);
    const ys = Object.values(geo.bar).map((b) => b.y);
    if (!xs.length) return { x: 0, y: 0, w: 100, h: 100 };
    const m = 120;
    return { x: Math.min(...xs) - m, y: Math.min(...ys) - m, w: Math.max(...xs) - Math.min(...xs) + 2 * m, h: Math.max(...ys) - Math.min(...ys) + 2 * m };
  }, [geo]);
  const [view, setView] = useState(bounds);
  useEffect(() => setView(bounds), [bounds]);
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ cx: number; cy: number; s: number; v: typeof view; moved: boolean } | null>(null);
  const zoom = (f: number, cx?: number, cy?: number) => setView((v) => {
    const px = cx ?? v.x + v.w / 2, py = cy ?? v.y + v.h / 2;
    return { x: px - (px - v.x) * f, y: py - (py - v.y) * f, w: v.w * f, h: v.h * f };
  });
  // centre on the selected bus when it changes from outside (search, tables)
  useEffect(() => {
    if (!selected || !geo.P[selected]) return;
    const p = geo.P[selected];
    setView((v) => (p.x > v.x && p.x < v.x + v.w && p.y > v.y && p.y < v.y + v.h ? v : { ...v, x: p.x - v.w / 2, y: p.y - v.h / 2 }));
  }, [selected]);

  const toSvg = (cx: number, cy: number) => {
    const r = svgRef.current!.getBoundingClientRect();
    const s = Math.max(view.w / r.width, view.h / r.height);
    const ox = view.x + (view.w - r.width * s) / 2, oy = view.y + (view.h - r.height * s) / 2;
    return { x: ox + (cx - r.left) * s, y: oy + (cy - r.top) * s };
  };

  // ---------------------------------------------------------------- drawing
  const vcol = (id: string) => {
    const v = res.bv[id]?.v;
    if (v === undefined) return "var(--ink)";
    if (v < 0.3) return "var(--mute)";
    return v < limits.vmin ? "var(--data)" : v > limits.vmax ? "var(--heat)" : "var(--power)";
  };
  const lcol = (br: any) => {
    const r = res.br[String(br.idx)];
    if (!br.u) return "var(--mute)";
    const ld = r?.loading;
    return ld == null ? "var(--body)" : ld > 100 ? "var(--red)" : ld > 80 ? "var(--heat)" : "var(--body)";
  };
  const els: ReactElement[] = [];
  const texts: ReactElement[] = [];
  const done = new Set<string>();
  let lane = 0;
  for (const id of Object.keys(geo.ends)) {
    for (const e of geo.ends[id]) {
      if (e.stub) continue;
      const key = String(e.br.idx);
      if (done.has(key)) continue;
      done.add(key);
      const a = String(e.br.bus1), b = String(e.br.bus2);
      const ea = geo.ends[a].find((x) => String(x.br.idx) === key)!, eb = geo.ends[b].find((x) => String(x.br.idx) === key)!;
      const x1 = ea.x!, y1 = ea.y!, x2 = eb.x!, y2 = eb.y!;
      const lanes = ((lane++ % 7) - 3) * 7;
      let ym: number;
      if (Math.abs(y1 - y2) < 1) ym = y1 - CH * 0.42 + lanes;
      else ym = (y1 + y2) / 2 + lanes;
      const d = `M${x1},${y1} V${ym} H${x2} V${y2}`;
      const col = lcol(e.br);
      const r = res.br[key];
      els.push(<path key={`b${key}`} d={d} fill="none" stroke={col} strokeWidth={e.br.trafo ? 1.4 : 1.6} strokeDasharray={e.br.u ? undefined : "5 4"}><title>{`${e.br.trafo ? "Transformer" : "Line"} ${e.br.name}: ${a} – ${b}${r ? ` · ${fmt1(r.p1)} MW, ${fmt1(r.q1)} Mvar${r.loading != null ? ` · ${r.loading.toFixed(0)}%` : ""}` : ""}`}</title></path>);
      const toStar = isStar(geo.busById[a]) || isStar(geo.busById[b]);
      if (e.br.trafo && !toStar) {
        const mx = (x1 + x2) / 2, my = ym;
        const horiz = Math.abs(x1 - x2) > 30;
        els.push(<g key={`x${key}`} fill="var(--bg-soft)" stroke={col} strokeWidth={1.4}>
          <circle cx={horiz ? mx - 5 : mx} cy={horiz ? my : my - 5} r={8} />
          <circle cx={horiz ? mx + 5 : mx} cy={horiz ? my : my + 5} r={8} />
        </g>);
      }
      if (r && ann !== "none" && e.br.u) {
        if (ann === "pq") {
          for (const [ex, ey, p, q, sgn] of [[x1, y1, r.p1, r.q1, ym < y1 ? -1 : 1], [x2, y2, r.p2, r.q2, ym < y2 ? -1 : 1]] as [number, number, number, number, number][]) {
            const ty = ey + sgn * (sgn < 0 ? 34 : 24);
            texts.push(<g key={`f${key}-${ex}`} className="sl-flow">
              <text x={ex + 4} y={ty} fill="var(--power)">{fmt1(p)}</text>
              <text x={ex + 4} y={ty + 12} fill="var(--data)">{fmt1(q)}</text>
            </g>);
            if (p > 0.05) {      // arrow: active power leaves this end
              const ay = ey + sgn * 9;
              els.push(<path key={`a${key}-${ex}`} d={`M${ex - 4},${ay - sgn * 3} L${ex + 4},${ay - sgn * 3} L${ex},${ay + sgn * 4} Z`} fill="var(--power)" />);
            }
          }
        } else if (r.s_mva != null) {
          const mx = (x1 + x2) / 2;
          texts.push(<text key={`m${key}`} className="sl-flow" x={mx + 12} y={ym - 4} fill={col}>{`${fmt1(r.s_mva)} MVA${r.loading != null ? ` · ${r.loading.toFixed(0)}%` : ""}`}</text>);
        }
      }
    }
  }
  // stubs to buses outside the focus
  const stubN: Record<string, number> = {};
  for (const s of geo.stubs) {
    const { e, here, there } = s;
    const x = e.x!, y = e.y!;
    const ob = geo.busById[there];
    const k = (stubN[here] = (stubN[here] || 0) + 1);
    const h = 40 + ((k - 1) % 3) * 16;     // stagger so neighbouring labels don't overlap
    els.push(<path key={`s${e.br.idx}`} d={`M${x},${y} V${y - h}`} stroke={lcol(e.br)} strokeWidth={1.4} strokeDasharray="2 3" fill="none" />);
    texts.push(<text key={`st${e.br.idx}`} className="sl-stub" x={x} y={y - h - 5} textAnchor="middle" onClick={() => onFocus?.(there)}>{`→${there}`}<title>{`To ${ob ? busLabel(ob) : there} (outside this view). Click to open the diagram around it.`}</title></text>);
  }
  // buses and their equipment
  for (const id of Object.keys(geo.bar)) {
    const b = geo.bar[id];
    const bus = geo.busById[id];
    if (isStar(bus)) {       // midpoint of a 3-winding transformer: draw the transformer itself
      const cx = (b.x0 + b.x1) / 2;
      els.push(<g key={`st3${id}`} fill="var(--bg-soft)" stroke="var(--body)" strokeWidth={1.4}>
        <circle cx={cx - 6} cy={b.y + 3} r={8} /><circle cx={cx + 6} cy={b.y + 3} r={8} /><circle cx={cx} cy={b.y - 7} r={8} />
        <title>{`3-winding transformer (${bus.name})`}</title>
      </g>);
      continue;
    }
    const col = vcol(id);
    const isSel = selected === id;
    const r = res.bv[id];
    els.push(<g key={`bus${id}`} className="sl-bus" onClick={() => { if (!drag.current?.moved) onSelect?.(id); }} onDoubleClick={(ev) => { ev.stopPropagation(); onFocus?.(id); }}>
      {isSel && <rect x={b.x0 - 8} y={b.y - 12} width={b.x1 - b.x0 + 16} height={24} fill="none" stroke="var(--ink)" strokeDasharray="4 3" />}
      <line x1={b.x0} y1={b.y} x2={b.x1} y2={b.y} stroke={col} strokeWidth={6} strokeLinecap="square" />
      <rect x={b.x0} y={b.y - 10} width={b.x1 - b.x0} height={20} fill="transparent" />
      <title>{`${busLabel(bus)} · ${bus?.Vn} kV${r ? ` · ${r.v.toFixed(4)} pu, ${r.angle.toFixed(2)}°` : ""}`}</title>
    </g>);
    texts.push(<text key={`bn${id}`} className="sl-name" x={b.x0} y={b.y - 21}>{busLabel(bus)}</text>);
    texts.push(<text key={`bv${id}`} className="sl-volt" x={b.x0} y={b.y - 9} fill={col}>
      {r ? (vmode === "pu" ? `${r.v.toFixed(3)}  ${r.angle.toFixed(1)}°` : `${r.kv.toFixed(1)} kV  ${r.angle.toFixed(1)}°`) : `${bus?.Vn} kV`}
    </text>);
    // equipment on the right part of the underside
    const list = geo.eq[id] || [];
    const used = (geo.ends[id] || []).filter((e) => e.side === "bot").length;
    const n = used + list.length;
    const w = b.x1 - b.x0;
    list.forEach((q, i) => {
      const x = b.x0 + 10 + ((used + i + 0.5) * (w - 20)) / Math.max(n, 1);
      const y = b.y;
      const c = q.on ? "var(--body)" : "var(--mute)";
      els.push(<line key={`eq${id}-${i}`} x1={x} y1={y} x2={x} y2={y + 26} stroke={c} strokeWidth={1.3} />);
      if (q.kind === "gen" || q.kind === "hvdc") {
        els.push(<g key={`g${id}-${i}`} stroke={q.kind === "hvdc" ? "var(--data)" : "var(--power)"} fill="var(--bg-soft)" strokeWidth={1.4}>
          <circle cx={x} cy={y + 37} r={11} />
          {q.kind === "gen" ? <path d={`M${x - 6},${y + 37} q3,-6 6,0 t6,0`} fill="none" /> : <text x={x} y={y + 41} textAnchor="middle" className="sl-tiny" stroke="none" fill="var(--data)">DC</text>}
          <title>{`${q.kind === "hvdc" ? "HVDC (modelled as negative generation)" : "Machine"} ${q.id}`}</title>
        </g>);
        const g = res.gq[q.id];
        if (g && ann !== "none") texts.push(<g key={`gq${id}-${i}`} className="sl-flow"><text x={x + 14} y={y + 34} fill="var(--power)">{fmt1(g.p_mw)}</text><text x={x + 14} y={y + 44} fill="var(--data)">{fmt1(g.q_mvar)}</text></g>);
      } else if (q.kind === "load") {
        els.push(<path key={`l${id}-${i}`} d={`M${x - 7},${y + 26} L${x + 7},${y + 26} L${x},${y + 38} Z`} fill={c}><title>{`Load ${q.id}`}</title></path>);
      } else {
        els.push(<g key={`sh${id}-${i}`} stroke={c} strokeWidth={1.6}><line x1={x - 8} y1={y + 26} x2={x + 8} y2={y + 26} /><line x1={x - 8} y1={y + 31} x2={x + 8} y2={y + 31} /><line x1={x} y1={y + 31} x2={x} y2={y + 38} /><line x1={x - 5} y1={y + 38} x2={x + 5} y2={y + 38} /><title>{`Shunt ${q.id}`}</title></g>);
      }
    });
  }

  return (
    <div className="sl" style={{ height }}>
      <svg
        ref={svgRef} viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`} preserveAspectRatio="xMidYMid meet"
        onPointerDown={(e) => {
          const r = svgRef.current!.getBoundingClientRect();
          drag.current = { cx: e.clientX, cy: e.clientY, s: Math.max(view.w / r.width, view.h / r.height), v: view, moved: false };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d || e.buttons !== 1) return;
          const dx = e.clientX - d.cx, dy = e.clientY - d.cy;
          if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true;
          if (d.moved) setView({ ...d.v, x: d.v.x - dx * d.s, y: d.v.y - dy * d.s });
        }}
        onPointerUp={() => setTimeout(() => (drag.current = null), 0)}
        onWheel={(e) => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); const p = toSvg(e.clientX, e.clientY); zoom(e.deltaY > 0 ? 1.15 : 0.87, p.x, p.y); }}
        role="img" aria-label={`Single-line diagram of ${t.label}`}
      >
        {els}
        {texts}
      </svg>
      <div className="iso-tools">
        <button onClick={() => zoom(0.75)} aria-label="Zoom in">+</button>
        <button onClick={() => zoom(1.33)} aria-label="Zoom out">−</button>
        <button onClick={() => setView(bounds)} aria-label="Fit">Fit</button>
      </div>
    </div>
  );
}

function geo_busById(t: Tables, id: string) {
  return t.buses.find((b) => String(b.idx) === id);
}

export function isStar(b: any) {
  return !!b && (b.star || /^\d+_\d+_\d+$/.test(String(b.name || "").trim()));
}

export function busLabel(b: any) {
  if (!b) return "?";
  if (isStar(b)) return `${b.idx} (3-wdg star)`;
  const n = String(b.name || "").trim();
  return `${b.idx}${n && n !== String(b.idx) ? ` ${n}` : ""}`;
}

const fmt1 = (v: any) => (v == null || !Number.isFinite(+v) ? "–" : (+v).toFixed(1));
