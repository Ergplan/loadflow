"""Security-constrained redispatch and N-1-1 (DC, checked against direct solves)."""
import numpy as np

from gridfold_engine import linear as L
from gridfold_engine import opf as O

RATED = {"source": {"kind": "stock", "key": "practice"}, "limits": {"default_rating_mva": 60}}


def test_redispatch_makes_the_case_n1_secure():
    before = L.dc_contingency(RATED)
    assert before["with_overloads"] > 0
    r = O.redispatch(RATED, contingencies=True, verify_ac=False)
    assert r["status"] == "optimal" and not r["remaining"] and r["edits"]
    after = L.dc_contingency({**RATED, "edits": r["edits"]})
    assert after["with_overloads"] == 0
    # total generation unchanged (the DC model has no losses)
    assert abs(sum(c["change"] for c in r["changes"])) < 0.5


def test_least_cost_moves_towards_the_cheap_unit():
    r = O.redispatch(RATED, contingencies=False, costs={"default": 30, "4": 10}, verify_ac=False)
    ch = {str(c["idx"]): c["change"] for c in r["changes"]}
    assert ch.get("4", 0) > 0 and r["cost_change"] < 0


def test_overloads_generation_cannot_clear_are_reported():
    r = O.redispatch({"source": {"kind": "stock", "key": "nz_si_peak"}}, contingencies=True, verify_ac=False)
    assert r["status"] == "optimal" and r["remaining"]
    assert any("TIM" in x["branch"] for x in r["remaining"])


def test_n_1_1_matches_a_direct_solve():
    r = O.n_1_1(RATED, verify_ac=0)
    assert r["pairs"]
    p = r["pairs"][0]
    net = L._Net({**RATED, "edits": [dict(model="Line", idx=i, param="u", value=0) for i in p["first"] + p["second"]]})
    f = net.flows(net.solve(net.P))
    rate = np.where(net.rate > 0, net.rate, 60)
    assert abs(float(np.max(np.abs(f) / rate)) * 100 - p["loading"]) < 0.2


def test_n_1_1_trips_three_winding_transformers_whole():
    r = O.n_1_1({"source": {"kind": "stock", "key": "nz_si_peak"}}, verify_ac=0)
    assert any(len(p["first"]) == 3 or len(p["second"]) == 3 for p in r["pairs"]) or r["elements"] < 444
    net = L._Net({"source": {"kind": "stock", "key": "nz_si_peak"}})
    els, names = O._elements(net)
    assert sorted(i for e in els for i in e) == list(range(len(net.br)))
    assert any(len(e) == 3 and n.startswith("3-wdg transformer") for e, n in zip(els, names, strict=True))
