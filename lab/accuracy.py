#!/usr/bin/env python3
"""Accuracy lab: how good is each engine, and does the consensus beat them?

  python lab/accuracy.py fetch    collect the photo set (Mapillary, known locations), kept for every later run
  python lab/accuracy.py run      run the engines on it (resumes; delete results.json to start over)
  python lab/accuracy.py report   score the engines and tune the consensus weights

Everything is kept in ~/GHOSTGRID/accuracy. Rule for changing the defaults: weights are tuned on one half and scored on
the other, both ways round, and must beat the current defaults there with a 95% interval that excludes zero.
"""
import itertools
import json
import math
import random
import statistics as st
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import duel  # noqa: E402
import server as s  # noqa: E402

DIR = Path.home() / "GHOSTGRID" / "accuracy"
SET, RES = DIR / "photos.json", DIR / "results.json"
PER_KIND = 50
ENGINES = ("geoclip", "streetclip", "ocr", "vlm")       # the vision model last: it needs the VRAM to itself
CURRENT = {"w_streetclip": 1.0, "w_vlm": 1.0, "w_ocr": 1.0, "consensus_sigma_km": 75}
GRID = {"w_streetclip": (0, .25, .5, 1), "w_vlm": (0, .5, 1, 1.5, 2, 3), "w_ocr": (0, .5, 1),
        "consensus_sigma_km": (25, 50, 75, 150, 300)}


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


# ---------------------------------------------------------------- photos
def fetch():
    (DIR / "img").mkdir(parents=True, exist_ok=True)
    rows = load(SET, [])
    for kind in ("easy", "hard"):
        m = duel.Match(kind, {"mapillary_key": s.KEYS["mapillary"]})
        pick = duel.spot_picker(kind, s.geonames()["cities"])
        groups, tries, jobs = {r["group"] for r in rows if r["kind"] == kind}, 0, {}
        n = sum(r["kind"] == kind for r in rows)
        with ThreadPoolExecutor(8) as ex:
            while n < PER_KIND:
                while len(jobs) < 8 and tries < 1500:
                    spot = pick()
                    if spot[3] in groups:                # one photo per city (easy) or country (hard)
                        continue
                    jobs[ex.submit(m._fetch, spot, ())] = spot
                    tries += 1
                if not jobs:
                    break
                for j in wait(jobs, return_when=FIRST_COMPLETED).done:
                    spot, got = jobs.pop(j), j.result()
                    if not got or n >= PER_KIND or spot[3] in groups or any(r["id"] == got[0]["id"] for r in rows):
                        continue
                    im, _, small = got
                    lon, lat = (im.get("computed_geometry") or im["geometry"])["coordinates"]
                    (DIR / "img" / f"{im['id']}.jpg").write_bytes(small)
                    rows.append({"id": im["id"], "kind": kind, "group": spot[3], "lat": lat, "lon": lon})
                    groups.add(spot[3])
                    n += 1
                    save(SET, rows)
        print(f"{kind}: {n} photos after {tries} searches", flush=True)


# ---------------------------------------------------------------- engines
def run():
    rows, res = load(SET, []), load(RES, {})
    s._duel_unload_vlm()
    s.SETTINGS["vlm_keep_alive"] = "2m"
    for e in ENGINES:
        t0, bad = time.time(), 0
        todo = [r for r in rows if e not in res.get(r["id"], {})]
        for i, r in enumerate(todo, 1):
            try:
                res.setdefault(r["id"], {})[e] = s.ENGINES[e](str(DIR / "img" / f"{r['id']}.jpg"))
            except Exception as ex:  # noqa: BLE001 - left out, so the next run retries it
                bad += 1
                print(f"  {e} {r['id']}: {type(ex).__name__}: {str(ex)[:150]}", flush=True)
            if i % 25 == 0 or i == len(todo):
                save(RES, res)
                print(f"{e} {i}/{len(todo)} {time.time() - t0:.0f}s failed={bad}", flush=True)
    s._duel_unload_vlm()


# ---------------------------------------------------------------- scoring
def predict(results: dict, w: dict):
    """Consensus pin under the given weights. Weight 0 means the engine is left out."""
    s.SETTINGS.update({"w_geoclip": 1.0, **w})
    use = {k: v for k, v in results.items() if k == "geoclip" or w.get("w_" + k, 0) > 0}
    c = s.consensus(use)
    return c["best"] and (c["best"]["lat"], c["best"]["lon"]), c["level"]


def _score_weights(args):
    w, rows, res = args
    s.place_name = lambda *a: ""                        # only a label, and slow
    return [km(predict(res[r["id"]], w)[0], r) for r in rows]


def km(p, r):
    return 20000.0 if not p else s.haversine_km(p, (r["lat"], r["lon"]))   # no answer = as wrong as possible


def typical(d):
    """Geometric mean distance: every halving of the error counts the same, near or far."""
    return math.exp(st.fmean(math.log(x + 1) for x in d)) - 1


def bootstrap(a, b, n=5000):
    """95% interval for typical(a)/typical(b) - 1 on paired photos (negative = a is closer)."""
    rng, diff = random.Random(1), [math.log(x + 1) - math.log(y + 1) for x, y in zip(a, b)]
    m = sorted(math.exp(st.fmean(rng.choices(diff, k=len(diff)))) - 1 for _ in range(n))
    return st.fmean(diff), m[int(.025 * n)], m[int(.975 * n)]


def report():
    res = load(RES, {})
    rows = [r for r in load(SET, []) if all(e in res.get(r["id"], {}) for e in ENGINES)]
    print(f"{len(rows)} photos with every engine\n")
    truth = s.reverse_cc([(r["lat"], r["lon"]) for r in rows])

    def pin(e, x):
        x = x[e]
        c = {"geoclip": lambda: x[0] if x else None, "streetclip": lambda: (x["cities"] or [None])[0],
             "ocr": lambda: max(x.get("places") or [None], key=lambda p: p["w"] if p else 0),
             "vlm": lambda: x.get("final")}[e]()
        return (c["lat"], c["lon"]) if c and c.get("lat") is not None else None

    pins = {e: [pin(e, res[r["id"]]) for r in rows] for e in ENGINES}
    both = [predict(res[r["id"]], CURRENT) for r in rows]
    pins["CONSENSUS now"] = [p for p, _ in both]
    print(f"{'':15}{'answered':>9}{'typical km':>11}{'median km':>10}{'<25 km':>8}{'<200 km':>8}{'<750 km':>8}{'country':>9}   (answered photos only)")
    for name, ps in pins.items():
        ok = [(p, r, t) for p, r, t in zip(ps, rows, truth) if p]
        if not ok:
            print(f"{name:15}{0:>9}")
            continue
        d, cc = [km(p, r) for p, r, _ in ok], s.reverse_cc([p for p, _, _ in ok])
        pct = lambda n: f"{100 * n / len(ok):.0f}%"  # noqa: E731
        print(f"{name:15}{len(ok):>9}{typical(d):>11.0f}{st.median(d):>10.0f}" + "".join(f"{pct(sum(x < k for x in d)):>8}" for k in (25, 200, 750))
              + f"{pct(sum(a == t for a, (_, _, t) in zip(cc, ok))):>9}")
    for e, get in (("streetclip", lambda x: s.country_code(x["streetclip"]["countries"][0]["name"])),
                   ("vlm", lambda x: (x["vlm"].get("final") or {}).get("cc"))):
        hit = [get(res[r["id"]]) for r in rows]
        print(f"{e} names a country on {sum(map(bool, hit))}, right on {sum(a == t for a, t in zip(hit, truth))}")
    print("\nby photo type (typical km, photos within 200 km):")
    for k in ("easy", "hard"):
        for name in ("geoclip", "streetclip", "vlm", "CONSENSUS now"):
            d = [km(p, r) for p, r in zip(pins[name], rows) if r["kind"] == k and p]
            print(f"  {k} {name:14} {typical(d):>5.0f} km  {sum(x < 200 for x in d)}/{len(d)} answered")
    print("\nconfidence label, current weights:")
    for lv in ("HIGH", "MEDIUM", "LOW"):
        d = [km(p, r) for (p, l), r in zip(both, rows) if l == lv]
        if d:
            print(f"  {lv:7}{len(d):>4} photos  median {st.median(d):>6.0f} km  within 200 km: {100 * sum(x < 200 for x in d) / len(d):.0f}%")

    combos = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
    with ProcessPoolExecutor(8) as ex:
        D = list(ex.map(_score_weights, [(w, rows, {r["id"]: res[r["id"]] for r in rows}) for w in combos], chunksize=4))
    now = D[combos.index(CURRENT)]
    solo = next(d for w, d in zip(combos, D) if w == {"w_streetclip": 0, "w_vlm": 0, "w_ocr": 0, "consensus_sigma_km": 75})
    # halves balanced by photo kind
    fold, rng = [0] * len(rows), random.Random(7)
    for k in ("easy", "hard"):
        idx = [i for i, r in enumerate(rows) if r["kind"] == k]
        rng.shuffle(idx)
        for n, i in enumerate(idx):
            fold[i] = n % 2
    held = [0.0] * len(rows)
    print("\ntuned on one half, scored on the other:")
    for f in (0, 1):
        tr, te = [i for i in range(len(rows)) if fold[i] != f], [i for i in range(len(rows)) if fold[i] == f]
        b = min(range(len(combos)), key=lambda c: typical([D[c][i] for i in tr]))
        for i in te:
            held[i] = D[b][i]
        print(f"  half {f + 1}: {combos[b]}  tuned {typical([held[i] for i in te]):.0f} km vs now {typical([now[i] for i in te]):.0f} km")
    for name, d in (("tuned (held out)", held), ("GeoCLIP cluster only", solo)):
        _, lo, hi = bootstrap(d, now)
        print(f"  {name}: typical {typical(d):.0f} km vs {typical(now):.0f} km now, change {100 * (typical(d) + 1) / (typical(now) + 1) - 100:+.0f}% (95%: {100 * lo:+.0f}% to {100 * hi:+.0f}%)"
              + ("  CLEAR WIN" if hi < 0 else "  clearly worse" if lo > 0 else "  not proven"))
    print("\nbest on all photos:")
    for c in sorted(range(len(combos)), key=lambda c: typical(D[c]))[:6]:
        d = D[c]
        print(f"  {typical(d):>5.0f} km  median {st.median(d):>5.0f}  <200 km {sum(x < 200 for x in d):>3}  {combos[c]}")
    print(f"  {typical(now):>5.0f} km  median {st.median(now):>5.0f}  <200 km {sum(x < 200 for x in now):>3}  current defaults")


if __name__ == "__main__":
    {"fetch": fetch, "run": run, "report": report}[sys.argv[1]]()
