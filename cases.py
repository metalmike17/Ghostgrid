"""GHOSTGRID case files: save / load investigations, and render a self-contained HTML report."""
import base64
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

import requests

ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
FILE_RE = re.compile(r"^[0-9a-f]{20}\.[a-z0-9]{1,5}$")
TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"
TILE_CACHE = Path.home() / ".cache" / "ghostgrid" / "tiles"


# ------------------------------------------------------------------ storage
def case_dir(base: Path, cid: str) -> Path:
    if not ID_RE.match(cid or ""):
        raise ValueError("bad case id")
    return base / cid


def new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + os.urandom(2).hex()


def create(base: Path, title: str) -> dict:
    cid = new_id()
    d = case_dir(base, cid)
    (d / "files").mkdir(parents=True)
    now = time.time()
    data = {"id": cid, "title": (title or "untitled case").strip()[:120], "created": now, "updated": now, "state": {}}
    _write(d, data)
    return data


def _write(d: Path, data: dict):
    tmp = d / "case.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(d / "case.json")


def load(base: Path, cid: str) -> dict:
    return json.loads((case_dir(base, cid) / "case.json").read_text())


def add_markers(base: Path, cid: str, markers: list) -> dict:
    """Append analyst markers to a case on disk. Each marker:
    {lat, lon, label, verdict?}. Returns the updated summary."""
    d = case_dir(base, cid)
    data = load(base, cid)
    st = data.get("state") or {}
    mk = st.setdefault("markers", [])
    for m in markers:
        mk.append({"lat": float(m["lat"]), "lon": float(m["lon"]),
                   "label": str(m.get("label") or "marker")[:120],
                   "verdict": m.get("verdict") or "match"})
    data["state"] = st
    data["updated"] = time.time()
    _write(d, data)
    return summary(data)


def save(base: Path, cid: str, title: str, state: dict) -> dict:
    d = case_dir(base, cid)
    data = load(base, cid)
    data["title"] = (title or data["title"]).strip()[:120]
    data["state"] = state
    data["updated"] = time.time()
    _write(d, data)
    # drop files no image references any more
    used = {im.get("file") for im in state.get("images", [])}
    for f in (d / "files").iterdir():
        if f.name not in used and time.time() - f.stat().st_mtime > 600:   # grace period for in-flight uploads
            f.unlink(missing_ok=True)
    return summary(data)


def add_file(base: Path, cid: str, data: bytes, filename: str) -> str:
    d = case_dir(base, cid)
    if not (d / "case.json").exists():
        raise FileNotFoundError("case not found")
    ext = re.sub(r"[^a-z0-9]", "", Path(filename or "x.jpg").suffix.lower())[:5] or "jpg"
    name = hashlib.sha256(data).hexdigest()[:20] + "." + ext
    p = d / "files" / name
    if not p.exists():
        p.write_bytes(data)
    else:
        p.touch()
    return name


def file_path(base: Path, cid: str, name: str) -> Path:
    if not FILE_RE.match(name or ""):
        raise ValueError("bad file name")
    p = case_dir(base, cid) / "files" / name
    if not p.exists():
        raise FileNotFoundError(name)
    return p


def summary(data: dict) -> dict:
    st = data.get("state") or {}
    c = st.get("consensus") or {}
    best = c.get("best") or {}
    ex = c.get("exif") or {}
    ims = st.get("images", [])
    return {"id": data["id"], "title": data["title"], "created": data["created"], "updated": data["updated"],
            "images": len(ims), "scanned": sum(1 for i in ims if i.get("results")),
            "thumb": ims[0]["file"] if ims else None,
            "verdict": {"level": c.get("level"), "confidence": c.get("confidence"),
                        "place": ex.get("place") or best.get("place")} if c else None,
            "notes": (st.get("notes") or "")[:200], "markers": len(st.get("markers", []))}


def list_cases(base: Path) -> list:
    out = []
    if base.exists():
        for d in base.iterdir():
            if d.is_dir() and ID_RE.match(d.name) and (d / "case.json").exists():
                try:
                    out.append(summary(json.loads((d / "case.json").read_text())))
                except Exception:
                    continue
    return sorted(out, key=lambda x: -x["updated"])


def delete(base: Path, cid: str):
    d = case_dir(base, cid)
    trash = base / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(d), str(trash / f"{cid}-{int(time.time())}"))


# ------------------------------------------------------------------ static map (for the report)
def _px(lat, lon, z):
    lat = max(-85.05, min(85.05, lat))
    n = 256 * 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _tile(z, x, y):
    n = 2 ** z
    x %= n
    if not 0 <= y < n:
        return None
    from PIL import Image
    p = TILE_CACHE / str(z) / str(x) / f"{y}.png"
    if not p.exists():
        try:
            r = requests.get(TILE_URL.format(z=z, x=x, y=y), timeout=15, headers={"User-Agent": "GHOSTGRID-report/1.0"})
            r.raise_for_status()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(r.content)
        except Exception:
            return None
    try:
        return Image.open(p).convert("RGB")
    except Exception:
        return None


def static_map(points: list, circles: list = (), cones: list = (), W=900, H=460, max_zoom=15, min_span_km=None, cone_px=70):
    """points: [{lat, lon, color, label}] · circles: [{lat, lon, km, color}] · cones: [{lat, lon, dir, color}] → data: URI PNG."""
    from PIL import Image, ImageDraw, ImageFont
    pts = [(p["lat"], p["lon"]) for p in points] + [(c["lat"], c["lon"]) for c in circles]
    if not pts:
        return None
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    for c in circles:   # include circle extent
        dlat = c["km"] / 111.0
        dlon = c["km"] / (111.0 * max(0.1, math.cos(math.radians(c["lat"]))))
        lats += [c["lat"] - dlat, c["lat"] + dlat]
        lons += [c["lon"] - dlon, c["lon"] + dlon]
    if min_span_km:
        clat, clon = sum(lats) / len(lats), sum(lons) / len(lons)
        d = min_span_km / 111.0
        lats += [clat - d / 2, clat + d / 2]
        lons += [clon - d / 2, clon + d / 2]
    z = max_zoom
    while z > 1:
        x0, y0 = _px(max(lats), min(lons), z)
        x1, y1 = _px(min(lats), max(lons), z)
        if x1 - x0 <= W * 0.8 and y1 - y0 <= H * 0.8:
            break
        z -= 1
    x0, y0 = _px(max(lats), min(lons), z)
    x1, y1 = _px(min(lats), max(lons), z)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left, top = cx - W / 2, cy - H / 2
    img = Image.new("RGB", (W, H), (230, 230, 230))
    for tx in range(int(left // 256), int((left + W) // 256) + 1):
        for ty in range(int(top // 256), int((top + H) // 256) + 1):
            t = _tile(z, tx, ty)
            if t:
                img.paste(t, (int(tx * 256 - left), int(ty * 256 - top)))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(ov)

    def xy(lat, lon):
        x, y = _px(lat, lon, z)
        return x - left, y - top

    def rgb(h, a=255):
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)

    for c in circles:
        x, y = xy(c["lat"], c["lon"])
        _, y2 = xy(c["lat"] - c["km"] / 111.0, c["lon"])
        r = max(6, abs(y2 - y))
        dr.ellipse([x - r, y - r, x + r, y + r], fill=rgb(c["color"], 40), outline=rgb(c["color"], 220), width=2)
    for c in cones:
        x, y = xy(c["lat"], c["lon"])
        L = cone_px
        poly = [(x, y)] + [(x + L * math.sin(math.radians(a)), y - L * math.cos(math.radians(a))) for a in range(int(c["dir"]) - 30, int(c["dir"]) + 31, 5)]
        dr.polygon(poly, fill=rgb(c["color"], 60), outline=rgb(c["color"], 200))
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 12)
    except Exception:
        font = ImageFont.load_default()
    for p in points:
        x, y = xy(p["lat"], p["lon"])
        r = p.get("r", 7)
        dr.ellipse([x - r, y - r, x + r, y + r], fill=rgb(p["color"], 230), outline=(255, 255, 255, 255), width=2)
        if p.get("label"):
            dr.text((x + r + 3, y - 7), str(p["label"]), fill=(0, 0, 0, 255), font=font, stroke_width=3, stroke_fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    ImageDraw.Draw(img).text((W - 150, H - 16), "map tiles © Esri", fill=(60, 60, 60), font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------ report
COL = {"exif": "#1f9d00", "geoclip": "#008fb3", "streetclip": "#c2008a", "vlm": "#7a3cff", "ocr": "#b08900",
       "geoseer": "#d97700", "consensus": "#0055ff", "marker": "#e0002a"}
E = lambda s: html.escape(str(s if s is not None else ""))


def _img_uri(path: Path, max_side=1100, crop=None):
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im) if crop is None else im
            if crop:
                x, y, w, h = crop
                im = im.crop((int(x), int(y), int(x + w), int(y + h)))
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _engine_html(R: dict) -> str:
    h = []
    ex = R.get("exif")
    if ex:
        rows = []
        if ex.get("gps"):
            g = ex["gps"]
            rows.append(("GPS", f"{g['lat']:.6f}, {g['lon']:.6f} {('· ' + g['place']) if g.get('place') else ''}"
                                f"{(' · ±' + str(g['accuracy_m']) + ' m') if g.get('accuracy_m') is not None else ''}"))
        for x in ex.get("highlights") or []:
            if x.get("k") != "gps":
                rows.append((x["label"], x["value"]))
        if not ex.get("highlights"):
            rows += list((ex.get("fields") or {}).items())
        h.append("<h4>Metadata</h4>" + (_kv(rows) if rows else "<p class=m>no metadata of note</p>"))
    o = R.get("ocr")
    if o:
        lines = " · ".join(l["text"] for l in o.get("lines", [])[:30])
        clues = ", ".join(f"{c.get('type', '')}: {c.get('value', '')}" for c in o.get("clues", [])[:20])
        places = ", ".join(f"\u201c{p.get('match')}\u201d → {p.get('name')}" for p in o.get("places", [])[:8])
        h.append("<h4>Text (OCR)</h4>" + _kv([("Read", lines or "no text"), ("Clues", clues or "-"), ("Place names", places or "-")]))
    g = R.get("geoclip")
    if g:
        h.append("<h4>GeoCLIP</h4><ol>" + "".join(f"<li>{E(x.get('place'))} <span class=m>({x['lat']:.4f}, {x['lon']:.4f}) · {x['prob'] * 100:.1f}%</span></li>" for x in g[:5]) + "</ol>")
    s = R.get("streetclip")
    if s:
        h.append("<h4>StreetCLIP</h4>" + _kv([("Countries", ", ".join(f"{c['name']} {c['prob'] * 100:.0f}%" for c in s.get("countries", [])[:5])),
                                              ("Cities", ", ".join(f"{c['name']} {c['prob'] * 100:.0f}%" for c in s.get("cities", [])[:5]) or "-")]))
    v = R.get("vlm")
    if v:
        f = v.get("final") or {}
        fin = ", ".join(x for x in (f.get("city"), f.get("region"), f.get("country")) if x and x != "unknown")
        h.append("<h4>Vision-LLM</h4>" + (f"<p><b>Final:</b> {E(fin)}</p>" if fin else "") + f"<pre>{E((v.get('text') or '')[:2500])}</pre>")
    gs = R.get("geoseer")
    if gs and gs.get("locations"):
        h.append("<h4>GeoSeer (cloud)</h4><ol>" + "".join(f"<li>{E(x.get('place'))} <span class=m>({x['lat']:.4f}, {x['lon']:.4f})</span></li>" for x in gs["locations"][:5]) + "</ol>")
    return "".join(h)


def _kv(rows):
    return "<table class=kv>" + "".join(f"<tr><th>{E(k)}</th><td>{E(v)}</td></tr>" for k, v in rows) + "</table>"


def report(base: Path, cid: str) -> str:
    data = load(base, cid)
    st = data.get("state") or {}
    c = st.get("consensus") or {}
    best, ex = c.get("best"), c.get("exif")
    ims = st.get("images", [])
    gen = datetime.now().strftime("%Y-%m-%d %H:%M")
    fmt = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else ""

    # ---- maps
    pts, circles, cones = [], [], []
    for i, im in enumerate(ims):
        R = im.get("results") or {}
        g = (R.get("exif") or {}).get("gps")
        if g:
            pts.append({"lat": g["lat"], "lon": g["lon"], "color": COL["exif"], "label": f"IMG{i + 1} GPS"})
            if g.get("direction") is not None:
                cones.append({"lat": g["lat"], "lon": g["lon"], "dir": g["direction"], "color": COL["exif"]})
        for x in (R.get("geoclip") or [])[:1]:
            pts.append({"lat": x["lat"], "lon": x["lon"], "color": COL["geoclip"], "r": 5})
        for x in ((R.get("streetclip") or {}).get("cities") or [])[:1]:
            pts.append({"lat": x["lat"], "lon": x["lon"], "color": COL["streetclip"], "r": 5})
        for x in ((R.get("ocr") or {}).get("places") or [])[:2]:
            pts.append({"lat": x["lat"], "lon": x["lon"], "color": COL["ocr"], "r": 5})
        f = (R.get("vlm") or {}).get("final") or {}
        if f.get("lat") is not None:
            pts.append({"lat": f["lat"], "lon": f["lon"], "color": COL["vlm"], "r": 5})
    for m in st.get("markers", []):
        vcol = {"match": "#14892c", "unsure": "#c98a00", "nomatch": "#777777"}.get(m.get("verdict"), COL["marker"])
        lab = m.get("label") or "marker"
        pts.append({"lat": m["lat"], "lon": m["lon"], "color": vcol, "label": lab if len(lab) < 40 else lab[:38] + "…"})
    if best:
        circles.append({"lat": best["lat"], "lon": best["lon"], "km": max(0.3, best.get("radius_km") or 1), "color": COL["consensus"]})
        pts.append({"lat": best["lat"], "lon": best["lon"], "color": COL["consensus"], "label": "CONSENSUS", "r": 8})
    overview, details = None, []
    try:
        overview = static_map(pts, circles, cones, max_zoom=12, min_span_km=40, cone_px=40) if pts else None
        focuses = []
        if ex:
            focuses.append(("Close-up: file metadata GPS", ex))
        if best and not (ex and abs(best["lat"] - ex["lat"]) < 0.4 and abs(best["lon"] - ex["lon"]) < 0.4):
            focuses.append(("Close-up: model consensus", best))
        for cap, f in focuses:
            near = lambda o: abs(o["lat"] - f["lat"]) < 0.4 and abs(o["lon"] - f["lon"]) < 0.4
            img = static_map([p for p in pts if near(p)] or [dict(f, color=COL["consensus"])],
                             [x for x in circles if near(x) and x["km"] < 30], [x for x in cones if near(x)], max_zoom=16, min_span_km=1.5)
            if img:
                details.append((cap, img))
    except Exception as e:
        print(f"[report] map failed: {e}")

    # ---- verdict
    v = []
    if c:
        v.append(f"<div class='big lvl-{E((c.get('level') or '').lower())}'>{E(c.get('confidence'))}%<small>{E(c.get('level'))}</small></div><div>")
        if ex:
            v.append(f"<p class=place>{E(ex.get('place') or 'GPS in file metadata')}</p><p>Exact coordinates from file metadata: <b>{ex['lat']:.6f}, {ex['lon']:.6f}</b>"
                     + (f" · the models' best guess was {E(ex.get('model_distance_km'))} km away" if ex.get('model_distance_km') is not None else "") + "</p>")
        if best:
            v.append(f"<p class={'place' if not ex else 'sub'}>{'Model consensus: ' if ex else ''}{E(best.get('place'))}</p>"
                     f"<p>{best['lat']:.5f}, {best['lon']:.5f} · ±{E(best.get('radius_km'))} km · {round((best.get('support') or 0) * 100)}% of evidence · "
                     f"engines agreeing: {E(', '.join(best.get('engines', [])) or 'none')} · "
                     f"<a href='https://www.google.com/maps?q={best['lat']:.6f},{best['lon']:.6f}'>Google Maps</a></p>")
        if c.get("countries"):
            v.append("<p><b>Country vote:</b> " + ", ".join(f"{E(k['name'])} {round(k['score'] * 100)}%" for k in c["countries"][:4]) + "</p>")
        if c.get("alternatives"):
            v.append("<p><b>Alternatives:</b> " + "; ".join(f"{E(a.get('place'))} ({a['lat']:.3f}, {a['lon']:.3f}, ±{E(a.get('radius_km'))} km)" for a in c["alternatives"]) + "</p>")
        if c.get("images"):
            v.append(f"<p><b>Images agreeing:</b> {len(c['images']['agree'])} of {c['images']['total']}</p>")
        for n in c.get("notes", []):
            v.append(f"<p class=warn>⚠ {E(n)}</p>")
        v.append("</div>")
    else:
        v.append("<p class=m>No consensus was computed for this case.</p>")

    # ---- images
    sec = []
    for i, im in enumerate(ims):
        try:
            p = file_path(base, cid, im["file"])
        except Exception:
            p = None
        uri = _img_uri(p) if p else None
        R = im.get("results") or {}
        vid = im.get("video")
        head = f"IMG{i + 1} · {E(im.get('name'))}" + (f" <span class=m>(video {E(vid.get('name'))} @ {E(vid.get('t'))} s)</span>" if vid else "")
        regs = []
        for r in im.get("regions", []):
            ru = _img_uri(p, 500, (r["x"], r["y"], r["w"], r["h"])) if p else None
            regs.append(f"<div class=reg>{f'<img src={chr(34)}{ru}{chr(34)}>' if ru else ''}<div><h4>Region {E(r.get('id'))} "
                        f"<span class=m>({r['w']}×{r['h']} px at {r['x']},{r['y']})</span></h4>{_engine_html(r.get('results') or {}) or '<p class=m>not scanned</p>'}</div></div>")
        sec.append(f"<section class=img><h3>{head}</h3><div class=imgrow>{f'<img class=main src={chr(34)}{uri}{chr(34)}>' if uri else ''}"
                   f"<div class=eng>{_engine_html(R) or '<p class=m>not scanned</p>'}</div></div>{''.join(regs)}</section>")

    # ---- sun
    sun_html = ""
    s = st.get("sun") or {}
    if s.get("result") and s["result"].get("candidates"):
        rows = "".join(f"<tr><td>{E(x.get('label') or x.get('kind'))}</td><td>{x['lat']:.3f}, {x['lon']:.3f}</td><td>{E(x.get('status'))}</td>"
                       f"<td>{E(x.get('sun_elevation'))}°</td><td>{E(x.get('shadow_azimuth'))}°</td><td>{E('; '.join(x.get('why', [])))}</td></tr>"
                       for x in s["result"]["candidates"][:15])
        inp = s.get("inputs") or {}
        sun_html = (f"<h2>Sun / shadow check</h2><p>Photo time <b>{E(inp.get('time'))}</b> ({E(inp.get('mode'))}"
                    f"{(', offset ' + str(inp.get('offset'))) if inp.get('mode') == 'offset' else ''}) · measured sun elevation {E(inp.get('elevation') or '-')}° · "
                    f"shadow azimuth {E(inp.get('azimuth') or '-')}° · tolerance ±{E(inp.get('tolerance'))}°</p>"
                    f"<table class=grid><tr><th>Candidate</th><th>Coords</th><th>Status</th><th>Sun el.</th><th>Shadow az.</th><th>Notes</th></tr>{rows}</table>")

    # ---- weather
    wx_html = ""
    w = st.get("weather") or {}
    if w.get("result") and w["result"].get("candidates"):
        lab = {"ok": "fits", "weak": "weak", "bad": "MISMATCH", "info": "-"}
        rows = "".join(f"<tr><td>{E(x.get('label') or x.get('kind'))}</td><td>{E(lab.get(x.get('status'), x.get('status')))}</td>"
                       f"<td>{E(x.get('conditions', ''))}</td><td>{E(x.get('temp_c', ''))}°C</td><td>{E(x.get('cloud', ''))}%</td>"
                       f"<td>{E(x.get('precip_mm', ''))} mm</td><td>{E('; '.join(x.get('why', [])))}</td></tr>"
                       for x in w["result"]["candidates"][:15])
        wx_html = (f"<h2>Weather check</h2><p>Photo shows: <b>{E(', '.join(w.get('observed') or []) or 'not specified')}</b> · "
                   f"source: Open-Meteo {E(w['result'].get('source', ''))} (~10-25 km resolution)</p>"
                   f"<table class=grid><tr><th>Candidate</th><th>Status</th><th>Conditions</th><th>Temp</th><th>Cloud</th>"
                   f"<th>Precip ±1h</th><th>Notes</th></tr>{rows}</table>")

    # ---- forensics
    fx_rows = []
    for im in st.get("images") or []:
        fx = im.get("fx")
        if fx:
            items = "".join(f"<li><b>{E(f.get('severity', '').upper())}</b> {E(f.get('signal'))}: {E(f.get('msg'))}</li>" for f in fx.get("findings", []))
            fx_rows.append(f"<h3>{E(im.get('name'))}: {E((fx.get('level') or '').upper())}</h3><p>{E(fx.get('verdict'))}</p><ul>{items}</ul>")
    fx_html = ("<h2>Forensics</h2>" + "".join(fx_rows)) if fx_rows else ""

    # ---- sweep
    sweep_html = ""
    sw = st.get("sweep") or {}
    if sw.get("rows"):
        rows = "".join(f"<tr><td>{E(r['file'])}</td><td>{E(' '.join(r.get('flags', [])))}</td>"
                       f"<td>{(str(r['gps']['lat']) + ', ' + str(r['gps']['lon']) + ' ' + E(r['gps'].get('place', ''))) if r.get('gps') else '-'}</td>"
                       f"<td>{E(r.get('taken'))}</td><td>{E(r.get('device'))}</td><td>{E(r.get('software'))}</td><td>{E(r.get('serial'))}</td></tr>" for r in sw["rows"][:500])
        sweep_html = (f"<h2>Metadata sweep · {E(sw.get('src'))}</h2><table class=grid><tr><th>File</th><th>Flags</th><th>GPS</th><th>Taken</th>"
                      f"<th>Device</th><th>Software</th><th>Serial</th></tr>{rows}</table>")

    maps_html = ""
    if overview or details:
        maps_html = ("<h2>Maps</h2><div class=maps>" + (f"<p class=cap>Overview</p><img src=\"{overview}\">" if overview else "")
                     + "".join(f"<p class=cap>{E(cap)}</p><img src=\"{img}\">" for cap, img in details)
                     + "<div class=legend>" + " ".join(f"<span><i style='background:{v}'></i>{k}</span>" for k, v in COL.items()) + "</div></div>")
    hu_html = ""
    for h in st.get("hunter") or []:
        k, r = h.get("kind"), h.get("result") or {}
        if k == "domain":
            rows = "".join(f"<tr><td>{E(e.get('email'))}</td><td>{E(e.get('confidence'))}%</td><td>{E(' '.join(x for x in (e.get('first'), e.get('last')) if x))}</td>"
                           f"<td>{E(e.get('position'))}</td><td>{E(e.get('verification'))}</td></tr>" for e in r.get("emails", [])[:200])
            org = r.get("org") or {}
            hu_html += (f"<h3>Domain search · {E(r.get('domain'))}</h3><p>Organisation: <b>{E(org.get('organization') or '-')}</b> · email pattern: "
                        f"<b>{E((r.get('pattern') or '?') + '@' + str(r.get('domain')))}</b> · {len(r.get('emails', []))} of {E(r.get('total'))} addresses</p>"
                        + (f"<table class=grid><tr><th>Email</th><th>Conf.</th><th>Name</th><th>Position</th><th>Status</th></tr>{rows}</table>" if rows else ""))
        elif k == "finder":
            hu_html += (f"<h3>Email finder · {E(r.get('first'))} {E(r.get('last'))} @ {E(r.get('domain'))}</h3>"
                        f"<p>{E(r.get('email') or 'not found')} · confidence {E(r.get('score'))}% · {E(r.get('verification') or '')}</p>")
        elif k == "verify":
            hu_html += (f"<h3>Email verification · {E(r.get('email'))}</h3><p>Status <b>{E(r.get('status'))}</b> · score {E(r.get('score'))} · "
                        f"MX {E(r.get('mx_records'))} · SMTP {E(r.get('smtp_check'))} · accept-all {E(r.get('accept_all'))} · disposable {E(r.get('disposable'))}</p>")
    if hu_html:
        hu_html = "<h2>Hunter.io lookups</h2>" + hu_html
    ni_html = ""
    for h in st.get("net") or []:
        k, r = h.get("kind"), h.get("result") or {}
        if k == "phone":
            ni_html += (f"<h3>Phone number · {E(r.get('international'))}</h3><p>{'valid' if r.get('valid') else 'not valid'} · {E(r.get('type'))} · "
                        f"{E(r.get('country') or '')} {E(r.get('area') or '')} · carrier {E(r.get('carrier') or '-')} · "
                        f"time zone {E(', '.join(r.get('timezones') or []) or '-')}</p>")
        elif k == "ip":
            loc = ", ".join(str(x) for x in (r.get("city"), r.get("region"), r.get("country")) if x)
            ni_html += (f"<h3>IP address · {E(r.get('ip'))}</h3><p>{E(loc or '-')} (approx. {E(r.get('lat'))}, {E(r.get('lon'))}) · "
                        f"ISP {E(r.get('isp') or '-')} · AS{E(r.get('asn'))} · source {E(r.get('source'))}</p>")
    if ni_html:
        ni_html = "<h2>IP &amp; phone lookups</h2>" + ni_html
    markers = st.get("markers", [])
    mk_html = ("<h2>Analyst markers</h2><table class=grid><tr><th>#</th><th>Label</th><th>Coords</th></tr>" + "".join(
        f"<tr><td>{i + 1}</td><td>{E(m.get('label'))}</td><td>{m['lat']:.6f}, {m['lon']:.6f}</td></tr>" for i, m in enumerate(markers)) + "</table>") if markers else ""
    notes = st.get("notes") or ""
    import timeline
    tl = timeline.build(data)
    tl_html = ""
    if any(e["kind"] != "case" for e in tl["events"]):
        tl_html = ("<h2>Timeline</h2>" + "".join(f"<p class=warn>⚠ {E(f)}</p>" for f in tl["flags"])
                   + "<table class=grid><tr><th>When</th><th>Clock</th><th>What</th><th>Source</th></tr>" + "".join(
                       f"<tr><td>{E(e['when'])}</td><td>{E(timeline.CLOCKS.get(e['clock'], e['clock']))}</td>"
                       f"<td>{E(e['label'])}</td><td>{E(e['source'])}</td></tr>" for e in tl["events"]) + "</table>")

    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{E(data['title'])} · GHOSTGRID case report</title>
<style>
body{{font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#111;max-width:1050px;margin:0 auto;padding:28px}}
header{{border-bottom:3px solid #111;padding-bottom:10px;margin-bottom:18px}} header h1{{margin:0;font-size:26px}}
.brand{{font:700 12px monospace;letter-spacing:3px;color:#0077aa}} .m{{color:#666}} h2{{border-bottom:1px solid #ccc;padding-bottom:4px;margin-top:30px}}
.verdict{{display:flex;gap:22px;align-items:flex-start;background:#f5f7fa;border:1px solid #dde;padding:14px}}
.big{{font:700 38px system-ui;min-width:110px;text-align:center}} .big small{{display:block;font-size:13px;letter-spacing:2px}}
.lvl-high,.lvl-exact{{color:#14892c}} .lvl-medium{{color:#b07800}} .lvl-low{{color:#c0392b}}
.place{{font-size:20px;font-weight:600;margin:0 0 4px}} .sub{{font-weight:600;margin:10px 0 2px}} .warn{{color:#a35b00;margin:2px 0}}
.maps img{{width:100%;border:1px solid #ccc;margin:2px 0 10px;page-break-inside:avoid}} .cap{{margin:8px 0 0;font-size:12px;color:#555;font-weight:600}} .legend span{{margin-right:12px;font-size:12px}} .legend i{{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px}}
section.img{{border:1px solid #ddd;padding:12px;margin:16px 0;page-break-inside:avoid}} section.img h3{{margin:0 0 8px}}
.imgrow{{display:grid;grid-template-columns:minmax(0,42%) 1fr;gap:16px}} .imgrow img.main{{width:100%;border:1px solid #ccc}}
.reg{{display:grid;grid-template-columns:180px 1fr;gap:12px;border-top:1px dashed #ccc;margin-top:10px;padding-top:10px}} .reg img{{width:100%}}
h4{{margin:8px 0 4px;font-size:13px;text-transform:uppercase;letter-spacing:1px;color:#0077aa}}
table.kv{{border-collapse:collapse;width:100%;font-size:12.5px}} table.kv th{{text-align:left;font-weight:500;color:#555;padding:2px 10px 2px 0;vertical-align:top;white-space:nowrap;width:1%}} table.kv td{{padding:2px 0;word-break:break-word}}
table.grid{{border-collapse:collapse;width:100%;font-size:12px}} table.grid th,table.grid td{{border:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top;word-break:break-word}} table.grid th{{background:#f0f2f5}}
pre{{white-space:pre-wrap;font-size:12px;background:#f7f7f7;padding:8px;max-height:none}} ol{{margin:4px 0;padding-left:22px}}
.notes{{white-space:pre-wrap;background:#fffbe6;border:1px solid #eed;padding:10px}}
.toolbar{{position:fixed;top:12px;right:12px}} .toolbar button{{font:600 13px system-ui;padding:8px 14px;cursor:pointer}}
footer{{margin-top:36px;border-top:1px solid #ccc;padding-top:8px;font-size:11.5px;color:#666}}
@media print{{.toolbar{{display:none}} body{{padding:0}} a{{color:#111}}}}
</style></head><body>
<div class=toolbar><button onclick="window.print()">🖶 Print / Save as PDF</button></div>
<header><div class=brand>GHOSTGRID // CASE REPORT</div><h1>{E(data['title'])}</h1>
<div class=m>Case {E(data['id'])} · created {fmt(data['created'])} · last updated {fmt(data['updated'])} · report generated {gen} · {len(ims)} image(s)</div></header>
<h2>Verdict</h2><div class=verdict>{''.join(v)}</div>
{maps_html}
{f'<h2>Analyst notes</h2><div class=notes>{E(notes)}</div>' if notes.strip() else ''}
{mk_html}
{tl_html}
<h2>Evidence by image</h2>{''.join(sec) or '<p class=m>no images</p>'}
{sun_html}{wx_html}{fx_html}{sweep_html}{hu_html}{ni_html}
<footer>Generated by GHOSTGRID. Model locations (GeoCLIP, StreetCLIP, Vision-LLM, GeoSeer) are probabilistic estimates, not proof; the consensus score
summarises how strongly independent engines agree. File metadata can be edited or forged. Verify findings independently before acting on them.</footer>
</body></html>"""
