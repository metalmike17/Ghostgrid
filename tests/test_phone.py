"""Phone access: pairing, and what a phone may and may not do. The phone listener is recognised by its socket port."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
testclient = pytest.importorskip("fastapi.testclient")

import phone  # noqa: E402
import server  # noqa: E402

H = {"X-GG-Token": server.TOKEN}


@pytest.fixture
def pairing(tmp_path, monkeypatch):
    p = phone.Pairing(tmp_path / "phones.json")
    monkeypatch.setattr(phone, "pairing", p)
    monkeypatch.setattr(phone, "PORT", 7079)
    monkeypatch.setitem(server.SETTINGS, "phone_osint", False)
    monkeypatch.setitem(server.SETTINGS, "advanced_osint", True)
    return p


def client(port=7079, **kw):
    return testclient.TestClient(server.app, base_url=f"https://testserver:{port}", follow_redirects=False, **kw)


@pytest.fixture
def paired(pairing):
    c = client()
    assert c.post("/pair", data={"pin": pairing.new_pin(), "name": "Pixel"}).status_code == 303
    return c


# ---------------------------------------------------------------- pairing
def test_pin_is_8_digits_and_single_use(pairing):
    pin = pairing.new_pin()
    assert len(pin) == 8 and pin.isdigit()
    assert pairing.redeem(pin, "a") and pairing.redeem(pin, "b") is None


def test_pin_expires_after_5_minutes(pairing, monkeypatch):
    pin, now = pairing.new_pin(), phone.time.monotonic()
    monkeypatch.setattr(phone.time, "monotonic", lambda: now + 301)
    assert pairing.redeem(pin, "a") is None


def test_pin_dies_after_5_wrong_tries(pairing):
    pin = pairing.new_pin()
    wrong = "00000000" if pin != "00000000" else "11111111"
    for _ in range(5):
        assert pairing.redeem(wrong, "a") is None
    assert pairing.redeem(pin, "a") is None


def test_no_pin_means_nothing_works(pairing):
    assert pairing.redeem("", "a") is None and pairing.redeem("None", "a") is None


def test_only_a_hash_is_stored_owner_only(pairing):
    cookie = pairing.redeem(pairing.new_pin(), "Pixel")
    assert cookie not in pairing.path.read_text() and pairing.check(cookie)
    assert pairing.path.stat().st_mode & 0o777 == 0o600
    assert not any("hash" in d for d in pairing.devices())


def test_damaged_file_locks_out_instead_of_crashing(pairing):
    pairing.path.write_text("{broken")
    assert pairing.check("x") is False and pairing.devices() == []


# ---------------------------------------------------------------- unpaired phones get nothing
def test_unpaired_phone_never_sees_the_token(pairing):
    c = client()
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/pair" and server.TOKEN not in r.text
    assert server.TOKEN not in c.get("/pair").text


@pytest.mark.parametrize("path", ["/api/status", "/api/cases", "/static/app.js", "/static/index.html"])
def test_unpaired_phone_is_refused_even_with_the_token(pairing, path):
    assert client().get(path, headers=H).status_code == 401


def test_headers_cannot_make_a_phone_look_local(pairing):
    fake = {**H, "Host": "127.0.0.1:7077", "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Port": "7077"}
    assert client().get("/api/status", headers=fake).status_code == 401


@pytest.mark.parametrize("path", ["/manifest.webmanifest", "/sw.js", "/pair"])
def test_install_files_are_open(pairing, path):
    assert client().get(path).status_code == 200


def test_wrong_pin_page(pairing):
    pairing.new_pin()
    r = client().post("/pair", data={"pin": "x", "name": "a"})
    assert r.status_code == 403 and "set-cookie" not in r.headers


# ---------------------------------------------------------------- paired phones
def test_cookie_flags(pairing):
    r = client().post("/pair", data={"pin": pairing.new_pin(), "name": "Pixel"})
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "secure" in ck and "samesite=strict" in ck


def test_paired_phone_opens_the_app(paired):
    r = paired.get("/")
    assert r.status_code == 200 and server.TOKEN in r.text and "GG_PHONE = true" in r.text
    assert paired.get("/api/settings", headers=H).status_code == 200
    assert paired.get("/api/settings").status_code == 403      # page token still needed


BLOCKED = [("POST", "/api/settings"), ("POST", "/api/settings/reset"), ("POST", "/api/keys"), ("POST", "/api/keys/test/hunter"),
           ("POST", "/api/cases/open-folder"), ("POST", "/api/insta/open"), ("POST", "/api/insta/install"),
           ("GET", "/api/phone/status"), ("POST", "/api/phone/pin"), ("DELETE", "/api/phone/devices/x")]
OSINT = [("POST", "/api/osint/run/sherlock"), ("POST", "/api/osint/install/sherlock"),
         ("GET", "/api/ghunt/status")]


@pytest.mark.parametrize("method,path", BLOCKED + OSINT)
def test_blocked_on_phone(paired, method, path):
    assert paired.request(method, path, headers=H).status_code == 403


@pytest.mark.parametrize("path", ["//api/settings", "/api//settings", "/api/settings/", "/api/x/../settings", "/API/settings", "/api/%73ettings"])
def test_path_tricks_do_not_change_settings(paired, monkeypatch, path):
    monkeypatch.setattr(server, "save_settings", lambda s: pytest.fail("settings were changed from a phone"))
    assert paired.post(path, headers=H, json={"phone_osint": True}).status_code >= 400


def test_osint_switch_opens_only_osint(paired, monkeypatch):
    monkeypatch.setitem(server.SETTINGS, "phone_osint", True)
    assert paired.get("/api/ghunt/status", headers=H).status_code == 200
    assert paired.post("/api/settings", headers=H, json={}).status_code == 403
    monkeypatch.setitem(server.SETTINGS, "advanced_osint", False)
    assert paired.get("/api/ghunt/status", headers=H).status_code == 403


def test_removed_phone_is_out_immediately(paired, pairing):
    dev = pairing.devices()[0]
    assert dev["name"] == "Pixel"
    assert client(7077).delete(f"/api/phone/devices/{dev['id']}", headers=H).status_code == 200
    assert paired.get("/api/status", headers=H).status_code == 401


# ---------------------------------------------------------------- the PC side is unchanged
def test_pc_needs_no_pairing(pairing):
    c = client(7077)
    r = c.get("/")
    assert r.status_code == 200 and server.TOKEN in r.text and "GG_PHONE = false" in r.text
    st = c.get("/api/phone/status", headers=H).json()
    assert st["devices"] == [] and st["listening"] is True
    assert c.get("/api/phone/status").status_code == 403


def test_pc_makes_a_working_pin(pairing):
    pin = client(7077).post("/api/phone/pin", headers=H).json()["pin"]
    assert client().post("/pair", data={"pin": pin, "name": "x"}).status_code == 303


def test_manifest_is_installable(pairing):
    m = json.loads(client().get("/manifest.webmanifest").text)
    assert m["display"] == "standalone" and m["start_url"] == "/" and {"192x192", "512x512"} <= {i["sizes"] for i in m["icons"]}
    c = client()
    assert all(c.get(i["src"]).status_code == 200 for i in m["icons"])
