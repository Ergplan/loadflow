"""Functions run inside worker processes. Each call is independent (stateless)."""
from __future__ import annotations

from . import core as E

PRACTICE_NAMES = {
    "1": "Northgate Power Station", "2": "Hill Town", "3": "Riverside", "4": "Central",
    "5": "Eastfield", "6": "Lakeside", "7": "Junction", "8": "Valley", "9": "Market Square",
    "10": "Old Mill", "11": "Brookside", "12": "Greenfield", "13": "Solar Park", "14": "Southend",
}


def _names_for(spec: dict) -> dict:
    src = spec.get("source", {})
    return PRACTICE_NAMES if src.get("kind") == "stock" and src.get("key") == "practice" else {}


def describe(spec: dict) -> dict:
    d = E.describe(spec)
    names = _names_for(spec)
    for b in d["buses"]:
        b["display"] = names.get(str(b["idx"])) or (b["name"].strip() if b.get("name") else None)
        if str(b["idx"]) == str(d.get("conn_bus")):
            b["display"] = (spec.get("connection") or {}).get("name") or "New connection"
    return d


def run_loadflow(spec):
    return E.run_loadflow(spec)


def run_contingency(spec, include_gens=True, max_seconds=240.0, near_bus=None, hops=3):
    return E.run_contingency(spec, include_gens, max_seconds, near_bus, hops)


def run_dynamics(spec, events, tf=10.0, criteria=None):
    return E.run_dynamics(spec, events, tf, criteria)


def grid_strength(spec, buses=None):
    return E.grid_strength(spec, buses)


def max_size(spec, conn, base_peak, base_light, light):
    from . import packs as P
    return P.max_size(spec, conn, base_peak, base_light, light)


FUNCS = {f.__name__: f for f in (describe, run_loadflow, run_contingency, run_dynamics, grid_strength, max_size)}


def call(name: str, *args):
    """Entry point used by the process pool."""
    try:
        return {"ok": FUNCS[name](*args)}
    except E.StudyError as e:
        return {"error": str(e), "kind": "study"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}", "kind": "internal"}


def warm():
    """Import ANDES and build its generated code once, so the first real study is fast."""
    E.describe({**E.DEFAULT_SPEC, "source": {"kind": "stock", "key": "practice"}})
    return True
