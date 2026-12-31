"""Phone access: pairing by PIN, and the rules for what a paired phone may do.

Phones never reach the PC's own port. They come in on a second loopback port (PORT) that `tailscale serve` forwards to,
so "is this a phone?" is answered by the socket the request arrived on, not by anything the request says about itself.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

PORT = 7079            # set to None by server.main() when the phone listener is off
COOKIE = "gg_phone"
COOKIE_DAYS = 365
PIN_SECONDS = 300
PIN_TRIES = 5

OPEN = {"/pair", "/manifest.webmanifest", "/sw.js"}
OPEN_PREFIX = "/static/phone/"      # icons only
# Always refused on a phone: they change the PC, hold secrets, or only make sense at the PC.
BLOCKED = ("/hook", "/api/phone", "/api/settings/reset", "/api/cases/open-folder", "/api/insta/open", "/api/insta/install")
READ_ONLY = ("/api/settings", "/api/keys")
OSINT = ("/api/osint", "/api/ghunt")


def _under(path: str, roots) -> bool:
    return any(path == r or path.startswith(r + "/") for r in roots)


def is_phone(scope) -> bool:
    srv = scope.get("server")
    return bool(PORT) and bool(srv) and srv[1] == PORT


def gate(method: str, path: str, cookie: str, allow_osint: bool):
    """None if a phone may make this request, else (status, reason)."""
    if path in OPEN or (path.startswith(OPEN_PREFIX) and ".." not in path):
        return None
    if not pairing.check(cookie):
        return 401, "This phone is not paired."
    if path != re.sub(r"/{2,}", "/", path) or "/.." in path or "/./" in path:
        return 403, "Bad path."
    if _under(path, BLOCKED) or (_under(path, READ_ONLY) and method not in ("GET", "HEAD")):
        return 403, "Only available on the PC."
    if _under(path, OSINT) and not allow_osint:
        return 403, "OSINT tools are off for phones. Turn them on at the PC: SETTINGS → PHONE ACCESS."
    return None


class Pairing:
    """Paired phones, kept in a small owner-only JSON file. The PIN lives in memory only."""

    def __init__(self, path):
        self.path = Path(path)
        self._pin, self._until, self._tries = None, 0.0, 0
        self._lock = threading.Lock()

    def _load(self) -> list:
        try:
            d = json.loads(self.path.read_text())
            return [x for x in d if isinstance(x, dict) and x.get("hash") and x.get("id")] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, devs: list):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(devs, f, indent=1)
        os.replace(tmp, self.path)

    def new_pin(self) -> str:
        with self._lock:
            self._pin = f"{secrets.randbelow(10 ** 8):08d}"
            self._until, self._tries = time.monotonic() + PIN_SECONDS, 0
            return self._pin

    def redeem(self, pin: str, name: str):
        """The cookie for a newly paired phone, or None if the PIN is wrong, used or expired."""
        with self._lock:
            if self._pin is None or time.monotonic() > self._until:
                self._pin = None
                return None
            if not hmac.compare_digest(str(pin).encode(), self._pin.encode()):
                self._tries += 1
                if self._tries >= PIN_TRIES:
                    self._pin = None
                return None
            self._pin = None
            cookie = secrets.token_urlsafe(32)
            name = re.sub(r"[^\w .\-]", "", str(name)).strip()[:40] or "Phone"
            self._save(self._load() + [{"id": secrets.token_hex(4), "name": name, "hash": _hash(cookie),
                                        "paired": time.strftime("%Y-%m-%d %H:%M")}])
            return cookie

    def check(self, cookie) -> bool:
        if not cookie:
            return False
        h = _hash(cookie)
        return any([hmac.compare_digest(h, str(d["hash"])) for d in self._load()])

    def devices(self) -> list:
        return [{k: d.get(k) for k in ("id", "name", "paired")} for d in self._load()]

    def remove(self, dev_id: str) -> bool:
        with self._lock:
            devs = self._load()
            keep = [d for d in devs if d["id"] != dev_id]
            if len(keep) == len(devs):
                return False
            self._save(keep)
            return True


def _hash(cookie: str) -> str:
    return hashlib.sha256(str(cookie).encode()).hexdigest()


pairing = Pairing(Path.home() / ".config/ghostgrid/phones.json")


def tailscale() -> dict:
    """What the PHONE ACCESS box needs to know: installed, signed in, and the address to open on the phone."""
    out = {"installed": bool(shutil.which("tailscale")), "online": False, "url": None, "serving": False}
    if not out["installed"]:
        return out
    try:
        st = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=4).stdout)
        out["online"] = st.get("BackendState") == "Running"
        name = (st.get("Self") or {}).get("DNSName", "").rstrip(".")
        out["url"] = f"https://{name}/" if name else None
        sv = subprocess.run(["tailscale", "serve", "status", "--json"], capture_output=True, text=True, timeout=4).stdout
        out["serving"] = f"127.0.0.1:{PORT}" in sv
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return out


MANIFEST = {
    "name": "GHOSTGRID", "short_name": "GHOSTGRID", "description": "Geolocation terminal", "id": "/", "start_url": "/", "scope": "/",
    "display": "standalone", "background_color": "#05060a", "theme_color": "#05060a",
    "icons": [{"src": f"/static/phone/icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png", "purpose": p}
              for s, p in ((192, "any"), (512, "any"), (512, "maskable"))],
}
# Needs the PC for everything, so nothing is cached: the worker only shows a clear message when the PC can't be reached.
SW = """const OFF = `<!DOCTYPE html><meta name="viewport" content="width=device-width"><title>GHOSTGRID</title>
<body style="background:#05060a;color:#00f0ff;font:16px monospace;display:grid;place-content:center;height:90vh;text-align:center;padding:20px">
<h2>PC OFFLINE</h2><p style="color:#9ab">Can't reach your PC. Check that Tailscale is on, and that the PC is on and logged in.</p>
<p><a href="/" style="color:#ff2bd6">[ TRY AGAIN ]</a></p></body>`;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => { if (e.request.mode === "navigate")
  e.respondWith(fetch(e.request).catch(() => new Response(OFF, { headers: { "Content-Type": "text/html" } }))); });
"""
