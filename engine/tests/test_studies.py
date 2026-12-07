"""DC load flow, distribution factors, DC contingency, transfer limit, PV/QV curves and data checks."""
import numpy as np
import pytest

from gridfold_engine import core as E
from gridfold_engine import linear as L
from gridfold_engine import studies as S


def test_dc_loadflow_close_to_ac(practice):
    r = L.dc_loadflow(practice)
    diffs = [abs(b["diff"]) for b in r["branches"] if b.get("diff") is not None]
    assert diffs and max(diffs) < 5.0          # a lossy 14-bus grid: DC within a few MW of AC


def test_ptdf_matches_a_perturbed_dc_solve(practice):
    net = L._Net(practice)
    H = net.ptdf()
    base = net.flows(net.solve(net.P))
    k = next(i for i, b in enumerate(net.bus_ids) if i != net.ref)
    P2 = net.P.copy()
    P2[k] += 10.0                               # 10 MW more at bus k, taken at the swing bus
    d = net.flows(net.solve(P2)) - base
    assert np.allclose(d, H[:, k] * 10.0, atol=1e-6)


def test_lodf_matches_opening_the_branch(practice):
    net = L._Net(practice)
    H = net.ptdf()
    Lm = net.lodf(H)
    fl = net.flows(net.solve(net.P))
    k = next(i for i in range(len(net.br)) if not np.isnan(Lm[:, i]).any())
    post = fl + Lm[:, k] * fl[k]
    edits = [dict(model="Line", param="u", idx=net.br_idx[k], value=0)]
    net2 = L._Net({**practice, "edits": edits})
    fl2 = dict(zip(net2.br_idx, net2.flows(net2.solve(net2.P))))
    for i, b in enumerate(net.br_idx):
        if i != k and b in fl2:
            assert abs(post[i] - fl2[b]) < 1e-6


def test_dc_contingency_and_transfer_need_ratings(practice):
    with pytest.raises(E.StudyError, match="Rate A"):
        L.transfer_limit(practice, {"zones": [1]}, {"zones": [2]})
    rated = {**practice, "limits": {"default_rating_mva": 60}}
    r = L.dc_contingency(rated)
    assert r["total"] == 20 and r["with_overloads"] >= 1
    t = L.transfer_limit(rated, {"zones": [1]}, {"zones": [2]})
    assert t["base_limit_mw"] > 0 and t["fcitc_mw"] <= t["base_limit_mw"]


def test_pv_curve_reaches_a_nose_with_constant_power_loads(practice):
    r = S.pv_curve(practice, step=0.25)
    assert r["margin_pct"] > 50
    v = next(iter(r["curves"].values()))
    assert v[-1] < 0.8 < v[0]                   # the voltage falls away towards the nose


def test_qv_curve_finds_the_bottom(practice):
    r = S.qv_curve(practice, 14, step=0.05)
    assert r["turned"] and r["margin_mvar"] > 0
    with pytest.raises(E.StudyError):
        S.qv_curve(practice, 1)                 # a generator bus


def test_data_checks_runs(practice):
    r = S.data_checks(practice)
    assert "items" in r and isinstance(r["log"], list)


def test_flat_start_falls_back_and_says_so():
    nz = {"source": {"kind": "stock", "key": "nz_si_peak"}}
    base = E.run_loadflow(nz)
    r = E.run_loadflow({**nz, "solver": {"flat_start": True}})
    assert r["converged"] and r.get("flat_start_failed")
    assert any("Flat start" in line for line in r["log"])
    va = {str(b["idx"]): b["v"] for b in base["buses"]}
    assert max(abs(va[str(b["idx"])] - b["v"]) for b in r["buses"]) < 1e-6
    c = E.run_contingency({**nz, "solver": {"flat_start": True}}, True, 60, "44960", 1)
    assert c["results"]                                  # other studies get the same fallback


def test_factors_by_column_and_row_match_the_full_matrices():
    """Large networks use factor columns/rows from one factorisation; they must equal the full matrices."""
    import numpy as np
    from gridfold_engine import linear as L
    net = L._Net({"source": {"kind": "stock", "key": "nz_si_peak"}})
    H = net.ptdf()
    rows = [0, 5, len(net.br) - 1]
    assert np.allclose(net.ptdf_rows(rows), H[rows], atol=1e-10)
    Lm = net.lodf(H)
    ks = np.arange(len(net.br))
    got = np.hstack([c for _, c in net.lodf_batches(ks, batch=37)])
    assert np.allclose(np.nan_to_num(got, nan=9), np.nan_to_num(Lm, nan=9), atol=1e-8)
    l, k, v, island = net.lodf_sparse(0.0)
    assert np.allclose(v, Lm[l, k]) and (island == np.isnan(Lm).any(axis=0)).all()
