"""Engine regression tests. Fast by default; the NZ golden cases need --nz <folder>."""
import os
from copy import deepcopy

import numpy as np
import pytest

from gridfold_engine import core as E
from gridfold_engine import explain as X
from gridfold_engine import packs as P

HERE = os.path.dirname(os.path.abspath(__file__))


def zpu(kv, km, r, x, b, mva=100):
    zb = kv * kv / mva
    return dict(r=r * km / zb, x=x * km / zb, b=b * 1e-6 * km * zb)


SOLAR = dict(type="solar", kind="ibr", name="Test Solar", poi_bus=13, v_set=1.0, **zpu(138, 5, 0.12, 0.4, 2.9))
DC = dict(type="datacentre", kind="load", name="Test DC", poi_bus=9, **zpu(138, 5, 0.12, 0.4, 2.9))


def check(practice, run, conn, **opts):
    o = {**dict(n1=True, dynamics=True, size_search=True), **opts}
    return P.connection_check(practice, conn, o, run, lambda *a: None)


# ---------------------------------------------------------------- load flow
def test_practice_loadflow_converges(practice):
    r = E.run_loadflow(practice)
    assert r["converged"]
    v = [b["v"] for b in r["buses"]]
    assert 0.95 < min(v) and max(v) < 1.1


def test_ybus_reproduces_loadflow_injections(practice):
    ss = E.build_system(practice)
    E.solve_pf(ss, True, spec=practice)
    Y, pos = E._ybus(ss, include_shunts=True)
    V = np.array(ss.Bus.v.v) * np.exp(1j * np.array(ss.Bus.a.v))
    S = V * np.conj(Y @ V)
    P1, Q1, P2, Q2 = E._line_flows(ss)
    inj = np.zeros(ss.Bus.n, complex)
    for k in range(ss.Line.n):
        inj[pos[str(ss.Line.bus1.v[k])]] += complex(P1[k], Q1[k])
        inj[pos[str(ss.Line.bus2.v[k])]] += complex(P2[k], Q2[k])
    for k in range(ss.Shunt.n):
        i = pos[str(ss.Shunt.bus.v[k])]
        inj[i] += complex(ss.Shunt.g.v[k], -ss.Shunt.b.v[k]) * abs(V[i]) ** 2
    assert np.abs(S - inj).max() * ss.config.mva < 1e-6


# ---------------------------------------------------------------- grid strength
TWO_BUS = """function mpc = twobus
mpc.version = '2';
mpc.baseMVA = 100;
mpc.bus = [
 1 3 0 0 0 0 1 1 0 132 1 1.1 0.9;
 2 1 10 0 0 0 1 1 0 132 1 1.1 0.9;
];
mpc.gen = [
 1 10 0 50 -50 1 100 1 200 0 0 0 0 0 0 0 0 0 0 0 0;
];
mpc.branch = [
 1 2 0 0.1 0 0 0 0 0 0 1 -360 360;
];
"""


def test_grid_strength_two_bus_hand_check(tmp_path):
    # generator x'' assumed 0.25 pu on its 100 MVA base, line 0.1 pu:
    # Sk'' = c * Sbase / |Z| -> bus 1: 1.1*100/0.25 = 440 MVA, bus 2: 1.1*100/0.35 = 314.3 MVA
    f = tmp_path / "twobus.m"
    f.write_text(TWO_BUS)
    spec = deepcopy(E.DEFAULT_SPEC)
    spec["source"] = {"kind": "file", "main": str(f), "name": "two bus"}
    r = E.grid_strength(spec)
    assert r["buses"]["1"]["sk_mva"] == pytest.approx(440.0, rel=1e-3)
    assert r["buses"]["2"]["sk_mva"] == pytest.approx(1.1 * 100 / 0.35, rel=1e-3)
    assert r["buses"]["2"]["ik_ka"] == pytest.approx(314.29 / (3 ** 0.5 * 132), abs=0.006)
    assert r["assumed_machines"]          # no dynamic data, so the 0.25 pu default is flagged


def test_grid_strength_practice(practice):
    r = E.grid_strength(practice)
    sk = {b: v["sk_mva"] for b, v in r["buses"].items()}
    assert not r["assumed_machines"]      # the practice grid has GENROU data
    assert sk["13"] == pytest.approx(507, rel=0.02)
    assert sk["2"] > sk["13"] > sk["14"]  # generator buses strongest, the far end weakest


# ---------------------------------------------------------------- plain-English layer
def test_explain_strength_bands():
    n = X.Namer([], [], [])
    assert X.explain_strength(dict(sk_mva=400), 100, n, 1)["status"] == "ok"
    assert X.explain_strength(dict(sk_mva=250), 100, n, 1)["status"] == "warn"
    assert X.explain_strength(dict(sk_mva=150), 100, n, 1)["status"] == "fail"
    assert X.explain_strength(None, 100, n, 1)["status"] == "skip"


def test_numbers_in_sentences_come_from_results(practice, run):
    r = check(practice, run, dict(DC, p_mw=40, q_mvar=10), n1=False, dynamics=False, size_search=False)
    lf = r["checks"][0]
    assert lf["id"] == "lf_peak"
    vio = [v for v in r["raw"]["lf_peak"]["violations"] if v["kind"] == "voltage"]
    assert vio, "the 40 MW data centre should pull voltages low"
    text = lf["sentence"] + " ".join(f["value"] for f in lf["figures"])
    # every voltage written out in the sentence is one the load flow produced
    import re
    vals = {f"{b['v']:.3f}" for b in r["raw"]["lf_peak"]["buses"]}
    for s in re.findall(r"(\d\.\d{3}) pu", text):
        assert s in vals, f"{s} pu is not a result value"


# ---------------------------------------------------------------- practice verdicts
def test_small_solar_is_green(practice, run):
    r = check(practice, run, dict(SOLAR, p_mw=30, s_mva=33))
    assert r["verdict"] == "green", r["headline"]
    assert {c["id"] for c in r["checks"]} >= {"lf_peak", "lf_light", "scr", "n1", "dyn"}


def test_big_solar_is_red(practice, run):
    r = check(practice, run, dict(SOLAR, p_mw=120, s_mva=132), size_search=False)
    assert r["verdict"] == "red", r["headline"]
    scr = next(c for c in r["checks"] if c["id"] == "scr")
    assert scr["scr"] == pytest.approx(507 / 120, rel=0.05)


def test_data_centre_size_search(practice, run):
    r = check(practice, run, dict(DC, p_mw=40, q_mvar=10), n1=False, dynamics=False)
    assert r["verdict"] in ("red", "amber")
    assert 20 < r["size_ok_mw"] < 40


def test_site_ranking_orders_by_size(practice, run):
    conn = dict(type="datacentre", kind="load", name="DC", p_mw=60, q_mvar=15, line=dict(km=5))
    r = P.site_ranking(practice, conn, dict(candidates=5), run, lambda *a: None)
    rows = r["rows"]
    assert len(rows) == 5
    rank = {"green": 0, "amber": 1, "red": 2}
    keys = [(rank[x["verdict"]], -x["max_mw"]) for x in rows]
    assert keys == sorted(keys)
    assert all(x["scr"] is None for x in rows)   # SCR applies to inverter plants only


def test_line_pu_picks_nearest_type():
    a = P.line_pu(dict(km=10), 138, 100)
    zb = 138 ** 2 / 100
    assert a["x"] == pytest.approx(0.4 * 10 / zb)


# ---------------------------------------------------------------- NZ golden (slow)
NZ = ["202008_NI_peakload_v32.raw", "202008_NI_lightload_v32.raw",
      "202008_SI_peakload_v32.raw", "202008_SI_lightload_v32.raw"]


@pytest.mark.slow
@pytest.mark.parametrize("fname", NZ)
def test_nz_cases_match_stored_solution(request, fname):
    folder = request.config.getoption("--nz")
    if not folder or not os.path.exists(os.path.join(folder, fname)):
        pytest.skip("NZ RAW files not available (pass --nz <folder>)")
    path = os.path.join(folder, fname)
    spec = deepcopy(E.DEFAULT_SPEC)
    spec["source"] = {"kind": "upload", "main": path, "name": fname}
    ss = E.build_system(spec)
    v0 = np.array(ss.Bus.v0.v)            # the solved voltages stored in the RAW file
    assert E.solve_pf(ss, True, spec=spec)
    on = np.array(ss.Bus.u.v) > 0
    d = np.abs(np.array(ss.Bus.v.v) - v0)[on]
    assert d.mean() < 0.002 and d.max() < 0.012


# ---------------------------------------------------------------- PSS/E version 35
@pytest.mark.parametrize("fname", ["IEEE_14_bus_completed_rev35.raw", "IEEE_14_bus_completed_rev35.rawx"])
def test_v35_converts_and_matches_stored_solution(tmp_path, fname):
    from gridfold_engine import psse_convert as C
    out = tmp_path / "case.raw"
    notes = C.convert_file(os.path.join(HERE, "data", fname), str(out))
    assert "converted to version 33" in notes[0]
    assert any("HVDC" in n for n in notes)            # HVDC records are converted or reported
    # the test file's HVDC and FACTS data were added without re-solving it, so the stored
    # voltages are the case without them: compare against a conversion without equivalents
    C.convert_file(os.path.join(HERE, "data", fname), str(out), use_equivalents=False)
    spec = deepcopy(E.DEFAULT_SPEC)
    spec["source"] = {"kind": "upload", "main": str(out), "name": fname}
    ss = E.build_system(spec)
    v0 = np.array(ss.Bus.v0.v)
    assert E.solve_pf(ss, True, spec=spec)
    assert np.abs(np.array(ss.Bus.v.v) - v0).max() < 1e-3


def test_raw_tokens_respect_quotes():
    from gridfold_engine import psse_convert as C
    assert C._tokens("1,'A, B', 2.0 / comment") == ["1", "'A, B'", "2.0"]
    assert C.raw_version(" 0,   100.0, 35, 0, 0, 50.0  / x") == 35


def test_connection_on_network_with_three_winding_transformers(run):
    # the South Island case has 3-winding transformers, whose midpoints ANDES names 'Bus_nnn'
    spec = deepcopy(E.DEFAULT_SPEC)
    spec["source"] = {"kind": "stock", "key": "nz_si_peak"}
    zb = 220 ** 2 / 100
    conn = dict(type="solar", kind="ibr", name="T", poi_bus=44960, p_mw=50, s_mva=55, v_set=1.0,
                r=0.08 * 10 / zb, x=0.4 * 10 / zb, b=2.85e-6 * 10 * zb)
    r = P.connection_check(spec, conn, dict(n1=False, dynamics=False, size_search=False), run, lambda *a: None)
    assert r["verdict"] in ("green", "amber", "red")
    assert r["checks"][0]["id"] == "lf_peak"


# ---------------------------------------------------------------- Studio: tables, edits, solver options
def test_network_tables_and_edits(practice):
    t = E.network_tables(practice)
    assert len(t["buses"]) == 14 and len(t["machines"]) == 5 and len(t["loads"]) == 11
    assert {b["type"] for b in t["buses"]} >= {1, 2, 3}
    assert any(b["trafo"] for b in t["branches"]) and any(not b["trafo"] for b in t["branches"])
    load = t["loads"][2]
    base = E.run_loadflow(practice)
    spec = dict(practice, edits=[dict(model="PQ", param="p0", idx=load["idx"], value=(load["p_mw"] + 30) / t["mva"])])
    r = E.run_loadflow(spec)
    assert r["summary"]["p_load"] == pytest.approx(base["summary"]["p_load"] + 30, abs=0.05)
    assert any("data change" in line for line in r["log"])


def test_solver_options_flat_start_same_answer(practice):
    a = E.run_loadflow(practice)
    b = E.run_loadflow(dict(practice, solver=dict(flat_start=True, tol=1e-8)))
    va = {x["idx"]: x["v"] for x in a["buses"]}
    assert all(abs(x["v"] - va[x["idx"]]) < 1e-3 for x in b["buses"])
    assert any("flat start" in line for line in b["log"])


# ---------------------------------------------------------------- PSS/E version 34
def test_v34_zero_impedance_merge_and_line_reactors(tmp_path):
    """A small v34 case: '@!' header lines, system-wide data, v34 generator and switched shunt
    layouts, a bus coupler below THRSHZ and line-end reactors. The answer is checked against
    pandapower's solution of the same network (bus 3 merged into bus 2)."""
    from gridfold_engine import psse_convert as C
    out = tmp_path / "case.raw"
    notes = C.convert_file(os.path.join(HERE, "data", "tiny_v34.raw"), str(out))
    assert "PSS/E version 34" in notes[0]
    assert any("zero-impedance" in n and "merged" in n for n in notes)
    r = E.run_loadflow({"source": {"kind": "upload", "main": str(out), "name": "tiny_v34.raw"}})
    assert r["converged"]
    v = {b["idx"]: b["v"] for b in r["buses"]}
    assert 3 not in v                                   # merged into bus 2
    assert v[2] == pytest.approx(1.01407, abs=2e-4)     # pandapower: 1.01407 (without the reactors: higher)


def test_sanitizer_repairs_names_and_contradictory_nomv(tmp_path):
    """PowerWorld exports put apostrophes inside quoted names; some v33 files give a winding
    NOMV that contradicts its bus kV with CW = CZ = 1 (ACTIVSg10k: 345 kV on a 138 kV bus)."""
    raw = tmp_path / "c.raw"
    raw.write_text("\n".join([
        " 0,    100.00, 33, 0, 0, 60.00       / test",
        "", "",
        "    1,'O'Donnell 1', 138.0000,3,   1,   1,   1,1.00000,   0.0000",
        "    2,'Gen        ',  13.8000,2,   1,   1,   1,1.00000,   0.0000",
        "0 / END OF BUS DATA, BEGIN LOAD DATA",
        "0 / END OF LOAD DATA, BEGIN FIXED SHUNT DATA",
        "0 / END OF FIXED SHUNT DATA, BEGIN GENERATOR DATA",
        "0 / END OF GENERATOR DATA, BEGIN BRANCH DATA",
        "0 / END OF BRANCH DATA, BEGIN TRANSFORMER DATA",
        "     1,     2,     0,'1 ',1,1,1,0.0,0.0,2,'  ',1,   1,1.0000",
        "5.0E-4,3.7E-2, 100.00",
        "1.043750,345.000,   0.000, 396.26,   0.00,   0.00,0,     0,1.1,0.9,1.01,0.99, 33, 0, 0.0, 0.0,  0.000",
        "1.000000, 13.800",
        "0 / END OF TRANSFORMER DATA, BEGIN AREA DATA",
        "Q"]))
    notes = E.sanitize_raw(str(raw))
    text = raw.read_text()
    assert "'O`Donnell 1'" in text and any("apostrophe" in n for n in notes)
    assert "1.043750,138.000," in text and any("NOMV" in n for n in notes)


def test_line_reactor_at_one_end_only(tmp_path):
    """A line reactor at the to-end only (BJ) must sit at that end: ANDES's own line model
    applies the from-end shunt at both ends, which lost such reactors on the NR case."""
    pp = pytest.importorskip("pandapower")
    from gridfold_engine import psse_convert as C
    src = open(os.path.join(HERE, "data", "tiny_v34.raw"), encoding="latin-1").read()
    a = "  0.00000, -0.50000,  0.00000, -0.50000,1,1,   300.0,   1,1.0000\n     2,     3,"
    assert a in src
    src = src.replace(a, "  0.00000,  0.00000,  0.00000, -1.00000,1,1,   300.0,   1,1.0000\n     2,     3,", 1)
    raw = tmp_path / "one_end.raw"
    raw.write_text(src, encoding="latin-1")
    out = tmp_path / "case.raw"
    C.convert_file(str(raw), str(out))
    r = E.run_loadflow({"source": {"kind": "upload", "main": str(out), "name": "one_end.raw"}})
    v = {b["idx"]: b["v"] for b in r["buses"]}
    n = pp.create_empty_network(sn_mva=100, f_hz=50)
    b = [pp.create_bus(n, 400) for _ in range(3)]
    zb = 400 ** 2 / 100
    for i, j in ((0, 1), (1, 2)):
        pp.create_line_from_parameters(n, b[i], b[j], 1, 0.002 * zb, 0.025 * zb, 1.2 / zb / (2 * np.pi * 50) * 1e9, 1)
    pp.create_shunt(n, b[1], q_mvar=100, p_mw=0)          # line 1: 100 Mvar at its to-end (bus 2)
    for k in (1, 2):
        pp.create_shunt(n, b[k], q_mvar=50, p_mw=0)       # line 2: 50 Mvar at each end
    pp.create_ext_grid(n, b[0], vm_pu=1.03)
    pp.create_load(n, b[1], 300, 80)
    pp.create_gen(n, b[2], 150, vm_pu=1.02)
    pp.runpp(n, tolerance_mva=1e-9)
    assert v[2] == pytest.approx(float(n.res_bus.vm_pu[b[1]]), abs=2e-4)
