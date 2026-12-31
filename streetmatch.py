"""Street-view matcher: rank candidate spots by how much their Mapillary street photos look like the target.

For every candidate (lat/lon) it pulls nearby Mapillary photos, embeds them and the target image(s) with the
StreetCLIP vision encoder that SCAN already uses, and scores the candidate by its best visual matches.
Thumbnails and embeddings are cached in ~/.cache/ghostgrid/mly so a re-run over the same area is fast.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from PIL import Image

CACHE = Path.home() / ".cache" / "ghostgrid" / "mly"
_emb_cache = {}          # mapillary id -> unit vector (list of float), kept for the life of the server
_emb_lock = threading.Lock()
MAX_CANDS, MAX_QUERY = 40, 8


def _thumb(im: dict):
    """Download (or read cached) thumbnail; returns a PIL image or None."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{im['id']}.jpg"
    try:
        if not f.exists():
            if not im.get("thumb"):
                return None
            r = requests.get(im["thumb"], timeout=25)
            r.raise_for_status()
            f.write_bytes(r.content)
        return Image.open(f).convert("RGB")
    except (requests.RequestException, OSError):
        f.unlink(missing_ok=True)
        return None


def _embed(images, get_streetclip, torch, batch=16):
    """Unit-length StreetCLIP image embeddings, shape (n, d), as a float32 CPU tensor."""
    m, p, dtype = get_streetclip()
    out = []
    for i in range(0, len(images), batch):
        inp = p(images=images[i:i + batch], return_tensors="pt")
        px = inp["pixel_values"].to(m.device, dtype)
        with torch.no_grad():
            e = m.get_image_features(pixel_values=px)
        if not isinstance(e, torch.Tensor):            # newer transformers return a model output
            e = e.image_embeds if getattr(e, "image_embeds", None) is not None else e.pooler_output
        out.append(torch.nn.functional.normalize(e.float(), dim=-1).cpu())
    return torch.cat(out) if out else torch.empty(0)


def run(query_images: list, candidates: list, radius_m: int, per: int, mapillary_near, get_streetclip, torch):
    """Generator of progress dicts; the last one has "result"."""
    cands = candidates[:MAX_CANDS]
    q = [im.convert("RGB") for im in query_images[:MAX_QUERY]]
    yield {"stage": "loading StreetCLIP + embedding target (first run loads the model: up to a few min)", "done": 0,
           "total": len(q)}
    qe = _embed(q, get_streetclip, torch)

    # 1. find street photos near each candidate (Mapillary API, parallel)
    yield {"stage": "finding street photos", "done": 0, "total": len(cands)}
    found = [None] * len(cands)

    def look(i):
        c = cands[i]
        try:
            return i, mapillary_near(float(c["lat"]), float(c["lon"]), radius_m, per), None
        except Exception as ex:  # noqa: BLE001 - reported per candidate
            return i, [], str(ex)[:160]

    errors = {}
    with ThreadPoolExecutor(6) as ex:
        for n, (i, ims, err) in enumerate(ex.map(look, range(len(cands))), 1):
            found[i] = ims
            if err:
                errors[i] = err
            if n % 4 == 0 or n == len(cands):
                yield {"stage": "finding street photos", "done": n, "total": len(cands)}

    # 2. download + embed every photo not embedded before
    allims = {im["id"]: im for ims in found for im in ims}
    todo = [im for iid, im in allims.items() if iid not in _emb_cache]
    yield {"stage": "embedding street photos", "done": 0, "total": len(todo)}
    with ThreadPoolExecutor(8) as ex:
        pics = list(ex.map(_thumb, todo))
    ok = [(im, pic) for im, pic in zip(todo, pics) if pic is not None]
    for i in range(0, len(ok), 32):
        chunk = ok[i:i + 32]
        embs = _embed([pic for _, pic in chunk], get_streetclip, torch)
        with _emb_lock:
            for (im, _), e in zip(chunk, embs):
                _emb_cache[im["id"]] = e
        yield {"stage": "embedding street photos", "done": min(i + 32, len(ok)), "total": len(todo)}

    # 3. score: for each street photo take its best similarity over the target frames;
    #    a candidate's score is the mean of its top-2 photos (one lucky photo counts less than two)
    res = []
    for i, c in enumerate(cands):
        ims = [im for im in found[i] if im["id"] in _emb_cache]
        if not ims:
            res.append({**c, "score": None, "photos": 0, "error": errors.get(i) or "no street photos nearby",
                        "best": []})
            continue
        ref = torch.stack([_emb_cache[im["id"]] for im in ims])
        sims = (ref @ qe.T).max(dim=1)                 # best target frame per photo
        vals = sims.values.tolist()
        order = sorted(range(len(ims)), key=lambda k: -vals[k])
        top = [vals[k] for k in order[:2]]
        best = [{**{k: ims[j][k] for k in ("id", "thumb", "url", "lat", "lon", "dist_m", "captured", "compass")},
                 "sim": round(vals[j], 4), "frame": int(sims.indices[j])} for j in order[:3]]
        res.append({**c, "score": round(sum(top) / len(top), 4), "photos": len(ims), "best": best})
    scored = [r for r in res if r["score"] is not None]
    if scored:   # 0-100 relative to this run, so the UI can show a bar
        lo, hi = min(r["score"] for r in scored), max(r["score"] for r in scored)
        for r in scored:
            r["rel"] = round(100 * (r["score"] - lo) / (hi - lo)) if hi > lo else 100
    res.sort(key=lambda r: -(r["score"] if r["score"] is not None else -9))
    spread = (max(r["score"] for r in scored) - min(r["score"] for r in scored)) if len(scored) > 1 else 0
    yield {"stage": "done", "result": {"candidates": res, "radius_m": radius_m, "frames": len(q),
                                       "photos": len(allims), "spread": round(spread, 4),
                                       # CLIP image-image similarities of street scenes bunch up: a gap under
                                       # 2 points is noise, 2-6 is a weak lead, 6+ is worth acting on
                                       "decisive": spread >= 0.02,
                                       "strength": "clear" if spread >= 0.06 else "weak" if spread >= 0.02 else "tie"}}
