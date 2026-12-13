"""
Plain-English explanations of study results.

Rule: every sentence here is a template filled only with values taken from a
result dict. Nothing is estimated or invented. If a value is missing, the
sentence is skipped rather than guessed.
"""
from __future__ import annotations

from typing import Any


def pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.0f}%"


def pu_words(v: float | None, kv: float | None = None) -> str:
    """0.973 -> '0.973 pu (97% of normal, 32.1 kV)'."""
    if v is None:
        return "not available"
    s = f"{v:.3f} pu ({pct(v)} of normal"
    if kv:
        s += f", {kv:.1f} kV"
    return s + ")"


def mw(v: float | None, nd: int = 1) -> str:
    return "–" if v is None else f"{v:,.{nd}f} MW"


class Namer:
    """Turns bus numbers into the names people use (practice grid has friendly names)."""

    def __init__(self, buses: list[dict], lines: list[dict] | None = None, gens: list[dict] | None = None):
        self.by = {str(b["idx"]): b for b in buses}
        self.lines = {str(l["idx"]): l for l in (lines or [])}
        self.gens = {str(g["idx"]): g for g in (gens or [])}

    def outage(self, row: dict) -> str:
        """'the line from Lakeside to Solar Park' / 'the generator at Hill Town'."""
        e = str(row.get("element"))
        if row.get("kind") == "line" and e in self.lines:
            l = self.lines[e]
            kind = "transformer" if l.get("trafo") else "line"
            return f"the {kind} from {self.short(l['bus1'])} to {self.short(l['bus2'])}"
        if row.get("kind") == "gen" and e in self.gens:
            return f"the generator at {self.short(self.gens[e]['bus'])}"
        return row.get("outage", "an element")

    def branch(self, idx: Any) -> str:
        """'the line from Ohau C 220 kV to Twizel 220 kV' for a line id like 'Line_99'."""
        l = self.lines.get(str(idx))
        if not l:
            return f"the line {idx}"
        kind = "transformer" if l.get("trafo") else "line"
        return f"the {kind} from {self.short(l['bus1'])} to {self.short(l['bus2'])}"

    def bus(self, idx: Any) -> str:
        b = self.by.get(str(idx))
        if not b:
            return f"bus {idx}"
        name = b.get("display") or (b.get("name") or "").strip()
        kv = b.get("Vn")
        label = name if name and name != str(idx) else f"Bus {idx}"
        return f"{label} ({kv:g} kV)" if kv and " kV" not in label else label

    def short(self, idx: Any) -> str:
        b = self.by.get(str(idx))
        if not b:
            return f"bus {idx}"
        return b.get("display") or f"Bus {idx}"


def limits_text(lim: dict) -> str:
    return f"{pct(lim['vmin'])}–{pct(lim['vmax'])}"


def explain_loadflow(r: dict, lim: dict, namer: Namer, label: str) -> dict:
    """One check: a load flow under one loading condition."""
    if not r.get("converged"):
        return dict(status="fail", title=f"Normal running — {label}",
                    sentence=("The grid could not find a steady operating point with this connection. "
                              "This usually means the connection is too large for this point, or the line "
                              "to it is too weak."),
                    figures=[])
    s = r["summary"]
    viol = [v for v in r.get("violations", []) if v["severity"] != "info"]
    high = [v for v in viol if v["severity"] == "high"]
    figures = [
        dict(label="Lowest voltage", value=pu_words(s["v_min"]), where=namer.bus(s["v_min_bus"])),
        dict(label="Highest voltage", value=pu_words(s["v_max"]), where=namer.bus(s["v_max_bus"])),
        dict(label="Losses", value=mw(s["p_loss"], 2)),
    ]
    if not viol:
        sentence = (f"Voltages stay healthy: between {pct(s['v_min'])} and {pct(s['v_max'])} of normal, "
                    f"inside the {limits_text(lim)} band, and no line or transformer is overloaded.")
        status = "ok"
    else:
        parts = []
        for v in viol[:3]:
            if v["kind"] == "voltage":
                where = namer.bus(v["bus"]) if "bus" in v else v["element"]
                parts.append(f"the voltage at {where} is {pu_words(v['value'])}")
            else:
                where = (f"the line from {namer.short(v['bus1'])} to {namer.short(v['bus2'])}"
                         if "bus1" in v else v["element"])
                parts.append(f"{where} is loaded to {v['value']:.0f}% of its rating")
        sentence = "Outside the limits: " + "; ".join(parts) + ("; and more." if len(viol) > 3 else ".")
        status = "fail" if high else "warn"
    return dict(status=status, title=f"Normal running — {label}", sentence=sentence, figures=figures)


def new_problems(base: dict, withc: dict, dv: float = 0.005, dload: float = 2.0, poi=None) -> list[dict]:
    """Limit breaks the connection itself causes.

    A violation counts when it was not there before and the connection moved that bus voltage by at
    least `dv` pu (or that branch loading by `dload` percentage points), or when it was there before
    and the connection made it clearly worse (4x those margins). On a real network many buses sit
    right at a limit; a 0.001 pu nudge across 1.05 pu is not a finding."""
    if not base.get("converged") or not withc.get("converged"):
        return []
    before = {(v["kind"], v["element"]): v for v in base.get("violations", [])}
    v0 = {str(b["idx"]): b.get("v") for b in base.get("buses", [])}
    l0 = {(str(b.get("bus1")), str(b.get("bus2")), str(b.get("name"))): b.get("loading") for b in base.get("branches", [])}
    out = []
    for v in withc.get("violations", []):
        if v["severity"] == "info":
            continue
        prev = before.get((v["kind"], v["element"]))
        if v["kind"] == "voltage":
            ref = prev["value"] if prev else v0.get(str(v.get("bus")))
            if ref is None and poi is not None:      # the new plant's own bus: compare with the connection point before
                ref = v0.get(str(poi))
            if ref is None or abs(float(v["value"]) - float(ref)) >= (4 * dv if prev else dv):
                out.append(v)
        elif v["kind"] == "thermal":
            name = str(v["element"]).split(" (")[0]
            ref = prev["value"] if prev else l0.get((str(v.get("bus1")), str(v.get("bus2")), name))
            if ref is None or float(v["value"]) - float(ref) >= (4 * dload if prev else dload):
                out.append(v)
        elif not prev:
            out.append(v)
    return out


def explain_n1(without: dict | None, withc: dict, namer: Namer) -> dict:
    rows = withc["results"]
    prev = {r["outage"]: r for r in (without or {}).get("results", [])}
    order = {"ok": 0, "medium": 1, "high": 2, "critical": 3}
    def moved(r, p):
        """The connection changed this outage's result by more than rounding noise."""
        if not p:
            return True
        dv = abs((r.get("v_min") or 0) - (p.get("v_min") or 0))
        dl = (r.get("max_loading") or 0) - (p.get("max_loading") or 0)
        dx = abs((r.get("v_max") or 0) - (p.get("v_max") or 0))
        return dv >= 0.005 or dx >= 0.005 or dl >= 2.0 or r["severity"] == "critical"

    worse = [r for r in rows if order[r["severity"]] > order[prev.get(r["outage"], {"severity": "ok"})["severity"]]
             and moved(r, prev.get(r["outage"]))]
    n = len(rows)
    if not worse:
        return dict(status="ok", title="If something nearby trips (N-1)",
                    sentence=(f"We switched off each of the {n} nearby lines, transformers and generators "
                              f"one at a time. None of these outages becomes a problem because of the new connection."),
                    figures=[dict(label="Outages checked", value=str(n))], worse=[])
    top = worse[0]
    if top["severity"] == "critical":
        what = "the grid nearby could not find a steady state"
    elif top.get("note") and "Islands" in str(top.get("note")):
        what = top["note"].lower()
    elif top.get("n_overloads"):
        what = f"{namer.branch(top['max_loading_line'])} would carry {top['max_loading']:.0f}% of its rating"
    else:
        what = f"the voltage would drop to {pu_words(top.get('v_min'))} at {namer.bus(top.get('v_min_bus'))}"
    status = "fail" if any(r["severity"] in ("high", "critical") for r in worse) else "warn"
    return dict(status=status, title="If something nearby trips (N-1)",
                sentence=(f"{len(worse)} of the {n} nearby outages {'gets' if len(worse) == 1 else 'get'} worse with the new connection. "
                          f"The worst: if {namer.outage(top)} trips, {what}."),
                figures=[dict(label="Outages checked", value=str(n)),
                         dict(label="Made worse by the connection", value=str(len(worse)))],
                worst_key=top["outage"],
                worse=[dict(outage=namer.outage(r), severity=r["severity"], note=r.get("note"),
                            v_min=r.get("v_min"), max_loading=r.get("max_loading"),
                            max_loading_line=r.get("max_loading_line")) for r in worse[:10]])


def explain_dynamics(d: dict, namer: Namer, where: str) -> dict:
    m = d["metrics"]
    figs = []
    if m.get("max_angle_sep") is not None:
        figs.append(dict(label="Largest swing between generators", value=f"{m['max_angle_sep']:.0f}°"))
    if m.get("v_dip_min") is not None:
        figs.append(dict(label="Deepest voltage dip (during the fault)", value=pu_words(m["v_dip_min"])))
    if m.get("f_nadir") is not None:
        figs.append(dict(label="Lowest frequency", value=f"{m['f_nadir']:.3f} Hz"))
    v = d["verdict"]
    if v == "stable":
        st, sent = "ok", (f"After a short-circuit at {where}, cleared in 0.1 s, all generators stay in step "
                          "and voltages recover.")
    elif v == "warning":
        st, sent = "warn", ("The grid stays in step after a fault at the connection point, but not every "
                            "check passed: " + " ".join(d["reasons"]))
    elif v == "unstable" and d["reasons"] and "unstable on its own" in d["reasons"][0]:
        st, sent = "fail", d["reasons"][0]
    elif v == "unstable":
        st, sent = "fail", ("After a fault at the connection point, generators lose step with each other "
                            "(loss of synchronism). " + " ".join(d["reasons"][:1]))
    else:
        st, sent = "unknown", ("The fault simulation did not complete, so stability could not be judged. "
                               + " ".join(d["reasons"]))
    for note in d.get("notes", []):
        sent += " " + note
    return dict(status=st, title="Straight after a fault (stability)", sentence=sent, figures=figs)


def explain_strength(sk: dict | None, p_mw: float, namer: "Namer", where_bus) -> dict:
    """Short-circuit ratio of an inverter plant: grid strength at its terminals / plant size."""
    title = "Grid strength at the connection (SCR)"
    if not sk or not sk.get("sk_mva") or p_mw <= 0:
        return dict(status="skip", title=title, sentence="Not calculated.", figures=[])
    scr = sk["sk_mva"] / p_mw
    figs = [dict(label="Short-circuit level", value=f"{sk['sk_mva']:,.0f} MVA"),
            dict(label="Short-circuit ratio (SCR)", value=f"{scr:.1f}")]
    if scr >= 3:
        st, s = "ok", (f"The grid is strong enough here: its short-circuit level at the plant is "
                       f"{sk['sk_mva']:,.0f} MVA, {scr:.1f} times the plant size. A ratio of 3 or more is "
                       "usually comfortable for inverter plants.")
    elif scr >= 2:
        st, s = "warn", (f"The grid is on the weak side here: its short-circuit level at the plant is "
                         f"{sk['sk_mva']:,.0f} MVA, only {scr:.1f} times the plant size. Below 3, inverter "
                         "plants need careful control tuning and usually a detailed study.")
    else:
        st, s = "fail", (f"The grid is weak here: its short-circuit level at the plant is {sk['sk_mva']:,.0f} MVA, "
                         f"only {scr:.1f} times the plant size. Below 2, inverter plants commonly have stability "
                         "problems; a stronger point or a smaller plant is usually needed.")
    return dict(status=st, title=title, sentence=s, figures=figs, scr=round(scr, 2))


VERDICT_TEXT = {
    "green": "Yes",
    "amber": "Yes, with conditions",
    "red": "No, not as specified",
    "grey": "Couldn't tell",
}


def overall(checks: list[dict]) -> str:
    sts = [c["status"] for c in checks if c["status"] != "skip"]
    if not sts or all(s == "unknown" for s in sts):
        return "grey"
    if "fail" in sts:
        return "red"
    if "warn" in sts or "unknown" in sts:
        return "amber"
    return "green"


def headline(verdict: str, conn: dict, namer: Namer, what: str) -> str:
    size = mw(conn.get("p_mw"), 0)
    place = namer.bus(conn["poi_bus"])
    if verdict == "green":
        return f"Yes. {place} can take a {size} {what}. Every check we ran passed."
    if verdict == "amber":
        return f"Probably, with conditions. {place} can take a {size} {what}, but some checks need attention."
    if verdict == "red":
        return f"Not as specified. A {size} {what} at {place} breaks at least one limit."
    return f"We couldn't tell whether {place} can take a {size} {what}. See the notes below."


def suggestions(checks: dict[str, dict], conn: dict, size_ok: float | None, namer: Namer) -> list[str]:
    out: list[str] = []
    p = conn.get("p_mw", 0)
    if size_ok is not None and size_ok < p - 0.5:
        if size_ok <= 0.5:
            out.append("Even a small plant fails the normal-running checks here; try a stronger point "
                       "(a higher-voltage substation).")
        else:
            out.append(f"A smaller size passes the normal-running checks here: up to about {int(size_ok)} MW. "
                       f"Try that size.")
    for key in ("lf_peak", "lf_light"):
        c = checks.get(key)
        if not c or c["status"] in ("ok", "skip"):
            continue
        s = c["sentence"].lower()
        if "voltage" in s and conn.get("kind") == "ibr" and key == "lf_light":
            out.append("Voltage runs high at light load. The plant could absorb some reactive power (MVAr) "
                       "to pull it down, or the connection could be made at a higher voltage.")
        elif "voltage" in s:
            out.append("Voltage runs low. Reactive power support (a capacitor bank, or a plant that supplies "
                       "MVAr), a shorter line, or a higher connection voltage would help.")
        if "rating" in s:
            out.append("A line or transformer would be overloaded. It would need upgrading (larger conductor "
                       "or a second circuit), or the connection should go elsewhere.")
    n1 = checks.get("n1")
    if n1 and n1.get("worse"):
        out.append("Problems appear only when a nearby line trips. A second connection path, or an "
                   "agreement to reduce output during outages, is the usual fix.")
    scr = checks.get("scr")
    if scr and scr.get("scr") and scr["status"] in ("warn", "fail") and p > 0:
        out.append(f"For a short-circuit ratio of 3, the plant here should be no larger than about "
                   f"{int(p * scr['scr'] / 3)} MW, or it should connect at a stronger (higher-voltage) point.")
    dyn = checks.get("dyn")
    if dyn and dyn["status"] == "fail" and p > 0:
        out.append("Try a smaller size: stability problems usually ease as the plant gets smaller compared "
                   "with the strength of the grid at that point.")
    if dyn and dyn["status"] in ("fail", "unknown"):
        out.append("Ask a power-system engineer to review the stability result in Expert mode before relying on it.")
    # unique, keep order
    seen, uniq = set(), []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq
