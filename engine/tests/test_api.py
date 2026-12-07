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


def _zip(files: dict) -> bytes:
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def test_zip_and_gzip_uploads_are_opened_in_memory():
    import gzip
    name, data, dname, dyr = api._unpack("case.zip", _zip({"x/NR case.raw": b"RAW", "x/m.dyr": b"DYR", "__MACOSX/._a.raw": b"?"}), 1000)
    assert (name, data, dname, dyr) == ("NR case.raw", b"RAW", "m.dyr", b"DYR")
    assert api._unpack("a.raw.gz", gzip.compress(b"RAW"), 1000)[:2] == ("a.raw", b"RAW")
    with pytest.raises(HTTPException) as e:
        api._unpack("two.zip", _zip({"a.raw": b"1", "b.raw": b"2"}), 1000)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:                  # a zip bomb stops at the size limit
        api._unpack("big.zip", _zip({"a.raw": b"0" * 5000}), 1000)
    assert e.value.status_code == 413
    with pytest.raises(HTTPException) as e:
        api._unpack("big.raw.gz", gzip.compress(b"0" * 5000), 1000)
    assert e.value.status_code == 413


def test_scope_is_cleaned():
    p = api._clamp({"scope": {"kv_min": "400", "areas": list(range(900)), "evil": "/etc"}})
    assert p["scope"]["kv_min"] == 400.0 and len(p["scope"]["areas"]) == 500 and "evil" not in p["scope"]
    assert api._clamp({"scope": "x"})["scope"] is None
