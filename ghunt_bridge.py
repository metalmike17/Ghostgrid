"""GHunt (github.com/mxrch/GHunt, AGPL-3.0) bridge: investigate a Google account from an email address.

GHunt runs as its own CLI (installed with `uv tool install ghunt` from the OSINT tab), so its licence stays
separate from GHOSTGRID's code. It needs a logged-in Google session: the user pastes the base64 blob from
the GHunt Companion browser extension, and we feed it to `ghunt login` (choice 2) on stdin. GHunt then stores a
master token in ~/.malfrats/ghunt/creds.m. Tokens never go to the UI: every line of GHunt output is masked.
"""
import base64
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

CREDS = Path.home() / ".malfrats" / "ghunt" / "creds.m"
_TOKEN_RX = re.compile(r"(oauth2_4/|aas_et/|ya29\.|1//)[A-Za-z0-9._\-/+=]{6,}")
EMAIL_RX = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}\.[A-Za-z]{2,}$")


def mask(text: str) -> str:
    """Hide Google OAuth / master / access / refresh tokens."""
    return _TOKEN_RX.sub(lambda m: m.group(1) + "•••• [hidden]", text)


def status(bin_path: Path) -> dict:
    return {"installed": bin_path.exists(), "logged_in": CREDS.is_file(),
            "creds_path": str(CREDS).replace(str(Path.home()), "~")}


def login(bin_path: Path, blob: str) -> dict:
    blob = (blob or "").strip().strip('"')
    try:
        data = json.loads(base64.b64decode(blob, validate=False))
        ok = isinstance(data, dict) and str(data.get("oauth_token", "")).startswith("oauth2_4/")
    except (ValueError, TypeError):
        ok = False
    if not ok:
        raise ValueError("that isn't a GHunt Companion code: in the extension choose 'Copy base64' and paste it here")
    # wipe any old session first so `ghunt login` goes straight to the choice dialog
    subprocess.run([str(bin_path), "login", "--clean"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    r = subprocess.run([str(bin_path), "login"], input=f"2\n{blob}\n", capture_output=True, text=True, timeout=120,
                       env={**os.environ, "NO_COLOR": "1", "PYTHONUNBUFFERED": "1"})
    out = mask(r.stdout + r.stderr)
    name = re.search(r"^Name : (.+)$", out, re.M)
    mail = re.search(r"^Email : (.+)$", out, re.M)
    ok = CREDS.is_file() and "Creds have been saved" in out
    hint = ""
    if not ok:
        if "may be expired" in out or "AndroidMasterAuth" in out:
            hint = ("Google rejected the code. Companion codes expire within minutes: open the extension again, "
                    "copy a fresh code and paste it straight away.")
        elif "blocked" in out.lower():
            hint = "Google is blocking requests from your IP for now. Try again later."
        else:
            hint = "GHunt couldn't log in. The details are below."
    return {"ok": ok, "hint": hint, "log": out[-4000:],
            "account": {"name": name.group(1).strip() if name else "", "email": mail.group(1).strip() if mail else ""}}


def logout(bin_path: Path) -> dict:
    r = subprocess.run([str(bin_path), "login", "--clean"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return {"ok": not CREDS.is_file(), "log": mask(r.stdout + r.stderr)[-1000:]}


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def summarize(j: dict) -> dict:
    """Pull the useful bits out of GHunt's email JSON (its layout is a dump of internal objects)."""
    out = {"person_id": "", "names": [], "photos": [], "covers": [], "emails": [], "last_edit": "", "places": [],
           "calendar": None, "services": []}
    for key, cont in j.items():
        if not isinstance(cont, dict):
            continue
        prof = cont.get("profile") or {}
        out["person_id"] = out["person_id"] or prof.get("personId", "")
        for n in (prof.get("names") or {}).values():
            if isinstance(n, dict) and n.get("fullname") and n["fullname"] not in out["names"]:
                out["names"].append(n["fullname"])
        for p in (prof.get("profilePhotos") or {}).values():
            if isinstance(p, dict) and p.get("url") and not p.get("isDefault"):
                out["photos"].append(p["url"])
        for p in (prof.get("coverPhotos") or {}).values():
            if isinstance(p, dict) and p.get("url") and not p.get("isDefault"):
                out["covers"].append(p["url"])
        for e in (prof.get("emails") or {}).values():
            if isinstance(e, dict) and e.get("value") and e["value"] not in out["emails"]:
                out["emails"].append(e["value"])
        meta = prof.get("sourceIds") or {}
        for v in meta.values() if isinstance(meta, dict) else []:
            if isinstance(v, dict) and v.get("lastUpdated"):
                out["last_edit"] = max(out["last_edit"], str(v["lastUpdated"]))
        apps = (prof.get("inAppReachability") or {})
        for v in apps.values() if isinstance(apps, dict) else []:
            if isinstance(v, dict):
                out["services"] += [a for a in v.get("apps", []) if a not in out["services"]]
        maps = cont.get("maps") or {}
        for kind in ("reviews", "photos"):
            for it in maps.get(kind) or []:
                loc = (it or {}).get("location") or {}
                pos = loc.get("position") or {}
                lat, lon = pos.get("latitude"), pos.get("longitude")
                if lat in (None, 0, 0.0) and lon in (None, 0, 0.0):
                    continue
                out["places"].append({"kind": kind[:-1], "name": loc.get("name", ""), "address": loc.get("address", ""),
                                      "lat": lat, "lon": lon, "date": str(it.get("date") or ""),
                                      "rating": it.get("rating"), "comment": (it.get("comment") or "")[:300],
                                      "url": it.get("url", ""), "types": loc.get("types") or []})
        cal = cont.get("calendar")
        if cal:
            ev = (cal.get("events") or {}).get("items") or []
            out["calendar"] = {"events": len(ev), "summary": (cal.get("details") or {}).get("summary", "")}
    out["places"].sort(key=lambda p: p["date"], reverse=True)
    return out


def email_cmd(bin_path: Path, email: str):
    """(argv, json_path) for an email lookup."""
    email = email.strip()
    if not EMAIL_RX.match(email):
        raise ValueError("enter one email address")
    tmp = Path(tempfile.mkstemp(prefix="ghunt_", suffix=".json")[1])
    return [str(bin_path), "email", email, "--json", str(tmp)], tmp
