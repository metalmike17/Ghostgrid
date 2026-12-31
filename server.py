#!/usr/bin/env python3
"""GHOSTGRID: local image geolocation + OSINT toolkit.

GeoCLIP, StreetCLIP and the Ollama vision model all run on this machine. The server binds to
127.0.0.1 only and every API call needs a per-launch token, so other websites can't drive it.
"""
import asyncio
import base64
import gc
import json
import os
import secrets
import shlex
import shutil
import tempfile
import sys
import threading
import time
import webbrowser
from pathlib import Path

import requests
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

APP_DIR = Path(__file__).resolve().parent
CONFIG_DIR = Path.home() / ".config" / "ghostgrid"
SETTINGS_FILE = CONFIG_DIR / "settings.json"


def _migrate_from_neontrace():
    """One-time move of data from the app's old name (NEONTRACE) to GHOSTGRID. Never overwrites."""
    home = Path.home()
    for old, new in ((home / ".config" / "neontrace", CONFIG_DIR), (home / "NEONTRACE", home / "GHOSTGRID"),
                     (home / ".cache" / "neontrace", home / ".cache" / "ghostgrid")):
        try:
            if old.is_dir() and not new.exists():
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
                print(f"[migrate] {old} -> {new}")
        except OSError as e:
            print(f"[migrate] could not move {old}: {e}")
    try:   # saved folder paths that still point at the old data folder
        if SETTINGS_FILE.exists():
            txt = SETTINGS_FILE.read_text()
            fixed = txt.replace(str(home / "NEONTRACE") + "/", str(home / "GHOSTGRID") + "/")
            if fixed != txt:
                SETTINGS_FILE.write_text(fixed)
    except OSError:
        pass


_migrate_from_neontrace()
import ghunt_bridge  # noqa: E402 - masks Google tokens in every OSINT tool's output
import phone  # noqa: E402 - pairing and the rules for the phone listener
UV = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
TOOL_BIN = Path.home() / ".local/bin"
TOKEN = secrets.token_urlsafe(24)

DEFAULT_SETTINGS = {
    "device": "auto",            # auto | cuda | cpu
    "fp16": True,
    "geoclip_top_k": 5,
    "streetclip_countries": 5,
    "streetclip_cities": 5,
    "streetclip_city_pool": 150,  # how many of the largest cities in the top country to rank
    "vlm_enabled": True,
    "vlm_model": "qwen2.5vl:7b",
    "vlm_prompt": (
        "You are an expert at geolocating photographs. List every clue to where this image was taken: "
        "language/script on signs, license plates, road markings, driving side, bollards, utility poles, "
        "architecture, vegetation, terrain, climate, sun position, vehicles, landmarks. Then give best guesses "
        "for country, region, city and specific place, each with confidence (low/medium/high). Be concise."
    ),
    "ollama_url": "http://127.0.0.1:11434",
    "free_vram_before_vlm": True,
    "vlm_keep_alive": "0",       # unload the VLM right after answering, to free VRAM
    "map_enabled": True,
    "map_style": "dark",         # dark | satellite
    "accent": "cyan",            # cyan | magenta | green | amber
    "scanlines": True,
    "glitch": True,
    "sfx_enabled": True,
    "sfx_volume": 0.35,
    "boot_sequence": True,
    "consensus_sigma_km": 25,     # how close guesses must be to reinforce each other (25 beat 75 in lab/accuracy.py)
    "w_geoclip": 1.0,
    "w_streetclip": 1.0,
    "w_vlm": 1.0,
    "w_geoseer": 1.0,
    "w_ocr": 1.0,
    "ocr_packs": "latin,cyrillic",
    "ocr_min_conf": 0.3,
    "exiftool": True,
    "region_weight": 0.7,
    "insta_dir": str(Path.home() / "GHOSTGRID" / "instagram"),
    "cases_dir": str(Path.home() / "GHOSTGRID" / "cases"),
    "insta_session": "",         # how much a zoomed region counts vs the full image
    "advanced_osint": False,     # GHunt: a tool that can profile a person. Off by default.
    "phone_osint": False,        # let paired phones use the OSINT tools and GHunt
}

OSINT_TOOLS = {
    "sherlock": {"pkg": "sherlock-project", "cmd": "sherlock", "desc": "Find a username across 400+ social networks", "example": "johndoe --timeout 10"},
    "maigret": {"pkg": "maigret", "cmd": "maigret", "desc": "Build a dossier on a username from 3000+ sites", "example": "johndoe --top-sites 200"},
    "holehe": {"pkg": "holehe", "cmd": "holehe", "desc": "Check which sites an email is registered on", "example": "someone@example.com --only-used"},
    "socialscan": {"pkg": "socialscan", "cmd": "socialscan", "desc": "Check username/email availability on major platforms", "example": "johndoe"},
    "theharvester": {"pkg": "git+https://github.com/laramies/theHarvester", "cmd": "theHarvester", "desc": "Gather emails, subdomains, hosts from public sources", "example": "-d example.com -b duckduckgo,crtsh"},
    "dnstwist": {"pkg": "dnstwist", "cmd": "dnstwist", "desc": "Find look-alike / phishing domains", "example": "--registered example.com"},
    # python pinned: ghunt pins pillow 10.4, which has no wheel for 3.14 and fails to build from source
    "ghunt": {"pkg": "ghunt", "cmd": "ghunt", "python": "3.12", "advanced": True, "desc": "Google account intel from an email: name, Gaia ID, photo, public Maps reviews/photos, calendar (needs a Google login: GHUNT box)", "example": "email someone@gmail.com"},
    "waybackpy": {"pkg": "waybackpy", "cmd": "waybackpy", "desc": "Query the Wayback Machine archive", "example": "--url example.com --oldest"},
}


# ---------------------------------------------------------------- settings
def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            s.update({k: v for k, v in json.loads(SETTINGS_FILE.read_text()).items() if k in DEFAULT_SETTINGS})
        except Exception:
            pass
    return s


def save_settings(s: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, indent=2))


SETTINGS = load_settings()


# ---------------------------------------------------------------- models (lazy-loaded)
_models: dict = {}
_model_lock = threading.Lock()


def _torch():
    import torch
    return torch


def device() -> str:
    if LITE:
        return "cpu"
    torch = _torch()
    d = SETTINGS["device"]
    if d == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if d == "cuda" and not torch.cuda.is_available():
        return "cpu"
    return d


def get_geoclip():
    with _model_lock:
        dev = device()
        if _models.get("geoclip_dev") != dev:
            from geoclip import GeoCLIP
            m = GeoCLIP()
            m.to(dev)
            m.device = dev
            m.eval()
            _models["geoclip"], _models["geoclip_dev"] = m, dev
        return _models["geoclip"]


def get_streetclip():
    with _model_lock:
        dev = device()
        key = (dev, SETTINGS["fp16"])
        if _models.get("streetclip_key") != key:
            torch = _torch()
            from transformers import CLIPModel, CLIPProcessor
            dtype = torch.float16 if (SETTINGS["fp16"] and dev == "cuda") else torch.float32
            m = CLIPModel.from_pretrained("geolocal/StreetCLIP", torch_dtype=dtype).to(dev).eval()
            p = CLIPProcessor.from_pretrained("geolocal/StreetCLIP")
            _models["streetclip"], _models["streetclip_key"] = (m, p, dtype), key
        return _models["streetclip"]


def free_models():
    with _model_lock:
        _models.clear()
    try:
        import forensics
        forensics.unload_ai()
    except Exception:
        pass
    try:
        import ocr
        ocr.unload()
    except Exception:
        pass
    gc.collect()
    try:
        torch = _torch()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


_geo = {}


def geonames():
    if not _geo:
        import geonamescache
        g = geonamescache.GeonamesCache()
        _geo["countries"] = g.get_countries()  # code -> {name, ...}
        _geo["cities"] = list(g.get_cities().values())
    return _geo


def place_name(lat: float, lon: float) -> str:
    try:
        import reverse_geocoder as rg
        r = rg.search([(lat, lon)], mode=1, verbose=False)[0]
        country = geonames()["countries"].get(r["cc"], {}).get("name", r["cc"])
        return "near " + ", ".join(x for x in (r["name"], r["admin1"], country) if x)
    except Exception:
        return ""


# ---------------------------------------------------------------- analysis
def run_exif(path: str) -> dict:
    import exif_tool
    if SETTINGS.get("exiftool", True) and exif_tool.available():
        try:
            return exif_tool.analyze(path, place_name)
        except Exception as e:
            print(f"[exif] exiftool failed, falling back to Pillow: {e}")
    out = run_exif_basic(path)
    out["tool"] = "pillow"
    return out


def run_exif_basic(path: str) -> dict:
    from PIL import ExifTags, Image

    out = {"gps": None, "fields": {}}
    with Image.open(path) as im:
        exif = im.getexif()
        for k, v in exif.items():
            name = ExifTags.TAGS.get(k, str(k))
            if name in ("Make", "Model", "DateTime", "Software", "Artist", "LensModel"):
                out["fields"][name] = str(v)
        try:
            sub = exif.get_ifd(0x8769)
            for k in (0x9003, 0x9011, 0xA434):  # DateTimeOriginal, OffsetTimeOriginal, LensModel
                if k in sub:
                    out["fields"][ExifTags.TAGS.get(k, str(k))] = str(sub[k])
        except Exception:
            pass
        gps = exif.get_ifd(0x8825)
        if gps and 2 in gps and 4 in gps:
            def dms(v):
                d, m, s = (float(x) for x in v)
                return d + m / 60 + s / 3600
            lat, lon = dms(gps[2]), dms(gps[4])
            if gps.get(1) == "S":
                lat = -lat
            if gps.get(3) == "W":
                lon = -lon
            out["gps"] = {"lat": lat, "lon": lon, "place": place_name(lat, lon)}
            if 6 in gps:
                out["fields"]["GPSAltitude"] = f"{float(gps[6]):.1f} m"
    return out


def run_geoclip(path: str) -> list:
    torch = _torch()
    m = get_geoclip()
    with torch.no_grad():
        gps, prob = m.predict(path, top_k=int(SETTINGS["geoclip_top_k"]))
    res = []
    for g, p in zip(gps, prob):
        lat, lon = float(g[0]), float(g[1])
        res.append({"lat": lat, "lon": lon, "prob": float(p), "place": place_name(lat, lon)})
    return res


def run_geoclip_within(path: str, center, radius_km: float) -> list:
    """GeoCLIP's best guess when the photo is known to be inside a circle: scores a grid of points in it."""
    import math
    from PIL import Image
    torch = _torch()
    m, n = get_geoclip(), 30
    grid = [(center[0] + radius_km * i / n / 111.32,
             center[1] + radius_km * j / n / (111.32 * max(0.1, math.cos(math.radians(center[0])))))
            for i in range(-n, n + 1) for j in range(-n, n + 1) if i * i + j * j <= n * n]
    with Image.open(path) as im:
        px = m.image_encoder.preprocess_image(im.convert("RGB")).to(m.device)
    with torch.no_grad():
        prob = m(px, torch.tensor(grid, dtype=torch.float32, device=m.device)).softmax(dim=-1)[0]
    k = int(prob.argmax())
    return [{"lat": grid[k][0], "lon": (grid[k][1] + 180) % 360 - 180, "prob": float(prob[k])}]


def _rank(image, labels):
    torch = _torch()
    m, p, dtype = get_streetclip()
    inputs = p(text=labels, images=image, return_tensors="pt", padding=True)
    inputs = {k: (v.to(m.device, dtype) if v.is_floating_point() else v.to(m.device)) for k, v in inputs.items()}
    with torch.no_grad():
        probs = m(**inputs).logits_per_image.softmax(dim=1)[0].float().cpu().tolist()
    return sorted(zip(labels, probs), key=lambda x: -x[1])


def run_streetclip(path: str) -> dict:
    from PIL import Image

    geo = geonames()
    countries = {c["name"]: code for code, c in geo["countries"].items()}
    with Image.open(path) as im:
        image = im.convert("RGB")
    top_c = _rank(image, list(countries))[: int(SETTINGS["streetclip_countries"])]
    best_code = countries[top_c[0][0]]
    pool = sorted((c for c in geo["cities"] if c["countrycode"] == best_code), key=lambda c: -c["population"])
    pool = pool[: int(SETTINGS["streetclip_city_pool"])]
    cities = []
    if pool:
        by_label = {}
        for c in pool:
            by_label.setdefault(f"{c['name']}, {top_c[0][0]}", c)
        for label, prob in _rank(image, list(by_label))[: int(SETTINGS["streetclip_cities"])]:
            c = by_label[label]
            cities.append({"name": label, "prob": prob, "lat": float(c["latitude"]), "lon": float(c["longitude"])})
    return {"countries": [{"name": n, "prob": p} for n, p in top_c], "cities": cities}


def run_ocr(path: str) -> dict:
    import ocr
    packs = [p.strip() for p in SETTINGS["ocr_packs"].split(",") if p.strip()]
    return ocr.run(path, packs, device() == "cuda", float(SETTINGS["ocr_min_conf"]), geonames())


def run_vlm(path: str, keep_alive: str = None, timeout: int = 900) -> dict:
    if SETTINGS["free_vram_before_vlm"]:
        free_models()
    with open(path, "rb") as f:
        img = base64.b64encode(f.read()).decode()
    r = requests.post(
        SETTINGS["ollama_url"].rstrip("/") + "/api/chat",
        json={
            "model": SETTINGS["vlm_model"],
            "stream": False,
            "keep_alive": SETTINGS["vlm_keep_alive"] if keep_alive is None else keep_alive,
            "messages": [{"role": "user", "content": SETTINGS["vlm_prompt"] + VLM_FINAL_SUFFIX, "images": [img]}],
        },
        timeout=timeout,
    )
    r.raise_for_status()
    text = r.json()["message"]["content"]
    final = parse_vlm_final(text)
    return {"text": text, "final": final}


VLM_FINAL_SUFFIX = (
    "\n\nFinally, on the very last line, output exactly this format and nothing after it:\n"
    "FINAL: country=<country name or unknown>; region=<region/state or unknown>; city=<city/town or unknown>"
)

COUNTRY_ALIASES = {
    "usa": "US", "us": "US", "united states of america": "US", "america": "US", "uk": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "great britain": "GB", "russia": "RU", "south korea": "KR", "korea": "KR",
    "north korea": "KP", "czechia": "CZ", "czech republic": "CZ", "vietnam": "VN", "iran": "IR", "syria": "SY",
    "uae": "AE", "the netherlands": "NL", "holland": "NL", "ivory coast": "CI", "cote d'ivoire": "CI",
    "laos": "LA", "bolivia": "BO", "venezuela": "VE", "tanzania": "TZ", "moldova": "MD", "taiwan": "TW",
    "macedonia": "MK", "north macedonia": "MK", "dr congo": "CD", "democratic republic of the congo": "CD",
    "palestine": "PS", "brunei": "BN", "vatican": "VA", "micronesia": "FM", "turkey": "TR", "türkiye": "TR",
}


def country_code(name: str):
    if not name:
        return None
    n = name.strip().lower().strip(".")
    if n in ("unknown", "n/a", "none", ""):
        return None
    if n in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[n]
    for code, c in geonames()["countries"].items():
        if c["name"].lower() == n or code.lower() == n:
            return code
    for code, c in geonames()["countries"].items():
        if n in c["name"].lower() or c["name"].lower() in n:
            return code
    return None


def find_city(name: str, cc: str):
    if not name or name.strip().lower() in ("unknown", "n/a", "none"):
        return None
    n = name.strip().lower()
    best = None
    for c in geonames()["cities"]:
        if cc and c["countrycode"] != cc:
            continue
        names = [c["name"].lower()] + [a.lower() for a in (c.get("alternatenames") or [])[:30]]
        if n in names and (best is None or c["population"] > best["population"]):
            best = c
    return best


def parse_vlm_final(text: str):
    import re
    m = None
    for m in re.finditer(r"FINAL:\s*(.+)", text):
        pass
    if not m:
        return None
    fields = dict(
        (k.strip().lower(), v.strip().strip("*").strip())
        for k, _, v in (p.partition("=") for p in m.group(1).split(";")) if v
    )
    cc = country_code(fields.get("country", ""))
    out = {"country": fields.get("country"), "region": fields.get("region"), "city": fields.get("city"), "cc": cc}
    c = find_city(fields.get("city", ""), cc)
    if c:
        out.update(lat=float(c["latitude"]), lon=float(c["longitude"]), matched=c["name"])
    return out


# ---------------------------------------------------------------- consensus
def haversine_km(a, b):
    import math
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(min(1, math.sqrt(h)))


def reverse_cc(points):
    if not points:
        return []
    import reverse_geocoder as rg
    return [r["cc"] for r in rg.search([(p[0], p[1]) for p in points], mode=1, verbose=False)]


def merge_sets(sets: list) -> dict:
    """Combine full-image + zoomed-region results. Each engine's total vote stays 1 (regions share it, they don't
    add a second vote), and OCR is merged as a union so re-reading the same sign isn't double counted."""
    def norm(items, key):
        tot = sum(max(float(i.get(key) or 0), 1e-6) for i in items) or 1
        return [max(float(i.get(key) or 0), 1e-6) / tot for i in items]

    m = {}
    for st in sets:
        r, w = st.get("results") or {}, float(st.get("weight", 1.0))
        if (r.get("exif") or {}).get("gps") and "exif" not in m:
            m["exif"] = r["exif"]
        if r.get("geoclip"):
            m.setdefault("geoclip", []).extend({**x, "prob": p * w} for x, p in zip(r["geoclip"], norm(r["geoclip"], "prob")))
        sc = r.get("streetclip")
        if sc:
            t = m.setdefault("streetclip", {"countries": {}, "cities": []})
            for x, p in zip(sc.get("countries", []), norm(sc.get("countries", []), "prob")):
                t["countries"][x["name"]] = t["countries"].get(x["name"], 0) + p * w
            t["cities"].extend({**x, "prob": p * w} for x, p in zip(sc.get("cities", []), norm(sc.get("cities", []), "prob")))
        v = r.get("vlm")
        if isinstance(v, dict) and v.get("final"):
            m.setdefault("vlm", {"finals": []})["finals"].append((v["final"], w))
        elif v and "vlm" not in m:
            m["vlm"] = {"finals": []}
        gs = (r.get("geoseer") or {}).get("locations") or []
        if gs:
            m.setdefault("geoseer", {"locations": []})["locations"].extend(
                {**x, "prob": p * w} for x, p in zip(gs, norm(gs, "prob")))
        o = r.get("ocr")
        if o:
            t = m.setdefault("ocr", {"places": [], "votes": {}, "clues": []})
            for p in o.get("places", []):
                old = next((q for q in t["places"] if q["name"] == p["name"] and q["cc"] == p["cc"]), None)
                if old:
                    old["w"] = max(old["w"], p["w"])
                else:
                    t["places"].append(dict(p))
            for cc, vv in (o.get("votes") or {}).items():
                t["votes"][cc] = max(t["votes"].get(cc, 0), vv)
    if "streetclip" in m:
        m["streetclip"]["countries"] = [{"name": k, "prob": v} for k, v in sorted(m["streetclip"]["countries"].items(), key=lambda x: -x[1])]
    return m


def image_evidence(sets: list):
    """All coordinate guesses + the top country from one image's result sets (full image + its regions)."""
    pts, cv = [], {}
    for st in sets:
        r = st.get("results") or {}
        for x in r.get("geoclip") or []:
            pts.append((x["lat"], x["lon"], x["prob"]))
        sc = r.get("streetclip") or {}
        for x in sc.get("cities") or []:
            pts.append((x["lat"], x["lon"], x["prob"]))
        for x in sc.get("countries") or []:
            cc = country_code(x["name"])
            if cc:
                cv[cc] = cv.get(cc, 0) + x["prob"]
        f = (r.get("vlm") or {}).get("final") if isinstance(r.get("vlm"), dict) else None
        if f:
            if f.get("lat") is not None:
                pts.append((f["lat"], f["lon"], 0.5))
            if f.get("cc"):
                cv[f["cc"]] = cv.get(f["cc"], 0) + 0.5
        for x in (r.get("geoseer") or {}).get("locations") or []:
            pts.append((x["lat"], x["lon"], x.get("prob") or 0.1))
        o = r.get("ocr") or {}
        for x in o.get("places") or []:
            pts.append((x["lat"], x["lon"], 0.3))
        for cc, v in (o.get("votes") or {}).items():
            cv[cc] = cv.get(cc, 0) + v * 0.5
        g = (r.get("exif") or {}).get("gps")
        if g:
            pts.append((g["lat"], g["lon"], 5.0))
    tw = sum(w for _, _, w in pts) or 1
    pts = [(la, lo, w / tw) for la, lo, w in pts]
    return pts, (max(cv, key=cv.get) if cv else None)


def consensus(results: dict) -> dict:
    """Fuse engine outputs into one best-guess area + confidence."""
    import math

    n_regions, groups = 0, {}
    if "sets" in results:
        for st in results["sets"]:
            groups.setdefault(int(st.get("group", 0)), []).append(st)
        n_regions = sum(1 for st in results["sets"] if st.get("region"))
        results = merge_sets(results["sets"])

    sigma = max(1.0, float(SETTINGS["consensus_sigma_km"]))
    W = {e: float(SETTINGS.get("w_" + e, 1.0)) for e in ("geoclip", "streetclip", "vlm", "geoseer", "ocr")}
    pts = []          # {lat, lon, w, engine, label}
    cvotes = {}       # engine -> {cc: weight}
    notes = []

    def add_points(engine, items):
        tot = sum(max(i[2], 1e-6) for i in items)
        for lat, lon, p, label in items:
            pts.append({"lat": lat, "lon": lon, "w": W[engine] * max(p, 1e-6) / tot, "engine": engine, "label": label})

    g = results.get("geoclip") or []
    if g:
        add_points("geoclip", [(x["lat"], x["lon"], x["prob"], x.get("place", "")) for x in g])
        votes = {}
        for x, cc in zip(g, reverse_cc([(x["lat"], x["lon"]) for x in g])):
            votes[cc] = votes.get(cc, 0) + x["prob"]
        cvotes["geoclip"] = votes

    sc = results.get("streetclip")
    if sc:
        if sc.get("cities"):
            add_points("streetclip", [(c["lat"], c["lon"], c["prob"], c["name"]) for c in sc["cities"]])
        cvotes["streetclip"] = {c: p["prob"] for p in sc.get("countries", []) if (c := country_code(p["name"]))}

    v = results.get("vlm")
    finals = []
    if isinstance(v, dict):
        finals = v.get("finals") or ([(v["final"], 1.0)] if v.get("final") else [])
    if finals:
        pts_v = [(f["lat"], f["lon"], w, f"{f.get('matched')}, {f.get('country')}") for f, w in finals if f.get("lat") is not None]
        if pts_v:
            add_points("vlm", pts_v)
        votes = {}
        for f, w in finals:
            if f.get("cc"):
                votes[f["cc"]] = votes.get(f["cc"], 0) + w
        if votes:
            cvotes["vlm"] = votes
    elif v:
        notes.append("vision model gave no FINAL line; only free-text reasoning (not counted)")

    gs = (results.get("geoseer") or {}).get("locations") or []
    if gs:
        add_points("geoseer", [(x["lat"], x["lon"], x["prob"] or 0.1, x.get("place", "")) for x in gs])
        votes = {}
        for x, cc in zip(gs, reverse_cc([(x["lat"], x["lon"]) for x in gs])):
            votes[cc] = votes.get(cc, 0) + (x["prob"] or 0.1)
        cvotes["geoseer"] = votes

    o = results.get("ocr")
    if o:
        if o.get("places"):
            top = sorted(o["places"], key=lambda p: -p["w"])[:5]
            add_points("ocr", [(p["lat"], p["lon"], p["w"], f"text '{p['match']}' → {p['name']}, {p['country']}") for p in top])
        if o.get("votes"):
            cvotes["ocr"] = dict(o["votes"])

    # ---- country vote
    country = {}
    for eng, votes in cvotes.items():
        tot = sum(votes.values()) or 1
        for cc, w in votes.items():
            country[cc] = country.get(cc, 0) + W[eng] * w / tot
    ctot = sum(country.values()) or 1
    cnames = geonames()["countries"]
    countries = []
    for cc, w in sorted(country.items(), key=lambda x: -x[1])[:6]:
        agree = [e for e, votes in cvotes.items() if votes and max(votes, key=votes.get) == cc]
        countries.append({"cc": cc, "name": cnames.get(cc, {}).get("name", cc), "score": w / ctot, "engines": agree})

    # ---- spatial clustering (kernel density + mean shift)
    def density(c, pool):
        return sum(p["w"] * math.exp(-haversine_km(c, (p["lat"], p["lon"])) ** 2 / (2 * sigma ** 2)) for p in pool)

    engines_with_pts = sorted({p["engine"] for p in pts})
    total_w = sum(p["w"] for p in pts) or 1
    clusters, pool = [], list(pts)
    while pool and len(clusters) < 4:
        seed = max(pool, key=lambda p: density((p["lat"], p["lon"]), pool))
        c = (seed["lat"], seed["lon"])
        for _ in range(10):  # mean shift
            ws = [(p, p["w"] * math.exp(-haversine_km(c, (p["lat"], p["lon"])) ** 2 / (2 * sigma ** 2))) for p in pool]
            sw = sum(w for _, w in ws) or 1
            c = (sum(p["lat"] * w for p, w in ws) / sw, sum(p["lon"] * w for p, w in ws) / sw)
        members = [p for p in pool if haversine_km(c, (p["lat"], p["lon"])) <= 2.5 * sigma]
        if not members:
            break
        mw = sum(p["w"] for p in members)
        rms = math.sqrt(sum(p["w"] * haversine_km(c, (p["lat"], p["lon"])) ** 2 for p in members) / mw)
        eng_w = {}
        for p in members:
            eng_w[p["engine"]] = eng_w.get(p["engine"], 0) + p["w"]
        agree = sorted(e for e, w in eng_w.items() if w >= 0.15 * W[e])
        clusters.append({"lat": c[0], "lon": c[1], "radius_km": round(max(rms * 1.5, 2.0), 1),
                         "support": mw / total_w, "engines": agree, "n": len(members)})
        pool = [p for p in pool if p not in members]

    best = clusters[0] if clusters else None
    conf = 0
    if best:
        eng_frac = len(best["engines"]) / max(1, len(engines_with_pts))
        conf = 100 * (0.55 * best["support"] + 0.45 * eng_frac)
        single = len(engines_with_pts) == 1
        if single:
            notes.append("only one engine produced coordinates, so nothing to cross-check")
        elif len(best["engines"]) < 2:
            conf = min(conf, 30)
            notes.append("engines disagree: no two engines point to the same area")
        best["place"] = place_name(best["lat"], best["lon"])
        best_cc = reverse_cc([(best["lat"], best["lon"])])[0]
        best["cc"] = best_cc
        if countries:
            if countries[0]["cc"] == best_cc:
                conf = min(100, conf + 10 * countries[0]["score"])
            else:
                conf *= 0.8
                notes.append(f"country vote favours {countries[0]['name']} but the densest cluster is in "
                             f"{cnames.get(best_cc, {}).get('name', best_cc)}")
        if single:
            conf = min(conf, 35)
        for cl in clusters[1:]:
            cl["place"] = place_name(cl["lat"], cl["lon"])

    exif = (results.get("exif") or {}).get("gps")
    if exif:
        if best:
            d = haversine_km((exif["lat"], exif["lon"]), (best["lat"], best["lon"]))
            exif["model_distance_km"] = round(d, 1)
            if d > 3 * sigma:
                notes.append(f"EXIF GPS is {d:.0f} km from the model consensus. Metadata may be edited, or models are wrong")
        conf = 100

    images = None
    if len(groups) > 1:
        # batch: which images independently point at the best area / country?
        agree = []
        for gi, sts in sorted(groups.items()):
            pts_g, ctry = image_evidence(sts)
            hit = False
            if best and pts_g:
                tw = sum(w for _, _, w in pts_g) or 1
                near = sum(w for la, lo, w in pts_g if haversine_km((la, lo), (best["lat"], best["lon"])) <= 2.5 * sigma)
                hit = near / tw >= 0.3
            if not hit and best and ctry and ctry == best.get("cc"):
                hit = True
            if hit:
                agree.append(gi)
        images = {"total": len(groups), "agree": agree}
        frac = len(agree) / len(groups)
        if not exif:
            if frac >= 0.999:
                conf = min(100, conf + 10)            # every photo independently points here
            else:
                conf *= 0.4 + 0.6 * frac
                if frac < 0.5:
                    conf = min(conf, 35)
        notes.insert(0, f"batch: {len(agree)}/{len(groups)} images point to this area"
                     + ("" if frac >= 0.5 else ". The photos disagree: are they all from the same place?"))
    if n_regions:
        notes.insert(0, f"includes evidence from {n_regions} zoomed region(s)")
    conf = round(conf)
    level = "EXACT" if exif else "HIGH" if conf >= 70 else "MEDIUM" if conf >= 40 else "LOW"
    return {"images": images, "best": best, "alternatives": clusters[1:], "countries": countries, "confidence": conf, "level": level,
            "exif": exif, "engines_used": engines_with_pts, "sigma_km": sigma, "notes": notes}


# ---------------------------------------------------------------- API keys
KEYS_FILE = CONFIG_DIR / "keys.json"
KEY_DEFS = {
    "geoseer": {"label": "GeoSeer", "desc": "Cloud geolocation engine (uploads the image to geoseeer.com)", "url": "https://geoseeer.com/dashboard", "env": "GEOSEER_API_KEY"},
    "mapillary": {"label": "Mapillary", "desc": "Street-level photos near each prediction, for verification", "url": "https://www.mapillary.com/dashboard/developers", "env": "MAPILLARY_TOKEN"},
    "shodan": {"label": "Shodan", "desc": "Exported to OSINT tools as SHODAN_API_KEY", "url": "https://account.shodan.io", "env": "SHODAN_API_KEY"},
    "hunter": {"label": "Hunter.io", "desc": "Exported to OSINT tools as HUNTER_API_KEY", "url": "https://hunter.io/api-keys", "env": "HUNTER_API_KEY"},
    "hibp": {"label": "HaveIBeenPwned", "desc": "Exported to OSINT tools as HIBP_API_KEY", "url": "https://haveibeenpwned.com/API/Key", "env": "HIBP_API_KEY"},
}


def load_keys() -> dict:
    try:
        return {k: v for k, v in json.loads(KEYS_FILE.read_text()).items() if k in KEY_DEFS and v}
    except Exception:
        return {}


def save_keys(keys: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(KEYS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keys, f, indent=2)
    os.chmod(KEYS_FILE, 0o600)


KEYS = load_keys()


def mask(v: str) -> str:
    return (v[:4] + "…" + v[-4:]) if len(v) > 12 else "•" * 8


def key_env() -> dict:
    return {KEY_DEFS[k]["env"]: v for k, v in KEYS.items()}


GEOSEER_URL = "https://geoseeer.com/api/v1"


def run_geoseer(path: str) -> dict:
    key = KEYS.get("geoseer")
    if not key:
        raise RuntimeError("no GeoSeer API key set (SETTINGS → API KEYS)")
    if os.path.getsize(path) > 10 * 1024 * 1024:
        raise RuntimeError("GeoSeer limit is 10 MiB per image")
    with open(path, "rb") as f:
        r = requests.post(
            GEOSEER_URL + "/analyze",
            headers={"X-API-Key": key},
            files={"file": (Path(path).name, f)},
            data={"analysis_mode": "fast"},
            timeout=300,
        )
    try:
        d = r.json()
    except Exception:
        d = {}
    if not r.ok or d.get("status") != "success":
        msg = d.get("error") or d.get("detail") or d.get("message") or r.text[:200]
        raise RuntimeError(f"GeoSeer HTTP {r.status_code}: {msg}")
    return {
        "locations": [
            {"lat": float(l["latitude"]), "lon": float(l["longitude"]), "prob": float(l.get("confidence") or 0),
             "place": l.get("address") or "", "reasoning": l.get("reasoning") or ""}
            for l in d.get("locations", [])
        ],
        "remaining": d.get("API_Requests_remaining"),
        "remote_time": d.get("processing_time"),
    }


def mapillary_near(lat: float, lon: float, radius_m: int = 300, limit: int = 8) -> list:
    key = KEYS.get("mapillary")
    if not key:
        raise RuntimeError("no Mapillary token set")
    import math
    dlat = radius_m / 111_320
    dlon = radius_m / (111_320 * max(0.1, math.cos(math.radians(lat))))
    r = requests.get(
        "https://graph.mapillary.com/images",
        params={
            "access_token": key, "fields": "id,thumb_1024_url,thumb_2048_url,computed_geometry,captured_at,compass_angle,computed_compass_angle,is_pano",
            "bbox": f"{lon - dlon},{lat - dlat},{lon + dlon},{lat + dlat}", "limit": limit,
        },
        timeout=20,
    )
    if not r.ok:
        raise RuntimeError(f"Mapillary HTTP {r.status_code}: {r.text[:200]}")
    out = []
    for im in r.json().get("data", []):
        g = (im.get("computed_geometry") or {}).get("coordinates") or [lon, lat]
        ca = im.get("computed_compass_angle", im.get("compass_angle"))
        dy = (g[1] - lat) * 111_320
        dx = (g[0] - lon) * 111_320 * math.cos(math.radians(lat))
        out.append({
            "id": im["id"], "thumb": im.get("thumb_1024_url"), "big": im.get("thumb_2048_url") or im.get("thumb_1024_url"),
            "lon": g[0], "lat": g[1], "compass": round(ca % 360, 1) if ca is not None else None, "pano": bool(im.get("is_pano")),
            "dist_m": round(math.hypot(dx, dy)),
            "captured": time.strftime("%Y-%m-%d", time.gmtime(im["captured_at"] / 1000)) if im.get("captured_at") else "",
            "url": f"https://www.mapillary.com/app/?pKey={im['id']}",
        })
    out.sort(key=lambda x: x["dist_m"])
    return out


# ---------------------------------------------------------------- app
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")


ADVANCED_PATHS = ("/api/ghunt",)


@app.middleware("http")
async def require_token(request: Request, call_next):
    supplied = request.headers.get("x-gg-token") or (request.query_params.get("t") if request.method == "GET" else None)
    path = request.scope["path"]
    if phone.is_phone(request.scope):
        no = phone.gate(request.method, path, request.cookies.get(phone.COOKIE), bool(SETTINGS.get("phone_osint")))
        if no and no[0] == 401 and path == "/" and request.method == "GET":
            return RedirectResponse("/pair", status_code=303)
        if no:
            return JSONResponse({"error": no[1]}, status_code=no[0])
    if path.startswith("/api/") and not secrets.compare_digest(supplied or "", TOKEN):
        return JSONResponse({"error": "bad token"}, status_code=403)
    # tools that can locate or profile a person only work when the user has switched them on (SETTINGS)
    if path.startswith(ADVANCED_PATHS) and not SETTINGS.get("advanced_osint"):
        return JSONResponse({"error": "Advanced OSINT tools are off. Turn them on in SETTINGS → ADVANCED OSINT."},
                            status_code=403)
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    html = (APP_DIR / "static" / "index.html").read_text().replace("__GG_TOKEN__", TOKEN)
    css = "".join(f'<link rel="stylesheet" href="/static/{n}.css">' for n in LOCAL_ADDONS if (APP_DIR / "static" / f"{n}.css").exists())
    js = "".join(f'<script src="/static/{n}.js"></script>' for n in LOCAL_ADDONS if (APP_DIR / "static" / f"{n}.js").exists())
    on_phone = phone.is_phone(request.scope)
    css += ('<link rel="stylesheet" href="/static/phone.css"><link rel="manifest" href="/manifest.webmanifest">'
            '<meta name="theme-color" content="#05060a">' if on_phone else "")
    css += f"<script>window.GG_PHONE = {'true' if on_phone else 'false'};</script>"
    js += '<script src="/static/phone.js"></script>'
    page = html.replace("</head>", css + "</head>", 1).replace("</body>", js + "</body>", 1)
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- phone access (see phone.py)
def _pair_page(msg: str = "", status: int = 200):
    html = (APP_DIR / "static" / "pair.html").read_text().replace("__MSG__", msg)
    return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})


@app.get("/pair")
def pair_page(request: Request):
    if not phone.is_phone(request.scope) or phone.pairing.check(request.cookies.get(phone.COOKIE)):
        return RedirectResponse("/", status_code=303)
    return _pair_page()


@app.post("/pair")
def pair_submit(request: Request, pin: str = Form(""), name: str = Form("")):
    if not phone.is_phone(request.scope):
        raise HTTPException(404)
    cookie = phone.pairing.redeem(pin.replace(" ", ""), name)
    if not cookie:
        return _pair_page("Wrong or expired PIN. Make a new one on the PC if it keeps failing.", 403)
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(phone.COOKIE, cookie, max_age=phone.COOKIE_DAYS * 86400, httponly=True, secure=True, samesite="strict", path="/")
    return r


@app.get("/manifest.webmanifest")
def manifest():
    return Response(json.dumps(phone.MANIFEST), media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return Response(phone.SW, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/api/phone/status")
def phone_status():
    return {"listening": phone.PORT is not None, "port": phone.PORT, "devices": phone.pairing.devices(),
            "allow_osint": bool(SETTINGS.get("phone_osint")), "tailscale": phone.tailscale()}


@app.post("/api/phone/pin")
def phone_pin():
    return {"pin": phone.pairing.new_pin(), "seconds": phone.PIN_SECONDS}


@app.delete("/api/phone/devices/{dev_id}")
def phone_remove(dev_id: str):
    if not phone.pairing.remove(dev_id):
        raise HTTPException(404, "no such phone")
    return {"ok": True}


@app.get("/api/status")
def status():
    info = {"device": None, "gpu": None, "vram_total": None, "vram_used": None, "ollama": False, "ollama_models": [],
            "lite": LITE, "caps": {f: can(f) for f in ("ocr", "geoclip", "streetclip", "streetmatch", "ai_detector")}}
    try:
        if LITE:
            raise ImportError("lite install")
        torch = _torch()
        info["device"] = device()
        if torch.cuda.is_available():
            info["gpu"] = torch.cuda.get_device_name(0)
            free, total = torch.cuda.mem_get_info()
            info["vram_total"], info["vram_used"] = total, total - free
    except Exception as e:
        info["device"] = "cpu (lite install: no AI models)" if LITE else f"error: {e}"
    try:
        r = requests.get(SETTINGS["ollama_url"].rstrip("/") + "/api/tags", timeout=2)
        info["ollama"] = r.ok
        info["ollama_models"] = [m["name"] for m in r.json().get("models", [])]
    except Exception:
        pass
    info["loaded"] = [k for k in ("geoclip", "streetclip") if k in _models]
    import exif_tool
    info["exiftool"] = None
    if exif_tool.available():
        try:
            info["exiftool"] = exif_tool._run(["-ver"], timeout=10).strip()
        except Exception:
            pass
    return info


@app.get("/api/settings")
def get_settings():
    return SETTINGS


@app.post("/api/settings")
async def set_settings(request: Request):
    data = await request.json()
    for k, v in data.items():
        if k in DEFAULT_SETTINGS:
            SETTINGS[k] = type(DEFAULT_SETTINGS[k])(v) if not isinstance(DEFAULT_SETTINGS[k], bool) else bool(v)
    save_settings(SETTINGS)
    return SETTINGS


@app.post("/api/settings/reset")
def reset_settings():
    SETTINGS.clear()
    SETTINGS.update(DEFAULT_SETTINGS)
    save_settings(SETTINGS)
    return SETTINGS


@app.post("/api/unload")
def unload():
    free_models()
    return {"ok": True}


ENGINES = {"exif": run_exif, "ocr": run_ocr, "geoclip": run_geoclip, "streetclip": run_streetclip, "vlm": run_vlm, "geoseer": run_geoseer}

# ---------------------------------------------------------------- lite mode
# The lite install (ghostgrid --setup --lite) has no PyTorch / AI models. Everything else still works; the
# features below are switched off with a clear reason instead of crashing.
import importlib.util as _iu  # noqa: E402
CAPS = {m: _iu.find_spec(m) is not None for m in ("torch", "transformers", "geoclip", "easyocr")}
LITE = not CAPS["torch"]
NEEDS = {"ocr": ("torch", "easyocr"), "geoclip": ("torch", "geoclip"), "streetclip": ("torch", "transformers"),
         "streetmatch": ("torch", "transformers"), "ai_detector": ("torch", "transformers")}
FULL_HINT = "needs the full install with the AI models (run: ghostgrid --setup --full)"


def can(feature: str) -> bool:
    return all(CAPS[m] for m in NEEDS.get(feature, ()))


# ---------------------------------------------------------------- Instagram (instaloader)
import re as _re

_USER_RE = _re.compile(r"^[A-Za-z0-9._]{1,30}$")
_SC_RE = _re.compile(r"^[A-Za-z0-9_-]{5,40}$")
VENV_PY = sys.executable   # the Python that runs GHOSTGRID (its own venv)


def _insta_user(t: str) -> str:
    t = (t or "").strip().lstrip("@").rstrip("/").split("/")[-1].split("?")[0]
    if not _USER_RE.match(t):
        raise HTTPException(400, "invalid Instagram username")
    return t


def _insta_session(s: str):
    import insta
    s = (s or "").strip()
    if s and s not in insta.sessions():
        raise HTTPException(400, f"no saved session for {s}")
    return s or None


@app.get("/api/insta/status")
def insta_status():
    import insta
    ok = insta.available()
    ver = None
    if ok:
        import instaloader
        ver = instaloader.__version__
    return {"installed": ok, "version": ver, "sessions": insta.sessions() if ok else [], "dir": SETTINGS["insta_dir"],
            "login_cmd": f"{Path(VENV_PY).parent / 'instaloader'} --login YOUR_USERNAME"}


@app.post("/api/insta/install")
def insta_install():
    return StreamingResponse(_stream("insta", [UV, "pip", "install", "--python", VENV_PY, "--upgrade", "instaloader"]), media_type="text/plain")


@app.post("/api/insta/profile")
async def insta_profile(request: Request):
    import insta
    d = await request.json()
    user, sess = _insta_user(d.get("target")), _insta_session(d.get("session"))
    limit = max(1, min(int(d.get("limit", 24)), 100))
    r = await asyncio.to_thread(insta.profile, user, limit, sess, bool(d.get("more")))
    if "error" in r:
        return JSONResponse(r, status_code=400)
    r["downloaded"] = insta.downloaded(Path(SETTINGS["insta_dir"]), r["profile"]["username"])
    return r


@app.get("/api/insta/post/{shortcode}")
async def insta_post(shortcode: str, session: str = ""):
    import insta
    if not _SC_RE.match(shortcode):
        raise HTTPException(400, "bad shortcode")
    r = await asyncio.to_thread(insta.post_detail, shortcode, _insta_session(session))
    return JSONResponse(r, status_code=400 if "error" in r else 200)


@app.get("/api/insta/img")
async def insta_img(u: str):
    import insta
    from fastapi.responses import Response
    try:
        data, ctype = await asyncio.to_thread(insta.thumb, u)
    except Exception as e:
        raise HTTPException(400, str(e)[:200])
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


@app.post("/api/insta/download")
async def insta_download(request: Request):
    import insta
    d = await request.json()
    user, sess = _insta_user(d.get("target")), _insta_session(d.get("session"))
    codes = [c for c in d.get("shortcodes", []) if isinstance(c, str) and _SC_RE.match(c)][:500]
    if not codes:
        raise HTTPException(400, "nothing selected")
    gen = insta.download(Path(SETTINGS["insta_dir"]).expanduser(), user, codes, bool(d.get("videos", True)), bool(d.get("metadata", True)), sess)
    return StreamingResponse(gen, media_type="text/plain")


@app.post("/api/insta/stop")
def insta_stop():
    import insta
    insta.stop()
    return {"ok": True}


@app.post("/api/insta/open")
async def insta_open(request: Request):
    d = await request.json()
    p = Path(SETTINGS["insta_dir"]).expanduser()
    if d.get("target"):
        p = p / _insta_user(d["target"])
    p.mkdir(parents=True, exist_ok=True)
    import subprocess
    subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "path": str(p)}


@app.post("/api/notify")
async def api_notify(request: Request):
    """Desktop notification (used when a long scan finishes in the background)."""
    d = await request.json()
    title, body = str(d.get("title") or "GHOSTGRID")[:80], str(d.get("body") or "")[:300]
    if shutil.which("notify-send"):
        import subprocess
        subprocess.Popen(["notify-send", "-a", "GHOSTGRID", "-i", "ghostgrid", title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    return {"ok": False}


# ---------------------------------------------------------------- hunter.io
async def _hunter(fn, *a):
    import hunter
    try:
        return await asyncio.to_thread(fn, KEYS.get("hunter"), *a)
    except hunter.HunterError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except requests.RequestException as e:
        return JSONResponse({"error": f"network error: {type(e).__name__}"}, status_code=502)


@app.get("/api/hunter/account")
async def hunter_account():
    import hunter
    return await _hunter(hunter.account)


@app.post("/api/hunter/domain")
async def hunter_domain(request: Request):
    import hunter
    d = await request.json()
    return await _hunter(hunter.domain_search, str(d.get("domain", "")), int(d.get("limit") or 10), int(d.get("offset") or 0), str(d.get("type") or ""))


@app.post("/api/hunter/finder")
async def hunter_finder(request: Request):
    import hunter
    d = await request.json()
    return await _hunter(hunter.email_finder, str(d.get("domain", "")), str(d.get("first", "")), str(d.get("last", "")))


@app.post("/api/hunter/verify")
async def hunter_verify(request: Request):
    import hunter
    d = await request.json()
    return await _hunter(hunter.email_verifier, str(d.get("email", "")))


# ---------------------------------------------------------------- IP & phone intel
async def _net(fn, *a):
    import netintel
    try:
        return await asyncio.to_thread(fn, *a)
    except netintel.NetIntelError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/api/net/phone")
async def net_phone(request: Request):
    import netintel
    d = await request.json()
    return await _net(netintel.phone_info, str(d.get("number", "")), str(d.get("region", "")))


@app.post("/api/net/ip")
async def net_ip(request: Request):
    import netintel
    d = await request.json()
    return await _net(netintel.ip_info, str(d.get("ip", "")))


# ---------------------------------------------------------------- case files
def _cases_base() -> Path:
    b = Path(os.path.expanduser(SETTINGS.get("cases_dir") or str(Path.home() / "GHOSTGRID" / "cases")))
    b.mkdir(parents=True, exist_ok=True)
    return b


def _case_call(fn, *a):
    try:
        return fn(_cases_base(), *a)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "case not found")


@app.get("/api/cases")
def cases_list():
    import cases
    return {"dir": str(_cases_base()), "cases": cases.list_cases(_cases_base())}


@app.post("/api/cases")
async def cases_create(request: Request):
    import cases
    data = await request.json()
    return cases.summary(cases.create(_cases_base(), str(data.get("title") or "")))


@app.get("/api/cases/{cid}")
def cases_get(cid: str):
    import cases
    return _case_call(cases.load, cid)


@app.put("/api/cases/{cid}")
async def cases_save(cid: str, request: Request):
    import cases
    data = await request.json()
    return _case_call(cases.save, cid, str(data.get("title") or ""), data.get("state") or {})


@app.post("/api/cases/{cid}/files")
async def cases_file_add(cid: str, file: UploadFile = File(...)):
    import cases
    data = await file.read()
    if len(data) > 500 * 1024 ** 2:
        raise HTTPException(413, "file too large for a case (500 MB max)")
    return {"file": _case_call(cases.add_file, cid, data, file.filename or "image.jpg")}


@app.get("/api/cases/{cid}/files/{name}")
def cases_file_get(cid: str, name: str):
    import cases
    from fastapi.responses import FileResponse
    return FileResponse(_case_call(cases.file_path, cid, name))


@app.delete("/api/cases/{cid}")
def cases_delete(cid: str):
    import cases
    _case_call(cases.delete, cid)
    return {"ok": True}


@app.post("/api/timeline")
async def api_timeline(request: Request):
    """Timeline of the case on screen (saved or not): {state, created, updated}."""
    import timeline
    return timeline.build(await request.json())


@app.get("/api/cases/{cid}/report", response_class=HTMLResponse)
def cases_report(cid: str):
    import cases
    return HTMLResponse(_case_call(cases.report, cid), headers={"Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'"})


@app.post("/api/cases/open-folder")
def cases_open_folder():
    import subprocess
    subprocess.Popen(["xdg-open", str(_cases_base())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True}


# ---------------------------------------------------------------- exif folder sweep
@app.post("/api/exif/sweep")
async def exif_sweep(files: list[UploadFile] = File(...)):
    import exif_tool
    if not exif_tool.available():
        raise HTTPException(400, "ExifTool is not installed")
    if len(files) > 2000:
        raise HTTPException(400, "too many files (max 2000 per sweep)")
    d = Path(tempfile.mkdtemp(prefix="ghostgrid_sweep_"))
    names, total = {}, 0
    try:
        for i, f in enumerate(files):
            orig = (f.filename or f"file{i}").replace("\\", "/")
            ext = Path(orig).suffix[:10]
            stored = f"{i:05d}{ext}"           # no user-controlled names on disk
            data = await f.read()
            total += len(data)
            if total > 4 * 1024 ** 3:
                raise HTTPException(413, "sweep larger than 4 GB")
            (d / stored).write_bytes(data)
            names[stored] = orig
        t0 = time.time()
        rows = await asyncio.to_thread(exif_tool.sweep, str(d), names, place_name)
        return {"rows": rows, "seconds": round(time.time() - t0, 1)}
    finally:
        shutil.rmtree(d, ignore_errors=True)


@app.post("/api/exif/scrub")
async def exif_scrub(files: list[UploadFile] = File(...)):
    """Returns a zip of copies with metadata removed. Originals are never touched (they stay on the user's disk)."""
    import io, zipfile, exif_tool
    from fastapi.responses import Response
    if not exif_tool.available():
        raise HTTPException(400, "ExifTool is not installed")
    if len(files) > 2000:
        raise HTTPException(400, "too many files (max 2000)")
    d = Path(tempfile.mkdtemp(prefix="ghostgrid_scrub_"))
    names, total = {}, 0
    try:
        for i, f in enumerate(files):
            orig = (f.filename or f"file{i}").replace("\\", "/")
            stored = f"{i:05d}{Path(orig).suffix[:10]}"
            data = await f.read()
            total += len(data)
            if total > 2 * 1024 ** 3:
                raise HTTPException(413, "scrub batch larger than 2 GB")
            (d / stored).write_bytes(data)
            names[stored] = orig
        rep = await asyncio.to_thread(exif_tool.scrub, str(d))
        buf, report, used = io.BytesIO(), [], set()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for stored, orig in names.items():
                p = Path(orig)
                arc = f"{p.stem}_clean{p.suffix}"
                while arc in used:
                    arc = f"{p.stem}_clean_{len(used)}{p.suffix}"
                used.add(arc)
                z.write(d / stored, arc)
                a = rep["after"].get(stored, {})
                report.append({"file": orig, "out": arc, "before": rep["before"].get(stored, 0), "after": a.get("tags", 0),
                               "left": a.get("sensitive_left", [])})
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"X-Scrub-Report": base64.b64encode(json.dumps(report).encode()).decode(),
                                 "Content-Disposition": 'attachment; filename="ghostgrid_scrubbed.zip"'})
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- video
MAX_VIDEO_BYTES = 4 * 1024 ** 3


@app.post("/api/video/analyze")
async def video_analyze(file: UploadFile = File(...), candidates: int = Form(48)):
    import video
    vid, d = video.new_job()
    suffix = (Path(file.filename or "v.mp4").suffix or ".mp4")[:8]
    src = d / ("source" + suffix)
    size = 0
    with open(src, "wb") as f:
        while chunk := await file.read(8 * 1024 * 1024):
            size += len(chunk)
            if size > MAX_VIDEO_BYTES:
                f.close()
                shutil.rmtree(d, ignore_errors=True)
                raise HTTPException(413, "video larger than 4 GB")
            f.write(chunk)
    t0 = time.time()
    try:
        meta = await asyncio.to_thread(video.probe, str(src))
        import exif_tool
        if SETTINGS.get("exiftool", True) and exif_tool.available():
            try:
                deep = await asyncio.to_thread(exif_tool.analyze, str(src), place_name)
                deep.pop("embedded", None)
                meta["deep"] = deep
                if not meta.get("gps") and deep.get("gps"):
                    meta["gps"] = {"lat": deep["gps"]["lat"], "lon": deep["gps"]["lon"]}
                for k in ("make", "model"):
                    meta[k] = meta.get(k) or deep["fields"].get(k.capitalize())
            except Exception as e:
                print(f"[video] exiftool failed: {e}")
        cands = await asyncio.to_thread(video.analyze, str(src), d, max(8, min(int(candidates), 120)))
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        return JSONResponse({"error": str(e)}, status_code=400)
    finally:
        src.unlink(missing_ok=True)   # frames are kept, the video itself isn't
    if meta.get("gps"):
        meta["gps"]["place"] = place_name(meta["gps"]["lat"], meta["gps"]["lon"])
    return {"id": vid, "name": file.filename, "meta": meta, "candidates": cands, "seconds": round(time.time() - t0, 1)}


@app.get("/api/video/{vid}/frame/{i}")
def video_frame(vid: str, i: int):
    import video
    from fastapi.responses import FileResponse
    p = video.frame_path(vid, i)
    if not p:
        raise HTTPException(404, "frame expired. Load the video again")
    return FileResponse(p, media_type="image/jpeg")


@app.get("/api/places")
def api_places(q: str, limit: int = 10):
    import ocr
    hits = ocr.search_places(q, geonames(), max(1, min(limit, 50)))
    if hits:      # state/region, to tell one Wilmington from another
        import reverse_geocoder as rg
        for h, r in zip(hits, rg.search([(h["lat"], h["lon"]) for h in hits], mode=1, verbose=False)):
            h["admin"] = r["admin1"]
    return {"results": hits}


@app.post("/api/sun")
async def api_sun(request: Request):
    import sun
    data = await request.json()
    try:
        return await asyncio.to_thread(sun.check, data)
    except Exception as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)


@app.post("/api/consensus")
async def api_consensus(request: Request):
    data = await request.json()
    try:
        return await asyncio.to_thread(consensus, data)
    except Exception as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)


@app.get("/api/keys")
def get_keys():
    return [{"id": k, **d, "set": k in KEYS, "masked": mask(KEYS[k]) if k in KEYS else ""} for k, d in KEY_DEFS.items()]


@app.post("/api/keys")
async def set_keys(request: Request):
    data = await request.json()
    for k, v in data.items():
        if k not in KEY_DEFS:
            continue
        v = (v or "").strip()
        if v:
            KEYS[k] = v
        else:
            KEYS.pop(k, None)
    save_keys(KEYS)
    return get_keys()


@app.post("/api/keys/test/{name}")
def test_key(name: str):
    key = KEYS.get(name)
    if not key:
        return {"ok": False, "msg": "not set"}
    try:
        if name == "geoseer":
            r = requests.get(GEOSEER_URL + "/queue", headers={"X-API-Key": key}, timeout=15)
            return {"ok": r.ok, "msg": f"HTTP {r.status_code}" + ("" if r.ok else f": {r.text[:150]}")}
        if name == "mapillary":
            r = requests.get("https://graph.mapillary.com/images", params={"access_token": key, "fields": "id", "bbox": "2.29,48.85,2.30,48.86", "limit": 1}, timeout=15)
            return {"ok": r.ok, "msg": f"HTTP {r.status_code}" + ("" if r.ok else f": {r.text[:150]}")}
        if name == "shodan":
            r = requests.get("https://api.shodan.io/api-info", params={"key": key}, timeout=15)
            return {"ok": r.ok, "msg": f"HTTP {r.status_code}" + (f", query credits: {r.json().get('query_credits')}" if r.ok else "")}
        if name == "hunter":
            import hunter
            try:
                a = hunter.account(key)
                s, v = a["searches"], a["verifications"]
                return {"ok": True, "msg": f"OK · {a['plan'] or 'plan ?'} · searches {s['used']}/{s['available']} · verifications {v['used']}/{v['available']}"}
            except hunter.HunterError as e:
                return {"ok": False, "msg": str(e)}
        if name == "hibp":
            r = requests.get("https://haveibeenpwned.com/api/v3/subscription/status", headers={"hibp-api-key": key, "user-agent": "ghostgrid"}, timeout=15)
            return {"ok": r.ok, "msg": f"HTTP {r.status_code}"}
    except Exception as e:
        return {"ok": False, "msg": f"{type(e).__name__}: {e}"}
    return {"ok": False, "msg": "no test available"}


@app.post("/api/streetmatch")
async def api_streetmatch(files: list[UploadFile] = File(...), candidates: str = Form(...),
                          radius: int = Form(250), per: int = Form(20)):
    """Rank candidate spots by how much nearby Mapillary street photos look like the target frame(s).
    Streams one JSON object per line (progress), the last one carrying "result"."""
    if not can("streetmatch"):
        raise HTTPException(400, f"street match {FULL_HINT}")
    import io
    import streetmatch
    from PIL import Image
    if not KEYS.get("mapillary"):
        raise HTTPException(400, "street match needs a Mapillary token (SETTINGS → API keys)")
    try:
        cands = [c for c in json.loads(candidates) if isinstance(c, dict) and "lat" in c and "lon" in c]
    except ValueError:
        raise HTTPException(400, "candidates must be a JSON list of {lat, lon, label}")
    if not cands:
        raise HTTPException(400, "no candidate locations to compare against")
    imgs = []
    for f in files[:streetmatch.MAX_QUERY]:
        try:
            imgs.append(Image.open(io.BytesIO(await f.read())).convert("RGB"))
        except OSError:
            raise HTTPException(400, f"{f.filename}: not an image")
    radius, per = max(50, min(radius, 2000)), max(4, min(per, 50))

    def gen():
        try:
            for ev in streetmatch.run(imgs, cands, radius, per, mapillary_near, get_streetclip, _torch()):
                yield json.dumps(ev) + "\n"
        except Exception as ex:  # noqa: BLE001 - reported to the UI
            yield json.dumps({"error": f"{type(ex).__name__}: {ex}"}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.get("/api/mapillary")
def api_mapillary(lat: float, lon: float, radius: int = 300, limit: int = 8):
    try:
        return {"images": mapillary_near(lat, lon, max(50, min(radius, 2000)), max(1, min(limit, 50)))}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/api/analyze/{engine}")
async def analyze(engine: str, file: UploadFile = File(...)):
    if engine not in ENGINES:
        raise HTTPException(404)
    if not can(engine):
        return JSONResponse({"engine": engine, "error": f"{engine.upper()} {FULL_HINT}"}, status_code=400)
    suffix = Path(file.filename or "img.jpg").suffix or ".jpg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
    t0 = time.time()
    try:
        result = await asyncio.to_thread(ENGINES[engine], tmp.name)
        return {"engine": engine, "result": result, "seconds": round(time.time() - t0, 2)}
    except Exception as e:
        return JSONResponse({"engine": engine, "error": f"{type(e).__name__}: {e}"}, status_code=500)
    finally:
        os.unlink(tmp.name)


# ---------------------------------------------------------------- forensics + weather
def _file_meta(path: str) -> dict:
    """Flat metadata tags for the provenance check (ExifTool when available, else Pillow EXIF)."""
    try:
        import exif_tool
        if SETTINGS.get("exiftool", True) and exif_tool.available():
            return exif_tool.read_all(path)[1]
    except Exception:
        pass
    try:
        from PIL import ExifTags, Image
        ex = Image.open(path).getexif()
        out = {ExifTags.TAGS.get(k, str(k)): v for k, v in ex.items()}
        out.update({ExifTags.TAGS.get(k, str(k)): v for k, v in ex.get_ifd(0x8769).items()})
        return {k: str(v) for k, v in out.items()}
    except Exception:
        return {}


@app.post("/api/forensics")
async def api_forensics(file: UploadFile = File(...), ai: bool = Form(False)):
    import forensics
    suffix = Path(file.filename or "img.jpg").suffix or ".jpg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
    t0 = time.time()
    try:
        meta = await asyncio.to_thread(_file_meta, tmp.name)
        ai = ai and can("ai_detector")
        res = await asyncio.to_thread(forensics.analyze, tmp.name, meta, ai, device(), bool(SETTINGS["fp16"]),
                                      _torch() if ai else None)
        res["seconds"] = round(time.time() - t0, 2)
        return res
    except Exception as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)
    finally:
        os.unlink(tmp.name)


@app.get("/api/forensics/ai-status")
def api_forensics_ai_status():
    import forensics
    return {"model": forensics.AI_MODEL, "cached": forensics.ai_model_cached(), "size_mb": 372}


@app.post("/api/weather")
async def api_weather(request: Request):
    import weather
    try:
        return await asyncio.to_thread(weather.check, await request.json())
    except Exception as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)


# ---------------------------------------------------------------- OSINT tools
_procs: dict = {}


def tool_installed(t: dict) -> bool:
    return (TOOL_BIN / t["cmd"]).exists()


@app.get("/api/osint/tools")
def osint_tools():
    return [{"id": k, **v, "installed": tool_installed(v)} for k, v in OSINT_TOOLS.items()
            if not v.get("advanced") or SETTINGS.get("advanced_osint")]


def _osint_tool(tool: str) -> dict:
    t = OSINT_TOOLS.get(tool)
    if not t:
        raise HTTPException(404)
    if t.get("advanced") and not SETTINGS.get("advanced_osint"):
        raise HTTPException(403, "Advanced OSINT tools are off. Turn them on in SETTINGS → ADVANCED OSINT.")
    return t


OSINT_DIR = Path.home() / "GHOSTGRID" / "osint"   # tools write their reports into their working folder


async def _stream(job: str, argv: list):
    OSINT_DIR.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=OSINT_DIR,
        stdin=asyncio.subprocess.DEVNULL,
        env={**os.environ, **key_env(), "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"},
    )
    _procs[job] = proc
    try:
        yield f"$ {shlex.join(argv)}\n"
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            yield ghunt_bridge.mask(line.decode(errors="replace"))
        yield f"\n[exit {await proc.wait()}]\n"
    finally:
        _procs.pop(job, None)
        if proc.returncode is None:
            proc.kill()


@app.post("/api/osint/install/{tool}")
def osint_install(tool: str):
    t = _osint_tool(tool)
    py = ["--python", t["python"]] if t.get("python") else []
    return StreamingResponse(_stream(tool, [UV, "tool", "install", "--force", *py, t["pkg"]]), media_type="text/plain")


@app.post("/api/osint/uninstall/{tool}")
def osint_uninstall(tool: str):
    t = _osint_tool(tool)
    name = t["pkg"].split("/")[-1] if t["pkg"].startswith("git+") else t["pkg"]
    return StreamingResponse(_stream(tool, [UV, "tool", "uninstall", name]), media_type="text/plain")


@app.post("/api/osint/run/{tool}")
def osint_run(tool: str, args: str = Form("")):
    t = _osint_tool(tool)
    if not tool_installed(t):
        raise HTTPException(400, "not installed")
    try:
        argv = [str(TOOL_BIN / t["cmd"]), *shlex.split(args)]
    except ValueError as e:
        raise HTTPException(400, str(e))
    if tool == "ghunt" and argv[1:2] == ["login"]:
        raise HTTPException(400, "log GHunt in from the GHUNT box below (it needs the GHunt Companion code)")
    return StreamingResponse(_stream(tool, argv), media_type="text/plain")


# ---------------------------------------------------------------- GHunt (Google account intel)
GHUNT_BIN = TOOL_BIN / "ghunt"


@app.get("/api/ghunt/status")
def api_ghunt_status():
    return ghunt_bridge.status(GHUNT_BIN)


@app.post("/api/ghunt/login")
async def api_ghunt_login(blob: str = Form(...)):
    if not GHUNT_BIN.exists():
        raise HTTPException(400, "install GHunt first (ARSENAL → ghunt → INSTALL)")
    try:
        return await asyncio.to_thread(ghunt_bridge.login, GHUNT_BIN, blob)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/ghunt/logout")
async def api_ghunt_logout():
    if not GHUNT_BIN.exists():
        raise HTTPException(400, "GHunt is not installed")
    return await asyncio.to_thread(ghunt_bridge.logout, GHUNT_BIN)


@app.post("/api/ghunt/email")
async def api_ghunt_email(email: str = Form(...)):
    """Streams GHunt's (masked) output; the last line is "@@GHUNT@@ <summary json>"."""
    if not GHUNT_BIN.exists():
        raise HTTPException(400, "install GHunt first (ARSENAL → ghunt → INSTALL)")
    if not ghunt_bridge.CREDS.is_file():
        raise HTTPException(400, "log GHunt in first (paste the GHunt Companion code)")
    try:
        argv, jpath = ghunt_bridge.email_cmd(GHUNT_BIN, email)
    except ValueError as e:
        raise HTTPException(400, str(e))

    async def gen():
        try:
            async for chunk in _stream("ghunt", argv):
                yield chunk
            try:
                summ = ghunt_bridge.summarize(json.loads(jpath.read_text() or "{}"))
            except (OSError, ValueError) as e:
                summ = {"error": f"no JSON result ({type(e).__name__})"}
            yield "@@GHUNT@@ " + json.dumps(summ) + "\n"
        finally:
            jpath.unlink(missing_ok=True)

    return StreamingResponse(gen(), media_type="text/plain")


@app.post("/api/osint/stop/{tool}")
def osint_stop(tool: str):
    p = _procs.get(tool)
    if p and p.returncode is None:
        p.terminate()
    return {"ok": True}


# ---------------------------------------------------------------- DUEL (you vs the AI)
_duel = None      # the current match; starting a new one replaces it


def _duel_tidy(text: str) -> str:
    """The vision model's notes without its FINAL line and the "License plates: Not visible" filler."""
    empty = _re.compile(r":\W*(not |none|no visible|n/a|unknown)[^,;]*$", _re.I)
    return "\n".join(x for x in text.split("FINAL:")[0].strip().splitlines() if x.strip() and not empty.search(x))


def _duel_clues(path: str, last: bool):
    """What the vision model sees in the photo. Kept loaded between rounds, released after the last one.
    Uses the SCAN prompt: a shorter one named far fewer places in the accuracy lab."""
    if not SETTINGS["vlm_enabled"]:
        return None
    r = run_vlm(path, keep_alive=SETTINGS["vlm_keep_alive"] if last else "2m", timeout=90)
    f = r["final"] or {}
    return {"text": _duel_tidy(r["text"]), "country": f.get("country") if f.get("cc") else None,
            "final": r["final"]}


def _duel_fast(path: str) -> dict:
    return {"geoclip": run_geoclip(path), "streetclip": run_streetclip(path)}


def _duel_fuse(results: dict):
    best = consensus(results)["best"] or results["geoclip"][0]
    return best["lat"], best["lon"]


def _duel_unload_vlm():
    """GeoCLIP and the vision model don't fit in 8 GB together: ask Ollama to drop the model and wait until it has."""
    url, model = SETTINGS["ollama_url"].rstrip("/"), SETTINGS["vlm_model"]
    try:
        for i in range(40):
            loaded = requests.get(url + "/api/ps", timeout=3).json().get("models") or []
            if not any(m.get("name") == model for m in loaded):
                return
            if i == 0:
                requests.post(url + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
            time.sleep(0.25)
    except (requests.RequestException, ValueError):
        pass        # Ollama isn't running: nothing to unload


def _duel_match(mid: str):
    if _duel is None or _duel.id != mid:
        raise HTTPException(404, "that match is over: start a new one")
    return _duel


@app.get("/api/duel/stats")
def duel_stats():
    import duel
    names = geonames()["countries"]
    ready = (f"DUEL {FULL_HINT}" if not can("geoclip") else
             "DUEL needs a free Mapillary token (SETTINGS → API keys)" if not KEYS.get("mapillary") else None)
    return {**duel.public_stats(lambda cc: names.get(cc, {}).get("name", cc)), "blocked": ready}


@app.post("/api/duel/home")
async def duel_home(request: Request):
    import duel
    b = await request.json()
    try:
        return duel.set_home(b["lat"], b["lon"], b.get("label", ""))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "pick a place for your home spot")


@app.post("/api/duel/start")
async def duel_start(request: Request):
    global _duel
    import duel
    if not can("geoclip"):
        raise HTTPException(400, f"DUEL {FULL_HINT}")
    if not KEYS.get("mapillary"):
        raise HTTPException(400, "DUEL needs a free Mapillary token (SETTINGS → API keys)")
    home = duel.load_stats()["home"]
    deps = {"cities": geonames()["cities"], "mapillary_key": KEYS["mapillary"], "fast": _duel_fast, "fuse": _duel_fuse,
            "geoclip_within": run_geoclip_within, "clues": _duel_clues, "unload_vlm": _duel_unload_vlm, "reverse_cc": reverse_cc, "place_name": place_name, "haversine_km": haversine_km}
    try:
        m = duel.Match((await request.json()).get("mode"), deps, home and (home["lat"], home["lon"]))
    except ValueError as e:
        raise HTTPException(400, str(e))
    old, _duel = _duel, m
    if old:
        old.stop()
    m.start(after=old)
    return m.state()


@app.get("/api/duel/match/{mid}")
def duel_state(mid: str):
    return _duel_match(mid).state()


@app.get("/api/duel/match/{mid}/photo/{n}")
def duel_photo(mid: str, n: int):
    from fastapi.responses import FileResponse
    m = _duel_match(mid)
    if not 0 <= n < len(m.rounds) or any(not r["locked"] for r in m.rounds[:n]):
        raise HTTPException(404, "that round isn't open yet")
    return FileResponse(m.dir / f"{n}.jpg", media_type="image/jpeg")


@app.post("/api/duel/match/{mid}/quit")
def duel_quit(mid: str):
    _duel_match(mid).stop()
    return {"ok": True}


@app.post("/api/duel/match/{mid}/round/{n}")
async def duel_guess(mid: str, n: int, request: Request):
    m, b = _duel_match(mid), await request.json()
    try:
        return await asyncio.to_thread(m.guess, n, (b["lat"], b["lon"]) if b.get("lat") is not None else None)
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/duel/match/{mid}/round/{n}")
def duel_reveal(mid: str, n: int):
    try:
        return _duel_match(mid).reveal(n)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- local add-ons
# Optional, machine-local tabs that are not part of GHOSTGRID itself (git-ignored, never packaged).
# An add-on is <name>_tab.py exposing `router`, plus optional static/<name>.js and static/<name>.css.
LOCAL_ADDONS = []
for _name in ("cashdrop",):
    if (APP_DIR / f"{_name}_tab.py").exists():
        try:
            import importlib
            app.include_router(importlib.import_module(f"{_name}_tab").router)
            LOCAL_ADDONS.append(_name)
        except Exception as _e:  # a broken local add-on must never stop the app
            print(f"[addon] {_name} not loaded: {type(_e).__name__}: {_e}")


def _listen(port: int):
    """A loopback-only listening socket."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        s.close()
        raise
    return s


def main():
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7077)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--phone-port", type=int, default=7079, help="loopback port for paired phones (0 = off)")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}/"
    print(f"\n  GHOSTGRID online -> {url}\n")
    if not a.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    socks = [_listen(a.port)]
    phone.PORT = None
    if a.phone_port and a.phone_port != a.port:
        try:
            socks.append(_listen(a.phone_port))
            phone.PORT = a.phone_port
        except OSError as e:      # e.g. a second GHOSTGRID already serves the phone: the PC side must still start
            print(f"  phone access off: port {a.phone_port} is not free ({e.strerror})\n")
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=socks)


if __name__ == "__main__":
    main()
