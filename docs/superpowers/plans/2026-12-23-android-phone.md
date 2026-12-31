# Android phone access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open GHOSTGRID from the owner's Android phone, privately, with the PC doing the work.

**Architecture:** One uvicorn server listens on two loopback sockets: 7077 (PC) and 7079 (phone). `phone.py` owns pairing and the phone rules; `server.py`'s middleware calls it for requests that arrived on 7079. `tailscale serve` forwards HTTPS from the tailnet to 7079.

**Tech Stack:** FastAPI, vanilla JS, web app manifest + service worker, systemd user unit, Tailscale.

**Spec:** docs/superpowers/specs/2026-12-23-android-phone-design.md

## Global Constraints

- Both sockets bind 127.0.0.1 only. "Phone" is decided by socket port, never by headers.
- PIN: 8 digits, 5 minutes, one use, dies after 5 wrong tries.
- Cookie: HttpOnly, Secure, SameSite=Strict; only its SHA-256 is stored.
- `phone_osint` setting is off by default.
- Desktop look and behaviour unchanged; keep the neon style.
- No commits without the owner asking (the working tree already holds their uncommitted Duel work).

## Review Focus

- Spoofed Host / X-Forwarded headers on 7079: still treated as a phone.
- Path tricks (`//api/settings`, `/api/../api/settings`, trailing slash): never bypass a block.
- Removed phone: refused on its very next request.
- Server restarted while the app is open on the phone: page reloads itself instead of showing "bad token".
- Port 7079 already taken: the PC app still starts.

---

### Task 1: Pairing and phone rules

**Files:** Create `phone.py`; Modify `server.py`; Test `tests/test_phone.py`

**Interfaces (produces):**
- `phone.PORT: int | None = 7079`
- `phone.Pairing(path)`: `new_pin() -> str`, `redeem(pin, name) -> str | None`, `check(cookie) -> bool`, `devices() -> list[dict]`, `remove(id) -> bool`
- `phone.gate(method, path, cookie, allow_osint) -> tuple[int, str] | None` (None = allowed)
- Routes: `GET/POST /pair`, `GET /manifest.webmanifest`, `GET /sw.js`, `GET /api/phone/status`, `POST /api/phone/pin`, `DELETE /api/phone/devices/{id}`

- [ ] Write `tests/test_phone.py` covering every Global Constraint and the first three Review Focus lines; run it, expect failure (no module `phone`).
- [ ] Implement; run all tests, expect pass.

### Task 2: Two sockets, autostart

**Files:** Modify `server.py` `main()`, `~/.local/bin/ghostgrid`; Create `~/.config/systemd/user/ghostgrid.service`

- [ ] `--phone-port` (default 7079, 0 = off). If the bind fails, print a warning, set `phone.PORT = None`, carry on.
- [ ] Launcher: if 7077 already answers, just open the browser. The service runs the launcher with `--no-browser`.
- [ ] Verify with a real server on spare ports, including a taken phone port.

### Task 3: Phone UI and PC controls

**Files:** Create `static/phone.js`, `static/phone.css`, `static/pair.html`; Modify `server.py` `index()`

- [ ] PC: a PHONE ACCESS box in SETTINGS (make PIN, address, paired phones, remove, `phone_osint` switch).
- [ ] Phone: `body.phone` styles, swipeable tabs, camera button, blocked controls hidden, service worker, reload on stale token.
- [ ] Verify in a phone-sized browser: pair, scan a photo, no sideways page scroll on any tab, no script errors; desktop view unchanged.
