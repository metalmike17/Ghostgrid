"""Historical weather check: does the weather in the photo fit each candidate place at the photo's time?

Uses Open-Meteo (free, no key): the ERA5 archive for anything older than ~5 days, the forecast API's
past_days for recent dates. Resolution is ~9-25 km, so it describes the area, not the street: a
passing shower or a single cloud can differ locally. Treat mismatches as "unlikely", not "impossible".
"""
from datetime import datetime, timedelta, timezone

import requests

import sun

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
HOURLY = "temperature_2m,relative_humidity_2m,precipitation,rain,snowfall,snow_depth,cloud_cover,weather_code,wind_speed_10m,is_day"
UA = {"User-Agent": "GHOSTGRID/1.0 (local OSINT app)"}

# WMO weather codes → short text
WMO = {0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "rime fog",
       51: "light drizzle", 53: "drizzle", 55: "dense drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
       82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
       96: "thunderstorm + hail", 99: "thunderstorm + hail"}

# what the user says the photo shows
OBSERVED = {
    "sunny": "sun / clear sky / hard shadows",
    "overcast": "fully overcast / no shadows",
    "rain": "rain falling",
    "wet": "wet ground / puddles",
    "snow_falling": "snow falling",
    "snow_ground": "snow on the ground",
    "fog": "fog / mist",
    "dry": "dry ground",
    "night": "dark / night",
}


def _fetch(lats, lons, day_from, day_to):
    recent = (datetime.now(timezone.utc).date() - day_to).days < 6
    params = {"latitude": ",".join(f"{x:.4f}" for x in lats), "longitude": ",".join(f"{x:.4f}" for x in lons),
              "hourly": HOURLY, "timezone": "GMT"}
    if recent:
        url = FORECAST
        params["past_days"] = min(92, max(1, (datetime.now(timezone.utc).date() - day_from).days + 1))
        params["forecast_days"] = 1
    else:
        url = ARCHIVE
        params["start_date"], params["end_date"] = day_from.isoformat(), day_to.isoformat()
    r = requests.get(url, params=params, headers=UA, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Open-Meteo HTTP {r.status_code}: {r.text[:200]}")
    d = r.json()
    return (d if isinstance(d, list) else [d]), ("forecast/past_days" if recent else "ERA5 archive")


def _series(h: dict, key: str, idx: int, back: int = 0, fwd: int = 0):
    v = h.get(key) or []
    vals = [x for x in v[max(0, idx - back): idx + fwd + 1] if x is not None]
    return vals


def judge(h: dict, idx: int, observed: list):
    """Compare the hour at idx with what the photo shows. Returns (status, why[])."""
    g = lambda k: (h.get(k) or [None])[idx] if idx < len(h.get(k) or []) else None
    cloud, code, temp = g("cloud_cover"), g("weather_code"), g("temperature_2m")
    rh, snow_d, is_day = g("relative_humidity_2m"), g("snow_depth"), g("is_day")
    p_near = sum(_series(h, "precipitation", idx, 1, 1))            # ±1 h
    p_before = sum(_series(h, "precipitation", idx, 12, 0))         # last 12 h
    snow_near = sum(_series(h, "snowfall", idx, 1, 1))
    bad, weak = [], []
    for o in observed:
        if o == "sunny":
            if cloud is not None and cloud >= 90:
                bad.append(f"sky was {cloud:.0f}% cloud-covered")
            elif cloud is not None and cloud >= 70:
                weak.append(f"mostly cloudy ({cloud:.0f}%)")
            if p_near >= 1.0:
                bad.append(f"{p_near:.1f} mm of precipitation around that hour")
        elif o == "overcast":
            if cloud is not None and cloud <= 15:
                bad.append(f"almost clear sky ({cloud:.0f}% cloud)")
            elif cloud is not None and cloud <= 40:
                weak.append(f"only {cloud:.0f}% cloud")
        elif o == "rain":
            if p_near == 0 and (cloud or 0) < 40:
                bad.append("no precipitation and little cloud around that hour")
            elif p_near == 0:
                weak.append("no precipitation recorded within ±1 h")
            if snow_near > 0 and (temp or 5) < 0:
                weak.append("precipitation was snow, not rain")
        elif o == "wet":
            if p_before == 0 and p_near == 0:
                weak.append("no precipitation in the previous 12 h (could still be sprinklers, dew or a local shower)")
        elif o == "dry":
            if p_near >= 1.0:
                bad.append(f"{p_near:.1f} mm of precipitation around that hour")
            elif p_before >= 3:
                weak.append(f"{p_before:.1f} mm fell in the previous 12 h")
        elif o == "snow_falling":
            if snow_near == 0:
                (bad if (temp or 0) > 3 else weak).append(f"no snowfall recorded ({temp:.0f}°C)" if temp is not None else "no snowfall recorded")
        elif o == "snow_ground":
            if (snow_d or 0) == 0:
                (bad if (temp or 0) > 5 else weak).append(f"no snow depth recorded ({temp:.0f}°C)" if temp is not None else "no snow depth recorded")
        elif o == "fog":
            if code not in (45, 48) and (rh or 100) < 85:
                weak.append(f"no fog reported (humidity {rh:.0f}%)" if rh is not None else "no fog reported")
        elif o == "night":
            if is_day == 1:
                bad.append("it was daytime there")
    if not observed:
        return "info", []
    if bad:
        return "bad", bad + weak
    if weak:
        return "weak", weak
    return "ok", ["consistent with the photo"]


def check(payload: dict) -> dict:
    t = str(payload.get("time") or "").strip()
    if not t:
        raise ValueError("set the photo date & time first")
    mode, off = payload.get("mode", "candidate"), float(payload.get("offset") or 0)
    observed = [o for o in payload.get("observed") or [] if o in OBSERVED]
    cands = [c for c in (payload.get("candidates") or []) if "lat" in c and "lon" in c][:40]
    if not cands:
        raise ValueError("no candidate locations: run a scan or click the map")
    rows = []
    for c in cands:
        dt, tzname = sun.to_utc(t, mode, off, float(c["lat"]), float(c["lon"]))
        rows.append((c, dt, tzname))
    if max(r[1] for r in rows) > datetime.now(timezone.utc) + timedelta(hours=1):
        raise ValueError("that time is in the future")
    if min(r[1] for r in rows).year < 1940:
        raise ValueError("weather archive starts in 1940")
    day_from = min(r[1] for r in rows).date() - timedelta(days=1)   # 12 h look-back can cross midnight
    day_to = max(r[1] for r in rows).date()
    out, source = [], ""
    for i in range(0, len(rows), 20):                                # Open-Meteo takes many points per call
        chunk = rows[i:i + 20]
        data, source = _fetch([float(c["lat"]) for c, _, _ in chunk], [float(c["lon"]) for c, _, _ in chunk], day_from, day_to)
        for (c, dt, tzname), d in zip(chunk, data):
            h = d.get("hourly") or {}
            times = h.get("time") or []
            key = dt.replace(minute=0, second=0, microsecond=0) + (timedelta(hours=1) if dt.minute >= 30 else timedelta())
            want = key.strftime("%Y-%m-%dT%H:%M")
            if want not in times:
                out.append({**c, "status": "info", "why": ["no weather data for that hour"], "utc": dt.isoformat(timespec="minutes"), "tz": tzname})
                continue
            idx = times.index(want)
            g = lambda k: (h.get(k) or [None])[idx]
            status, why = judge(h, idx, observed)
            out.append({**c, "status": status, "why": why, "utc": dt.isoformat(timespec="minutes"), "tz": tzname,
                        "temp_c": g("temperature_2m"), "cloud": g("cloud_cover"), "code": g("weather_code"),
                        "conditions": WMO.get(g("weather_code"), "?"), "precip_mm": round(sum(_series(h, "precipitation", idx, 1, 1)), 1),
                        "precip_12h": round(sum(_series(h, "precipitation", idx, 12, 0)), 1), "snow_depth": g("snow_depth"),
                        "wind_kmh": g("wind_speed_10m"), "humidity": g("relative_humidity_2m"), "is_day": g("is_day"),
                        # the day around the photo, for a small sparkline: cloud % and precipitation per hour
                        "day": {"cloud": (h.get("cloud_cover") or [])[max(0, idx - 6): idx + 7],
                                "precip": (h.get("precipitation") or [])[max(0, idx - 6): idx + 7], "at": min(6, idx)}})
    order = {"ok": 0, "info": 1, "weak": 2, "bad": 3}
    return {"source": source, "observed": observed, "candidates": out,
            "counts": {k: sum(1 for r in out if r["status"] == k) for k in order}}
