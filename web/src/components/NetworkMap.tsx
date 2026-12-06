import { useEffect, useRef } from "react";
import type { Case } from "../api";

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
};

/** A simple auto-arranged picture of the network. Buses are circles (diamonds have
 *  generators); transformers are dashed; the new connection is a square. */
export function NetworkMap({ c, volts, highlight = [], problems = [], newBus, onPick, tall, limits = { vmin: 0.95, vmax: 1.05 } }: Props) {
  const ref = useRef<HTMLDivElement>(null);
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
          borderWidth: hi.has(id) ? 3 : 1,
          font: { size: 12, face: "Inter Tight", color: col("--body"), vadjust: -2, multi: false },
        };
      });
      const edges = c.lines.map((l) => ({
        id: l.idx, from: String(l.bus1), to: String(l.bus2), dashes: l.trafo,
        color: { color: col("--mute") }, width: 1.4, title: `${l.name}${l.trafo ? " (transformer)" : ""}`,
      }));
      net = new vis.Network(ref.current, { nodes, edges }, {
        physics: { solver: "forceAtlas2Based", stabilization: { iterations: 250 }, forceAtlas2Based: { gravitationalConstant: -70, springLength: 95 } },
        interaction: { hover: true, tooltipDelay: 100 }, edges: { smooth: false },
      });
      net.once("stabilizationIterationsDone", () => net.setOptions({ physics: false }));
      if (onPick) net.on("click", (p: any) => { if (p.nodes.length) onPick(String(p.nodes[0])); });
    });
    return () => { alive = false; net?.destroy(); };
  }, [c, volts, highlight.join(","), problems.join(","), newBus]);
  return (
    <div>
      <div className={`net ${tall ? "tall" : ""}`} ref={ref} />
      <div className="legend">
        <span><i style={{ background: "var(--power)" }} />Voltage healthy</span>
        <span><i style={{ background: "var(--data)" }} />Too low</span>
        <span><i style={{ background: "var(--heat)" }} />Too high</span>
        <span><i style={{ background: "var(--red)" }} />Problem spot</span>
        <span><i style={{ background: "#9b87f5", borderRadius: 2 }} />New connection</span>
        <span>◆ has a generator · dashed = transformer</span>
      </div>
    </div>
  );
}
