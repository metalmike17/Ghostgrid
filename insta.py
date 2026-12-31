"""GHOSTGRID Instagram module: preview a profile's posts as a gallery, then download only the ones you pick.

Uses the instaloader library. Login is never handled here: the user creates a session once in a terminal with
`instaloader --login NAME` (password typed there), and this module only loads that saved session file.
"""
import os
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse

import requests

ALLOWED_CDN = (".cdninstagram.com", ".fbcdn.net")
_lock = threading.RLock()
_cancel = threading.Event()   # set by the STOP button


class Stopped(Exception):
    """Raised inside instaloader's waits when the user presses STOP."""


def stop():
    _cancel.set()


def _wait(secs: float):
    if _cancel.wait(secs):
        raise Stopped()
_state = {"L": None, "session": None, "iters": {}}
_thumbs: "OrderedDict[str, tuple]" = OrderedDict()


def available() -> bool:
    try:
        import instaloader  # noqa: F401
        return True
    except ImportError:
        return False


def session_dir() -> Path:
    from instaloader.instaloader import get_default_session_filename
    return Path(get_default_session_filename("x")).parent


def sessions() -> list:
    d = session_dir()
    return sorted(p.name[len("session-"):] for p in d.glob("session-*")) if d.exists() else []


def loader(session: str = None, fresh: bool = False):
    import instaloader
    with _lock:
        if fresh or _state["L"] is None or _state["session"] != session:
            from instaloader.instaloadercontext import RateController
            import random

            class StoppableRC(RateController):
                def sleep(self, secs):           # rate-limit waits (can be minutes) → interruptible
                    _wait(secs)

            L = instaloader.Instaloader(quiet=True, max_connection_attempts=2, request_timeout=30,
                                        download_video_thumbnails=False, compress_json=False,
                                        filename_pattern="{date_utc}_UTC_{shortcode}",
                                        rate_controller=lambda ctx: StoppableRC(ctx))
            # the short random pause before every request → interruptible too
            L.context.do_sleep = lambda: _wait(min(random.expovariate(0.6), 15.0)) if L.context.sleep else None
            if session:
                L.load_session_from_file(session)
            _state.update(L=L, session=session, iters={})
        return _state["L"]


def _err(e: Exception) -> str:
    import instaloader.exceptions as ex
    msg = str(e) or type(e).__name__
    if isinstance(e, ex.ProfileNotExistsException):
        return "profile not found"
    if isinstance(e, ex.LoginRequiredException) or "login" in msg.lower() or "401" in msg:
        return ("Instagram wants a login for this. Create a session in a terminal: "
                f"{os.path.join(os.path.dirname(sys.executable), 'instaloader')} --login YOUR_USERNAME, then pick it under SESSION. "
                f"({msg[:160]})")
    if "429" in msg or "wait a few minutes" in msg.lower():
        return f"Instagram is rate-limiting you. Wait several minutes and load fewer posts at a time. ({msg[:160]})"
    return msg[:300]


def _post_brief(p) -> dict:
    return {"shortcode": p.shortcode, "date": p.date_utc.isoformat(timespec="minutes"), "likes": p.likes,
            "comments": p.comments, "is_video": p.is_video, "typename": p.typename,
            "carousel": p.typename == "GraphSidecar", "caption": (p.caption or "")[:280], "thumb": p.url,
            "pinned": bool(getattr(p, "is_pinned", False))}


def profile(target: str, limit: int, session: str = None, more: bool = False) -> dict:
    from instaloader import Profile
    target = target.strip().lstrip("@").split("/")[-1] or target
    stopped = False
    with _lock:
        _cancel.clear()
        L = loader(session)
        it_state = _state["iters"].get(target)
        try:
            if not more or not it_state:
                prof = Profile.from_username(L.context, target)
                it_state = {"profile": prof, "it": iter(prof.get_posts()), "done": False}
                _state["iters"][target] = it_state
            prof = it_state["profile"]
            posts = []
            if not (prof.is_private and not prof.followed_by_viewer):
                while len(posts) < limit and not it_state["done"]:
                    if _cancel.is_set():
                        stopped = True
                        break
                    try:
                        posts.append(_post_brief(next(it_state["it"])))
                    except StopIteration:
                        it_state["done"] = True
                    except Stopped:
                        stopped = True
                        break
        except Stopped:
            return {"error": "stopped before the profile finished loading"}
        except Exception as e:
            return {"error": _err(e)}
    def safe(attr, default=None):  # some fields need a login; skip them instead of failing
        try:
            return getattr(prof, attr)
        except Exception:
            return default

    info = {"username": prof.username, "full_name": safe("full_name", ""), "bio": safe("biography", ""),
            "followers": safe("followers"), "following": safe("followees"), "posts": safe("mediacount"),
            "private": safe("is_private", False), "verified": safe("is_verified", False), "pic": safe("profile_pic_url"),
            "external_url": safe("external_url"), "viewer_follows": bool(safe("followed_by_viewer", False)) if session else False}
    return {"profile": info, "posts": posts, "has_more": not it_state["done"], "stopped": stopped,
            "locked": prof.is_private and not prof.followed_by_viewer}


def post_detail(shortcode: str, session: str = None) -> dict:
    from instaloader import Post
    with _lock:
        L = loader(session)
        try:
            p = Post.from_shortcode(L.context, shortcode)
            items = []
            if p.typename == "GraphSidecar":
                for n in p.get_sidecar_nodes():
                    items.append({"url": n.display_url, "is_video": n.is_video, "video_url": n.video_url if n.is_video else None})
            else:
                items.append({"url": p.url, "is_video": p.is_video, "video_url": p.video_url if p.is_video else None})
            return {"shortcode": p.shortcode, "date": p.date_utc.isoformat(timespec="minutes"), "caption": p.caption or "",
                    "likes": p.likes, "comments": p.comments, "items": items, "owner": p.owner_username,
                    "url": f"https://www.instagram.com/p/{p.shortcode}/"}
        except Exception as e:
            return {"error": _err(e)}


def thumb(url: str):
    """Fetch an Instagram CDN image for the gallery (the browser can't load it cross-origin). CDN hosts only."""
    host = (urlparse(url).hostname or "").lower()
    if urlparse(url).scheme != "https" or not host.endswith(ALLOWED_CDN):
        raise ValueError("not an Instagram CDN URL")
    if url in _thumbs:
        _thumbs.move_to_end(url)
        return _thumbs[url]
    r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    out = (r.content, r.headers.get("content-type", "image/jpeg"))
    if len(r.content) > 3 * 1024 * 1024:
        return out   # don't keep videos/large files in memory
    _thumbs[url] = out
    while len(_thumbs) > 400:
        _thumbs.popitem(last=False)
    return out


def downloaded(base: Path, target: str) -> list:
    d = base / target
    if not d.exists():
        return []
    import re
    out = set()
    for f in d.iterdir():
        if "_UTC_" in f.name:
            rest = f.name.split("_UTC_", 1)[1].split(".")[0]   # shortcode, maybe + "_<n>" for album items
            out.add(rest)
            out.add(re.sub(r"_\d{1,2}$", "", rest))
    return sorted(out)


def download(base: Path, target: str, shortcodes: list, videos: bool, metadata: bool, session: str = None):
    """Generator yielding progress lines."""
    from instaloader import Post
    out = base / target
    out.mkdir(parents=True, exist_ok=True)
    with _lock:
        _cancel.clear()
        L = loader(session)
        L.download_videos = videos
        L.download_video_thumbnails = not videos   # videos off → still keep the cover image
        L.save_metadata = metadata
        L.dirname_pattern = str(base / "{target}")
        ok = 0
        yield f"saving to {out}\n"
        for i, sc in enumerate(shortcodes, 1):
            if _cancel.is_set():
                yield f"\n■ stopped: {ok}/{len(shortcodes)} posts saved before stopping → {out}\n"
                return
            try:
                p = Post.from_shortcode(L.context, sc)
                L.download_post(p, target=target)
                ok += 1
                yield f"[{i}/{len(shortcodes)}] ✓ {sc} ({p.date_utc:%Y-%m-%d})\n"
            except Stopped:
                yield f"\n■ stopped: {ok}/{len(shortcodes)} posts saved before stopping → {out}\n"
                return
            except Exception as e:
                yield f"[{i}/{len(shortcodes)}] ✗ {sc}: {_err(e)}\n"
        yield f"\ndone: {ok}/{len(shortcodes)} posts saved → {out}\n"
