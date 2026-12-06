"""
The Studio's study agent.

A typed request ("run N-1 around Islington and tell me the five worst outages")
goes to Claude through the Anthropic API with the engine's studies as tools.
The model plans, calls tools one at a time (each runs in a worker process),
reads compact results and answers in plain English. Every step is recorded so
the Studio can show it live, and each tool's full result is returned as an
"artifact" the Studio opens in the matching view.

Needs ANTHROPIC_API_KEY in the engine's environment (~/.gridfold/engine.env).
The model defaults to claude-sonnet-5-5 and can be set with GRIDFOLD_AI_MODEL.
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from typing import Any, Callable

from . import core as E
from . import packs as P

MODEL = os.environ.get("GRIDFOLD_AI_MODEL", "claude-sonnet-5-5")
MAX_TURNS = 14


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


SYSTEM = """You are the study agent inside GridFold AI Studio, a power-system analysis workspace (PSS/E-style) used by jouleWise engineers for grid connection pre-studies.
You run studies on the network that is open in the Studio by calling tools. Rules:
- Every number you state must come from a tool result in this conversation. Never estimate a result you did not compute.
- Find buses with find_buses before using a bus number the user gave only by name.
- Solve the load flow before reporting voltages or flows. After changing data with set_data, solve again.
- Prefer the cheapest study that answers the question (DC contingency before AC N-1 on large networks unless AC is asked for).
- Keep the final answer short: what you ran, the key numbers, and what they mean, in plain English with units. Mention screening limits (DC studies are approximate; dynamics needs a .dyr).
- If a study cannot answer the question, say so instead of guessing."""

TOOLS: list[dict] = [
    dict(name="find_buses", description="Search buses by number, name or substation name. Returns up to 15 matches with kV.",
         input_schema=dict(type="object", properties=dict(query=dict(type="string")), required=["query"])),
    dict(name="solve_loadflow", description="AC Newton-Raphson load flow of the open case (with any data changes). Returns totals, voltage range and limit violations.",
         input_schema=dict(type="object", properties=dict(flat_start=dict(type="boolean"), var_limits=dict(type="boolean"),
                                                          load_scale=dict(type="number", description="1.0 = loads as in the case"),
                                                          adjust_taps=dict(type="boolean", description="step voltage-controlling transformer taps (RAW COD 1)"),
                                                          adjust_shunts=dict(type="boolean", description="switch voltage-controlling switched shunts")))),
    dict(name="bus_report", description="Voltage, generation, load and the flow on every branch at one bus, from the last load flow.",
         input_schema=dict(type="object", properties=dict(bus=dict(type="string")), required=["bus"])),
    dict(name="set_data", description="Change case data, then solve again. Each change: kind load|machine|branch|shunt, id (device id from the tables), field (load: p_mw,q_mvar,in_service; machine: p_mw,v_set,qmax,qmin,in_service; branch: in_service,r,x,rate_a,tap; shunt: b_mvar,in_service), value.",
         input_schema=dict(type="object", properties=dict(changes=dict(type="array", items=dict(type="object", properties=dict(
             kind=dict(type="string"), id=dict(type="string"), field=dict(type="string"), value=dict(type="number")),
             required=["kind", "id", "field", "value"]))), required=["changes"])),
    dict(name="list_devices", description="List devices of one kind (load, machine, branch, shunt) at or around a bus, with their ids, so set_data can refer to them.",
         input_schema=dict(type="object", properties=dict(kind=dict(type="string"), bus=dict(type="string")), required=["kind"])),
    dict(name="run_n1", description="AC N-1: switch off each branch and machine in turn (optionally only within `hops` of a bus) and solve. Returns counts and the worst outages.",
         input_schema=dict(type="object", properties=dict(near_bus=dict(type="string"), hops=dict(type="integer")))),
    dict(name="dc_contingency", description="Fast DC N-1 screening of every branch outage with LODFs against Rate A.",
         input_schema=dict(type="object", properties={})),
    dict(name="short_circuit", description="Three-phase fault level (IEC 60909, c=1.1) at buses: Sk'' MVA, Ik'' kA, X/R.",
         input_schema=dict(type="object", properties=dict(buses=dict(type="array", items=dict(type="string"))))),
    dict(name="redispatch", description="Security-constrained redispatch (DC, linear programme): move generation the least (or at least cost, with prices per unit idx) so no rated branch is overloaded with all lines in and, if contingencies, after any single branch outage. Reports overloads generation cannot clear and an AC check. Returns edits the user can apply.",
         input_schema=dict(type="object", properties=dict(contingencies=dict(type="boolean"),
                                                          costs=dict(type="object", description="unit idx -> price per MWh; key 'default' for the rest"),
                                                          fixed=dict(type="array", items=dict(type="string"), description="unit idx not to move")))),
    dict(name="n_1_1", description="N-1-1: every pair of branch outages screened with the DC model; pairs that overload a branch beyond any single outage, with AC checks of the worst.",
         input_schema=dict(type="object", properties=dict(top=dict(type="integer")))),
    dict(name="unbalanced_faults", description="Fault currents for three-phase, single-line-to-ground, line-to-line and double-line-to-ground faults (IEC 60909 sequence networks). Zero-sequence data is assumed unless the case has it; the assumptions come back and must be mentioned. Give detail_bus for branch contributions and retained voltages.",
         input_schema=dict(type="object", properties=dict(buses=dict(type="array", items=dict(type="string")),
                                                          types=dict(type="array", items=dict(type="string", enum=["3ph", "slg", "ll", "llg"])),
                                                          detail_bus=dict(type="string")))),
    dict(name="transfer_limit", description="DC first-contingency transfer capability from a source subsystem to a sink subsystem (each given as areas, zones or buses).",
         input_schema=dict(type="object", properties=dict(source=dict(type="object"), sink=dict(type="object")), required=["source", "sink"])),
    dict(name="pv_curve", description="PV curve: raise all load (generation follows) until the load flow fails; returns the loadability margin and weakest buses.",
         input_schema=dict(type="object", properties=dict(step=dict(type="number")))),
    dict(name="qv_curve", description="QV curve at a bus without a generator: Mvar needed to hold each voltage; returns the reactive margin.",
         input_schema=dict(type="object", properties=dict(bus=dict(type="string")), required=["bus"])),
    dict(name="data_checks", description="Validate case data (impedances, ratings, taps, machine limits, unconnected buses).",
         input_schema=dict(type="object", properties={})),
    dict(name="connection_check", description="Full connection pre-study of a new plant or load at a bus: load flow at peak and light load, grid strength, N-1 near the bus, stability (if dynamic data). type: solar|wind|battery|hybrid|factory|datacentre.",
         input_schema=dict(type="object", properties=dict(type=dict(type="string"), mw=dict(type="number"), bus=dict(type="string"),
                                                          km=dict(type="number")), required=["type", "mw", "bus"])),
    dict(name="site_ranking", description="Try a new plant or load at the strongest substations and rank them by the size each can take.",
         input_schema=dict(type="object", properties=dict(type=dict(type="string"), mw=dict(type="number"), min_kv=dict(type="number")),
                           required=["type", "mw"])),
    dict(name="dynamics", description="RMS dynamic simulation of one event: a three-phase bus fault (bus, duration s), or tripping a branch or a machine. Needs dynamic data.",
         input_schema=dict(type="object", properties=dict(event=dict(type="string", description="fault|trip_line|trip_gen"), bus=dict(type="string"),
                                                          duration=dict(type="number"), line=dict(type="string"), gen=dict(type="string"),
                                                          tf=dict(type="number")), required=["event"])),
    dict(name="show_diagram", description="Point the Studio's single-line diagram at a bus (depth 1-3 levels).",
         input_schema=dict(type="object", properties=dict(bus=dict(type="string"), depth=dict(type="integer")), required=["bus"])),
]

FIELD = {  # set_data field -> (model, param, multiplier on the shown value)
    ("load", "p_mw"): ("PQ", "p0", "mva"), ("load", "q_mvar"): ("PQ", "q0", "mva"), ("load", "in_service"): ("PQ", "u", 1),
    ("machine", "p_mw"): (None, "p0", "mva"), ("machine", "v_set"): (None, "v0", 1), ("machine", "qmax"): (None, "qmax", "mva"),
    ("machine", "qmin"): (None, "qmin", "mva"), ("machine", "in_service"): (None, "u", 1),
    ("branch", "in_service"): ("Line", "u", 1), ("branch", "r"): ("Line", "r", 1), ("branch", "x"): ("Line", "x", 1),
    ("branch", "rate_a"): ("Line", "rate_a", 1), ("branch", "tap"): ("Line", "tap", 1),
    ("shunt", "b_mvar"): ("Shunt", "b", "mva"), ("shunt", "in_service"): ("Shunt", "u", 1),
}


class Session:
    """State the tools share during one agent run."""

    def __init__(self, spec: dict, run: Callable, progress: Callable, step: Callable):
        self.spec = deepcopy(spec)
        self.spec.setdefault("edits", [])
        self.run, self.progress, self.step = run, progress, step
        self.tables = None
        self.lf = None
        self.artifacts: list[dict] = []

    def t(self):
        if self.tables is None:
            self.tables = self.run("network_tables", self.spec)
        return self.tables

    def bus_name(self, b):
        x = next((x for x in self.t()["buses"] if str(x["idx"]) == str(b)), None)
        return f"{b} {str(x['name']).strip()}{' (' + x['display'] + ')' if x and x.get('display') else ''}" if x else str(b)

    # ------------------------------------------------------------------ tools
    def find_buses(self, query: str):
        q = str(query).strip().lower()
        hits = [b for b in self.t()["buses"] if q == str(b["idx"]) or q in str(b["name"]).lower()
                or q in str(b.get("display") or "").lower() or q in str(b.get("site_name") or "").lower()]
        hits.sort(key=lambda b: -float(b["Vn"]))
        return [dict(bus=b["idx"], name=str(b["name"]).strip(), description=b.get("display"), kv=b["Vn"], area=b["area"], zone=b["zone"])
                for b in hits[:15]] or f"No bus matches '{query}'."

    def solve_loadflow(self, flat_start=False, var_limits=True, load_scale=None, adjust_taps=None, adjust_shunts=None):
        s = deepcopy(self.spec)
        s["solver"] = {**(s.get("solver") or {}), "flat_start": bool(flat_start), "var_limits": bool(var_limits)}
        if adjust_taps is not None:
            s["solver"]["adjust_taps"] = bool(adjust_taps)
        if adjust_shunts is not None:
            s["solver"]["adjust_shunts"] = bool(adjust_shunts)
        if load_scale:
            s["load_scale"] = float(load_scale)
        r = self.run("run_loadflow", s)
        self.lf = r
        self.artifacts.append(dict(type="lf", data=r))
        v = [x for x in r.get("violations", []) if x["severity"] != "info"]
        return dict(converged=r["converged"], iterations=r.get("iterations"), summary=r.get("summary"),
                    violations=[dict(kind=x["kind"], element=x["element"], value=x["value"]) for x in v[:12]],
                    n_violations=len(v),
                    adjustment={k: x for k, x in (r.get("adjustment") or {}).items() if k not in ("tap_changes", "shunt_changes")} or None)

    def bus_report(self, bus):
        if not self.lf:
            self.solve_loadflow()
        b = next((x for x in self.lf["buses"] if str(x["idx"]) == str(bus)), None)
        if not b:
            return f"Bus {bus} is not in the solution."
        flows = []
        for br in self.lf["branches"]:
            if str(br["bus1"]) == str(bus):
                flows.append(dict(to=self.bus_name(br["bus2"]), branch=br["name"], p_mw=br["p1"], q_mvar=br["q1"], loading=br.get("loading")))
            elif str(br["bus2"]) == str(bus):
                flows.append(dict(to=self.bus_name(br["bus1"]), branch=br["name"], p_mw=br["p2"], q_mvar=br["q2"], loading=br.get("loading")))
        self.artifacts.append(dict(type="select", bus=str(bus), view="report"))
        return dict(bus=self.bus_name(bus), v_pu=b["v"], kv=b["kv"], angle=b["angle"], gen_mw=b["pg"], gen_mvar=b["qg"],
                    load_mw=b["pl"], load_mvar=b["ql"], branches=flows)

    def list_devices(self, kind, bus=None):
        t = self.t()
        key = {"load": "loads", "machine": "machines", "branch": "branches", "shunt": "shunts"}.get(kind)
        if not key:
            return "kind must be load, machine, branch or shunt"
        rows = t[key]
        if bus is not None:
            rows = [r for r in rows if str(r.get("bus")) == str(bus) or str(r.get("bus1")) == str(bus) or str(r.get("bus2")) == str(bus)]
        out = []
        for r in rows[:40]:
            d = {k: r.get(k) for k in ("idx", "bus", "bus1", "bus2", "u", "p_mw", "q_mvar", "v_set", "qmax", "qmin", "rate_a", "x", "b_mvar", "trafo") if k in r}
            out.append(d)
        return out

    def set_data(self, changes):
        t = self.t()
        mva = t["mva"]
        done = []
        for c in changes:
            kind, fid, field = c["kind"], str(c["id"]), c["field"]
            spec_ = FIELD.get((kind, field))
            if not spec_:
                return f"Unsupported change {kind}.{field}."
            model, param, mult = spec_
            if kind == "machine":
                m = next((m for m in t["machines"] if str(m["idx"]) == fid), None)
                if not m:
                    return f"No machine with id {fid}."
                model = m["model"]
            val = float(c["value"]) / (mva if mult == "mva" else 1)
            self.spec["edits"] = [e for e in self.spec["edits"] if not (e["model"] == model and str(e["idx"]) == fid and e["param"] == param)]
            self.spec["edits"].append(dict(model=model, param=param, idx=self._idx(fid), value=val))
            done.append(f"{kind} {fid} {field} = {c['value']}")
        self.tables = None
        self.lf = None
        self.artifacts.append(dict(type="edits", edits=self.spec["edits"]))
        return dict(applied=done, note="Solve the load flow again to see the effect.")

    @staticmethod
    def _idx(x):
        try:
            return int(x)
        except ValueError:
            return x

    def run_n1(self, near_bus=None, hops=3):
        r = self.run("run_contingency", self.spec, True, 240.0, near_bus, int(hops or 3))
        self.artifacts.append(dict(type="n1", data=r))
        bad = [x for x in r["results"] if x["severity"] != "ok"][:8]
        return dict(counts=r["counts"], outages=len(r["results"]),
                    worst=[dict(outage=x["outage"], severity=x["severity"], v_min=x.get("v_min"), v_min_bus=x.get("v_min_bus"),
                                max_loading=x.get("max_loading"), note=x.get("note")) for x in bad])

    def dc_contingency(self):
        r = self.run("dc_contingency", self.spec)
        self.artifacts.append(dict(type="dcc", data=r))
        return dict(summary=r["log"][0], worst=[dict(outage=x["outage"], max_loading=x.get("max_loading"), overloads=x.get("overloads", [])[:3])
                                                 for x in r["results"] if x.get("n_over")][:8])

    def short_circuit(self, buses=None):
        r = self.run("grid_strength", self.spec, buses or None)
        self.artifacts.append(dict(type="sc", data=r))
        rows = sorted(r["buses"].values(), key=lambda x: -x["sk_mva"])
        if not buses:
            rows = rows[:10]
        return dict(method=r["method"], assumed_machines=len(r["assumed_machines"]),
                    buses=[dict(bus=self.bus_name(x["bus"]), kv=x["kv"], sk_mva=x["sk_mva"], ik_ka=x["ik_ka"], x_r=x["x_r"]) for x in rows])

    def redispatch(self, contingencies=True, costs=None, fixed=None):
        r = self.run("redispatch", self.spec, contingencies, costs, fixed)
        self.artifacts.append(dict(type="redispatch", data=r))
        return dict(summary=" ".join(r["log"]), changes=r["changes"][:15], remaining=r.get("remaining", [])[:10], ac=r.get("ac"))

    def n_1_1(self, top=20):
        r = self.run("n_1_1", self.spec, int(top), 5)
        self.artifacts.append(dict(type="n11", data=r))
        return dict(summary=" ".join(r["log"]), pairs=r["pairs"][:int(top)])

    def unbalanced_faults(self, buses=None, types=None, detail_bus=None):
        r = self.run("run_faults", self.spec, buses or ([detail_bus] if detail_bus else None), types, 1.1, detail_bus)
        self.artifacts.append(dict(type="faults", data=r))
        rows = r["buses"][: 10 if not buses else len(r["buses"])]
        out = dict(summary=r["log"][0], assumptions=r["assumptions"],
                   buses=[{"bus": self.bus_name(b["bus"]), "kv": b["kv"], **{t: b[t].get("i_ka") for t in r["types"]},
                           "x0_x1": b["x0_x1"]} for b in rows])
        if r.get("detail"):
            d = r["detail"]["by_type"]
            out["detail"] = {t: dict(phase_ka=v["i_phase_ka"], top_branches=v["branches"][:5]) for t, v in d.items()}
        return out

    def transfer_limit(self, source, sink):
        r = self.run("transfer_limit", self.spec, source, sink, True)
        self.artifacts.append(dict(type="tlti", data=r))
        return dict(summary=r["log"][0], base_limit_mw=r["base_limit_mw"], fcitc_mw=r["fcitc_mw"], worst=r["worst"])

    def pv_curve(self, step=0.05):
        r = self.run("pv_curve", self.spec, float(step or 0.05), 3.0, None)
        self.artifacts.append(dict(type="pv", data=r))
        return dict(summary=r["log"][0], nose_load_mw=r["nose_load_mw"], margin_mw=r["margin_mw"], margin_pct=r["margin_pct"])

    def qv_curve(self, bus):
        r = self.run("qv_curve", self.spec, bus, 1.10, 0.70, 0.02)
        self.artifacts.append(dict(type="qv", data=r))
        return dict(summary=r["log"][0], q_min_mvar=r["q_min"], at_v=r["v_min_point"])

    def data_checks(self):
        r = self.run("data_checks", self.spec)
        self.artifacts.append(dict(type="check", data=r))
        return dict(counts=r["counts"], top=[x for x in r["items"] if x["severity"] != "info"][:12])

    def connection_check(self, type, mw, bus, km=5):
        b = next((x for x in self.t()["buses"] if str(x["idx"]) == str(bus)), None)
        if not b:
            return f"No bus {bus}."
        kind = "load" if type in ("factory", "datacentre", "load") else "ibr"
        conn = dict(type=type, kind=kind, name=f"New {type}", poi_bus=self._idx(str(bus)), p_mw=float(mw),
                    **P.line_pu(dict(km=float(km or 5)), float(b["Vn"]), self.t()["mva"]))
        if kind == "load":
            conn["q_mvar"] = float(mw) * 0.25
        else:
            conn.update(s_mva=float(mw) * 1.1, v_set=1.0)
        r = P.connection_check(self.spec, conn, dict(n1=True, dynamics=True, size_search=True), self.run, self.progress)
        self.artifacts.append(dict(type="answer", data=r))
        return dict(verdict=r["verdict_text"], headline=r["headline"], size_ok_mw=r.get("size_ok_mw"),
                    checks=[dict(title=c["title"], status=c["status"], sentence=c["sentence"]) for c in r["checks"]],
                    suggestions=r.get("suggestions", []))

    def site_ranking(self, type, mw, min_kv=0):
        kind = "load" if type in ("factory", "datacentre", "load") else "ibr"
        conn = dict(type=type, kind=kind, name=f"New {type}", p_mw=float(mw), line=dict(km=5))
        if kind == "load":
            conn["q_mvar"] = float(mw) * 0.25
        else:
            conn.update(s_mva=float(mw) * 1.1, v_set=1.0)
        r = P.site_ranking(self.spec, conn, dict(min_kv=float(min_kv or 0), candidates=12), self.run, self.progress)
        self.artifacts.append(dict(type="ranking", data=r))
        return dict(headline=r["headline"], rows=[dict(bus=x["name"], verdict=x["verdict"], max_mw=x["max_mw"], sk_mva=x["sk_mva"]) for x in r["rows"]])

    def dynamics(self, event, bus=None, duration=0.1, line=None, gen=None, tf=10):
        ev = (dict(type="fault", bus=self._idx(str(bus)), t=1.0, duration=float(duration or 0.1)) if event == "fault"
              else dict(type="trip_line", line=line, t=1.0) if event == "trip_line" else dict(type="trip_gen", gen=gen, t=1.0))
        r = self.run("run_dynamics", self.spec, [ev], float(tf or 10), None)
        self.artifacts.append(dict(type="dyn", data=r))
        return dict(verdict=r["verdict"], reasons=r["reasons"], metrics=r["metrics"])

    def show_diagram(self, bus, depth=2):
        self.artifacts.append(dict(type="select", bus=str(bus), view="diagram", depth=int(depth or 2)))
        return "Shown."


def _compact(x: Any, limit: int = 6000) -> str:
    s = json.dumps(x, default=str)
    return s if len(s) <= limit else s[:limit] + " …(truncated)"


def _describe(name: str, out) -> str:
    """One plain line for the step list."""
    if isinstance(out, str):
        return out
    if isinstance(out, dict) and isinstance(out.get("summary"), str):
        return out["summary"]
    try:
        if name == "solve_loadflow":
            if not out["converged"]:
                return "The load flow did not converge."
            sm = out.get("summary") or {}
            return (f"Solved: losses {sm.get('p_loss', 0):.2f} MW, voltages {sm.get('v_min', 0):.3f}–{sm.get('v_max', 0):.3f} pu, "
                    f"{out['n_violations']} limit violation(s).")
        if name == "run_n1":
            c = out["counts"]
            return f"{out['outages']} outages: " + ", ".join(f"{v} {k}" for k, v in c.items() if v)
        if name == "find_buses":
            return f"{len(out)} bus(es): " + ", ".join(str(b.get("name") or b.get("idx")) for b in out[:6]) if isinstance(out, list) else "Searched."
        if name == "bus_report":
            return f"{out['bus']}: {out['v_pu']:.4f} pu, {len(out['branches'])} branch(es)"
        if name == "list_devices":
            return f"{len(out)} device(s)"
        if name == "set_data":
            return "; ".join(out["applied"])
        if name == "short_circuit":
            rows = out.get("buses") or []
            return ("Fault level " + ", ".join(f"{r['bus']} {r['sk_mva']:.0f} MVA" for r in rows[:3])
                    + (f" and {len(rows) - 3} more" if len(rows) > 3 else "")) if rows else "Fault levels calculated."
        if name == "show_diagram":
            return "Shown on the diagram."
    except (KeyError, TypeError, ValueError):
        pass
    return "Done."


def run_agent(prompt: str, spec: dict, context: dict, run: Callable, progress: Callable, steps: list,
              client=None) -> dict:
    """Plan-and-act loop. `client` is an anthropic.Anthropic (or a stand-in with .messages.create for tests)."""
    if client is None:
        if not available():
            raise E.StudyError("The AI agent isn't set up on this engine: add ANTHROPIC_API_KEY to ~/.gridfold/engine.env "
                               "and restart it. Plain commands (type 'help') work without it.")
        import anthropic
        client = anthropic.Anthropic()

    def step(tool, args, summary):
        steps.append(dict(tool=tool, input=args, summary=summary))
        progress(len(steps), len(steps) + 2, summary)

    ses = Session(spec, run, progress, step)
    ctx = []
    t = ses.t()
    ctx.append(f"Open case: {t['label']} ({len([b for b in t['buses'] if not b.get('star')])} buses, {len(t['branches'])} branches, "
               f"{len(t['machines'])} machines, {len(t['loads'])} loads, dynamic data: {'yes' if t['has_dynamics'] else 'no'}).")
    if context.get("selected_bus"):
        ctx.append(f"Selected bus in the Studio: {ses.bus_name(context['selected_bus'])}.")
    if spec.get("edits"):
        ctx.append(f"{len(spec['edits'])} data change(s) already applied in the Studio.")
    messages = [dict(role="user", content="\n".join(ctx) + "\n\nRequest: " + prompt)]
    progress(0, 3, "Planning")
    answer = ""
    for _ in range(MAX_TURNS):
        resp = client.messages.create(model=MODEL, max_tokens=2000, system=SYSTEM, tools=TOOLS, messages=messages)
        content = resp.content
        messages.append(dict(role="assistant", content=content))
        uses = [c for c in content if getattr(c, "type", None) == "tool_use"]
        text = "".join(getattr(c, "text", "") for c in content if getattr(c, "type", None) == "text").strip()
        if text and uses:          # the final text is the answer, not a step
            steps.append(dict(tool=None, input=None, summary=text))
        if not uses:
            answer = text
            break
        results = []
        for u in uses:
            fn = getattr(ses, u.name, None)
            label = f"{u.name}({', '.join(f'{k}={v}' for k, v in (u.input or {}).items())})"
            progress(len(steps) + 1, len(steps) + 3, f"Running {label}")
            try:
                if fn is None:
                    raise E.StudyError(f"Unknown tool {u.name}")
                out = fn(**(u.input or {}))
                step(u.name, u.input, _describe(u.name, out))
                results.append(dict(type="tool_result", tool_use_id=u.id, content=_compact(out)))
            except Exception as e:  # noqa: BLE001
                step(u.name, u.input, f"{u.name} failed: {e}")
                results.append(dict(type="tool_result", tool_use_id=u.id, content=f"Error: {e}", is_error=True))
        messages.append(dict(role="user", content=results))
    else:
        answer = answer or "I stopped after the maximum number of steps; the results so far are in the Studio."
    return dict(kind="agent", answer=answer, steps=steps, artifacts=ses.artifacts, edits=ses.spec["edits"], model=MODEL)
