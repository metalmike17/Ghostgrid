"""Server rules: the token check and the Advanced OSINT switch (enforced on the server, not just hidden in the page)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
fastapi_testclient = pytest.importorskip("fastapi.testclient")

import server  # noqa: E402

client = fastapi_testclient.TestClient(server.app)
H = {"X-GG-Token": server.TOKEN}


def test_token_required():
    assert client.get("/api/status").status_code == 403


@pytest.mark.parametrize("path", ["/api/ghunt/status"])
def test_advanced_routes_blocked_when_off(monkeypatch, path):
    monkeypatch.setitem(server.SETTINGS, "advanced_osint", False)
    r = client.get(path, headers=H)
    assert r.status_code == 403 and "Advanced OSINT" in r.json()["error"]


def test_ghunt_hidden_from_tool_list_when_off(monkeypatch):
    monkeypatch.setitem(server.SETTINGS, "advanced_osint", False)
    ids = [t["id"] for t in client.get("/api/osint/tools", headers=H).json()]
    assert "ghunt" not in ids and "sherlock" in ids
    assert client.post("/api/osint/run/ghunt", headers=H, data={"args": "--help"}).status_code == 403


def test_advanced_routes_open_when_on(monkeypatch):
    monkeypatch.setitem(server.SETTINGS, "advanced_osint", True)
    assert client.get("/api/ghunt/status", headers=H).status_code != 403
    assert "ghunt" in [t["id"] for t in client.get("/api/osint/tools", headers=H).json()]


def test_status_reports_capabilities():
    s = client.get("/api/status", headers=H).json()
    assert isinstance(s["lite"], bool) and set(s["caps"]) >= {"ocr", "geoclip", "streetclip", "streetmatch", "ai_detector"}


def test_timeline_route():
    r = client.post("/api/timeline", headers=H, json={"state": {"images": []}, "created": 1, "updated": 2})
    assert r.status_code == 200 and r.json()["flags"] == []
