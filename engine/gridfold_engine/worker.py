"""Functions run inside worker processes. Each call is independent (stateless)."""
from __future__ import annotations

import re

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
    return _named(spec, E.describe(spec))


def network_tables(spec: dict) -> dict:
    t = E.network_tables(spec)
    _named(spec, dict(buses=t["buses"], gens=[], conn_bus=None))
    return t


def _named(spec: dict, d: dict) -> dict:
    names = _names_for(spec)
    src = spec.get("source", {})
    nz = src.get("kind") == "stock" and str(src.get("key", "")).startswith("nz_")
    by_idx = {str(b["idx"]): b for b in d["buses"]}
    if nz:   # the South Island fleet is hydro; units with no output are synchronous condensers
        for g in d["gens"]:
            if (g.get("p_mw") or 0) >= 1:
                g["fuel"] = "hydro"
    for b in d["buses"]:
        b["display"] = names.get(str(b["idx"])) or (b["name"].strip() if b.get("name") else None)
        if nz and b.get("name") and str(b["idx"]) != str(d.get("conn_bus")):
            from .nz_sites import NZ_SITES, display, site_of
            star = re.fullmatch(r"(\d+)_\d+_\d+", b["name"].strip())
            if star:   # midpoint ANDES adds for a 3-winding transformer: belongs to its primary bus's site
                prim = by_idx.get(star.group(1), {})
                b["site"] = site_of(prim.get("name", ""))
                b["site_name"] = NZ_SITES.get(b["site"], b["site"])
                b["display"] = f"{b['site_name']} 3-winding transformer midpoint"
                b["star"] = True
                continue
            b["display"] = display(b["name"], float(b["Vn"]))
            b["site"] = site_of(b["name"])
            b["site_name"] = NZ_SITES.get(b["site"], b["site"])
        if str(b["idx"]) == str(d.get("conn_bus")):
            b["display"] = (spec.get("connection") or {}).get("name") or "New connection"
    return d


def run_loadflow(spec):
    return E.run_loadflow(spec)


def run_contingency(spec, include_gens=True, max_seconds=240.0, near_bus=None, hops=3, live=None):
    return E.run_contingency(spec, include_gens, max_seconds, near_bus, hops, live=live)


def run_dynamics(spec, events, tf=10.0, criteria=None):
    return E.run_dynamics(spec, events, tf, criteria)


def grid_strength(spec, buses=None):
    return E.grid_strength(spec, buses)


def max_size(spec, conn, base_peak, base_light, light):
    from . import packs as P
    return P.max_size(spec, conn, base_peak, base_light, light)


def dc_loadflow(spec):
    from . import linear as L
    return L.dc_loadflow(spec)


def distribution(spec, branches=None):
    from . import linear as L
    return L.distribution(spec, branches)


def dc_contingency(spec, scope=None):
    from . import linear as L
    return L.dc_contingency(spec, scope=scope)


def transfer_limit(spec, source, sink, contingencies=True):
    from . import linear as L
    return L.transfer_limit(spec, source, sink, contingencies)


def pv_curve(spec, step=0.05, max_scale=3.0, monitor=None):
    from . import studies as S
    return S.pv_curve(spec, step, max_scale, monitor)


def qv_curve(spec, bus, v_hi=1.10, v_lo=0.70, step=0.02):
    from . import studies as S
    return S.qv_curve(spec, bus, v_hi, v_lo, step)


def run_faults(spec, buses=None, types=None, c=1.1, detail_bus=None):
    from . import faults as F
    return F.run_faults(spec, buses, types, c, detail_bus)


def export_raw(spec, with_solution=True):
    from . import raw_export as R
    return R.export_raw(spec, with_solution)


def redispatch(spec, contingencies=True, costs=None, fixed=None, scope=None):
    from . import opf as O
    return O.redispatch(spec, contingencies, costs, fixed, scope=scope)


def n_1_1(spec, top=60, verify_ac=8, scope=None):
    from . import opf as O
    return O.n_1_1(spec, top, verify_ac, scope=scope)


def data_checks(spec):
    from . import studies as S
    return S.data_checks(spec)


FUNCS = {f.__name__: f for f in (describe, network_tables, run_loadflow, run_contingency, run_dynamics, grid_strength,
                                 max_size, dc_loadflow, distribution, dc_contingency, transfer_limit, pv_curve,
                                 qv_curve, data_checks, run_faults, export_raw, redispatch, n_1_1)}


def call(name: str, *args):
    """Entry point used by the process pool."""
    try:
        return {"ok": FUNCS[name](*args)}
    except E.StudyError as e:
        return {"error": str(e), "kind": "study"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}", "kind": "internal"}


def _watch_parent():
    """Exit this worker if the server process dies (e.g. killed without a clean shutdown)."""
    import os
    import threading
    import time
    parent = os.getppid()

    def loop():
        while True:
            time.sleep(5)
            if os.getppid() != parent:
                os._exit(0)

    threading.Thread(target=loop, daemon=True).start()


def init_worker():
    """Runs once in every worker process when the pool starts it."""
    _watch_parent()


def warm():
    """Import ANDES and build its generated code once, so the first real study is fast."""
    E.describe({**E.DEFAULT_SPEC, "source": {"kind": "stock", "key": "practice"}})
    return True
