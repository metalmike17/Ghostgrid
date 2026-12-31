"""GHOSTGRID sign & text reader: EasyOCR (GPU) + language/script detection + geographic clue extraction."""
import math
import re
import threading
import unicodedata

SCRIPT_PACKS = {
    "latin": ["en", "fr", "de", "es", "pt", "it", "nl", "pl", "tr", "cs", "sv", "id", "vi"],
    "cyrillic": ["ru", "uk", "bg", "en"],
    "arabic": ["ar", "fa", "ur", "en"],
    "chinese": ["ch_sim", "en"],
    "japanese": ["ja", "en"],
    "korean": ["ko", "en"],
    "thai": ["th", "en"],
    "devanagari": ["hi", "mr", "ne", "en"],
}

_readers: dict = {}
_lock = threading.Lock()
_lingua = {}
_gaz = {}


def unload():
    with _lock:
        _readers.clear()


def reader(pack: str, gpu: bool):
    import easyocr

    with _lock:
        key = (pack, gpu)
        if key not in _readers:
            _readers[key] = easyocr.Reader(SCRIPT_PACKS[pack], gpu=gpu, verbose=False)
        return _readers[key]


# ------------------------------------------------------------------ language & script
LANG_COUNTRIES = {
    "EN": ["US", "GB", "AU", "CA", "IE", "NZ", "ZA", "IN", "PH", "SG", "NG", "KE"],
    "FR": ["FR", "BE", "CH", "CA", "LU", "MC", "SN", "CI", "MA", "TN", "DZ", "CM", "MG", "HT"],
    "DE": ["DE", "AT", "CH", "LU", "LI"], "IT": ["IT", "CH", "SM"], "NL": ["NL", "BE", "SR", "AW", "CW"],
    "ES": ["ES", "MX", "AR", "CO", "PE", "CL", "VE", "EC", "GT", "CU", "BO", "DO", "HN", "PY", "SV", "NI", "CR", "PA", "UY", "PR"],
    "PT": ["PT", "BR", "AO", "MZ", "CV"], "PL": ["PL"], "CS": ["CZ"], "SK": ["SK"], "SV": ["SE", "FI"],
    "NB": ["NO"], "NN": ["NO"], "DA": ["DK"], "FI": ["FI"], "ET": ["EE"], "LV": ["LV"], "LT": ["LT"], "HU": ["HU"],
    "RO": ["RO", "MD"], "BG": ["BG"], "RU": ["RU", "BY", "KZ", "KG"], "UK": ["UA"], "BE": ["BY"], "SR": ["RS", "BA", "ME"],
    "HR": ["HR", "BA"], "SL": ["SI"], "BS": ["BA"], "MK": ["MK"], "SQ": ["AL", "XK"], "EL": ["GR", "CY"], "TR": ["TR", "CY"],
    "KA": ["GE"], "HY": ["AM"], "AZ": ["AZ"], "KK": ["KZ"], "MN": ["MN"], "HE": ["IL"], "IS": ["IS"], "GA": ["IE"],
    "CY": ["GB"], "EU": ["ES", "FR"], "CA": ["ES", "AD"],
    "AR": ["SA", "EG", "AE", "MA", "DZ", "TN", "JO", "LB", "IQ", "SY", "OM", "QA", "KW", "BH", "LY", "YE", "SD"],
    "FA": ["IR", "AF"], "UR": ["PK"], "HI": ["IN"], "MR": ["IN"], "BN": ["BD", "IN"], "TA": ["IN", "LK"], "TE": ["IN"],
    "GU": ["IN"], "PA": ["IN", "PK"], "TH": ["TH"], "VI": ["VN"], "ID": ["ID"], "MS": ["MY", "BN", "SG"], "TL": ["PH"],
    "JA": ["JP"], "KO": ["KR"], "ZH": ["CN", "TW", "HK", "SG"], "SW": ["KE", "TZ", "UG"], "AF": ["ZA", "NA"],
    "ZU": ["ZA"], "XH": ["ZA"], "SO": ["SO"], "YO": ["NG"], "IG": ["NG"], "MI": ["NZ"], "SN": ["ZW"],
    "ST": ["ZA", "LS"], "TN": ["BW", "ZA"], "TS": ["ZA"],
}
SCRIPT_COUNTRIES = {
    "HANGUL": ["KR"], "HIRAGANA": ["JP"], "KATAKANA": ["JP"], "THAI": ["TH"], "GEORGIAN": ["GE"], "ARMENIAN": ["AM"],
    "HEBREW": ["IL"], "GREEK": ["GR", "CY"], "KHMER": ["KH"], "LAO": ["LA"], "MYANMAR": ["MM"], "SINHALA": ["LK"],
    "ETHIOPIC": ["ET", "ER"], "BENGALI": ["BD", "IN"], "TAMIL": ["IN", "LK"], "GUJARATI": ["IN"], "GURMUKHI": ["IN"],
    "DEVANAGARI": ["IN", "NP"], "TIBETAN": ["CN", "BT"], "MONGOLIAN": ["MN", "CN"],
}


def script_of(text: str) -> str:
    counts = {}
    for ch in text:
        if not ch.isalpha():
            continue
        try:
            s = unicodedata.name(ch).split()[0]
        except ValueError:
            continue
        s = "CJK" if s.startswith("CJK") else s
        counts[s] = counts.get(s, 0) + 1
    return max(counts, key=counts.get) if counts else ""


def detect_lang(text: str):
    if len(re.sub(r"\W", "", text)) < 4:
        return None
    if "d" not in _lingua:
        from lingua import LanguageDetectorBuilder
        _lingua["d"] = LanguageDetectorBuilder.from_all_languages().build()
    vals = _lingua["d"].compute_language_confidence_values(text)
    if not vals:
        return None
    top = vals[0]
    iso = top.language.iso_code_639_1.name
    return {"code": iso, "name": top.language.name.title(), "conf": round(float(top.value), 3)}


# ------------------------------------------------------------------ clues
CALLING = {
    "1": ["US", "CA"], "7": ["RU", "KZ"], "20": ["EG"], "27": ["ZA"], "30": ["GR"], "31": ["NL"], "32": ["BE"], "33": ["FR"],
    "34": ["ES"], "36": ["HU"], "39": ["IT"], "40": ["RO"], "41": ["CH"], "43": ["AT"], "44": ["GB"], "45": ["DK"],
    "46": ["SE"], "47": ["NO"], "48": ["PL"], "49": ["DE"], "51": ["PE"], "52": ["MX"], "53": ["CU"], "54": ["AR"],
    "55": ["BR"], "56": ["CL"], "57": ["CO"], "58": ["VE"], "60": ["MY"], "61": ["AU"], "62": ["ID"], "63": ["PH"],
    "64": ["NZ"], "65": ["SG"], "66": ["TH"], "81": ["JP"], "82": ["KR"], "84": ["VN"], "86": ["CN"], "90": ["TR"],
    "91": ["IN"], "92": ["PK"], "93": ["AF"], "94": ["LK"], "95": ["MM"], "98": ["IR"], "212": ["MA"], "213": ["DZ"],
    "216": ["TN"], "218": ["LY"], "220": ["GM"], "221": ["SN"], "225": ["CI"], "233": ["GH"], "234": ["NG"],
    "237": ["CM"], "251": ["ET"], "254": ["KE"], "255": ["TZ"], "256": ["UG"], "260": ["ZM"], "263": ["ZW"],
    "297": ["AW"], "299": ["GL"], "351": ["PT"], "352": ["LU"], "353": ["IE"], "354": ["IS"], "355": ["AL"],
    "356": ["MT"], "357": ["CY"], "358": ["FI"], "359": ["BG"], "370": ["LT"], "371": ["LV"], "372": ["EE"],
    "373": ["MD"], "374": ["AM"], "375": ["BY"], "380": ["UA"], "381": ["RS"], "382": ["ME"], "385": ["HR"],
    "386": ["SI"], "387": ["BA"], "389": ["MK"], "420": ["CZ"], "421": ["SK"], "502": ["GT"], "503": ["SV"],
    "504": ["HN"], "505": ["NI"], "506": ["CR"], "507": ["PA"], "509": ["HT"], "591": ["BO"], "593": ["EC"],
    "595": ["PY"], "598": ["UY"], "599": ["CW"], "852": ["HK"], "853": ["MO"], "855": ["KH"], "856": ["LA"],
    "880": ["BD"], "886": ["TW"], "960": ["MV"], "961": ["LB"], "962": ["JO"], "963": ["SY"], "964": ["IQ"],
    "965": ["KW"], "966": ["SA"], "968": ["OM"], "970": ["PS"], "971": ["AE"], "972": ["IL"], "973": ["BH"],
    "974": ["QA"], "976": ["MN"], "977": ["NP"], "994": ["AZ"], "995": ["GE"], "996": ["KG"], "998": ["UZ"],
}
CURRENCY = {
    "€": (["DE", "FR", "IT", "ES", "NL", "BE", "AT", "PT", "IE", "FI", "GR"], "euro"), "£": (["GB"], "pound"),
    "₹": (["IN"], "rupee"), "₽": (["RU"], "ruble"), "₺": (["TR"], "lira"), "₩": (["KR"], "won"), "฿": (["TH"], "baht"),
    "₱": (["PH"], "peso"), "R$": (["BR"], "real"), "zł": (["PL"], "złoty"), "Kč": (["CZ"], "koruna"),
    "₫": (["VN"], "đồng"), "₴": (["UA"], "hryvnia"), "₪": (["IL"], "shekel"), "lei": (["RO", "MD"], "leu"),
    "Ft": (["HU"], "forint"), "CHF": (["CH", "LI"], "franc"), "kr": (["SE", "NO", "DK", "IS"], "krona/krone"),
    "¥": (["JP", "CN"], "yen/yuan"), "円": (["JP"], "yen"), "元": (["CN"], "yuan"), "RM": (["MY"], "ringgit"),
    "Rp": (["ID"], "rupiah"), "AED": (["AE"], "dirham"), "SAR": (["SA"], "riyal"), "MXN": (["MX"], "peso"),
}
GENERIC_TLDS = {"com", "net", "org", "info", "biz", "io", "co", "app", "dev", "shop", "online", "store", "site", "xyz", "tv", "me", "ly", "fm"}
TLD_FIX = {"uk": "GB", "su": "RU"}
STOP = set("""police hotel bar restaurant center centre city park beach bank post mobile nice split sale bath reading orange
union independence liberty progress enterprise commerce opportunity paradise eden hope marina playa santa san saint new port
royal grand central garden river lake hill valley bay ocean sea star sun moon love life free open stop exit taxi bus metro
station market mall plaza shop store cafe pizza burger coffee beer wine bistro palace tower bridge church school university
hospital pharmacy museum parking welcome hello sport club casa villa china india jordan chad georgia guinea niger""".split())
STREET_WORDS = set("""rua rue calle carrer via viale corso avenida avenue av ave avda street st road rd strasse straße str gasse weg
platz plaza praca praça largo travessa alameda boulevard blvd bd lane ln drive dr ulica ul utca ulitsa ulitsa prospekt
cesta ulice sokak caddesi cad jalan jl""".split())


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c)).strip()


def gazetteer(geo):
    if not _gaz:
        cities, alts = {}, {}
        for c in geo["cities"]:
            cities.setdefault(_norm(c["name"]), []).append(c)
        for c in geo["cities"]:
            for a in c.get("alternatenames") or []:
                k = _norm(a)
                if len(k) >= 4 and k not in cities and not a.isupper():
                    lst = alts.setdefault(k, [])
                    if c not in lst:
                        lst.append(c)
        _gaz["cities"] = cities
        _gaz["alts"] = alts
        _gaz["countries"] = {_norm(c["name"]): code for code, c in geo["countries"].items()}
    return _gaz


def search_places(query: str, geo, limit: int = 10):
    g = gazetteer(geo)
    q = _norm(query)
    hits = list(g["cities"].get(q, [])) + [c for c in g["alts"].get(q, []) if c not in g["cities"].get(q, [])]
    if len(hits) < limit and len(q) >= 3:
        for name, cs in g["cities"].items():
            if name != q and name.startswith(q):
                hits.extend(cs)
                if len(hits) > 200:
                    break
    hits.sort(key=lambda c: -c["population"])
    return [{"name": c["name"], "cc": c["countrycode"], "country": geo["countries"].get(c["countrycode"], {}).get("name", ""),
             "lat": float(c["latitude"]), "lon": float(c["longitude"]), "pop": c["population"]} for c in hits[:limit]]


def extract_clues(full_text: str, lines: list, geo) -> dict:
    clues, votes, places = [], {}, []

    def vote(ccs, w):
        for cc in ccs:
            votes[cc] = votes.get(cc, 0) + w / len(ccs)

    for m in re.finditer(r"(?:\+|00)\s?(\d{1,3})[\s\-.()]*\d", full_text):
        code = m.group(1)
        for n in (3, 2, 1):
            if code[:n] in CALLING:
                ccs = CALLING[code[:n]]
                clues.append({"type": "phone", "value": m.group(0).strip(), "ccs": ccs, "detail": f"+{code[:n]} calling code"})
                vote(ccs, 1.0)
                break
    low = full_text.lower()
    found = {}
    for m in re.finditer(r"\b[\w\-]+\.([a-z]{2,6})\b", low):
        found.setdefault(m.group(1), m.group(0))
    for m in re.finditer(r"\bw{3}[.\-\s,][\w\-]+?[.\-\s,]([a-z]{2})\b", low):  # OCR often reads dots as - or space
        found.setdefault(m.group(1), m.group(0))
    for tld, value in found.items():
        if tld in GENERIC_TLDS or len(tld) != 2:
            continue
        cc = TLD_FIX.get(tld, tld.upper())
        if cc in geo["countries"]:
            clues.append({"type": "domain", "value": value, "ccs": [cc], "detail": f".{tld} country domain"})
            vote([cc], 1.0)
    for sym, (ccs, name) in CURRENCY.items():
        pat = re.escape(sym) if not sym.isalpha() else r"(?<![A-Za-z])" + re.escape(sym) + r"(?![A-Za-z])"
        if re.search(pat, full_text):
            clues.append({"type": "currency", "value": sym, "ccs": ccs, "detail": name})
            vote(ccs, 0.7)

    scripts = {}
    for ln in lines:
        if ln["script"]:
            scripts[ln["script"]] = scripts.get(ln["script"], 0) + len(ln["text"])
    for s, n in scripts.items():
        if s in SCRIPT_COUNTRIES:
            clues.append({"type": "script", "value": s.title(), "ccs": SCRIPT_COUNTRIES[s], "detail": "writing system"})
            vote(SCRIPT_COUNTRIES[s], 0.8)

    # place names: 1-3 word n-grams that match the offline gazetteer
    g = gazetteer(geo)
    seen = set()
    for ln in lines:
        words = re.findall(r"[^\W\d_][\w'\-]*", ln["text"])
        for n in (3, 2, 1):
            for i in range(len(words) - n + 1):
                phrase = " ".join(words[i:i + n])
                key = _norm(phrase)
                if len(key) < 4 or key in STOP or key in seen:
                    continue
                if i > 0 and _norm(words[i - 1]).strip(".") in STREET_WORDS:
                    continue  # "Rua Augusta", "Calle Valencia": a street named after a place, not the place
                if key in g["countries"]:
                    cc = g["countries"][key]
                    seen.add(key)
                    clues.append({"type": "country", "value": phrase, "ccs": [cc], "detail": "country name in text"})
                    vote([cc], 1.0)
                elif key in g["cities"] or key in g["alts"]:
                    seen.add(key)
                    exact = key in g["cities"]
                    cands = sorted(g["cities"].get(key) or g["alts"][key], key=lambda c: -c["population"])[:3]
                    for c in cands:
                        places.append({"name": c["name"], "cc": c["countrycode"],
                                       "country": geo["countries"].get(c["countrycode"], {}).get("name", ""),
                                       "lat": float(c["latitude"]), "lon": float(c["longitude"]), "pop": c["population"],
                                       "match": phrase, "w": math.log10(max(c["population"], 10)) * ln["conf"] * (1 if exact else 0.8)})
    if places:
        # places in countries that the hard clues (phone, domain, script, currency) point to are far more likely
        hard = sum(votes.values()) or 1
        for p in places:
            p["w"] *= 1 + 4 * votes.get(p["cc"], 0) / hard
        places.sort(key=lambda p: -p["w"])
        tot = sum(p["w"] for p in places)
        for p in places:
            vote([p["cc"]], 1.2 * p["w"] / tot)
    return {"clues": clues, "places": places[:12], "votes": votes}


# ------------------------------------------------------------------ main
def run(path: str, packs: list, gpu: bool, min_conf: float, geo) -> dict:
    from PIL import Image

    with Image.open(path) as im:
        w, h = im.size
    mag = 1.6 if max(w, h) < 1200 else 1.0
    raw = []
    for pack in packs or ["latin"]:
        if pack not in SCRIPT_PACKS:
            continue
        for box, text, conf in reader(pack, gpu).readtext(path, mag_ratio=mag, paragraph=False):
            if conf >= min_conf and text.strip():
                raw.append((box, text.strip(), float(conf), pack))

    # de-duplicate the same region read by several packs: keep the most confident reading
    def iou(a, b):
        ax0, ay0 = min(p[0] for p in a), min(p[1] for p in a)
        ax1, ay1 = max(p[0] for p in a), max(p[1] for p in a)
        bx0, by0 = min(p[0] for p in b), min(p[1] for p in b)
        bx1, by1 = max(p[0] for p in b), max(p[1] for p in b)
        ix = max(0, min(ax1, bx1) - max(ax0, bx0))
        iy = max(0, min(ay1, by1) - max(ay0, by0))
        inter = ix * iy
        union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
        return inter / union if union else 0

    def quality(r):
        text, conf, pack = r[1], r[2], r[3]
        letters = [c for c in text if c.isalpha()]
        scripts = {script_of(c) for c in letters}
        q = conf
        if len(scripts) > 1:
            q *= 0.4          # e.g. "Саfe": Cyrillic + Latin letters → misread by the wrong pack
        if pack == "latin":
            q *= 1.05         # tie-break toward Latin, the most common script on signs
        return q

    kept = []
    for r in sorted(raw, key=lambda r: -quality(r)):
        if all(iou(r[0], k[0]) < 0.5 for k in kept):
            kept.append(r)
    kept.sort(key=lambda r: (min(p[1] for p in r[0]), min(p[0] for p in r[0])))

    lines = []
    for box, text, conf, pack in kept:
        lines.append({"text": text, "conf": round(conf, 3), "pack": pack, "script": script_of(text),
                      "box": [[float(x), float(y)] for x, y in box],
                      "lang": None})  # per-line language ID is unreliable on short sign text; whole-text only
    full = "\n".join(l["text"] for l in lines)
    words = " ".join(l["text"] for l in lines if sum(c.isalpha() for c in l["text"]) >= 3)
    lang = detect_lang(words) if sum(c.isalpha() for c in words) >= 20 else None  # too little text → no language guess
    out = extract_clues(full, lines, geo)
    if lang and lang["code"] in LANG_COUNTRIES and lang["conf"] >= 0.3:
        ccs = LANG_COUNTRIES[lang["code"]]
        lw = (0.25 if lang["code"] == "EN" else 0.8) * lang["conf"]
        for cc in ccs:
            out["votes"][cc] = out["votes"].get(cc, 0) + lw / len(ccs)
        out["clues"].append({"type": "language", "value": lang["name"], "ccs": ccs[:6], "detail": f"{lang['conf'] * 100:.0f}% confidence"})
    return {"width": w, "height": h, "lines": lines, "full_text": full, "language": lang, **out}
