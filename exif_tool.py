"""GHOSTGRID deep metadata engine (ExifTool).

Reads every tag ExifTool knows, then distils the geolocation-relevant ones into highlights: precise GPS (+ accuracy,
altitude, camera heading), true UTC time, timezone, editing history, serial numbers, IPTC/XMP location fields,
social-media fingerprints and embedded thumbnails/previews (which can show an uncropped original)."""
import base64
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

EMBEDDED_TAGS = ["ThumbnailImage", "PreviewImage", "JpgFromRaw", "OtherImage", "PreviewTIFF", "ThumbnailTIFF"]
EDITORS = ["photoshop", "lightroom", "gimp", "snapseed", "affinity", "pixelmator", "capture one", "darktable",
           "rawtherapee", "luminar", "picsart", "vsco", "facetune", "canva", "instagram", "paint", "acdsee",
           "picasa", "faststone", "irfanview", "photos", "google", "meitu", "lightx", "remini"]


def exiftool_bin():
    return shutil.which("exiftool") or (str(Path.home() / ".local/bin/exiftool") if (Path.home() / ".local/bin/exiftool").exists() else None)


def available() -> bool:
    return exiftool_bin() is not None


def _run(args: list, binary: bool = False, timeout: int = 60):
    r = subprocess.run([exiftool_bin(), *args], capture_output=True, timeout=timeout)
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def read_all(path: str) -> tuple:
    """(human-readable tags grouped, numeric tags flat)."""
    human = json.loads(_run(["-j", "-G1", "-a", "-u", "-sort", "-charset", "filename=utf8", path]) or "[{}]")[0]
    num = json.loads(_run(["-j", "-n", "-a", "-u", path]) or "[{}]")[0]
    return human, num


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def compass(deg: float) -> str:
    return ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"][int((deg % 360) / 22.5 + 0.5) % 16]


def _parse_dt(s: str):
    if not s or not isinstance(s, str):
        return None
    s = s.strip().replace("Z", "+00:00")
    for fmt in ("%Y:%m:%d %H:%M:%S.%f%z", "%Y:%m:%d %H:%M:%S%z", "%Y:%m:%d %H:%M:%S.%f", "%Y:%m:%d %H:%M:%S", "%Y:%m:%d %H:%M%z"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def embedded_images(path: str, main_w, main_h) -> list:
    out = []
    for tag in EMBEDDED_TAGS:
        data = _run(["-b", f"-{tag}", path], binary=True)
        if not data or len(data) < 200:
            continue
        info = {"tag": tag, "bytes": len(data), "w": None, "h": None, "note": ""}
        try:
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(data)) as im:
                info["w"], info["h"] = im.size
                fmt = (im.format or "JPEG").lower()
                if fmt not in ("jpeg", "png", "webp"):
                    buf = BytesIO()
                    im.convert("RGB").save(buf, "JPEG", quality=90)
                    data, fmt = buf.getvalue(), "jpeg"
        except Exception:
            continue
        if main_w and main_h and info["w"] and info["h"]:
            ar_main, ar_emb = main_w / main_h, info["w"] / info["h"]
            if abs(ar_main - ar_emb) / ar_emb > 0.04:
                info["note"] = (f"different shape from the main image ({info['w']}×{info['h']} vs {int(main_w)}×{int(main_h)}). "
                                "The main photo was probably cropped: this preview may show the original framing")
        if len(data) <= 6 * 1024 * 1024:
            info["data"] = f"data:image/{fmt};base64," + base64.b64encode(data).decode()
        out.append(info)
    return out


def analyze(path: str, place_name=None) -> dict:
    human, n = read_all(path)
    H = []  # highlights: {k, label, value, level}

    def hl(k, label, value, level="info"):
        H.append({"k": k, "label": label, "value": value, "level": level})

    # strip noisy local-filesystem groups from the full table
    groups = {}
    for key, val in human.items():
        if key == "SourceFile":
            continue
        g, _, tag = key.partition(":")
        if g in ("System", "ExifTool") or not tag:
            continue
        if isinstance(val, (list, dict)):
            val = json.dumps(val, ensure_ascii=False) if isinstance(val, dict) else ", ".join(map(str, val))
        groups.setdefault(g, {})[tag] = str(val)[:400]
    total = sum(len(v) for v in groups.values())

    # ---- GPS
    gps = None
    lat, lon = _f(n.get("GPSLatitude")), _f(n.get("GPSLongitude"))
    if lat is not None and lon is not None:
        if n.get("GPSLatitudeRef") in ("S", "s") and lat > 0:
            lat = -lat
        if n.get("GPSLongitudeRef") in ("W", "w") and lon > 0:
            lon = -lon
    if lat is not None and lon is not None and not (lat == 0 and lon == 0) and -90 <= lat <= 90 and -180 <= lon <= 180:
        gps = {"lat": lat, "lon": lon, "place": place_name(lat, lon) if place_name else ""}
        alt = _f(n.get("GPSAltitude"))
        if alt is not None:
            gps["alt"] = round(-alt if str(n.get("GPSAltitudeRef")) == "1" else alt, 1)
        acc = _f(n.get("GPSHPositioningError"))
        if acc is not None:
            gps["accuracy_m"] = round(acc, 1)
        d = _f(n.get("GPSImgDirection"))
        if d is None:
            d = _f(n.get("GimbalYawDegree") or n.get("FlightYawDegree"))
            if d is not None:
                d %= 360
        if d is not None:
            gps["direction"] = round(d % 360, 1)
            gps["direction_ref"] = "magnetic" if str(n.get("GPSImgDirectionRef")).upper().startswith("M") else "true"
        sp = _f(n.get("GPSSpeed"))
        if sp is not None and sp > 0:
            gps["speed"] = f"{sp:g} {({'K': 'km/h', 'M': 'mph', 'N': 'knots'}).get(str(n.get('GPSSpeedRef')), '')}".strip()
        hl("gps", "GPS position", f"{lat:.6f}, {lon:.6f}" + (f" · ±{gps['accuracy_m']} m" if "accuracy_m" in gps else "")
           + (f" · alt {gps['alt']} m" if "alt" in gps else "") + (f" · {gps['place']}" if gps["place"] else ""), "hit")
        if "direction" in gps:
            hl("dir", "Camera facing", f"{gps['direction']}° {compass(gps['direction'])} ({gps['direction_ref']} north)", "hit")
        for k in ("RelativeAltitude", "AbsoluteAltitude", "GimbalPitchDegree"):
            if n.get(k) is not None:
                hl("drone", f"Drone {k}", str(n.get(k)), "hit")

    # ---- time
    t = {}
    dto = n.get("DateTimeOriginal") or n.get("CreateDate") or n.get("DateCreated")
    off = n.get("OffsetTimeOriginal") or n.get("OffsetTime") or n.get("TimeZoneOffset")
    is_qt = str(n.get("FileType") or "").upper() in ("MOV", "MP4", "M4V", "3GP", "3G2", "HEIC", "HEIF", "AVIF", "CR3")
    qt_utc = is_qt and not n.get("DateTimeOriginal") and n.get("CreateDate") and not off
    if dto:
        t["local"] = str(dto)
        if qt_utc:
            hl("time", "Recorded (QuickTime, UTC)", f"{dto} UTC")
        else:
            hl("time", "Taken (camera clock)", str(dto) + (f" {off}" if off else " (no timezone recorded)"))
    if off:
        t["offset"] = str(off)
    gdt = human.get("Composite:GPSDateTime") or n.get("GPSDateTime")
    if gdt:
        g = _parse_dt(str(gdt))
        if g:
            t["utc"] = g.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if g.tzinfo else g.strftime("%Y-%m-%d %H:%M:%S")
            hl("utc", "GPS clock (true UTC)", t["utc"] + " UTC", "hit")
    if "utc" not in t and qt_utc:
        d0 = _parse_dt(str(dto))
        if d0 and d0.year > 1970:
            t["utc"] = d0.strftime("%Y-%m-%d %H:%M:%S")
    if "utc" not in t and dto and off:
        d0 = _parse_dt(f"{dto}{off}") or _parse_dt(f"{dto} {off}")
        if d0 and d0.tzinfo:
            t["utc"] = d0.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            hl("utc", "UTC (from camera time + offset)", t["utc"] + " UTC")

    # ---- device
    make, model = n.get("Make"), n.get("Model")
    if make or model:
        hl("dev", "Device", " ".join(str(x) for x in (make, model) if x) + (f" · {n['LensModel']}" if n.get("LensModel") else ""))
    for k in ("SerialNumber", "InternalSerialNumber", "BodySerialNumber", "LensSerialNumber", "CameraSerialNumber"):
        if n.get(k):
            hl("serial", k.replace("SerialNumber", " serial").strip(), str(n[k]), "warn")
    for k in ("ShutterCount", "ImageCount", "ImageNumber"):
        if n.get(k):
            hl("count", k, str(n[k]))
    if n.get("OwnerName") or n.get("CameraOwnerName"):
        hl("owner", "Camera owner name", str(n.get("OwnerName") or n.get("CameraOwnerName")), "warn")

    # ---- editing
    soft = [str(v) for k, v in n.items() if k in ("Software", "ProcessingSoftware", "CreatorTool", "HistorySoftwareAgent") and v]
    edited = {}
    ed_soft = sorted({s for s in soft if any(e in s.lower() for e in EDITORS)})
    if ed_soft:
        edited["software"] = ed_soft
        hl("edit", "Edited with", ", ".join(ed_soft)[:200], "warn")
    elif soft:
        hl("soft", "Software", ", ".join(sorted(set(soft)))[:200])
    md, od = _parse_dt(str(n.get("ModifyDate") or "")), _parse_dt(str(dto or ""))
    if md and od and (md.replace(tzinfo=None) - od.replace(tzinfo=None)) > timedelta(minutes=2):
        edited["modified_after"] = str(n.get("ModifyDate"))
        hl("mod", "Modified after capture", f"{n.get('ModifyDate')} (taken {dto})", "warn")
    if n.get("HistoryAction") or n.get("HistoryWhen"):
        edited["xmp_history"] = True
        hl("hist", "XMP edit history", str(n.get("HistoryAction") or "")[:120], "warn")

    # ---- IPTC / XMP descriptive location
    for k, label in (("City", "City"), ("Sub-location", "Sub-location"), ("Location", "Location"),
                     ("Province-State", "State/Province"), ("State", "State/Province"),
                     ("Country-PrimaryLocationName", "Country"), ("Country", "Country"),
                     ("Caption-Abstract", "Caption"), ("Description", "Description"), ("ImageDescription", "Description"),
                     ("Headline", "Headline"), ("Keywords", "Keywords"), ("Subject", "Subject"),
                     ("Artist", "Artist"), ("Creator", "Creator"), ("By-line", "By-line"), ("Copyright", "Copyright")):
        v = n.get(k)
        if v and not any(h["label"] == label and h["value"] == str(v) for h in H):
            v = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
            hl("iptc", label, v[:300], "hit" if label in ("City", "Sub-location", "Location", "Country", "State/Province") else "info")

    # ---- platform fingerprints
    special = str(n.get("SpecialInstructions") or "")
    if "FBMD" in special:
        hl("plat", "Platform fingerprint", "Facebook/Instagram upload ID (FBMD) in IPTC: file came from Facebook/Instagram", "warn")
    if total < 25 and not gps:
        hl("strip", "Metadata", "almost nothing left: stripped (typical of social-media / messaging downloads or screenshots)", "info")

    main_w = int(_f(n.get("ImageWidth") or n.get("ExifImageWidth")) or 0) or None
    main_h = int(_f(n.get("ImageHeight") or n.get("ExifImageHeight")) or 0) or None
    emb = embedded_images(path, main_w, main_h)
    for e in emb:
        hl("emb", f"Embedded {e['tag']}", f"{e['w']}×{e['h']}" + (f" · {e['note']}" if e["note"] else ""), "warn" if e["note"] else "info")

    # legacy "fields" (sun tool + consensus use these)
    fields = {}
    for k in ("Make", "Model", "LensModel", "Software", "DateTimeOriginal", "OffsetTimeOriginal", "CreateDate", "ModifyDate"):
        if n.get(k):
            fields[k] = str(n[k])
    if gps and "alt" in gps:
        fields["GPSAltitude"] = f"{gps['alt']} m"
    if t.get("utc"):
        fields["UTC"] = t["utc"]

    return {"tool": "exiftool", "gps": gps, "time": t, "fields": fields, "highlights": H, "edited": edited,
            "embedded": emb, "groups": groups, "tag_count": total,
            "file": {"type": n.get("FileType"), "mime": n.get("MIMEType"), "w": main_w, "h": main_h}}


# ------------------------------------------------------------------ folder sweep (many files, two exiftool runs total)
def _brief(n: dict, place_name=None) -> dict:
    row = {"gps": None, "flags": []}
    lat, lon = _f(n.get("GPSLatitude")), _f(n.get("GPSLongitude"))
    if lat is not None and lon is not None:
        if str(n.get("GPSLatitudeRef")).upper().startswith("S") and lat > 0:
            lat = -lat
        if str(n.get("GPSLongitudeRef")).upper().startswith("W") and lon > 0:
            lon = -lon
        if not (lat == 0 and lon == 0) and -90 <= lat <= 90 and -180 <= lon <= 180:
            g = {"lat": round(lat, 6), "lon": round(lon, 6)}
            if place_name:
                g["place"] = place_name(lat, lon)
            d = _f(n.get("GPSImgDirection"))
            if d is not None:
                g["direction"] = round(d % 360, 1)
            a = _f(n.get("GPSHPositioningError"))
            if a is not None:
                g["accuracy_m"] = round(a, 1)
            row["gps"] = g
            row["flags"].append("GPS")
    dto = n.get("DateTimeOriginal") or n.get("CreateDate")
    off = n.get("OffsetTimeOriginal") or n.get("OffsetTime")
    row["taken"] = f"{dto}{' ' + str(off) if off else ''}" if dto else ""
    row["device"] = " ".join(str(x) for x in (n.get("Make"), n.get("Model")) if x)
    row["lens"] = str(n.get("LensModel") or "")
    row["serial"] = next((str(n[k]) for k in ("SerialNumber", "BodySerialNumber", "InternalSerialNumber", "CameraSerialNumber") if n.get(k)), "")
    soft = [str(n[k]) for k in ("Software", "CreatorTool", "HistorySoftwareAgent") if n.get(k)]
    row["software"] = ", ".join(sorted(set(soft)))[:120]
    if any(e in row["software"].lower() for e in EDITORS):
        row["flags"].append("EDITED")
    row["iptc"] = ", ".join(str(n[k]) for k in ("Sub-location", "City", "Province-State", "Country-PrimaryLocationName", "Country") if n.get(k))
    row["owner"] = str(n.get("Artist") or n.get("Creator") or n.get("By-line") or n.get("OwnerName") or "")
    if isinstance(n.get("Creator"), list):
        row["owner"] = ", ".join(map(str, n["Creator"]))
    if any(k in n for k in EMBEDDED_TAGS):
        row["flags"].append("PREVIEW")
    if "FBMD" in str(n.get("SpecialInstructions") or ""):
        row["flags"].append("FB/IG")
    row["type"] = str(n.get("FileType") or "")
    row["w"], row["h"] = n.get("ImageWidth"), n.get("ImageHeight")
    return row


def sweep(folder: str, names: dict, place_name=None) -> list:
    """names: stored filename -> original relative path."""
    num = json.loads(_run(["-j", "-n", "-a", "-u", "-q", "-q", "-charset", "filename=utf8", folder], timeout=900) or "[]")
    hum = json.loads(_run(["-j", "-G1", "-a", "-u", "-sort", "-q", "-q", "-charset", "filename=utf8", folder], timeout=900) or "[]")
    hmap = {Path(h.get("SourceFile", "")).name: h for h in hum}
    rows = []
    for n in num:
        stored = Path(n.get("SourceFile", "")).name
        row = _brief(n, place_name)
        row["file"] = names.get(stored, stored)
        tags = {}
        for k, v in (hmap.get(stored) or {}).items():
            g, _, t = k.partition(":")
            if k == "SourceFile" or g in ("System", "ExifTool") or not t:
                continue
            tags[k] = (", ".join(map(str, v)) if isinstance(v, list) else str(v))[:300]
        row["tags"] = tags
        row["tag_count"] = len(tags)
        if row["tag_count"] < 25 and not row["gps"]:
            row["flags"].append("STRIPPED")
        rows.append(row)
    rows.sort(key=lambda r: r["file"].lower())
    return rows


def scrub(folder: str) -> dict:
    """Lossless metadata strip of every file in folder (in place on temp copies). Keeps orientation + colour profile."""
    before = {Path(r["SourceFile"]).name: len(r) for r in json.loads(_run(["-j", "-a", "-u", "-q", "-q", folder], timeout=900) or "[]")}
    _run(["-q", "-q", "-overwrite_original", "-all=", "-tagsFromFile", "@", "-Orientation", "-ICC_Profile", "-ColorSpaceTags", folder], timeout=900)
    after = {}
    for r in json.loads(_run(["-j", "-a", "-u", "-q", "-q", folder], timeout=900) or "[]"):
        name = Path(r["SourceFile"]).name
        left = [k for k in r if k.split(":")[-1] in ("GPSLatitude", "GPSLongitude", "Make", "Model", "SerialNumber", "DateTimeOriginal", "Artist", "Creator")]
        after[name] = {"tags": len(r), "sensitive_left": left}
    return {"before": before, "after": after}
