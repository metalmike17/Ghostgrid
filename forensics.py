"""Image forensics: is this photo edited, cloned or AI-generated?

All local. Signals, strongest first:
  provenance   generator / editor traces in the file (C2PA manifests, IPTC "trainedAlgorithmicMedia",
               Stable Diffusion prompt chunks, Photoshop/GIMP history, ...). These are near-certain when present.
  copy-move    regions duplicated inside the image (ORB keypoints matched against themselves, grouped by offset)
  ELA          error-level analysis: re-save at a known JPEG quality and amplify the difference; pasted or
               retouched areas often stand out from the rest. Visual aid, needs a human eye.
  JPEG         estimated quality from the quantization tables; a re-saved / edited file often has a different
               table than the camera's
  AI detector  optional SigLIP classifier (Ateeqq/ai-vs-human-image-detector, ~370 MB, loaded on demand).
               A weak signal: it errs on heavily compressed, filtered or screenshotted images.
No finding means "nothing detected", not "authentic".
"""
import base64
import io
import re
import threading

import numpy as np
from PIL import Image, ImageChops, ImageOps

AI_MODEL = "Ateeqq/ai-vs-human-image-detector"
_ai = {}
_ai_lock = threading.Lock()

# byte patterns found in files written by generators / editors (searched in the raw file)
TRACES = [
    (rb"c2pa", "C2PA content-credentials manifest present (records how the file was made; check it with a C2PA viewer)", "info"),
    (rb"trainedAlgorithmicMedia", "IPTC DigitalSourceType = trainedAlgorithmicMedia: the file declares itself AI-generated", "high"),
    (rb"compositeWithTrainedAlgorithmicMedia", "IPTC DigitalSourceType: composite with AI-generated content", "high"),
    (rb"algorithmicMedia", "IPTC DigitalSourceType = algorithmicMedia (computer-generated)", "high"),
    (rb"Steps: \d+, Sampler:", "Stable Diffusion generation parameters embedded (prompt / sampler / seed)", "high"),
    (rb"\"prompt\"\s*:\s*\{", "ComfyUI workflow embedded (AI generation graph)", "high"),
    (rb"Midjourney", "mentions Midjourney", "high"),
    (rb"DALL[\-\xc2\xb7 ]?E", "mentions DALL-E", "high"),
    (rb"Adobe Firefly", "mentions Adobe Firefly (generative fill / AI)", "high"),
    (rb"OpenAI", "mentions OpenAI", "medium"),
    (rb"Google AI|Imagen|Gemini", "mentions a Google generative model", "medium"),
    (rb"NovelAI", "mentions NovelAI", "high"),
    (rb"(?i)stable[\-_ ]diffusion", "mentions Stable Diffusion", "high"),
    (rb"Adobe Photoshop", "edited / saved by Adobe Photoshop", "medium"),
    (rb"GIMP", "edited / saved by GIMP", "medium"),
    (rb"Lightroom", "processed in Lightroom", "low"),
    (rb"Snapseed|PicsArt|Facetune|Meitu|Canva", "touched by a mobile editing app", "medium"),
    (rb"photoshop:History|stEvt:action", "XMP edit history present", "medium"),
]


def _data_url(img: Image.Image, fmt="JPEG", q=88) -> str:
    buf = io.BytesIO()
    img.save(buf, fmt, **({"quality": q} if fmt == "JPEG" else {}))
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(buf.getvalue()).decode()


def _fit(img: Image.Image, side=1600) -> Image.Image:
    img = img.copy()
    img.thumbnail((side, side))
    return img


# ------------------------------------------------------------------ provenance
def provenance(raw: bytes, meta: dict) -> list:
    out, seen = [], set()
    head = raw[:4_000_000]
    for pat, msg, sev in TRACES:
        if re.search(pat, head) and msg not in seen:
            seen.add(msg)
            out.append({"signal": "provenance", "severity": sev, "msg": msg})
    sw = " ".join(str(meta.get(k, "")) for k in ("Software", "CreatorTool", "ProcessingSoftware", "HistorySoftwareAgent"))
    if sw.strip():
        out.append({"signal": "provenance", "severity": "info", "msg": f"software tag: {sw.strip()[:120]}"})
    cam = meta.get("Make") or meta.get("Model")
    if not cam and not meta.get("DateTimeOriginal"):
        out.append({"signal": "provenance", "severity": "low",
                    "msg": "no camera make/model or capture time: stripped by a platform (Instagram, WhatsApp…), a screenshot, an editor, or a generator"})
    return out


# ------------------------------------------------------------------ JPEG quality
_STD_LUMA = np.array([16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56,
                      14, 17, 22, 29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
                      49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99], dtype=float)


def jpeg_quality(img: Image.Image):
    q = getattr(img, "quantization", None)
    if not q or 0 not in q:
        return None
    t = np.array(q[0], dtype=float)
    if t.size != 64:
        return None
    # IJG scaling: S = 5000/Q (Q<50) or 200-2Q; table = (std*S+50)/100. Invert with the mean ratio.
    s = float(t.sum() * 100 / _STD_LUMA.sum())          # order-independent (zigzag vs natural)
    qual = 5000 / s if s > 100 else (200 - s) / 2
    return max(1, min(100, round(qual)))


# ------------------------------------------------------------------ ELA
def ela(img: Image.Image, quality=90, scale=None):
    img = _fit(img.convert("RGB"))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    resaved = Image.open(io.BytesIO(buf.getvalue()))
    diff = ImageChops.difference(img, resaved)
    arr = np.asarray(diff, dtype=float).max(axis=2)
    p99 = float(np.percentile(arr, 99.5)) or 1.0
    k = scale or (255.0 / p99)
    vis = Image.fromarray(np.clip(np.asarray(diff, dtype=float) * k, 0, 255).astype(np.uint8))
    # how uneven is the error across the frame? (8x8 grid of block means; edited areas make outliers)
    h, w = arr.shape
    gh, gw = max(1, h // 8), max(1, w // 8)
    blocks = np.array([[arr[y:y + gh, x:x + gw].mean() for x in range(0, gw * 8, gw)] for y in range(0, gh * 8, gh)])
    med = float(np.median(blocks)) or 1e-6
    hot = int((blocks > 3 * med + 2).sum())
    return {"image": _data_url(vis), "mean": round(float(arr.mean()), 2), "p99": round(p99, 1), "hot_blocks": hot}


# ------------------------------------------------------------------ copy-move
def copy_move(img: Image.Image):
    import cv2
    small = _fit(img.convert("RGB"), 1400)
    rgb = np.asarray(small)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    orb = cv2.ORB_create(nfeatures=6000, fastThreshold=10)
    kps, des = orb.detectAndCompute(gray, None)
    res = {"keypoints": len(kps), "clusters": [], "image": None}
    if des is None or len(kps) < 20:
        return res
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)
    knn = bf.knnMatch(des, des, k=3)                      # first match is the point itself
    pairs = []
    min_shift = max(30, 0.04 * max(gray.shape))
    for ms in knn:
        if len(ms) < 3:
            continue
        a, b = ms[1], ms[2]
        if a.distance < 40 and a.distance < 0.75 * b.distance:
            p, q = np.array(kps[a.queryIdx].pt), np.array(kps[a.trainIdx].pt)
            if np.linalg.norm(p - q) > min_shift:
                pairs.append((p, q) if p[0] <= q[0] else (q, p))
    # genuine copy-move = many pairs sharing (almost) the same offset vector
    groups = {}
    for p, q in pairs:
        d = q - p
        key = (round(d[0] / 12), round(d[1] / 12))
        groups.setdefault(key, []).append((p, q))
    found = []
    for key, g in groups.items():
        # merge with neighbouring bins
        if len(g) < 8:
            continue
        uniq = {(round(p[0]), round(p[1])) for p, _ in g}
        if len(uniq) < 8:
            continue
        src = np.array([p for p, _ in g])
        spread = float(np.ptp(src[:, 0]) + np.ptp(src[:, 1]))
        if spread < 20:          # all from one tiny spot: repetitive texture, not a pasted region
            continue
        found.append({"pairs": len(g), "offset": [int(key[0] * 12), int(key[1] * 12)], "g": g})
    found.sort(key=lambda f: -f["pairs"])
    found = found[:4]
    if found:
        vis = rgb.copy()
        cols = [(255, 43, 214), (0, 240, 255), (255, 230, 0), (57, 255, 20)]
        for f, c in zip(found, cols):
            for p, q in f["g"][:150]:
                cv2.line(vis, tuple(map(int, p)), tuple(map(int, q)), c, 1, cv2.LINE_AA)
                cv2.circle(vis, tuple(map(int, p)), 3, c, -1)
                cv2.circle(vis, tuple(map(int, q)), 3, c, 1)
        res["image"] = _data_url(Image.fromarray(vis))
    res["clusters"] = [{k: v for k, v in f.items() if k != "g"} for f in found]
    return res


# ------------------------------------------------------------------ AI detector
def ai_model_cached() -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
        p = try_to_load_from_cache(AI_MODEL, "model.safetensors")
        return isinstance(p, str)
    except Exception:
        return False


def ai_detect(img: Image.Image, device: str, fp16: bool, torch):
    with _ai_lock:
        key = (device, fp16)
        if _ai.get("key") != key:
            from transformers import AutoImageProcessor, AutoModelForImageClassification
            dtype = torch.float16 if (fp16 and device == "cuda") else torch.float32
            m = AutoModelForImageClassification.from_pretrained(AI_MODEL, torch_dtype=dtype).to(device).eval()
            _ai.update(key=key, m=m, p=AutoImageProcessor.from_pretrained(AI_MODEL), dtype=dtype)
        m, p, dtype = _ai["m"], _ai["p"], _ai["dtype"]
    inp = p(images=img.convert("RGB"), return_tensors="pt")
    px = inp["pixel_values"].to(m.device, dtype)
    with torch.no_grad():
        probs = m(pixel_values=px).logits.float().softmax(-1)[0].cpu().tolist()
    labels = m.config.id2label
    out = {labels[i]: round(v, 4) for i, v in enumerate(probs)}
    ai = out.get("ai", next((v for k, v in out.items() if "ai" in k.lower() or "fake" in k.lower()), 0.0))
    return {"model": AI_MODEL, "ai_prob": ai, "labels": out}


def unload_ai():
    with _ai_lock:
        _ai.clear()


# ------------------------------------------------------------------ run all
def analyze(path: str, meta: dict, ai: bool = False, device: str = "cpu", fp16: bool = True, torch=None) -> dict:
    raw = open(path, "rb").read()
    img = Image.open(io.BytesIO(raw))
    fmt = img.format
    img = ImageOps.exif_transpose(img)
    findings = provenance(raw, meta)
    q = jpeg_quality(Image.open(io.BytesIO(raw))) if fmt in ("JPEG", "MPO") else None
    if q is not None:
        if q >= 98:
            findings.append({"signal": "jpeg", "severity": "low", "msg": f"saved at very high quality (~{q}): typical of editors/exports rather than phone cameras or social media"})
        elif q < 80:
            findings.append({"signal": "jpeg", "severity": "info", "msg": f"low JPEG quality (~{q}): recompressed by a platform; ELA and noise clues are weaker"})
    e = ela(img) if fmt in ("JPEG", "MPO", "PNG", "WEBP", "TIFF", "BMP") else None
    if e and e["hot_blocks"] >= 2:
        findings.append({"signal": "ela", "severity": "medium" if e["hot_blocks"] >= 4 else "low",
                         "msg": f"{e['hot_blocks']} of 64 regions have much higher error than the rest: look at the ELA view for bright patches that don't follow edges/texture"})
    cm = copy_move(img)
    # Calibrated on real phone frames: repeated letters in a text overlay or repeating tiles/fence boards give
    # 20-40 same-offset pairs; a cloned patch of any real size gives 100+.
    for c in cm["clusters"]:
        n, (dx, dy) = c["pairs"], c["offset"]
        if n >= 100:
            sev, msg = "high", f"{n} matching points shifted by the same offset ({dx}, {dy}) px: a region looks cloned (see the COPY-MOVE view)"
        elif n >= 45:
            sev, msg = "medium", f"{n} matching points shifted by ({dx}, {dy}) px: possible cloned region, or a strongly repeating pattern. Check the COPY-MOVE view"
        else:
            sev, msg = "info", f"{n} small same-offset matches at ({dx}, {dy}) px: most likely repeated text, tiles or fence boards, not a clone"
        c["severity"] = sev
        findings.append({"signal": "copy-move", "severity": sev, "msg": msg})
    det = None
    if ai and torch is not None:
        det = ai_detect(img, device, fp16, torch)
        pr = det["ai_prob"]
        # Never more than "low": in testing it scored a real phone close-up of rocks/dirt 99.8% AI.
        if pr >= 0.5:
            findings.append({"signal": "ai-detector", "severity": "low",
                             "msg": f"AI-image classifier says {pr * 100:.0f}% AI. Unreliable on its own (it misfires on close-ups, "
                                    "graphics and heavy compression); only meaningful alongside other red flags"})
    rank = {"high": 3, "medium": 2, "low": 1, "info": 0}
    worst = max((rank[f["severity"]] for f in findings), default=0)
    verdict = ["no red flags found (this does not prove the image is authentic)", "minor anomalies only",
               "suspicious: review the flagged views", "strong evidence of editing or generation"][worst]
    findings.sort(key=lambda f: -rank[f["severity"]])
    return {"format": fmt, "size": list(img.size), "jpeg_quality": q, "findings": findings, "verdict": verdict,
            "level": ["clean", "minor", "suspicious", "strong"][worst], "ela": e, "copy_move": cm, "ai": det,
            "original": _data_url(_fit(img.convert("RGB")))}
