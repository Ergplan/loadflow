import { useEffect } from "react";

// Printing turns the page into a report: light colours, every detail section open, no navigation.
export function usePrintMode() {
  useEffect(() => {
    let theme = "";
    let opened: HTMLDetailsElement[] = [];
    const before = () => {
      theme = document.documentElement.dataset.theme || "";
      document.documentElement.dataset.theme = "light";
      opened = [...document.querySelectorAll<HTMLDetailsElement>("details.more:not([open])")];
      opened.forEach((d) => (d.open = true));
      window.dispatchEvent(new Event("resize")); // let charts redraw for the page width
    };
    const after = () => {
      if (theme) document.documentElement.dataset.theme = theme;
      opened.forEach((d) => (d.open = false));
      opened = [];
    };
    window.addEventListener("beforeprint", before);
    window.addEventListener("afterprint", after);
    return () => { window.removeEventListener("beforeprint", before); window.removeEventListener("afterprint", after); };
  }, []);
}

export function ReportHead({ kind, items, refId }: { kind: string; items: [string, string][]; refId?: string }) {
  const now = new Date();
  return (
    <div className="print-only report-head">
      <div className="rh-top">
        <b>GridFold AI</b><span>by jouleWise · grid connection pre-study</span>
      </div>
      <h1>{kind}</h1>
      <div className="rh-grid">
        {items.map(([k, v]) => <div key={k}><span>{k}</span>{v}</div>)}
        <div><span>Prepared</span>{now.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}</div>
        {refId && <div><span>Reference</span>{refId}</div>}
      </div>
    </div>
  );
}

export function ReportMethods({ ranking }: { ranking?: boolean }) {
  return (
    <section className="section print-only">
      <div className="wrap">
        <p className="eyebrow">/ How this was checked</p>
        <ul className="try">
          <li>Load flow: full AC Newton–Raphson load flow (ANDES), with generator reactive-power limits enforced.</li>
          {!ranking && <li>N-1: each line, transformer and generator within three substations of the connection point is switched off in turn, with and without the new connection; results are compared with the case without it.</li>}
          {!ranking && <li>Stability: RMS simulation of a three-phase fault at the connection point, cleared in 0.1 s; inverter plants use the WECC generic models (REGCA1, REECA1, REPCA1).</li>}
          <li>Grid strength: maximum three-phase short-circuit level by the IEC 60909 equivalent voltage source (c = 1.1), machines at subtransient reactance; SCR = short-circuit level ÷ plant MW.</li>
          {ranking && <li>Ranking: each substation is tried with the same plant or load at normal and light load; the largest size that adds no new limit violation is found by bisection. Outages and stability are not run for every substation.</li>}
        </ul>
        <p className="note">This is a pre-study for screening and planning. The formal connectivity study for CTU, Grid-India or a state utility is still done in PSS/E on the utility's latest case.</p>
      </div>
    </section>
  );
}
