"""Saving the case back to RAW: unchanged without edits, and an exported case solves like the edited one."""
from gridfold_engine import core as E
from gridfold_engine import raw_export as R

NZ = {"source": {"kind": "stock", "key": "nz_si_peak"}}


def _volts(r):
    return {str(b["idx"]): b["v"] for b in r["buses"]}


def test_split_join_keeps_quotes_and_comments():
    line = " 41030,'ABY 33, A  ', 33.0000,1   / comment, with comma"
    toks, cm = R.split_rec(line)
    assert toks[1] == "'ABY 33, A  '" and cm.startswith("/")
    assert R.join_rec(toks, cm).replace(" /", "/") == line.replace(" /", "/")


def test_no_edits_rewrites_only_the_heading():
    main, _, _ = E.source_paths(NZ)
    orig = open(main, encoding="latin-1").read().split("\n")
    new = R.export_raw(NZ, with_solution=False)["text"].split("\n")
    assert len(orig) == len(new)
    assert [i for i, (a, b) in enumerate(zip(orig, new)) if a != b] == [1]


def test_edited_case_round_trips(tmp_path):
    t = E.network_tables(NZ)
    ld = t["loads"][3]
    br = [b for b in t["branches"] if not b["trafo"]][5]
    tr = [b for b in t["branches"] if b["trafo"] and "_" not in str(b["bus2"])][2]
    m = [x for x in t["machines"] if x["u"]][4]
    edits = [dict(model="PQ", idx=ld["idx"], param="p0", value=ld["p_mw"] / 100 * 1.5),
             dict(model="Line", idx=br["idx"], param="x", value=br["x"] * 1.3),
             dict(model="Line", idx=tr["idx"], param="tap", value=tr["tap"] * 1.0125),
             dict(model=m["model"], idx=m["idx"], param="v0", value=1.03)]
    spec = {**NZ, "edits": edits, "load_scale": 0.9}
    out = R.export_raw(spec, with_solution=False)
    f = tmp_path / "edited.raw"
    f.write_text(out["text"], encoding="latin-1")
    a = E.run_loadflow(spec)
    b = E.run_loadflow({"source": {"kind": "file", "main": str(f), "name": "exported"}})
    va, vb = _volts(a), _volts(b)
    assert max(abs(va[k] - vb[k]) for k in va) < 2e-4
    assert abs(a["summary"]["p_loss"] - b["summary"]["p_loss"]) < 0.05


def test_solution_with_adjustment_round_trips(tmp_path):
    spec = {**NZ, "solver": {"adjust_taps": True, "adjust_shunts": True}}
    out = R.export_raw(spec, with_solution=True)
    f = tmp_path / "solved.raw"
    f.write_text(out["text"], encoding="latin-1")
    a = E.run_loadflow(spec)
    b = E.run_loadflow({"source": {"kind": "file", "main": str(f), "name": "exported"}})
    va, vb = _volts(a), _volts(b)
    assert max(abs(va[k] - vb[k]) for k in va) < 5e-4
