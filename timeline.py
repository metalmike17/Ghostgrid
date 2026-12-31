"""Case timeline: every timestamp a case knows about, in order, with the clashes worth a second look.

Times come from different clocks (camera clock without a zone, GPS UTC, video UTC, the analyst's assumed time), so each
event says which clock it is on, and the times are compared only where that is fair.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_FORMS = ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M")


def parse(s) -> datetime | None:
    """Best-effort parse of EXIF / ISO / ffprobe timestamps. Aware if a zone is given, naive otherwise."""
    if not s:
        return None
    s = str(s).strip()
    s = re.sub(r"\.\d+", "", s)                       # fractional seconds
    s = re.sub(r"\s*(UTC|Z)$", "+00:00", s)
    m = re.match(r"^(.*?)\s*([+-]\d{2}):?(\d{2})$", s)
    tz = None
    if m and re.search(r"\d{2}:\d{2}", m.group(1)):
        s, tz = m.group(1), timezone(timedelta(hours=int(m.group(2)), minutes=int(m.group(2)[0] + m.group(3))))
    for f in _FORMS:
        try:
            d = datetime.strptime(s, f)
            if d.year < 1971:
                return None
            return d.replace(tzinfo=tz) if tz else d
        except ValueError:
            continue
    return None


CLOCKS = {"utc": "UTC", "zoned": "local, zone known", "camera": "camera clock, zone unknown",
          "assumed": "entered by you"}


def _ev(when: datetime, label: str, source: str, clock: str, kind: str) -> dict:
    return {"when": when, "label": label, "source": source, "clock": clock, "kind": kind}


def build(data: dict) -> dict:
    st = data.get("state") or {}
    ev: list[dict] = []
    for i, im in enumerate(st.get("images") or []):
        name = im.get("name") or f"image {i + 1}"
        tag = f"IMG{i + 1} · {name}"
        ex = (im.get("results") or {}).get("exif") or {}
        t = ex.get("time") or {}
        if t.get("utc") and (d := parse(t["utc"])):
            ev.append(_ev(d.replace(tzinfo=timezone.utc), "Photo taken (true UTC)", tag, "utc", "photo"))
        if t.get("local") and (d := parse(f"{t['local']}{t.get('offset') or ''}")):
            ev.append(_ev(d, "Photo taken (camera clock)", tag, "zoned" if d.tzinfo else "camera", "photo"))
        created = ((im.get("video") or {}).get("meta") or {}).get("created")
        if created and (d := parse(created)):
            ev.append(_ev(d if d.tzinfo else d.replace(tzinfo=timezone.utc), "Video recorded (container clock, UTC)",
                          tag, "utc", "photo"))
    sun_t = ((st.get("sun") or {}).get("inputs") or {}).get("time")
    if sun_t and (d := parse(sun_t)):
        ev.append(_ev(d, "Time used for the sun / weather check", "SUN & WEATHER", "assumed", "analysis"))
    for r in ((st.get("sweep") or {}).get("rows") or [])[:300]:
        if r.get("taken") and (d := parse(r["taken"])):
            ev.append(_ev(d, "Taken (metadata sweep)", r.get("file") or "?", "zoned" if d.tzinfo else "camera", "sweep"))
    for k, label in (("created", "Case opened"), ("updated", "Case last saved")):
        if data.get(k):
            ev.append(_ev(datetime.fromtimestamp(data[k], timezone.utc), label, "GHOSTGRID", "utc", "case"))

    def key(e):  # zone-less times sort as if UTC: close enough to order a day, and flagged as such
        w = e["when"]
        return w.astimezone(timezone.utc).replace(tzinfo=None) if w.tzinfo else w
    ev.sort(key=key)

    flags = []
    photos = [e for e in ev if e["kind"] == "photo"]
    # same image, camera clock vs UTC: a whole-hour gap is just the time zone; anything else means a wrong camera clock
    by_img: dict[str, list] = {}
    for e in photos:
        by_img.setdefault(e["source"], []).append(e)
    for src, es in by_img.items():
        utc = next((e for e in es if e["clock"] == "utc"), None)
        cam = next((e for e in es if e["clock"] == "camera"), None)
        if utc and cam:
            gap = (cam["when"] - utc["when"].replace(tzinfo=None)).total_seconds() / 3600
            frac = abs(gap - round(gap) * 1.0) if abs(gap) < 15 else 1
            if abs(gap) > 14.5 or frac * 60 > 20:
                flags.append(f"{src}: camera clock and GPS UTC differ by {gap:+.1f} h, more than a time zone. "
                             "The camera clock was probably wrong, so trust the UTC time.")
            else:
                flags.append(f"{src}: camera clock is UTC{round(gap):+d} h, which suggests the local time zone.")
    # images far apart in time
    stamps = [key(e) for e in photos]
    if len(set(e["source"] for e in photos)) > 1 and stamps:
        span = max(stamps) - min(stamps)
        if span > timedelta(days=1):
            flags.append(f"The images were taken {span.days} day(s) apart, so they may not show the same moment or season.")
    # the analyst's assumed time vs the photos' own times
    assumed = next((e for e in ev if e["clock"] == "assumed"), None)
    if assumed and photos:
        nearest = min(photos, key=lambda e: abs(key(e) - key(assumed)))
        gap_h = abs(key(nearest) - key(assumed)).total_seconds() / 3600
        if gap_h > 14:
            flags.append(f"The sun / weather check uses {key(assumed):%Y-%m-%d %H:%M}, but the closest photo time is "
                         f"{key(nearest):%Y-%m-%d %H:%M} ({nearest['source']}). Check the time you entered.")

    out = []
    for e in ev:
        w = e["when"]
        when = w.strftime("%Y-%m-%d %H:%M:%S") + (w.strftime(" %z")[:-2] + ":" + w.strftime("%z")[-2:] if w.tzinfo else "")
        out.append({**e, "when": when.replace(" +00:00", " UTC")})
    return {"events": out, "flags": flags, "clocks": CLOCKS}
