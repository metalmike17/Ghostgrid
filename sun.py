"""GHOSTGRID sun & shadow math (NOAA solar position algorithm, accurate to ~0.1° for 1950-2050)."""
import math
from datetime import datetime, timedelta, timezone

_tf = {}


def tz_at(lat: float, lon: float):
    if "tf" not in _tf:
        from timezonefinder import TimezoneFinder
        _tf["tf"] = TimezoneFinder(in_memory=True)
    return _tf["tf"].timezone_at(lat=lat, lng=lon)


def _jd(dt_utc: datetime) -> float:
    return dt_utc.timestamp() / 86400.0 + 2440587.5


def subsolar(dt_utc: datetime):
    """Return (declination°, subsolar longitude°, equation of time in minutes)."""
    jc = (_jd(dt_utc) - 2451545.0) / 36525.0
    l0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360
    m = 357.52911 + jc * (35999.05029 - 0.0001537 * jc)
    e = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc)
    mr = math.radians(m)
    c = math.sin(mr) * (1.914602 - jc * (0.004817 + 0.000014 * jc)) + math.sin(2 * mr) * (0.019993 - 0.000101 * jc) + math.sin(3 * mr) * 0.000289
    true_long = l0 + c
    omega = 125.04 - 1934.136 * jc
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    eps0 = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(math.radians(omega))
    decl = math.degrees(math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(app_long))))
    y = math.tan(math.radians(eps / 2)) ** 2
    l0r = math.radians(l0)
    eot = 4 * math.degrees(y * math.sin(2 * l0r) - 2 * e * math.sin(mr) + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
                           - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr))
    minutes = dt_utc.hour * 60 + dt_utc.minute + dt_utc.second / 60
    sub_lon = -15 * ((minutes + eot) / 60 - 12)
    sub_lon = (sub_lon + 180) % 360 - 180
    return decl, sub_lon, eot


def sun_position(lat: float, lon: float, dt_utc: datetime):
    """Return (elevation°, azimuth° clockwise from north)."""
    decl, sub_lon, _ = subsolar(dt_utc)
    la, d = math.radians(lat), math.radians(decl)
    ha = math.radians(lon - sub_lon)
    sin_el = math.sin(la) * math.sin(d) + math.cos(la) * math.cos(d) * math.cos(ha)
    el = math.degrees(math.asin(max(-1, min(1, sin_el))))
    az = math.degrees(math.atan2(-math.sin(ha), math.tan(d) * math.cos(la) - math.sin(la) * math.cos(ha))) % 360
    if el > -0.575:  # atmospheric refraction (approx.)
        te = math.tan(math.radians(el)) if abs(el) > 0.01 else 0.01
        if el > 5:
            r = 58.1 / te - 0.07 / te ** 3 + 0.000086 / te ** 5
        else:
            r = 1735 + el * (-518.2 + el * (103.4 + el * (-12.79 + el * 0.711)))
        el += r / 3600
    return el, az


def parse_dt(s: str) -> datetime:
    """Accepts EXIF '2022:03:11 16:41:17', ISO '2022-03-11T16:41' and similar."""
    import re
    m = re.match(r"\s*(\d{4})[:\-/](\d{1,2})[:\-/](\d{1,2})[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if not m:
        raise ValueError(f"can't read date/time {s!r}; use YYYY-MM-DD HH:MM")
    y, mo, d, h, mi, se = (int(x or 0) for x in m.groups())
    return datetime(y, mo, d, h, mi, se)


def to_utc(local: str, mode: str, offset_h: float, lat: float, lon: float):
    """local: 'YYYY-MM-DDTHH:MM[:SS]'. mode: utc | offset | candidate (local clock time at the candidate)."""
    dt = parse_dt(local)
    if mode == "utc":
        return dt.replace(tzinfo=timezone.utc), "UTC"
    if mode == "offset":
        return (dt - timedelta(hours=offset_h)).replace(tzinfo=timezone.utc), f"UTC{offset_h:+g}"
    from zoneinfo import ZoneInfo
    name = tz_at(lat, lon) or "UTC"
    return dt.replace(tzinfo=ZoneInfo(name)).astimezone(timezone.utc), name


def check(payload: dict) -> dict:
    """Score candidate locations against a measured sun elevation / shadow azimuth."""
    t = payload["time"]
    mode = payload.get("mode", "candidate")
    off = float(payload.get("offset", 0) or 0)
    m_el = payload.get("elevation")
    m_az = payload.get("shadow_azimuth")
    tol = float(payload.get("tolerance", 5) or 5)
    out = []
    for c in payload.get("candidates", []):
        dt, tzname = to_utc(t, mode, off, c["lat"], c["lon"])
        el, az = sun_position(c["lat"], c["lon"], dt)
        shadow_az = (az + 180) % 360
        status, score, why = "ok", 1.0, []
        if el < -0.8:
            status, score = "impossible", 0.0
            why.append("sun below horizon (night) at this place and time")
        elif el < 3 and m_el is not None and m_el > 8:
            status, score = "impossible", 0.0
            why.append("sun on the horizon here, but the photo shows a high sun")
        if m_el is not None and status != "impossible":
            d = abs(el - float(m_el))
            score *= math.exp(-((d / tol) ** 2) / 2)
            why.append(f"elevation off by {d:.1f}°")
            if d > 2.5 * tol:
                status = "mismatch"
            elif d > tol:
                status = "weak"
        if m_az is not None and status != "impossible":
            d = abs((shadow_az - float(m_az) + 180) % 360 - 180)
            score *= math.exp(-((d / (tol * 3)) ** 2) / 2)
            why.append(f"shadow direction off by {d:.0f}°")
            if d > 45:
                status = "mismatch"
        out.append({**c, "utc": dt.isoformat(timespec="minutes"), "tz": tzname, "sun_elevation": round(el, 2),
                    "sun_azimuth": round(az, 1), "shadow_azimuth": round(shadow_az, 1), "status": status,
                    "score": round(score, 3), "why": why})
    out.sort(key=lambda r: -r["score"])

    band = None
    ref = out[0] if out else None
    if m_el is not None:
        dt_ref = datetime.fromisoformat(ref["utc"]) if ref else to_utc(t, "offset" if mode == "offset" else "utc", off, 0, 0)[0]
        decl, sub_lon, _ = subsolar(dt_ref)
        band = {"utc": dt_ref.isoformat(timespec="minutes"), "subsolar": [decl, sub_lon],
                "rings": {k: ring(decl, sub_lon, float(m_el) + d) for k, d in (("lo", -tol), ("mid", 0), ("hi", tol))}}
    return {"candidates": out, "band": band}


def ring(lat0: float, lon0: float, elevation: float, n: int = 240):
    """Small circle of points where the sun is at `elevation`: angular distance 90°-el from the subsolar point."""
    d = math.radians(90 - elevation)
    if not 0 < d < math.pi:
        return []
    la0, lo0 = math.radians(lat0), math.radians(lon0)
    pts = []
    for i in range(n + 1):
        b = 2 * math.pi * i / n
        la = math.asin(math.sin(la0) * math.cos(d) + math.cos(la0) * math.sin(d) * math.cos(b))
        lo = lo0 + math.atan2(math.sin(b) * math.sin(d) * math.cos(la0), math.cos(d) - math.sin(la0) * math.sin(la))
        pts.append([round(math.degrees(la), 4), round((math.degrees(lo) + 540) % 360 - 180, 4)])
    return pts
