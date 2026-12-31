"""GHOSTGRID Hunter.io client: domain search, email finder, email verifier, account usage.
The API key stays server-side and is sent as a header (never in URLs or logs)."""
import re
import time

import requests

API = "https://api.hunter.io/v2/"
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)
NAME_RE = re.compile(r"^[\w .'\-]{1,60}$", re.U)


class HunterError(Exception):
    pass


def clean_domain(d: str) -> str:
    d = (d or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/")[0].split("?")[0].split("@")[-1]
    d = d[4:] if d.startswith("www.") else d
    if not DOMAIN_RE.match(d):
        raise HunterError("enter a valid domain, e.g. example.com")
    return d


def _get(key: str, path: str, params: dict, timeout=30) -> dict:
    if not key:
        raise HunterError("no Hunter.io key set. Add it in SETTINGS → API KEYS")
    r = requests.get(API + path, params=params, headers={"X-API-KEY": key}, timeout=timeout)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code == 401:
        raise HunterError("Hunter rejected the key (401). Check it in SETTINGS → API KEYS")
    if r.status_code == 429:
        raise HunterError("Hunter rate limit or monthly quota reached (429)")
    if r.status_code == 451:
        raise HunterError("Hunter declined this lookup (451): the person asked not to be processed")
    if not r.ok:
        det = "; ".join(e.get("details", "") for e in j.get("errors", []) if isinstance(e, dict)) or r.text[:200]
        raise HunterError(f"Hunter HTTP {r.status_code}: {det}")
    j["_status"] = r.status_code
    return j


def account(key: str) -> dict:
    d = _get(key, "account", {}, 15).get("data", {})
    req = d.get("requests") or {}
    def pair(k):
        x = req.get(k) or {}
        return {"used": x.get("used"), "available": x.get("available")}
    # deliberately not returning the account holder's name/email
    return {"plan": d.get("plan_name"), "reset": d.get("reset_date"), "searches": pair("searches"),
            "verifications": pair("verifications"), "credits": pair("credits") if "credits" in req else None}


def _sources(src):
    return [{"domain": s.get("domain"), "uri": s.get("uri"), "seen": s.get("last_seen_on"), "still": s.get("still_on_page")}
            for s in (src or [])[:20]]


def domain_search(key: str, domain: str, limit: int = 10, offset: int = 0, kind: str = "") -> dict:
    domain = clean_domain(domain)
    p = {"domain": domain, "limit": max(1, min(int(limit), 100)), "offset": max(0, int(offset))}
    if kind in ("personal", "generic"):
        p["type"] = kind
    j = _get(key, "domain-search", p)
    d, meta = j.get("data", {}), j.get("meta", {})
    emails = [{
        "email": e.get("value"), "type": e.get("type"), "confidence": e.get("confidence"),
        "first": e.get("first_name"), "last": e.get("last_name"), "position": e.get("position"),
        "department": e.get("department"), "seniority": e.get("seniority"),
        "verification": (e.get("verification") or {}).get("status"), "sources": _sources(e.get("sources")),
    } for e in d.get("emails", [])]
    org = {k: d.get(k) for k in ("organization", "description", "industry", "country", "state", "city", "headcount",
                                 "company_type", "twitter", "facebook", "linkedin", "disposable", "webmail", "accept_all")}
    return {"domain": d.get("domain") or domain, "pattern": d.get("pattern"), "org": org, "emails": emails,
            "total": meta.get("results"), "limit": meta.get("limit"), "offset": meta.get("offset"), "at": time.time()}


def email_finder(key: str, domain: str, first: str, last: str) -> dict:
    domain = clean_domain(domain)
    first, last = (first or "").strip(), (last or "").strip()
    if not (NAME_RE.match(first) and NAME_RE.match(last)):
        raise HunterError("enter a first and last name")
    d = _get(key, "email-finder", {"domain": domain, "first_name": first, "last_name": last}).get("data", {})
    return {"domain": domain, "first": first, "last": last, "email": d.get("email"), "score": d.get("score"),
            "position": d.get("position"), "verification": (d.get("verification") or {}).get("status"),
            "sources": _sources(d.get("sources")), "at": time.time()}


def email_verifier(key: str, email: str) -> dict:
    email = (email or "").strip()
    if not EMAIL_RE.match(email):
        raise HunterError("enter a valid email address")
    for attempt in range(4):   # Hunter answers 202 while the SMTP check is still running
        j = _get(key, "email-verifier", {"email": email}, 60)
        if j["_status"] != 202:
            break
        time.sleep(3)
    d = j.get("data", {})
    if j["_status"] == 202:
        return {"email": email, "status": "pending", "note": "Hunter is still checking. Try again in a minute", "at": time.time()}
    keys = ("status", "result", "score", "regexp", "gibberish", "disposable", "webmail", "mx_records", "smtp_server",
            "smtp_check", "accept_all", "block")
    return {"email": email, **{k: d.get(k) for k in keys}, "sources": _sources(d.get("sources")), "at": time.time()}
