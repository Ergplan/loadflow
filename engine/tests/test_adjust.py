"""Tap and switched-shunt adjustment on the NZ South Island case (RAW control data)."""
from gridfold_engine import adjust as AJ
from gridfold_engine import core as E

NZ = {"source": {"kind": "stock", "key": "nz_si_peak"}}


def test_controls_read_from_raw():
    ss = E.build_system(NZ)
    main, _, _ = E.source_paths(NZ)
    c = AJ.read_controls(ss, main)
    assert len(c["taps"]) >= 70 and len(c["shunts"]) == 15
    t = c["taps"][0]
    assert t["tmin"] < t["tmax"] and t["step"] > 0 and t["vmin"] < t["vmax"]


def test_taps_settle_inside_band_or_at_limit():
    r = E.run_loadflow({**NZ, "solver": {"adjust_taps": True, "adjust_shunts": True}})
    a = r["adjustment"]
    assert r["converged"] and a["converged"] and a["taps_moved"] > 0
    assert a["taps_outside_band"] == a["taps_at_limit"]
    base = E.run_loadflow(NZ)
    assert "adjustment" not in base            # off unless asked for


def test_adjustment_brings_controlled_buses_into_band():
    ss = E.build_system(NZ)
    E.solve_pf(ss, True, spec=NZ)
    main, _, _ = E.source_paths(NZ)
    c = AJ.read_controls(ss, main)
    out_before = sum(1 for t in c["taps"] if not (t["vmin"] - 1e-3 <= float(ss.Bus.v.v[t["target"]]) <= t["vmax"] + 1e-3))
    res = AJ.adjust(ss, NZ, c)
    assert res["taps_outside_band"] < out_before
