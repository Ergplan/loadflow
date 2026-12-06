"""The engine API only accepts built-in or uploaded cases, keeps study settings in bounds,
and caps use of the AI agent."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from gridfold_engine import api


@pytest.mark.parametrize("src", [
    {"kind": "file", "main": "/etc/passwd"},
    {"kind": "upload", "main": "/tmp/x.raw"},
    {"kind": "case", "id": "../../etc"},
    {"kind": "case", "id": "abc"},
    {"kind": "stock", "key": "nope"},
    {},
])
def test_paths_on_the_engine_cannot_be_named(src):
    with pytest.raises(HTTPException):
        api.full_spec({"source": src})


def test_known_sources_pass():
    api.full_spec({"source": {"kind": "stock", "key": "practice"}})
    api.full_spec({"source": {"kind": "case", "id": "0123456789abcdef"}})


def test_routes_reject_a_file_path(monkeypatch):
    monkeypatch.setattr(api, "TOKEN", "t")
    c = TestClient(api.app)
    r = c.post("/network", json={"spec": {"source": {"kind": "file", "main": "/etc/hosts"}}}, headers={"x-engine-token": "t"})
    assert r.status_code == 400
    r = c.post("/jobs", json={"kind": "raw", "spec": {"source": {"kind": "file", "main": "/etc/hosts.raw"}}},
               headers={"x-engine-token": "t"})
    assert r.status_code == 400
    assert c.post("/network", json={"spec": {}}).status_code == 401


def test_settings_are_clamped():
    p = api._clamp({"step": 1e-9, "max_scale": 100, "tf": 1e6, "buses": list(range(5000)), "c": "x"})
    assert p["step"] == 0.005 and p["max_scale"] == 5.0 and p["tf"] == 60 and len(p["buses"]) == 2000 and "c" not in p


def test_agent_limits(monkeypatch):
    monkeypatch.setattr(api, "AI_PER_HOUR", 2)
    monkeypatch.setattr(api, "AI_PER_DAY", 3)
    api._ai_log.clear()
    assert api._ai_allowed("a") is None and api._ai_allowed("a") is None
    assert "hour" in api._ai_allowed("a")
    assert api._ai_allowed("b") is None
    assert "today" in api._ai_allowed("c")
    api._ai_log.clear()
