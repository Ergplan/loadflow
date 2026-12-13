import { useEffect, useRef, useState } from "react";
import type { Case } from "../api";
import { IsoMap, ISO_MAX_BUSES, isoNodeCount, type Callout, type Camera } from "./IsoMap";

type Props = {
  c: Case;
  /** bus idx -> voltage pu, to colour buses after a load flow */
  volts?: Record<string, number>;
  highlight?: (string | number)[];
  problems?: (string | number)[];
  newBus?: string | number | null;
  onPick?: (bus: string) => void;
  tall?: boolean;
  limits?: { vmin: number; vmax: number };
  /** type of the new plant or load, for its figure in the isometric view */
  newKind?: string;
  /** frame these buses, gliding there (null focus: the whole network) */
  camera?: Camera | null;
  /** the switched-off element: both ends of a line, or a generator's bus */
  outage?: (string | number)[] | null;
  /** buses being looked at right now */
  scan?: (string | number)[];
  callout?: Callout | null;
  /** hide the legend (the run view has its own) */
  noLegend?: boolean;
};

type View = "iso" | "diagram";

/** The network picture, as an isometric illustration (default for up to 250 substations) or a plain diagram. */
export function NetworkMap(props: Props) {
  const big = isoNodeCount(props.c) > ISO_MAX_BUSES;
  const [view, setView] = useState<View>(() => {
    try { return (localStorage.getItem("gf-mapview") as View) || "iso"; } catch { return "iso"; }
  });
  const v: View = big ? "diagram" : view;
  const pick = (x: View) => { setView(x); try { localStorage.setItem("gf-mapview", x); } catch { /* private mode */ } };
  return (
    <div>
      <div className="mapbar no-print">
        <div className="seg" role="group" aria-label="Map style">
          <button aria-pressed={v === "iso"} disabled={big} onClick={() => pick("iso")}>3D view</button>
          <button aria-pressed={v === "diagram"} onClick={() => pick("diagram")}>Diagram</button>
        </div>
        <span className="note" style={{ margin: 0 }}>{big ? `The 3D view is for networks up to ${ISO_MAX_BUSES} substations.` : v === "iso" ? "Drag to move · double-click or + to zoom" + (props.onPick ? " · click a substation to choose it" : "") : ""}</span>
      </div>
      {v === "iso" ? <IsoMap {...props} /> : <Diagram {...props} />}
      {!props.noLegend && <div className="legend">
        <span><i style={{ background: "var(--power)" }} />Voltage healthy</span>
        <span><i style={{ background: "var(--data)" }} />Too low</span>
        <span><i style={{ background: "var(--heat)" }} />Too high</span>
        <span><i style={{ background: "var(--red)" }} />Problem spot</span>
        <span><i style={{ background: "#9b87f5", borderRadius: 2 }} />New connection</span>
        {v === "iso"
          ? <span>Platforms are substations (bigger = higher voltage); pylons carry lines; boxes with fins are transformers</span>
          : <span>◆ has a generator · dashed = transformer</span>}
      </div>}
    </div>
  );
}

/** A simple auto-arranged picture of the network. Buses are circles (diamonds have
 *  generators); transformers are dashed; the new connection is a square. */
function Diagram({ c, volts, highlight = [], problems = [], newBus, onPick, tall, limits = { vmin: 0.95, vmax: 1.05 }, camera, outage, scan = [] }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const netRef = useRef<any>(null);
  const [ready, setReady] = useState(0);
  // camera, switched-off element and scanning marks, without rebuilding the picture
  const camKey = camera ? `${camera.key}|${(camera.focus || []).join(",")}` : "";
  useEffect(() => {
    const net = netRef.current;
    if (!net || !camera) return;
    const ids = (camera.focus || []).map(String).filter((id) => net.body.nodes[id]);
    const animation = { duration: 1000, easingFunction: "easeInOutCubic" };
    if (ids.length) net.fit({ nodes: ids, animation, maxZoomLevel: 1.6 }); else net.fit({ animation });
  }, [camKey, ready]);
  const markKey = `${(outage || []).join(",")}|${scan.join(",")}`;
  useEffect(() => {
    const net = netRef.current;
    if (!net) return;
    const red = getComputedStyle(document.documentElement).getPropertyValue("--red").trim();
    const acc = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
    const out = (outage || []).map(String);
    const edges = net.body.data.edges, nodes = net.body.data.nodes;
    edges.update(edges.get().map((e: any) => {
      const hit = out.length === 2 && ((e.from === out[0] && e.to === out[1]) || (e.from === out[1] && e.to === out[0]));
      return { id: e.id, color: hit ? { color: red } : e.baseColor, width: hit ? 4 : 1.4, dashes: hit ? [6, 5] : e.trafo };
    }));
    const sc = new Set(scan.map(String));
    nodes.update(nodes.get().map((n: any) => ({ id: n.id, borderWidth: sc.has(n.id) || (out.length === 1 && out[0] === n.id) ? 4 : n.baseBorder,
      color: { ...n.color, border: out.length === 1 && out[0] === n.id ? red : sc.has(n.id) ? acc : n.baseBorderColor } })));
  }, [markKey, ready]);
  useEffect(() => {
    let net: any;
    let alive = true;
    Promise.all([import("vis-network/standalone")]).then(([vis]: any[]) => {
      if (!alive || !ref.current) return;
      const css = getComputedStyle(document.documentElement);
      const col = (n: string) => css.getPropertyValue(n).trim();
      const hi = new Set(highlight.map(String));
      const bad = new Set(problems.map(String));
      const genBus = new Set(c.gens.map((g) => String(g.bus)));
      const nodes = c.buses.map((b) => {
        const id = String(b.idx);
        const v = volts?.[id];
        let bg = col("--line-2");
        if (v !== undefined) bg = v < limits.vmin ? col("--data") : v > limits.vmax ? col("--heat") : col("--power");
        if (bad.has(id)) bg = col("--red");
        const isNew = newBus != null && String(newBus) === id;
        const name = b.display || (b.name && b.name.trim() !== id ? b.name.trim() : `Bus ${id}`);
        return {
          id, label: `${name}${v !== undefined ? `\n${(v * 100).toFixed(1)}%` : ""}`,
          title: `${name} · ${b.Vn} kV${v !== undefined ? ` · ${(v * 100).toFixed(1)}% of normal` : ""}`,
          shape: isNew ? "box" : genBus.has(id) ? "diamond" : "dot",
          size: isNew ? 16 : hi.has(id) ? 16 : genBus.has(id) ? 12 : 9,
          color: { background: isNew ? "#9b87f5" : bg, border: hi.has(id) ? col("--ink") : col("--bg"), highlight: { background: bg, border: col("--ink") } },
          borderWidth: hi.has(id) ? 3 : 1, baseBorder: hi.has(id) ? 3 : 1, baseBorderColor: hi.has(id) ? col("--ink") : col("--bg"),
          font: { size: 12, face: "Inter Tight", color: col("--body"), vadjust: -2, multi: false },
        };
      });
      const edges = c.lines.map((l) => ({
        id: l.idx, from: String(l.bus1), to: String(l.bus2), dashes: l.trafo, trafo: l.trafo,
        color: { color: col("--mute") }, baseColor: { color: col("--mute") }, width: 1.4, title: `${l.name}${l.trafo ? " (transformer)" : ""}`,
      }));
      net = new vis.Network(ref.current, { nodes, edges }, {
        physics: { solver: "forceAtlas2Based", stabilization: { iterations: 250 }, forceAtlas2Based: { gravitationalConstant: -70, springLength: 95 } },
        interaction: { hover: true, tooltipDelay: 100 }, edges: { smooth: false },
      });
      net.once("stabilizationIterationsDone", () => { net.setOptions({ physics: false }); setReady((k) => k + 1); });
      netRef.current = net;
      if (onPick) net.on("click", (p: any) => { if (p.nodes.length) onPick(String(p.nodes[0])); });
    });
    return () => { alive = false; netRef.current = null; net?.destroy(); };
  }, [c, volts, highlight.join(","), problems.join(","), newBus]);
  return <div className={`net ${tall ? "tall" : ""}`} ref={ref} />;
}
