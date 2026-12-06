"""Unbalanced faults: checked against pandapower (IEC 60909) and by hand."""
import copy
import math

import pytest

from gridfold_engine import core as E
from gridfold_engine import faults as F

THREE_BUS = """function mpc = three
mpc.version = '2';
mpc.baseMVA = 100;
mpc.bus = [
 1 3 0 0 0 0 1 1 0 220 1 1.1 0.9;
 2 1 0 0 0 0 1 1 0 220 1 1.1 0.9;
 3 1 20 5 0 0 1 1 0 33 1 1.1 0.9;
];
mpc.gen = [
 1 20 0 50 -50 1 100 1 200 0 0 0 0 0 0 0 0 0 0 0 0;
];
mpc.branch = [
 1 2 0.005 0.05 0 0 0 0 0 0 1 -360 360;
 2 3 0.005 0.1 0 0 0 0 1 0 1 -360 360;
];
"""


@pytest.fixture
def three(tmp_path):
    f = tmp_path / "three.m"
    f.write_text(THREE_BUS)
    sp = copy.deepcopy(E.DEFAULT_SPEC)
    sp["source"] = {"kind": "file", "main": str(f), "name": "three bus"}
    # the source: X1 = X2 = 0.25 pu, grounded with X0 = 0.3 pu
    sp["seq"] = {"machine": {"1": {"x2": 0.25, "x0": 0.3, "grounded": True}}}
    return sp


def _pandapower_three_bus():
    pp = pytest.importorskip("pandapower")
    import pandapower.shortcircuit as sc
    net = pp.create_empty_network(sn_mva=100)
    b1, b2, b3 = pp.create_bus(net, 220), pp.create_bus(net, 220), pp.create_bus(net, 33)
    # an external grid of 400 MVA at c = 1.0 is X = 0.25 pu on 100 MVA
    pp.create_ext_grid(net, b1, s_sc_max_mva=440, s_sc_min_mva=400, rx_max=0.0, rx_min=0.0,
                       x0x_max=1.2, x0x_min=1.2, r0x0_max=0.0, r0x0_min=0.0)
    zb = 220 ** 2 / 100
    pp.create_line_from_parameters(net, b1, b2, 1.0, r_ohm_per_km=0.005 * zb, x_ohm_per_km=0.05 * zb, c_nf_per_km=0,
                                   max_i_ka=10, r0_ohm_per_km=0.015 * zb, x0_ohm_per_km=0.15 * zb, c0_nf_per_km=0)
    vk = math.hypot(0.1, 0.005) * 100
    pp.create_transformer_from_parameters(net, b2, b3, sn_mva=100, vn_hv_kv=220, vn_lv_kv=33, vk_percent=vk,
                                          vkr_percent=0.5, pfe_kw=0, i0_percent=0, vector_group="YNd", vk0_percent=vk,
                                          vkr0_percent=0.5, mag0_percent=1e9, mag0_rx=0, si0_hv_partial=0.9)
    pp.create_load(net, b3, 20, 5)
    net.line["endtemp_degree"] = 20.0
    out = {}
    for f in ("3ph", "2ph", "1ph"):
        sc.calc_sc(net, fault=f, case="min")       # the min case: c = 1.0 and no transformer correction factor
        out[f] = list(net.res_bus_sc.ikss_ka.values)
    return out


def test_faults_match_pandapower(three):
    ref = _pandapower_three_bus()
    r = F.run_faults(three, c=1.0)
    ours = {str(b["bus"]): b for b in r["buses"]}
    for i, bus in enumerate(("1", "2", "3")):
        assert ours[bus]["3ph"]["i_ka"] == pytest.approx(ref["3ph"][i], rel=2e-3)
        assert ours[bus]["ll"]["i_ka"] == pytest.approx(ref["2ph"][i], rel=2e-3)
        assert ours[bus]["slg"]["i_ka"] == pytest.approx(ref["1ph"][i], rel=2e-3, abs=2e-3)
    assert ours["3"]["slg"]["i_ka"] < 1e-3          # the delta side has no path to ground


def test_llg_by_hand(three):
    r = F.run_faults(three, c=1.0, buses=["1"])
    b = r["buses"][0]
    z1, z2, z0 = 0.25j, 0.25j, 1 / (1 / 0.3j + 1 / (0.015 + 0.15j + 0.005 + 0.1j))
    ie = 3 * abs(z2) / abs(z1 * z2 + z2 * z0 + z0 * z1)          # earth current, pu
    ib = 100 / (math.sqrt(3) * 220)
    assert b["llg"]["ie_ka"] == pytest.approx(ie * ib, rel=2e-3)


def test_fault_detail_contributions_add_up(three):
    r = F.run_faults(three, c=1.0, detail_bus="2", types=["slg", "3ph"])
    d = r["detail"]["by_type"]
    # at bus 2 the fault is fed only through the line from bus 1 and, in zero sequence, the YNd winding
    line = next(x for x in d["3ph"]["branches"] if x["branch"] == "Line_1")
    total = next(b for b in r["buses"] if str(b["bus"]) == "2")["3ph"]["i_ka"]
    assert line["i_ka"] == pytest.approx(total, rel=1e-3)


def test_faults_on_practice_list_assumptions(practice):
    r = F.run_faults(practice)
    assert r["assumptions"] and all(b["slg"]["i_ka"] > 0 for b in r["buses"])
    three = {str(b["bus"]): b["3ph"]["sk_mva"] for b in r["buses"]}
    strength = E.grid_strength(practice)["buses"]
    assert three["13"] == pytest.approx(strength["13"]["sk_mva"], rel=1e-3)
