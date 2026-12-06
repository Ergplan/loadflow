"""The agent loop with a scripted stand-in for the model (no API key needed)."""
from types import SimpleNamespace as NS

from gridfold_engine import agent as A


class Script:
    """Replays a fixed plan: each call returns the next list of content blocks."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen = []
        self.messages = self

    def create(self, **kw):
        self.seen.append(kw["messages"][-1])
        return NS(content=self.turns.pop(0))


def tool(i, name, **inp):
    return NS(type="tool_use", id=f"t{i}", name=name, input=inp)


def text(s):
    return NS(type="text", text=s)


def test_agent_runs_a_plan_on_the_practice_grid(practice, run):
    script = Script([
        [text("Finding the bus."), tool(1, "find_buses", query="Solar Park")],
        [tool(2, "solve_loadflow")],
        [tool(3, "bus_report", bus="13"), tool(4, "short_circuit", buses=["13"])],
        [tool(5, "set_data", changes=[dict(kind="load", id="PQ_10", field="p_mw", value=40)]), tool(6, "solve_loadflow")],
        [tool(7, "dc_contingency")],
        [text("Solar Park holds 98% voltage; done.")],
    ])
    steps = []
    out = A.run_agent("check Solar Park", practice, {"selected_bus": "13"}, run, lambda *a: None, steps, client=script)
    assert out["answer"].startswith("Solar Park")
    names = [s["tool"] for s in steps if s["tool"]]
    assert names == ["find_buses", "solve_loadflow", "bus_report", "short_circuit", "set_data", "solve_loadflow", "dc_contingency"]
    assert not any("failed" in s["summary"] for s in steps)
    kinds = [a["type"] for a in out["artifacts"]]
    assert {"lf", "select", "sc", "edits", "dcc"} <= set(kinds)
    assert out["edits"] and out["edits"][0]["model"] == "PQ"
    # the tool results the model saw are compact JSON with real numbers
    last_results = script.seen[3]["content"]
    assert "sk_mva" in last_results[1]["content"]
