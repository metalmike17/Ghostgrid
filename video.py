"""GHOSTGRID video support: sample a video, score frames for sharpness and difference, keep full-res candidates on
disk so the user can pick which ones go into batch mode. Also reads container metadata (GPS, recording time)."""
import base64
import json
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(tempfile.gettempdir()) / "ghostgrid_video"
MAX_AGE_S = 3 * 3600
_jobs: dict = {}


def cleanup():
    """Remove extracted frames from old sessions."""
    ROOT.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for d in ROOT.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > MAX_AGE_S:
                shutil.rmtree(d, ignore_errors=True)
                _jobs.pop(d.name, None)
        except OSError:
            pass


def new_job() -> tuple:
    cleanup()
    vid = uuid.uuid4().hex[:16]
    d = ROOT / vid
    d.mkdir(parents=True)
    _jobs[vid] = d
    return vid, d


def frame_path(vid: str, i: int):
    if not re.fullmatch(r"[0-9a-f]{16}", vid or ""):
        return None
    p = ROOT / vid / f"f{int(i):04d}.jpg"
    return p if p.exists() else None


# ------------------------------------------------------------------ metadata
def _iso6709(s: str):
    m = re.match(r"\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", s or "")
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def probe(path: str) -> dict:
    try:
        out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
                             capture_output=True, text=True, timeout=60).stdout
        info = json.loads(out or "{}")
    except Exception:
        info = {}
    fmt = info.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    for k, v in (vstream.get("tags") or {}).items():
        tags.setdefault(k.lower(), v)
    gps = None
    for key in ("com.apple.quicktime.location.iso6709", "location", "location-eng"):
        if key in tags:
            gps = _iso6709(tags[key])
            if gps:
                break
    meta = {
        "duration": float(fmt.get("duration") or 0),
        "width": vstream.get("width"), "height": vstream.get("height"), "codec": vstream.get("codec_name"),
        "fps": None, "size_mb": round(int(fmt.get("size") or 0) / 1e6, 1),
        "created": ((tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or "").split(";")[0].strip() or None),
        "make": tags.get("com.apple.quicktime.make") or tags.get("make"),
        "model": tags.get("com.apple.quicktime.model") or tags.get("model"),
        "software": tags.get("com.apple.quicktime.software") or tags.get("encoder"),
        "gps": {"lat": gps[0], "lon": gps[1]} if gps else None,
    }
    try:
        n, d = (vstream.get("avg_frame_rate") or "0/1").split("/")
        meta["fps"] = round(float(n) / float(d), 2) if float(d) else None
    except Exception:
        pass
    return meta


# ------------------------------------------------------------------ frames
def _dhash(gray_small) -> int:
    import cv2
    s = cv2.resize(gray_small, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (s[:, 1:] > s[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def analyze(path: str, out_dir: Path, n_candidates: int = 48) -> list:
    """Sample n positions across the video; at each, read a few consecutive frames and keep the sharpest."""
    import cv2

    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError("could not open video (unsupported codec?)")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    dur = total / fps if total else 0
    if dur <= 0:
        raise RuntimeError("video has no readable frames")
    n = max(4, min(n_candidates, int(dur * 2) + 1))
    cands = []
    for k in range(n):
        t = (k + 0.5) * dur / n
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        best = None
        for _ in range(4):                       # pick the sharpest of a few neighbouring frames (motion blur)
            pos = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            ok, frame = cap.read()
            if not ok:
                break
            h, w = frame.shape[:2]
            sc = 640 / max(w, h)
            small = cv2.resize(frame, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA) if sc < 1 else frame
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            if best is None or sharp > best[0]:
                best = (sharp, frame, gray, small, pos)
        if best is None:
            continue
        sharp, frame, gray, small, pos = best
        i = len(cands)
        cv2.imwrite(str(out_dir / f"f{i:04d}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 93])
        th = cv2.resize(small, (320, int(320 * small.shape[0] / small.shape[1])), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", th, [cv2.IMWRITE_JPEG_QUALITY, 78])
        cands.append({"i": i, "t": round(pos, 2), "sharp": round(sharp, 1), "bright": round(float(gray.mean()), 1),
                      "hash": format(_dhash(gray), "016x"), "w": frame.shape[1], "h": frame.shape[0],
                      "thumb": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()})
    cap.release()
    if not cands:
        raise RuntimeError("no frames could be decoded")
    return cands
