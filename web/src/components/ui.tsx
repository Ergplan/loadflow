import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { GLOSSARY } from "../content/glossary";

/** A dotted-underlined word that explains itself on hover, focus or tap. */
export function T({ k, children }: { k: keyof typeof GLOSSARY | string; children?: ReactNode }) {
  const term = GLOSSARY[k as string];
  const [open, setOpen] = useState(false);
  if (!term) return <>{children}</>;
  return (
    <span className="term" tabIndex={0} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={() => setOpen((v) => !v)}
      aria-label={`${term.name}: ${term.short}`}>
      {children ?? term.name}
      {open && (
        <span className="tip" role="tooltip">
          <b>{term.name}</b>
          {term.short}
          {term.long ? <> {term.long}</> : null}
          {term.learn ? <><br /><a href={`#/learn/${term.learn}`}>Learn more →</a></> : null}
        </span>
      )}
    </span>
  );
}

export const fmt = (v: unknown, d = 2) =>
  v === null || v === undefined || Number.isNaN(v as number) ? "–" : Number(v).toFixed(d);
export const pctOf = (v: number | null | undefined) => (v == null ? "–" : `${(v * 100).toFixed(0)}%`);
export const puWords = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(3)} pu (${pctOf(v)})`);

export type Col<R> = { k: keyof R & string; label: string; num?: number; cls?: (r: R) => string; fmt?: (v: any, r: R) => ReactNode };

/** Sortable table with CSV export. */
export function Table<R extends Record<string, any>>({ cols, rows, name }: { cols: Col<R>[]; rows: R[]; name: string }) {
  const [sort, setSort] = useState<{ k: string; dir: number } | null>(null);
  const data = useMemo(() => {
    if (!sort) return rows;
    return [...rows].sort((a, b) => {
      const x = a[sort.k], y = b[sort.k];
      if (x === y) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (x > y ? 1 : -1) * sort.dir;
    });
  }, [rows, sort]);
  const csv = () => {
    const q = (v: unknown) => { const s = String(v ?? ""); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const text = [cols.map((c) => q(c.label)).join(","), ...rows.map((r) => cols.map((c) => q(r[c.k])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = `${name}.csv`;
    a.click();
  };
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 10 }}>
        <span className="note" style={{ margin: 0 }}>{rows.length} rows<span className="no-print"> · click a heading to sort</span></span>
        <button className="btn no-print" onClick={csv} style={{ padding: "7px 12px" }}>Export CSV</button>
      </div>
      <div className="tablewrap">
        <table>
          <thead><tr>{cols.map((c) => (
            <th key={c.k} onClick={() => setSort((s) => ({ k: c.k, dir: s?.k === c.k ? -s.dir : 1 }))}>
              {c.label}{sort?.k === c.k ? (sort.dir > 0 ? " ▲" : " ▼") : ""}
            </th>))}</tr></thead>
          <tbody>{data.map((r, i) => (
            <tr key={i}>{cols.map((c) => (
              <td key={c.k} className={`${c.num !== undefined ? "num" : ""} ${c.cls ? c.cls(r) : ""}`}>
                {c.fmt ? c.fmt(r[c.k], r) : c.num !== undefined ? fmt(r[c.k], c.num) : String(r[c.k] ?? "–")}
              </td>))}</tr>))}</tbody>
        </table>
      </div>
    </div>
  );
}

/** Plotly chart loaded on demand (it is large). */
export function Plot({ data, layout, height = 340 }: { data: any[]; layout?: any; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let alive = true;
    import("plotly.js-dist-min").then((Plotly: any) => {
      if (!alive || !ref.current) return;
      const css = getComputedStyle(document.documentElement);
      const ink = css.getPropertyValue("--body").trim() || "#ccc";
      const grid = css.getPropertyValue("--line").trim() || "#333";
      (Plotly.default || Plotly).newPlot(ref.current, data, {
        margin: { l: 56, r: 12, t: 10, b: 40 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
        font: { family: "Inter Tight, sans-serif", size: 11, color: ink },
        xaxis: { gridcolor: grid, zerolinecolor: grid, title: { text: "Time (s)" } },
        yaxis: { gridcolor: grid, zerolinecolor: grid },
        legend: { orientation: "h", y: -0.22, font: { size: 10 } }, hovermode: "x unified",
        colorway: ["#3dd68c", "#5b8def", "#f2994a", "#c9a43a", "#9b87f5", "#3ec9d6", "#e0604a", "#a19f9a"],
        ...layout,
      }, { displaylogo: false, responsive: true });
    });
    return () => { alive = false; };
  }, [data, layout]);
  return <div className="plot" ref={ref} style={{ height }} />;
}

export function Busy({ msg }: { msg: string | null }) {
  if (!msg) return null;
  return <div className="busy"><div>{msg}</div></div>;
}
