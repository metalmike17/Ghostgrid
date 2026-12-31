"""DUEL rules, with fake photos and a fake AI (no models, no network)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import duel  # noqa: E402
import server  # noqa: E402

PARIS, LYON, TOKYO = (48.8566, 2.3522), (45.764, 4.8357), (35.6762, 139.6503)


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(duel, "STATS_FILE", tmp_path / "duel.json")
    monkeypatch.setattr(duel, "CACHE", tmp_path / "cache")


def make(mode="hard", ai=LYON, ai_error=None):
    deps = {"cities": [], "haversine_km": server.haversine_km, "place_name": lambda a, b: "near Paris",
            "reverse_cc": lambda pts: ["JP" if p[1] > 100 else "FR" for p in pts]}
    m = duel.Match(mode, deps, home=PARIS)
    m.rounds = [{"id": str(i), "group": None, "truth": PARIS, "by": "ana", "captured": "2024-05", "ai": ai,
                 "ai_error": ai_error, "clues": None, "clues_done": True, "you": None, "locked": False}
                for i in range(duel.ROUNDS)]
    return m


def play(m, point):
    return [m.guess(i, point) for i in range(duel.ROUNDS)][-1]


def test_points_curve():
    assert duel.points(0, "hard") == 5000 and duel.points(None, "hard") == 0
    assert duel.points(2000, "hard") == duel.points(10, "local") == 1839


def test_closest_wins_and_no_pin_loses():
    assert duel.round_winner(1, 2) == "you" and duel.round_winner(2, 1) == "ai"
    assert duel.round_winner(None, 9000) == "ai" and duel.round_winner(None, None) == "draw"


def test_wrapped_map_pin_is_normalised():
    assert duel.norm_point(10, 200) == (10, -160)
    m = make()
    assert m.guess(0, (PARIS[0], PARIS[1] + 360))["you"]["km"] < 0.01


@pytest.mark.parametrize("bad", [(float("nan"), 0), ("x", 0), (None, 1)])
def test_junk_pin_rejected_and_round_stays_open(bad):
    m = make()
    with pytest.raises((ValueError, TypeError)):
        m.guess(0, bad)
    assert not m.rounds[0]["locked"]


def test_locking_twice_keeps_the_first_pin():
    m = make()
    a = m.guess(0, TOKYO)
    assert m.guess(0, PARIS)["you"] == a["you"]


def test_rounds_open_in_order_and_reveal_needs_a_lock():
    m = make()
    with pytest.raises(ValueError):
        m.guess(1, PARIS)
    with pytest.raises(ValueError):
        m.reveal(0)


def test_state_gives_nothing_away():
    assert set(make().state()) == {"id", "mode", "rounds", "seconds", "ready", "error"}


def test_reveal_waits_for_the_ai():
    m = make(ai=None)
    assert m.guess(0, PARIS) == {"pending": True}
    m.rounds[0]["ai"] = LYON
    assert m.reveal(0)["winner"] == "you"


def test_finished_match_is_recorded_once():
    m = make()
    assert play(m, PARIS)["final"] == {"you": 25000, "ai": 5 * duel.points(server.haversine_km(PARIS, LYON), "hard"),
                                       "winner": "you", "recorded": True}
    m.reveal(4)
    s = duel.load_stats()
    assert s["record"]["hard"] == {"w": 1, "l": 0, "d": 0} and s["best_streak"] == 1


def test_loss_resets_streak_and_counts_missed_country():
    play(make(), PARIS)
    play(make(), TOKYO)
    s = duel.public_stats(lambda cc: cc)
    assert (s["streak"], s["best_streak"]) == (0, 1)
    assert s["missed"] == {"you": [{"country": "FR", "missed": 5, "seen": 10}], "ai": []}


def test_local_match_leaves_countries_alone():
    play(make("local"), TOKYO)
    s = duel.load_stats()
    assert s["record"]["local"]["l"] == 1 and s["countries"] == {}


def test_ai_failure_voids_the_match():
    r = play(make(ai=None, ai_error="boom"), PARIS)
    assert r["winner"] == "void" and r["final"]["recorded"] is False
    assert duel.load_stats()["record"]["hard"]["w"] == 0


@pytest.mark.parametrize("junk", ["{oops", "[]", '{"record": 3}'])
def test_damaged_record_is_set_aside(junk):
    duel.STATS_FILE.write_text(junk)
    assert duel.load_stats()["streak"] == 0
    assert duel.STATS_FILE.with_suffix(".json.bad").read_text() == junk


def test_every_famous_city_exists():
    found = {(c["name"], c["countrycode"]) for c in duel.famous_cities(server.geonames()["cities"])}
    assert set(duel.FAMOUS) - found == set()


def test_local_spots_stay_near_home():
    pick = duel.spot_picker("local", [], home=PARIS)
    assert all(server.haversine_km(PARIS, pick()[:2]) <= duel.LOCAL_KM * 1.02 for _ in range(300))


def test_local_needs_a_home():
    with pytest.raises(ValueError):
        duel.Match("local", {})


def test_add_refuses_same_city_and_neighbouring_photos():
    m = make()
    m.rounds = []
    m.dir.mkdir(parents=True)
    img = lambda i, la, lo: ({"id": i, "computed_geometry": {"coordinates": [lo, la]}}, b"x", b"y")  # noqa: E731
    assert m._add((0, 0, 0, "Paris"), img("a", *PARIS))
    assert not m._add((0, 0, 0, "Paris"), img("b", *LYON))
    assert not m._add((0, 0, 0, None), img("c", PARIS[0] + .001, PARIS[1]))
    assert m._add((0, 0, 0, "Lyon"), img("d", *LYON))


def test_routes_need_token_and_hide_location(monkeypatch):
    from fastapi.testclient import TestClient
    c, h = TestClient(server.app), {"X-GG-Token": server.TOKEN}
    m = make()
    m.dir.mkdir(parents=True)
    (m.dir / "0.jpg").write_bytes(b"\xff\xd8jpeg")
    monkeypatch.setattr(server, "_duel", m)
    assert c.get(f"/api/duel/match/{m.id}").status_code == 403
    assert c.get(f"/api/duel/match/{m.id}", headers=h).json()["ready"] == 5
    assert c.get(f"/api/duel/match/{m.id}/photo/0", headers=h).content == b"\xff\xd8jpeg"
    assert c.get(f"/api/duel/match/{m.id}/photo/1", headers=h).status_code == 404   # round 2 isn't open yet
    assert c.get(f"/api/duel/match/{m.id}/round/0", headers=h).status_code == 400
    assert c.get("/api/duel/match/nope", headers=h).status_code == 404
    r = c.post(f"/api/duel/match/{m.id}/round/0", headers=h, json={"lat": PARIS[0], "lon": PARIS[1]})
    assert r.json()["winner"] == "you"
    assert c.post(f"/api/duel/match/{m.id}/round/1", headers=h, json={"lat": "x", "lon": 1}).status_code == 400
    assert json.loads(c.get("/api/duel/stats", headers=h).text)["home"] is None


def test_new_match_waits_for_the_old_ai_then_frees_the_gpu(monkeypatch):
    import threading
    log, release = [], threading.Event()
    old = threading.Thread(target=lambda: (release.wait(5), log.append("old done")))
    old.start()
    m = make()
    for r in m.rounds:
        r["ai"] = None
    m.photos_done.set()
    m.deps.update(unload_vlm=lambda: log.append("unload"), clues=lambda p, last: log.append("clue"),
                  fast=lambda p: log.append("fast") or {}, fuse=lambda r: (1, 2))
    t = threading.Thread(target=m._think, args=(old,))
    t.start()
    release.set()
    t.join(5)
    assert log == ["old done", "unload"] + ["fast"] * 5 + ["clue"] * 5 + ["unload"]


def test_level_points_are_settled_by_rounds_won():
    far = (-40.0, -178.0)
    assert play(make("local", ai=TOKYO), far)["final"]["winner"] == "ai"


def test_local_tells_the_ai_the_home_area():
    m, asked = make("local"), []
    for r in m.rounds:
        r["ai"] = None
    m.photos_done.set()
    m.deps.update(unload_vlm=lambda: None, clues=lambda p, last: None, fast=None,
                  geoclip_within=lambda p, c, km: asked.append((c, km)) or [{"lat": 1, "lon": 2}])
    m._think()
    assert asked == [(PARIS, duel.LOCAL_KM)] * 5


def ai_run(**deps):
    m = make()
    for r in m.rounds:
        r["ai"] = None
    m.photos_done.set()
    m.deps.update({"unload_vlm": lambda: None, "fast": lambda p: {"geoclip": [1]}, "clues": lambda p, last: None,
                   "fuse": lambda r: (1, 2), **deps})
    m._think()
    return m


def test_vision_guess_goes_into_the_consensus():
    seen, final = [], {"city": "Lyon"}
    m = ai_run(clues=lambda p, last: {"text": "t", "country": "France", "final": final}, fuse=lambda r: seen.append(r) or LYON)
    assert seen == [{"geoclip": [1], "vlm": {"final": final}}] * 5
    assert m.rounds[0]["ai"] == pytest.approx(LYON) and m.rounds[0]["clues"] == {"text": "t", "country": "France"}


def test_dead_vision_model_is_tried_once_and_pins_still_land():
    calls = []

    def dead(p, last):
        calls.append(p)
        raise TimeoutError("no answer")
    m = ai_run(clues=dead)
    assert len(calls) == 1 and all(r["ai"] == (1, 2) and r["clues_done"] for r in m.rounds)


def test_fast_engine_failure_voids_the_round():
    def boom(p):
        raise RuntimeError("out of memory")
    assert all(r["ai"] is None and "out of memory" in r["ai_error"] for r in ai_run(fast=boom).rounds)


def test_fuse_without_vision_answer_uses_the_other_engines():
    g = [{"lat": LYON[0], "lon": LYON[1], "prob": 1, "place": ""}]
    lat, lon = server._duel_fuse({"geoclip": g, "vlm": {"final": None}})
    assert server.haversine_km((lat, lon), LYON) < 1


def test_clue_filler_is_dropped():
    raw = ("Clues:\n- **License plates:** Not visible.\n- Signs: No visible text on signs.\n- Driving side: Right\n\n"
           "- Plates: Not readable, but yellow\nFINAL: country=France; region=unknown; city=unknown")
    assert server._duel_tidy(raw) == "Clues:\n- Driving side: Right\n- Plates: Not readable, but yellow"
