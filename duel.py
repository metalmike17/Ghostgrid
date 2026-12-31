"""DUEL: guess where a street photo was taken, against GHOSTGRID's own AI.

A match is five Mapillary photos. The true location stays in here until the player locks a pin, and the AI only ever
gets the image file (plus the home area in LOCAL, which the player knows too). Its pin is the same consensus SCAN
uses (GeoCLIP + StreetCLIP + the vision model); in LOCAL it is GeoCLIP's best point inside the home area.
"""
import io
import json
import math
import random
import secrets
import shutil
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import requests
from PIL import Image

CACHE = Path.home() / ".cache" / "ghostgrid" / "duel"
STATS_FILE = Path.home() / ".config" / "ghostgrid" / "duel.json"
ROUNDS, SECONDS, MAX_POINTS = 5, 60, 5000
MODES = ("easy", "hard", "local")
SCALE_KM = {"easy": 2000, "hard": 2000, "local": 10}   # distance at which the score has dropped to 37%
LOCAL_KM = 25
MIN_QUALITY = 0.55
MAX_TRIES = 160
SEEN_KEEP = 400

# (city, country code) as geonamescache spells them
FAMOUS = [
    ("New York City", "US"), ("Los Angeles", "US"), ("San Francisco", "US"), ("Chicago", "US"), ("Miami", "US"),
    ("Las Vegas", "US"), ("New Orleans", "US"), ("Washington", "US"), ("Toronto", "CA"), ("Vancouver", "CA"),
    ("Montréal", "CA"), ("Mexico City", "MX"), ("Havana", "CU"), ("Rio de Janeiro", "BR"), ("São Paulo", "BR"),
    ("Buenos Aires", "AR"), ("Santiago", "CL"), ("Lima", "PE"), ("Bogotá", "CO"), ("London", "GB"),
    ("Edinburgh", "GB"), ("Dublin", "IE"), ("Paris", "FR"), ("Nice", "FR"), ("Madrid", "ES"), ("Barcelona", "ES"),
    ("Lisbon", "PT"), ("Rome", "IT"), ("Venice", "IT"), ("Milan", "IT"), ("Florence", "IT"), ("Berlin", "DE"),
    ("Munich", "DE"), ("Amsterdam", "NL"), ("Brussels", "BE"), ("Vienna", "AT"), ("Prague", "CZ"),
    ("Budapest", "HU"), ("Warsaw", "PL"), ("Athens", "GR"), ("Istanbul", "TR"), ("Stockholm", "SE"), ("Oslo", "NO"),
    ("Copenhagen", "DK"), ("Helsinki", "FI"), ("Reykjavík", "IS"), ("Moscow", "RU"), ("Cairo", "EG"),
    ("Cape Town", "ZA"), ("Nairobi", "KE"), ("Marrakesh", "MA"), ("Dubai", "AE"), ("Jerusalem", "IL"),
    ("Mumbai", "IN"), ("Delhi", "IN"), ("Bangkok", "TH"), ("Singapore", "SG"), ("Kuala Lumpur", "MY"),
    ("Jakarta", "ID"), ("Manila", "PH"), ("Hanoi", "VN"), ("Hong Kong", "HK"), ("Taipei", "TW"), ("Tokyo", "JP"),
    ("Kyoto", "JP"), ("Osaka", "JP"), ("Seoul", "KR"), ("Sydney", "AU"), ("Melbourne", "AU"), ("Auckland", "NZ"),
]


# ---------------------------------------------------------------- pure helpers
def norm_point(lat, lon):
    """Valid (lat, lon) floats with the longitude wrapped to -180..180. Raises ValueError on junk."""
    lat, lon = float(lat), float(lon)
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise ValueError("not a coordinate")
    return max(-90.0, min(90.0, lat)), (lon + 180) % 360 - 180


def points(km, mode: str) -> int:
    return 0 if km is None else round(MAX_POINTS * math.exp(-km / SCALE_KM[mode]))


def round_winner(you_km, ai_km) -> str:
    if you_km == ai_km:
        return "draw"
    if you_km is None or ai_km is None:
        return "ai" if you_km is None else "you"
    return "you" if you_km < ai_km else "ai"


def famous_cities(cities: list) -> list:
    best = {}
    want = set(FAMOUS)
    for c in cities:
        k = (c["name"], c["countrycode"])
        if k in want and (k not in best or c["population"] > best[k]["population"]):
            best[k] = c
    return list(best.values())


def spot_picker(mode: str, cities: list, home=None, rng=random):
    """Returns a function giving (lat, lon, half-width of the search box in degrees, group). Two rounds of a match
    never share a group (city or country); None means no such rule."""
    if mode == "local":
        def pick():
            r, a = LOCAL_KM * math.sqrt(rng.random()), rng.random() * 2 * math.pi
            la = home[0] + r * math.cos(a) / 111.32
            return la, home[1] + r * math.sin(a) / (111.32 * max(0.1, math.cos(math.radians(home[0])))), 0.02, None
    elif mode == "easy":
        pool = famous_cities(cities)

        def pick():
            c = rng.choice(pool)
            return (float(c["latitude"]) + rng.uniform(-.02, .02), float(c["longitude"]) + rng.uniform(-.02, .02), 0.005,
                    c["name"])
    else:
        by_cc = {}
        for c in cities:
            by_cc.setdefault(c["countrycode"], []).append(c)
        ccs = list(by_cc)
        weights = [math.sqrt(len(by_cc[k])) for k in ccs]

        def pick():
            cc = rng.choices(ccs, weights)[0]
            c = rng.choice(by_cc[cc])
            return (float(c["latitude"]) + rng.uniform(-.04, .04), float(c["longitude"]) + rng.uniform(-.04, .04), 0.01, cc)
    return pick


def usable(im: dict) -> bool:
    return bool(im.get("thumb_2048_url") and not im.get("is_pano") and im.get("camera_type") == "perspective"
                and (im.get("quality_score") or 0) >= MIN_QUALITY and (im.get("width") or 0) >= (im.get("height") or 1)
                and (im.get("computed_geometry") or im.get("geometry")))


# ---------------------------------------------------------------- record
_stats_lock = threading.RLock()


def _blank() -> dict:
    return {"home": None, "record": {m: {"w": 0, "l": 0, "d": 0} for m in MODES}, "streak": 0, "best_streak": 0,
            "countries": {}, "seen": []}


def load_stats() -> dict:
    with _stats_lock:
        s = _blank()
        try:
            d = json.loads(STATS_FILE.read_text())
            if not isinstance(d, dict) or any(k in d and type(d[k]) is not type(v) for k, v in s.items() if v is not None):
                raise ValueError("unexpected contents")
            s.update({k: d[k] for k in s if k in d})
        except FileNotFoundError:
            pass
        except ValueError:                       # damaged: keep a copy and start over
            STATS_FILE.replace(STATS_FILE.with_suffix(".json.bad"))
        return s


def save_stats(s: dict):
    with _stats_lock:
        STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(s, indent=1))
        tmp.replace(STATS_FILE)


def set_home(lat, lon, label: str) -> dict:
    lat, lon = norm_point(lat, lon)
    with _stats_lock:
        s = load_stats()
        s["home"] = {"lat": lat, "lon": lon, "label": str(label)[:80]}
        save_stats(s)
    return s["home"]


def public_stats(country_name) -> dict:
    """The record for the page: totals plus the countries each side gets wrong most often."""
    s = load_stats()

    def worst(side):
        rows = [{"country": country_name(cc), "missed": c[side], "seen": c["n"]} for cc, c in s["countries"].items() if c[side]]
        return sorted(rows, key=lambda r: (-r["missed"], r["seen"], r["country"]))[:5]

    return {"home": s["home"], "record": s["record"], "streak": s["streak"], "best_streak": s["best_streak"],
            "missed": {"you": worst("you"), "ai": worst("ai")}}


# ---------------------------------------------------------------- match
class Match:
    """deps: cities, mapillary_key, fast(path)->engine results, geoclip_within(path, center, km)->[{lat,lon}],
    clues(path, last)->{text, country, final} or None, fuse(engine results)->(lat, lon),
    unload_vlm() frees its VRAM,
    reverse_cc([(lat,lon)])->[cc], place_name(lat,lon), haversine_km(a,b)."""

    def __init__(self, mode: str, deps: dict, home=None):
        if mode not in MODES:
            raise ValueError("unknown mode")
        if mode == "local" and not home:
            raise ValueError("set your home spot first")
        self.id, self.mode, self.deps, self.home = secrets.token_hex(6), mode, deps, home
        self.dir = CACHE / self.id
        self.rounds, self.error, self.stopped = [], None, False
        self.recorded, self.thinker = False, None
        self.lock = threading.RLock()
        self.photos_done = threading.Event()

    def start(self, after=None):
        """after: the match this one replaces. Its AI has to be off the GPU before ours starts."""
        shutil.rmtree(CACHE, ignore_errors=True)       # only the current match is kept
        self.dir.mkdir(parents=True, exist_ok=True)
        threading.Thread(target=self._find_photos, daemon=True).start()
        self.thinker = threading.Thread(target=self._think, args=(after and after.thinker,), daemon=True)
        self.thinker.start()

    def stop(self):
        self.stopped = True

    # ---- photos
    def _search(self, spot):
        la, lo, half, _ = spot
        r = requests.get("https://graph.mapillary.com/images", timeout=12, params={
            "access_token": self.deps["mapillary_key"], "is_pano": "false", "limit": 40,
            "bbox": f"{lo - half},{la - half},{lo + half},{la + half}",
            "fields": "id,thumb_2048_url,computed_geometry,geometry,is_pano,quality_score,camera_type,width,height,"
                      "captured_at,creator"})
        if r.status_code in (400, 401, 403):
            msg = (r.json().get("error") or {}).get("message", "") if "json" in r.headers.get("content-type", "") else ""
            if r.status_code != 400 or "token" in msg.lower():
                raise PermissionError(f"Mapillary refused the token: {msg or r.status_code}")
        return [im for im in r.json().get("data", []) if usable(im)] if r.ok else []

    def _fetch(self, spot, seen):
        """One photo for a spot: (image dict, jpeg bytes, 1024px jpeg bytes) or None."""
        try:
            ims = self._search(spot)
            ims = [im for im in ims if im["id"] not in seen] or (ims if self.mode == "local" else [])
            if not ims:
                return None
            im = random.choice(ims)
            r = requests.get(im["thumb_2048_url"], timeout=20)
            r.raise_for_status()
            pic = Image.open(io.BytesIO(r.content)).convert("RGB")
        except (requests.RequestException, OSError, ValueError) as ex:
            if isinstance(ex, PermissionError):
                raise
            return None
        full, small = io.BytesIO(), io.BytesIO()        # re-encoded, so no metadata reaches the page or the AI
        pic.save(full, "JPEG", quality=88)
        pic.thumbnail((1024, 1024))
        pic.save(small, "JPEG", quality=90)
        return im, full.getvalue(), small.getvalue()

    def _add(self, spot, got) -> bool:
        im, full, small = got
        lon, lat = (im.get("computed_geometry") or im["geometry"])["coordinates"]
        with self.lock:
            if len(self.rounds) >= ROUNDS or any(
                    r["id"] == im["id"] or (spot[3] and r["group"] == spot[3])
                    or self.deps["haversine_km"](r["truth"], (lat, lon)) < 0.3 for r in self.rounds):
                return False
            n = len(self.rounds)
            (self.dir / f"{n}.jpg").write_bytes(full)
            (self.dir / f"{n}_ai.jpg").write_bytes(small)
            ts = im.get("captured_at")
            self.rounds.append({
                "id": im["id"], "group": spot[3], "truth": (lat, lon), "by": (im.get("creator") or {}).get("username", ""),
                "captured": time.strftime("%Y-%m", time.gmtime(ts / 1000)) if ts else "",
                "ai": None, "ai_error": None, "clues": None, "clues_done": False, "you": None, "locked": False})
            return True

    def _find_photos(self):
        try:
            pick = spot_picker(self.mode, self.deps["cities"], self.home)
            seen, tries = set(load_stats()["seen"]), 0
            ex, jobs = ThreadPoolExecutor(8), {}
            try:
                while len(self.rounds) < ROUNDS and not self.stopped:
                    while len(jobs) < 8 and tries < MAX_TRIES:
                        s = pick()
                        jobs[ex.submit(self._fetch, s, seen)] = s
                        tries += 1
                    if not jobs:
                        break
                    for j in wait(jobs, return_when=FIRST_COMPLETED).done:
                        spot, got = jobs.pop(j), j.result()
                        if got:
                            self._add(spot, got)
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
            if len(self.rounds) < ROUNDS and not self.stopped:
                self.error = ("Not enough street photos around your home spot. Try a spot nearer a town."
                              if self.mode == "local" else "Couldn't find enough street photos. Check your connection and try again.")
            elif not self.stopped:
                with _stats_lock:
                    s = load_stats()
                    s["seen"] = (s["seen"] + [r["id"] for r in self.rounds])[-SEEN_KEEP:]
                    save_stats(s)
        except Exception as ex:  # noqa: BLE001 - shown in the page
            self.error = str(ex) or type(ex).__name__
        finally:
            self.photos_done.set()

    # ---- the AI
    def _think(self, previous=None):
        if previous:
            previous.join()
        self.deps["unload_vlm"]()
        try:
            self._pins_then_clues()
        finally:
            self.deps["unload_vlm"]()          # also covers a match that was quit halfway

    def _pins_then_clues(self):
        """First the fast engines on every photo, then the vision model on every photo. In LOCAL the first step places
        the pin; otherwise the pin is the consensus of both steps."""
        n, fast = 0, {}
        while not self.stopped:
            if n < len(self.rounds):
                r, f = self.rounds[n], str(self.dir / f"{n}_ai.jpg")
                try:
                    if self.mode == "local":       # the player knows the photo is near home, so the AI is told that too
                        g = self.deps["geoclip_within"](f, self.home, LOCAL_KM)[0]
                        r["ai"] = norm_point(g["lat"], g["lon"])
                    else:
                        fast[n] = self.deps["fast"](f)
                except Exception as ex:  # noqa: BLE001 - voids the round
                    r["ai_error"] = f"{type(ex).__name__}: {ex}"[:200]
                n += 1
            elif self.photos_done.is_set():
                if n >= len(self.rounds):
                    break
            else:
                self.photos_done.wait(0.1)
        working = True
        for i, r in enumerate(self.rounds):
            if self.stopped or self.error:
                break
            final = None
            if working:
                try:
                    c = self.deps["clues"](str(self.dir / f"{i}_ai.jpg"), i == len(self.rounds) - 1)
                    if c:
                        final, r["clues"] = c["final"], {"text": c["text"], "country": c["country"]}
                except Exception as ex:  # noqa: BLE001 - play on without it, and don't make every round wait for it
                    working = False
                    print(f"[duel] vision model unavailable: {type(ex).__name__}: {ex}")
            if i in fast:
                try:
                    r["ai"] = norm_point(*self.deps["fuse"]({**fast[i], "vlm": {"final": final}}))
                except Exception as ex:  # noqa: BLE001 - voids the round
                    r["ai_error"] = f"{type(ex).__name__}: {ex}"[:200]
            r["clues_done"] = True

    # ---- play
    def state(self) -> dict:
        """What the page may know at any time: nothing here gives a location away."""
        return {"id": self.id, "mode": self.mode, "rounds": ROUNDS, "seconds": SECONDS, "ready": len(self.rounds),
                "error": self.error}

    def guess(self, n: int, point) -> dict:
        with self.lock:
            if not 0 <= n < len(self.rounds) or any(not r["locked"] for r in self.rounds[:n]):
                raise ValueError("that round isn't open yet")
            r = self.rounds[n]
            if not r["locked"]:
                r["you"] = norm_point(*point) if point else None
                r["locked"] = True
        return self.reveal(n)

    def reveal(self, n: int) -> dict:
        if not 0 <= n < len(self.rounds) or not self.rounds[n]["locked"]:
            raise ValueError("lock your pin first")
        r = self.rounds[n]
        if not r["ai"] and not r["ai_error"]:
            return {"pending": True}
        if "result" not in r:
            r["result"] = self._score(r)
        out = {**r["result"], "clues": r["clues"], "clues_done": r["clues_done"]}
        if n == ROUNDS - 1:
            out["final"] = self._finish()
        return out

    def _score(self, r) -> dict:
        d = self.deps
        pts = [r["truth"]] + [p for p in (r["you"], r["ai"]) if p]
        ccs = iter(d["reverse_cc"](pts))
        r["cc"] = next(ccs)

        def side(p):
            if not p:
                return {"lat": None, "lon": None, "km": None, "points": 0, "right_country": False}
            km = d["haversine_km"](p, r["truth"])
            return {"lat": p[0], "lon": p[1], "km": round(km, 3), "points": points(km, self.mode),
                    "right_country": next(ccs) == r["cc"]}

        you, ai = side(r["you"]), side(r["ai"])
        return {"truth": {"lat": r["truth"][0], "lon": r["truth"][1], "place": d["place_name"](*r["truth"])},
                "you": you, "ai": ai, "winner": "void" if r["ai_error"] else round_winner(you["km"], ai["km"]),
                "ai_error": r["ai_error"], "captured": r["captured"], "by": r["by"],
                "url": f"https://www.mapillary.com/app/?pKey={r['id']}"}

    def _finish(self) -> dict:
        with self.lock:
            res = [r["result"] if "result" in r else self._score(r) for r in self.rounds]
            void = any(x["winner"] == "void" for x in res)
            you, ai = (sum(x[k]["points"] for x in res if x["winner"] != "void") for k in ("you", "ai"))
            won = {k: sum(x["winner"] == k for x in res) for k in ("you", "ai")}
            a, b = (you, won["you"]), (ai, won["ai"])      # level on points (say 0:0 in LOCAL): rounds won decide
            winner = "you" if a > b else "ai" if b > a else "draw"
            if not self.recorded and not void:
                with _stats_lock:
                    s = load_stats()
                    s["record"][self.mode][{"you": "w", "ai": "l", "draw": "d"}[winner]] += 1
                    s["streak"] = s["streak"] + 1 if winner == "you" else 0
                    s["best_streak"] = max(s["best_streak"], s["streak"])
                    if self.mode != "local":
                        for r, x in zip(self.rounds, res):
                            c = s["countries"].setdefault(r["cc"], {"n": 0, "you": 0, "ai": 0})
                            c["n"] += 1
                            for k in ("you", "ai"):
                                c[k] += not x[k]["right_country"]
                    save_stats(s)
                self.recorded = True
            return {"you": you, "ai": ai, "winner": winner, "recorded": self.recorded}
