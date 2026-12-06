import { useEffect, useState } from "react";
import { usePrintMode } from "./components/report";
import { health } from "./api";
import { Home } from "./pages/Home";
import { Check } from "./pages/Check";
import { Answer } from "./pages/Answer";
import { Learn } from "./pages/Learn";
import { Studio } from "./pages/Studio";

export type Route = { page: string; arg?: string; query: URLSearchParams };

function parse(): Route {
  const h = location.hash.replace(/^#/, "") || "/";
  const [path, q] = h.split("?");
  const parts = path.split("/").filter(Boolean);
  return { page: parts[0] || "home", arg: parts.slice(1).join("/") || undefined, query: new URLSearchParams(q || "") };
}

export function go(hash: string) {
  location.hash = hash;
  window.scrollTo(0, 0);
}

export type EngineState = "checking" | "online" | "offline";

export default function App() {
  const [route, setRoute] = useState<Route>(parse());
  usePrintMode();
  const [engine, setEngine] = useState<EngineState>("checking");
  const [theme, setTheme] = useState<string>(() => localStorage.getItem("gf-theme") || "dark");

  useEffect(() => {
    const on = () => setRoute(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("gf-theme", theme); } catch { /* private mode */ }
  }, [theme]);
  useEffect(() => {
    let alive = true;
    const ping = () => health().then(() => alive && setEngine("online")).catch(() => alive && setEngine("offline"));
    ping();
    const t = setInterval(ping, 30_000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const cur = (p: string) => (route.page === p ? "page" : undefined);
  let page;
  switch (route.page) {
    case "check": page = <Check route={route} engine={engine} />; break;
    case "answer": page = <Answer route={route} engine={engine} />; break;
    case "example": page = <Answer route={route} engine={engine} example />; break;
    case "learn": page = <Learn slug={route.arg} />; break;
    case "expert": case "studio": page = <Studio engine={engine} />; break;
    default: page = <Home engine={engine} />;
  }

  return (
    <>
      <header className="hdr">
        <div className="hdr-in">
          <a className="brand" href="#/" aria-label="GridFold AI home">
            <span className="gf">Grid<b>Fold</b> AI</span>
            <span className="by">by <span className="j">joule</span>Wise</span>
          </a>
          <nav className="nav" aria-label="Primary">
            <a href="#/" aria-current={cur("home")}>Ask a question</a>
            <a href="#/learn" aria-current={cur("learn")} className="opt">Grid basics</a>
            <a href="#/studio" aria-current={route.page === "studio" || route.page === "expert" ? "page" : undefined}>Studio</a>
            <span className="status" title="The calculation engine runs on jouleWise's own server">
              <span className={`dot ${engine === "online" ? "on" : engine === "offline" ? "off" : ""}`} />
              {engine === "online" ? "Engine on" : engine === "offline" ? "Engine off" : "…"}
            </span>
            <button className="theme" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Switch light or dark">
              {theme === "dark" ? "Light" : "Dark"}
            </button>
          </nav>
        </div>
      </header>
      <main>{page}</main>
      {route.page !== "studio" && route.page !== "expert" && <footer className="ftr">
        <div className="ftr-in">
          <span>GridFold AI · grid connection pre-studies · a <span style={{ color: "var(--gold)" }}>joule</span>Wise tool</span>
          <span>Pre-study results. Formal connectivity studies are still done in PSS/E.</span>
        </div>
      </footer>}
    </>
  );
}
