import { useEffect, useState } from "react";
import { DEMOS, type Case } from "../api";
import { IsoMap } from "../components/IsoMap";
import type { EngineState } from "../App";
import { T } from "../components/ui";
import { LEARN } from "../content/learn";

const QUESTIONS = [
  { href: "#/check/plant", n: "01", title: "Can a new solar, wind or battery plant connect here?",
    text: "Pick a point on the grid and a plant size. We check voltages, overloads, outages nearby and stability after a fault.",
    meta: "About 5 questions · results in under a minute" },
  { href: "#/check/load", n: "02", title: "Can a new factory or data centre connect here?",
    text: "Check whether the grid can supply a new load without voltages sagging or lines overheating, even if a nearby line trips.",
    meta: "About 5 questions · results in under a minute" },
  { href: "#/check/plant?size=1", n: "03", title: "How big a plant can this point take?",
    text: "Start with a large size; if it fails, the answer tells you the largest size that passes normal running.",
    meta: "Same questions · we search the size for you" },
  { href: "#/check/where", n: "04", title: "Where is the best place to connect?",
    text: "Give the plant or load and its size. We try it at the strongest substations and rank them by how much each can take.",
    meta: "About 4 questions · compares up to 40 substations" },
  { href: "#/studio", n: "05", title: "Open the Studio",
    text: "The engineer's workspace: single-line diagram with flows, editable spreadsheets, solution options, bus reports, N-1, short circuit and dynamics.",
    meta: "For engineers · PSS/E-style screens" },
  { href: "#/studio", n: "06", title: "What happens if a line or generator trips?",
    text: "Run an N-1 scan in the Studio: every branch and machine switched off in turn, with the worst cases first.",
    meta: "For engineers · upload your own PSS/E file" },
];

export function Home({ engine }: { engine: EngineState }) {
  const [grid, setGrid] = useState<Case | null>(null);
  useEffect(() => { fetch("/demo/practice-case.json").then((r) => r.json()).then(setGrid).catch(() => setGrid(null)); }, []);
  return (
    <>
      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ GridFold AI <i>· grid connection pre-studies</i></p>
          <h1>Will the grid <span className="g">take it?</span></h1>
          <p className="lede">
            Ask a plain question about connecting a plant or a load to the grid. GridFold AI runs the same checks an engineer
            would (<T k="loadflow">load flow</T>, <T k="n1">N-1</T> outages and <T k="stability">stability</T> after a <T k="fault">fault</T>) and
            explains the answer in plain English.
          </p>
          {engine === "offline" && (
            <div className="banner">
              <b>The calculation engine is offline right now.</b> You can still read the example answers below and the
              Grid basics pages. New checks will run when the engine is back.
            </div>
          )}
          {grid && (
            <figure className="hero-grid">
              <IsoMap c={grid} bare />
              <figcaption className="note">The practice grid: 14 substations, five power stations and the towns they supply. Every check can be tried on it.</figcaption>
            </figure>
          )}
        </div>
      </section>

      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ What do you want to find out?</p>
          <div className="grid g-2">
            {QUESTIONS.map((q) => (
              <a key={q.n + q.title} className="card" href={q.href}>
                <span className="num">{q.n}</span>
                <h3 style={{ marginTop: 10 }}>{q.title}</h3>
                <p>{q.text}</p>
                <p className="meta">{q.meta}</p>
                <p className="go">Start →</p>
              </a>
            ))}
            <a className="card" href="#/learn">
              <span className="num">?</span>
              <h3 style={{ marginTop: 10 }}>New to grid studies?</h3>
              <p>Ten two-minute pages: what a bus is, why voltage has limits, what N-1 means, and how to read an answer.</p>
              <p className="go">Grid basics →</p>
            </a>
          </div>
        </div>
      </section>

      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ Example answers <i>· on the practice grid</i></p>
          <p className="body" style={{ maxWidth: "70ch" }}>
            The practice grid is a small 14-substation network (the IEEE 14-bus test system) with friendly names. These are real
            results from the engine, saved so you can see what an answer looks like.
          </p>
          <div className="grid g-3" style={{ marginTop: 20 }}>
            {DEMOS.map((d) => (
              <a key={d.id} className="card" href={`#/example/${d.id}`}>
                <h3>{d.title}</h3>
                <p className="go">See the answer →</p>
              </a>
            ))}
          </div>
        </div>
      </section>

      <section className="section">
        <div className="wrap">
          <p className="eyebrow">/ Grid basics</p>
          <div className="grid g-3">
            {LEARN.slice(0, 6).map((l, i) => (
              <a key={l.slug} className="card" href={`#/learn/${l.slug}`}>
                <span className="num">{String(i + 1).padStart(2, "0")} · {l.minutes} min</span>
                <h3 style={{ marginTop: 10 }}>{l.title}</h3>
              </a>
            ))}
          </div>
        </div>
      </section>
    </>
  );
}
