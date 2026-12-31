"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const H = { "X-GG-Token": window.GG_TOKEN };
let S = {};

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { ...H, ...(opts.headers || {}) } });
  const ct = r.headers.get("content-type") || "";
  const body = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body.error || body.detail || body || r.statusText);
  return body;
}

/* ---------------------------------------------------------------- log */
function log(msg, cls = "") {
  const el = $("#log");
  const t = new Date().toTimeString().slice(0, 8);
  el.insertAdjacentHTML("beforeend", `<span class="dim">[${t}]</span> <span class="${cls}">${esc(msg)}</span>\n`);
  el.scrollTop = el.scrollHeight;
  if (cls === "err") sfx("error");
}

/* ---------------------------------------------------------------- tabs */
$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + b.dataset.tab));
  if (b.dataset.tab === "scan" && map) setTimeout(() => map.invalidateSize(), 50);
  if (b.dataset.tab === "osint") loadTools();
  if (b.dataset.tab === "settings") refreshSysinfo();
  if (b.dataset.tab === "sun") openSun();
  if (b.dataset.tab === "insta") igStatus();
  if (b.dataset.tab === "cases") loadCases();
}));

/* ---------------------------------------------------------------- clock + status */
setInterval(() => ($("#hud-clock").textContent = new Date().toTimeString().slice(0, 8)), 1000);
let lastStatus = {};
async function refreshStatus() {
  try {
    const s = (lastStatus = await api("/api/status"));
    $("#hud-gpu").innerHTML = `GPU: <b>${esc(s.gpu || s.device || "cpu")}</b>`;
    $("#hud-vram").innerHTML = s.vram_total
      ? `VRAM: <b>${(s.vram_used / 2 ** 30).toFixed(1)}/${(s.vram_total / 2 ** 30).toFixed(1)}G</b>` : "VRAM: --";
    $("#hud-ollama").innerHTML = `OLLAMA: <span class="${s.ollama ? "on" : "off"}">${s.ollama ? "ONLINE" : "OFFLINE"}</span>`;
    $("#ollama-models").innerHTML = s.ollama_models.map((m) => `<option value="${esc(m)}">`).join("");
    applyCaps(s);
  } catch (e) { /* server busy */ }
}
/* Lite install (no PyTorch / AI models): grey out what can't run, once, with the reason. */
let capsApplied = false;
function applyCaps(s) {
  if (capsApplied || !s.caps) return;
  capsApplied = true;
  const why = "needs the full install with the AI models: run  ghostgrid --setup --full";
  for (const e of ["ocr", "geoclip", "streetclip"]) {
    const el = $("#en-" + e);
    if (el && !s.caps[e]) {
      el.checked = false; el.disabled = true;
      el.parentElement.title = why; el.parentElement.classList.add("cap-off");
      el.parentElement.insertAdjacentHTML("beforeend", ` <span class="tag cap-tag">FULL INSTALL</span>`);
    }
  }
  syncPanels();
  if (!s.caps.streetmatch && $("#sm-run")) { $("#sm-run").disabled = true; $("#sm-run").title = why; }
  if (!s.caps.ai_detector && $("#fx-ai")) {
    $("#fx-ai").checked = false; $("#fx-ai").disabled = true;
    $("#fx-ai").parentElement.title = why; $("#fx-ai-note").textContent = "(full install only)";
  }
  if (s.lite) {
    $("#hud-gpu").title = "lite install: no AI models";
    log("lite install: GeoCLIP, StreetCLIP, sign reading, street match and the AI detector are off. Everything else works. Full install: ghostgrid --setup --full", "inf");
  }
}
setInterval(refreshStatus, 5000);

/* ---------------------------------------------------------------- map */
let map = null, layer = null, tiles = null;
const esri = (svc) => `https://server.arcgisonline.com/ArcGIS/rest/services/${svc}/MapServer/tile/{z}/{y}/{x}`;
/* base map in the style picked in SETTINGS; `el` gets the neon recolour when that style needs it */
function baseTiles(el) {
  const style = S.map_style;
  el.classList.toggle("neon-filter", style === "neon");
  if (style === "satellite") {
    return L.layerGroup([
      L.tileLayer(esri("World_Imagery"), { maxZoom: 19, attribution: "Imagery © Esri" }),
      L.tileLayer(esri("Reference/World_Boundaries_and_Places"), { maxZoom: 19 }),
    ]);
  }
  if (style === "neon" || style === "street") {
    return L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap contributors" });
  }
  return L.layerGroup([
    L.tileLayer(esri("Canvas/World_Dark_Gray_Base"), { maxZoom: 16, attribution: "© Esri, HERE, Garmin, OpenStreetMap" }),
    L.tileLayer(esri("Canvas/World_Dark_Gray_Reference"), { maxZoom: 16 }),
  ]);
}
function initMap() {
  const on = S.map_enabled;
  $("#map").classList.toggle("hidden", !on);
  $("#map-off").classList.toggle("hidden", on);
  if (!on) return;
  if (!map) {
    map = L.map("map", { worldCopyJump: true, zoomControl: true }).setView([20, 0], 2);
    layer = L.layerGroup().addTo(map);
  }
  if (tiles) map.removeLayer(tiles);
  tiles = baseTiles($("#map"));
  tiles.addTo(map);
  setTimeout(() => map.invalidateSize(), 50);
}
const COLORS = () => {
  const cs = getComputedStyle(document.body);
  return { exif: cs.getPropertyValue("--ok"), geoclip: cs.getPropertyValue("--accent"), streetclip: cs.getPropertyValue("--accent2"), geoseer: cs.getPropertyValue("--warn"), vlm: "#b388ff", ocr: "#ffe600", consensus: cs.getPropertyValue("--accent") };
};
const pins = [];
let candidates = [];   // every location produced by the last scan → used by the SUN tool
let pinPrefix = "", renderActive = true, quiet = false;
function pin(kind, lat, lon, label, weight = 1) {
  label = pinPrefix + label;
  pins.push([lat, lon]);
  candidates.push({ kind, lat, lon, label });
  if (!map) return;
  const c = COLORS()[kind];
  L.circleMarker([lat, lon], { radius: 5 + 9 * weight, color: c, fillColor: c, fillOpacity: 0.35, weight: 2 })
    .bindPopup(`<b>${esc(kind.toUpperCase())}</b><br>${esc(label)}<br><small>${lat.toFixed(5)}, ${lon.toFixed(5)}</small>`)
    .addTo(layer);
}
function viewCone(lat, lon, dir, acc) {
  // camera heading from metadata → a 60° wedge on the map (length ~ 400 m, more if GPS is imprecise)
  if (!map) return;
  const len = Math.max(400, (acc || 0) * 4), R = 6371000, pts = [[lat, lon]];
  for (let a = dir - 30; a <= dir + 30; a += 5) {
    const b = (a * Math.PI) / 180, d = len / R, p1 = (lat * Math.PI) / 180, l1 = (lon * Math.PI) / 180;
    const p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(b));
    const l2 = l1 + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p1), Math.cos(d) - Math.sin(p1) * Math.sin(p2));
    pts.push([(p2 * 180) / Math.PI, (l2 * 180) / Math.PI]);
  }
  const c = COLORS().exif;
  L.polygon(pts, { color: c, weight: 1, fillColor: c, fillOpacity: 0.18, dashArray: "4 3" })
    .bindPopup(`<b>CAMERA HEADING</b><br>${dir}° from metadata`).addTo(layer);
  if (acc) L.circle([lat, lon], { radius: acc, color: c, weight: 1, fillOpacity: 0.05 }).addTo(layer);
}
function fitPins() {
  if (!map || !pins.length) return;
  map.fitBounds(L.latLngBounds(pins).pad(0.4), { maxZoom: 11 });
}
function flyTo(lat, lon) { if (map) map.flyTo([lat, lon], 12); }

/* ---------------------------------------------------------------- image input */
let file = null;
const drop = $("#drop");
drop.addEventListener("click", () => { if (!drop.classList.contains("cropping")) $("#file").click(); });
$("#file").addEventListener("change", (e) => {
  const all = [...e.target.files];
  const vids = all.filter(isVideo), fs = all.filter((f) => f.type.startsWith("image/"));
  if (fs.length) setFiles(fs, e.target.dataset.append === "1");
  if (vids.length) openVideo(vids[0]);
  e.target.dataset.append = ""; e.target.value = "";
});
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("drag");
  const all = [...e.dataTransfer.files];
  const vids = all.filter(isVideo), fs = all.filter((f) => f.type.startsWith("image/"));
  if (fs.length) setFiles(fs, e.shiftKey || (vids.length > 0 && imgs.length > 0));
  if (vids.length) openVideo(vids[0]);
});
document.addEventListener("paste", (e) => {
  if (e.target.closest?.("input,textarea")) return;
  const it = [...(e.clipboardData?.items || [])].find((i) => i.type.startsWith("image/"));
  if (it) setFiles([it.getAsFile()], imgs.length > 0);
});

/* ---------------------------------------------------------------- BATCH: many images, one investigation */
let imgs = [], active = -1;
function setFiles(fs, append = false) {
  if (busy) return log("wait for the current scan to finish", "err");
  if (!append) { imgs.forEach((im) => URL.revokeObjectURL(im.url)); imgs = []; active = -1; }
  for (const f of fs) {
    const url = URL.createObjectURL(f), im = new Image();
    const entry = { file: f, url, name: f.name || "clipboard.png", results: null, regions: [], status: "queued", origImg: im, video: f._video || null };
    im.onload = () => { if (imgs[active] === entry) $("#crop-svg").setAttribute("viewBox", `0 0 ${im.naturalWidth} ${im.naturalHeight}`); };
    im.src = url;
    imgs.push(entry);
    log(`target acquired: ${entry.name} (${(f.size / 1024).toFixed(0)} KB)`, "inf");
  }
  if (imgs.length > 1) log(`batch: ${imgs.length} images loaded. EXECUTE SCAN runs them all`, "inf");
  switchTo(append ? imgs.length - fs.length : 0);
  if (fs.length) caseTouched();
}
// back-compat for single-file callers
function setFile(f) { setFiles([f], false); }

function switchTo(i) {
  if (i < 0 || i >= imgs.length) return;
  if (imgs[active]) imgs[active].regions = regions;
  active = i;
  const im = imgs[i];
  file = im.file; origImg = im.origImg; regions = im.regions; lastResults = im.results;
  $("#preview").src = im.url;
  drop.classList.add("has");
  if (origImg.naturalWidth) $("#crop-svg").setAttribute("viewBox", `0 0 ${origImg.naturalWidth} ${origImg.naturalHeight}`);
  sunImgDirty = true;
  renderRegions(); renderBatch(); redrawAll();
  if (typeof fxRender === "function") fxRender();
}
function renderBatch() {
  const box = $("#batch-box");
  box.classList.toggle("hidden", !imgs.length);
  const done = imgs.filter((x) => x.status === "done").length;
  $("#batch-info").textContent = imgs.length ? `${imgs.length} image${imgs.length > 1 ? "s" : ""} · ${done} scanned` : "";
  $("#batch-strip").innerHTML = imgs.map((im, i) => `
    <div class="bt ${i === active ? "act" : ""} st-${im.status}" data-i="${i}" title="${esc(im.name)}">
      <img src="${im.url}" alt=""><span class="bn">IMG${i + 1}</span>${im.video ? `<span class="bv">▶ ${esc(fmtT(im.video.t))}</span>` : ""}<span class="bs">${{ queued: "○", scanning: "◌", done: "✓", error: "✗" }[im.status]}</span>
      <span class="bx" data-x="1" title="remove">✕</span>
    </div>`).join("");
}
$("#batch-strip").addEventListener("click", (e) => {
  const t = e.target.closest(".bt"); if (!t) return;
  const i = +t.dataset.i;
  if (e.target.closest("[data-x]")) {
    if (busy) return;
    URL.revokeObjectURL(imgs[i].url); imgs.splice(i, 1);
    if (!imgs.length) { active = -1; file = null; regions = []; lastResults = null; drop.classList.remove("has"); $("#preview").removeAttribute("src"); renderRegions(); renderBatch(); redrawAll(); return; }
    active = -1; switchTo(Math.min(i, imgs.length - 1)); runConsensus(); caseTouched();
  } else if (!busy) switchTo(i);
});
$("#batch-add").addEventListener("click", () => { $("#file").dataset.append = "1"; $("#file").click(); });
$("#batch-clear").addEventListener("click", () => { if (busy) return; setFiles([], false); drop.classList.remove("has"); $("#preview").removeAttribute("src"); file = null; renderBatch(); redrawAll(); $("#r-consensus").textContent = "load images and run a scan"; });

const ENGINE_LIST = ["exif", "ocr", "geoclip", "streetclip", "vlm", "geoseer"];
function setPanel(e, html, muted = false) {
  const el = $("#r-" + e);
  el.className = "res" + (muted ? " muted" : "") + (e === "vlm" ? " pre" : "");
  el.innerHTML = html;
  syncPanels();
}
/* Declutter: a result box for an engine that is off (or not installed) is hidden until it has something to show. */
function syncPanels() {
  for (const e of ENGINE_LIST) {
    const cb = $("#en-" + e), r = $("#r-" + e);
    if (!cb || !r) continue;
    const off = !cb.checked || cb.disabled;
    r.closest(".box").classList.toggle("hidden", off && r.classList.contains("muted"));
  }
}
ENGINE_LIST.forEach((e) => $("#en-" + e)?.addEventListener("change", syncPanels));
setTimeout(syncPanels, 0);
// re-pin every image's results on the map; panels show the active image only
function redrawAll() {
  if (layer) layer.clearLayers();
  pins.length = 0; candidates = [];
  $("#ocr-svg").innerHTML = ""; $("#ocr-svg").removeAttribute("viewBox");
  quiet = true;
  const order = imgs.map((_, i) => i).filter((i) => i !== active).concat(active >= 0 ? [active] : []);
  for (const i of order) {
    const im = imgs[i];
    pinPrefix = imgs.length > 1 ? `IMG${i + 1} · ` : "";
    renderActive = i === active;
    for (const e of ENGINE_LIST) {
      if (im.results && e in im.results) {
        const html = RENDER[e](im.results[e]);
        if (renderActive) setPanel(e, html);
      } else if (renderActive) setPanel(e, im.results ? "not run" : imgs.length ? "not scanned yet" : "awaiting target…", true);
    }
    const regs = i === active ? regions : im.regions;
    regs.forEach((r) => r.results && pinRegion(r, renderActive));
  }
  pinPrefix = ""; renderActive = true; quiet = false;
  if (ringLayer && map) ringLayer.addTo(map);
}

/* ---------------------------------------------------------------- rendering */
const gmaps = (lat, lon) => `https://www.google.com/maps?q=${lat.toFixed(6)},${lon.toFixed(6)}`;
const hitRow = (i, title, sub, prob, lat, lon) => `
  <div class="hit" ${lat != null ? `data-lat="${lat}" data-lon="${lon}"` : ""}>
    <span class="n">${i}</span>
    <span>${esc(title)}${sub ? `<br><span class="c">${esc(sub)}</span>` : ""}</span>
    <span>${prob != null ? (prob * 100).toFixed(1) + "%" : ""}${lat != null ? `<br><a href="${gmaps(lat, lon)}" target="_blank" rel="noopener">MAPS↗</a><a class="cmp-link" data-cmp="${esc(title)}" title="compare your photo with street-level & satellite imagery here">⇄</a>` : ""}</span>
    ${prob != null ? `<div class="bar"><i style="width:${Math.max(2, prob * 100)}%"></i></div>` : ""}
  </div>`;

const RENDER = {
  exif(r) {
    let h = "";
    $("#exif-tool-badge").textContent = r.tool === "exiftool" ? `// ExifTool · ${r.tag_count} tags` : r.tool === "pillow" ? "// basic reader (ExifTool not available)" : "";
    if (r.gps) {
      h += hitRow("◉", r.gps.place || "GPS in metadata", `${r.gps.lat.toFixed(6)}, ${r.gps.lon.toFixed(6)}${r.gps.accuracy_m != null ? ` · ±${r.gps.accuracy_m} m` : ""}`, null, r.gps.lat, r.gps.lon);
      pin("exif", r.gps.lat, r.gps.lon, "EXIF GPS: " + (r.gps.place || ""), 1);
      if (r.gps.direction != null) viewCone(r.gps.lat, r.gps.lon, r.gps.direction, r.gps.accuracy_m);
      if (!quiet) log(`EXIF GPS FOUND, exact coordinates embedded in file${r.gps.direction != null ? ` · camera facing ${r.gps.direction}°` : ""}`, "inf");
    } else h += `<div class="muted">no GPS tag (stripped or never recorded)</div>`;
    if (!r.highlights) {   // basic reader
      const kv = Object.entries(r.fields || {});
      if (kv.length) h += `<div class="kv" style="margin-top:8px">${kv.map(([k, v]) => `<b>${esc(k)}</b><span>${esc(v)}</span>`).join("")}</div>`;
      return h;
    }
    const flags = [];
    if (r.gps) flags.push(["GPS", "ok"]);
    if (r.gps?.direction != null) flags.push(["HEADING", "ok"]);
    if (r.time?.utc) flags.push(["UTC TIME", "ok"]);
    if (r.edited?.software || r.edited?.modified_after || r.edited?.xmp_history) flags.push(["EDITED", "warn"]);
    if (r.embedded?.some((e) => e.note)) flags.push(["CROPPED? PREVIEW DIFFERS", "warn"]);
    if (r.highlights.some((x) => x.k === "plat")) flags.push(["SOCIAL MEDIA FILE", "warn"]);
    if (r.highlights.some((x) => x.k === "strip")) flags.push(["STRIPPED", "muted"]);
    if (flags.length) h += `<div class="exflags">${flags.map(([t, c]) => `<span class="exflag ${c}">${t}</span>`).join("")}</div>`;
    const rows = r.highlights.filter((x) => x.k !== "gps");
    if (rows.length) h += `<div class="exh">${rows.map((x) => `<b>${esc(x.label)}</b><span class="lv-${x.level}">${esc(x.value)}</span>`).join("")}</div>`;
    if (r.embedded?.length) {
      h += `<div class="c muted" style="margin-top:10px">EMBEDDED IMAGES // previews stored inside the file</div><div class="exemb">${r.embedded.map((e, j) => `
        <figure class="${e.note ? "warn" : ""}">${e.data ? `<img src="${e.data}" alt="" data-emb="${j}" title="open full size">` : ""}
          <figcaption>${esc(e.tag)} · ${e.w}×${e.h}${e.note ? `<br><span style="color:var(--warn)">${esc(e.note)}</span>` : ""}</figcaption>
          ${e.data ? `<button class="btn small" data-emb-add="${j}" style="margin-top:4px">⊕ ADD TO BATCH</button>` : ""}
        </figure>`).join("")}</div>`;
    }
    const groups = Object.entries(r.groups || {});
    if (groups.length) h += `<details class="exall"><summary>▸ ALL TAGS (${r.tag_count})</summary>
      <input class="input" placeholder="filter tags… e.g. gps, serial, date, xmp" data-exfilter>
      <div class="extbl">${groups.map(([g, tags]) => `<div class="grp" data-g>${esc(g)}</div>${Object.entries(tags).map(([k, v]) =>
        `<div class="row2" data-t="${esc((g + " " + k + " " + v).toLowerCase())}"><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("")}`).join("")}</div></details>`;
    return h;
  },
  geoclip(r) {
    const max = Math.max(...r.map((x) => x.prob));
    r.forEach((p, i) => pin("geoclip", p.lat, p.lon, `#${i + 1} ${p.place} (${(p.prob * 100).toFixed(1)}%)`, p.prob / max));
    return r.map((p, i) => hitRow(i + 1, p.place || "unknown", `${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`, p.prob, p.lat, p.lon)).join("");
  },
  streetclip(r) {
    let h = `<div class="c muted">COUNTRY</div>` + r.countries.map((c, i) => hitRow(i + 1, c.name, "", c.prob)).join("");
    if (r.cities.length) {
      const max = Math.max(...r.cities.map((x) => x.prob));
      r.cities.forEach((c) => pin("streetclip", c.lat, c.lon, `${c.name} (${(c.prob * 100).toFixed(1)}%)`, c.prob / max));
      h += `<div class="c muted" style="margin-top:8px">CITY</div>` + r.cities.map((c, i) => hitRow(i + 1, c.name, "", c.prob, c.lat, c.lon)).join("");
    }
    return h;
  },
  vlm(r) {
    if (typeof r === "string") return esc(r);
    const f = r.final;
    let h = "";
    if (f) {
      h += `<div class="final">FINAL ▸ <b>${esc(f.city || "?")}</b>, ${esc(f.region || "?")}, <b>${esc(f.country || "?")}</b>`
        + (f.lat != null ? ` <a href="${gmaps(f.lat, f.lon)}" target="_blank" rel="noopener">MAPS↗</a>` : ` <span class="muted">(city not in gazetteer, so country vote only)</span>`) + `</div>`;
      if (f.lat != null) pin("vlm", f.lat, f.lon, `Vision-LLM: ${f.matched}, ${f.country}`, 0.8);
    }
    return h + esc(r.text.replace(/\n?FINAL:.*$/s, "").trim());
  },
  ocr(r) {
    if (renderActive) {
      const svg = $("#ocr-svg");
      svg.setAttribute("viewBox", `0 0 ${r.width} ${r.height}`);
      svg.insertAdjacentHTML("afterbegin", r.lines.map((l, i) => `<polygon data-i="${i}" points="${l.box.map((p) => p.join(",")).join(" ")}"/>`).join(""));
    }
    if (!r.lines.length) return `<div class="muted">no readable text found${S.ocr_packs ? ` (packs: ${esc(S.ocr_packs)})` : ""}</div>`;
    let h = "";
    if (r.language) h += `<div class="muted small">dominant language: <b style="color:#b388ff">${esc(r.language.name)}</b> (${(r.language.conf * 100).toFixed(0)}%)</div>`;
    if (r.clues.length) {
      h += `<div class="chips">${r.clues.map((c) => `<span class="chip ${esc(c.type)}" title="${esc(c.detail)}">${esc(c.type.toUpperCase())} <b>${esc(c.value)}</b> → ${esc(c.ccs.join(" "))}</span>`).join("")}</div>`;
    }
    if (r.places.length) {
      const seen = new Set();
      const top = r.places.filter((p) => !seen.has(p.match) && seen.add(p.match)).slice(0, 5);
      const max = Math.max(...r.places.map((p) => p.w));
      r.places.slice(0, 8).forEach((p) => pin("ocr", p.lat, p.lon, `text "${p.match}" → ${p.name}, ${p.country}`, p.w / max));
      h += `<div class="c muted">PLACE NAMES IN TEXT</div>` + top.map((p, i) => hitRow("T" + (i + 1), `"${p.match}" → ${p.name}, ${p.country}`, `pop ${p.pop.toLocaleString()}`, null, p.lat, p.lon)).join("");
    }
    h += `<div class="c muted" style="margin:8px 0 4px">TEXT READ · click a word to search places</div><div class="ocr-lines">`
      + r.lines.map((l, i) => `<span class="t" data-i="${i}">${l.text.split(/(\s+)/).map((w) => w.trim() ? `<span class="w" data-q="${esc(w.replace(/[^\p{L}\p{N}'\-]/gu, ""))}">${esc(w)}</span>` : w).join("")}</span>
        <span class="muted" data-i="${i}">${esc(l.lang ? l.lang.name : l.script.toLowerCase() || "")}</span><span class="muted" data-i="${i}">${(l.conf * 100).toFixed(0)}%</span>`).join("")
      + `</div><div id="psearch" class="psearch hidden"></div>`;
    return h;
  },
  geoseer(r) {
    if (!r.locations.length) return `<div class="muted">no candidates returned</div>`;
    const max = Math.max(...r.locations.map((x) => x.prob)) || 1;
    r.locations.forEach((p, i) => pin("geoseer", p.lat, p.lon, `#${i + 1} ${p.place} (${(p.prob * 100).toFixed(0)}%)`, p.prob / max));
    if (r.remaining != null && !quiet) log(`geoseer: ${r.remaining} API requests remaining on your plan`, r.remaining < 3 ? "err" : "");
    return r.locations.map((p, i) => hitRow(i + 1, p.place || "unknown", `${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`, p.prob, p.lat, p.lon)
      + (p.reasoning ? `<div class="reason">${esc(p.reasoning)}</div>` : "")).join("")
      + `<div class="c muted" style="margin-top:6px">remote ${esc(r.remote_time || "?")} · ${r.remaining ?? "?"} requests left</div>`;
  },
};

// OCR: hover a line → highlight its box on the image; click a word → gazetteer search
$("#r-ocr").addEventListener("mouseover", (e) => {
  const i = e.target.closest("[data-i]")?.dataset.i;
  $$("#ocr-svg polygon").forEach((p) => p.classList.toggle("hl", p.dataset.i === i));
});
$("#r-ocr").addEventListener("mouseleave", () => $$("#ocr-svg polygon").forEach((p) => p.classList.remove("hl")));
$("#r-ocr").addEventListener("click", async (e) => {
  const w = e.target.closest(".w"); if (!w) return;
  const q = w.dataset.q; if (!q || q.length < 2) return;
  const box = $("#psearch"); box.classList.remove("hidden");
  box.innerHTML = `<span class="spin">searching gazetteer for "${esc(q)}" </span>`;
  const r = await api(`/api/places?q=${encodeURIComponent(q)}&limit=8`);
  const ext = `<a href="https://www.openstreetmap.org/search?query=${encodeURIComponent(q)}" target="_blank" rel="noopener">OSM SEARCH↗</a> · <a href="https://www.google.com/maps/search/${encodeURIComponent(q)}" target="_blank" rel="noopener">GOOGLE MAPS↗</a>`;
  box.innerHTML = `<div class="c muted">PLACES MATCHING "${esc(q)}" · ${ext}</div>` + (r.results.length
    ? r.results.map((p, i) => hitRow(i + 1, `${p.name}, ${p.country}`, `pop ${p.pop.toLocaleString()}`, null, p.lat, p.lon)).join("")
    : `<div class="muted">no city of 15k+ people by that name. Try the external search (sends the word to that site).</div>`);
});

document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-cmp]");
  if (c) {
    e.preventDefault(); e.stopPropagation();
    const src = c.dataset.lat ? c : c.closest("[data-lat]");
    if (src) openCompare(+src.dataset.lat, +src.dataset.lon, c.dataset.cmp);
    return;
  }
  const h = e.target.closest(".hit[data-lat]");
  if (h && !e.target.closest("a")) { flyTo(+h.dataset.lat, +h.dataset.lon); mapillary(+h.dataset.lat, +h.dataset.lon); }
});

/* ---------------------------------------------------------------- scan */
let busy = false, scanT0 = 0;
$("#run").addEventListener("click", async () => {
  if (busy) return;
  if (!imgs.length) return log("no target image loaded", "err");
  const engines = ENGINE_LIST.filter((e) => $("#en-" + e).checked && !$("#en-" + e).disabled && (e !== "vlm" || S.vlm_enabled));
  if (!engines.length) return log("no engines selected", "err");
  sfx("ping"); scanT0 = Date.now();
  let todo = imgs.map((_, i) => i).filter((i) => imgs[i].status !== "done");
  if (!todo.length) todo = imgs.map((_, i) => i);   // everything scanned → rescan all
  if (engines.includes("geoseer") && todo.length > 1 && !confirm(`GeoSeer will use ${todo.length} API requests (one per image). Continue?`)) return;
  busy = true; $("#run").disabled = true;
  setConsensusPending(engines);
  log(`>>> scan start: ${todo.length} image(s) [${engines.join(", ")}]`, "inf");
  for (const i of todo) { imgs[i].status = "queued"; }
  for (const [n, i] of todo.entries()) {
    switchTo(i);
    imgs[i].status = "scanning"; renderBatch();
    drop.classList.add("scanning");
    if (todo.length > 1) log(`── image #${i + 1} (${n + 1}/${todo.length}): ${imgs[i].name}`, "inf");
    ENGINE_LIST.forEach((e) => setPanel(e, engines.includes(e) ? `<span class="spin">queued </span>` : "skipped", true));
    const results = await scanImage(i, engines);
    const v = imgs[i].video;
    if (v?.meta?.deep && v.first && !results.exif?.gps) {
      const d = v.meta.deep;
      results.exif = { ...d, fields: { Source: "video metadata (ExifTool)", Video: v.name, ...d.fields }, highlights: [{ k: "src", label: "Source", value: `metadata of ${v.name} (frame at ${fmtT(v.t)})`, level: "info" }, ...d.highlights] };
      setPanel("exif", RENDER.exif(results.exif));
      if (d.gps) log(`video metadata: GPS ${d.gps.lat.toFixed(5)}, ${d.gps.lon.toFixed(5)} from ${v.name}`, "inf");
    } else if (v?.meta?.gps && v.first && !results.exif?.gps) {
      // container GPS from the video file counts as exact metadata (attached to the first frame only)
      results.exif = { gps: { ...v.meta.gps }, fields: { Source: "video metadata", Video: v.name, ...(v.meta.created ? { Created: v.meta.created } : {}), ...(v.meta.model ? { Model: v.meta.model } : {}) } };
      log(`video metadata: GPS ${v.meta.gps.lat.toFixed(5)}, ${v.meta.gps.lon.toFixed(5)} from ${v.name}`, "inf");
    }
    imgs[i].results = results; lastResults = results;
    imgs[i].status = Object.keys(results).length ? "done" : "error";
    drop.classList.remove("scanning");
    redrawAll(); renderBatch(); fitPins();
    if (todo.length > 1) await runConsensus();   // live verdict as the batch progresses
  }
  await runConsensus();
  const ef = imgs[active]?.results?.exif?.fields || {};
  const vmeta = imgs[active]?.video?.meta;
  if (vmeta?.created && !ef.DateTimeOriginal) {
    // video creation time is UTC (+ the frame's offset into the clip)
    const d = new Date(new Date(vmeta.created).getTime() + (imgs[active].video.t || 0) * 1000);
    if (!isNaN(d)) { $("#sun-time").value = d.toISOString().slice(0, 16).replace("T", " "); $("#sun-mode").value = "utc"; log(`sun tool: frame time ${d.toISOString().slice(0, 19)}Z from video metadata`); }
  }
  const t = ef.DateTimeOriginal || ef.DateTime;
  const utc = imgs[active]?.results?.exif?.time?.utc;
  if (utc && !imgs[active]?.video) {
    $("#sun-time").value = utc.slice(0, 16); $("#sun-mode").value = "utc";
    log(`sun tool: true UTC time ${utc} loaded from metadata (GPS clock / timezone offset)`);
  } else if (t) {
    $("#sun-time").value = t.replace(/^(\d{4}):(\d{2}):(\d{2})/, "$1-$2-$3");
    const off = ef.OffsetTimeOriginal;
    if (off && /^[+-]\d{2}:\d{2}$/.test(off)) { $("#sun-mode").value = "offset"; $("#sun-offset").value = (+off.slice(0, 3)) + Math.sign(+off.slice(0, 3) || 1) * (+off.slice(4)) / 60; }
    else $("#sun-mode").value = "candidate";
    log(`sun tool: photo time ${t}${off ? " " + off : ""} loaded from EXIF`);
  }
  log("<<< scan complete", "inf");
  if ((document.hidden || !document.hasFocus()) && Date.now() - scanT0 > 8000)
    api("/api/notify", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "Scan complete", body: lastConsensus ? `${lastConsensus.level} ${lastConsensus.confidence}% · ${lastConsensus.exif?.place || lastConsensus.best?.place || ""}` : `${imgs.length} image(s) scanned` }) }).catch(() => {});
  busy = false; $("#run").disabled = false;
});
async function scanImage(i, engines) {
  const results = {}, f = imgs[i].file;
  for (const e of engines) {
    const out = $("#r-" + e);
    out.innerHTML = `<span class="spin">running ${e} </span>`;
    log(e === "geoseer" ? "geoseer: uploading image to geoseeer.com (cloud)…" : `${e}: engaging…${e !== "exif" ? " (first run loads/downloads model)" : ""}`);
    const fd = new FormData(); fd.append("file", f, f.name || "image.png");
    try {
      const r = await api("/api/analyze/" + e, { method: "POST", body: fd });
      results[e] = r.result;
      sfx("blip");
      pinPrefix = imgs.length > 1 ? `IMG${i + 1} · ` : "";
      setPanel(e, RENDER[e](r.result));
      pinPrefix = "";
      log(`${e}: done in ${r.seconds}s`);
    } catch (err) {
      out.innerHTML = `<span class="err">${esc(err.message)}</span>`;
      log(`${e}: ${err.message}`, "err");
    }
    refreshStatus();
  }
  return results;
}
$("#unload").addEventListener("click", async () => {
  await api("/api/unload", { method: "POST" }); log("models unloaded, VRAM released"); refreshStatus();
});

/* ---------------------------------------------------------------- settings */
function applyLook() {
  document.body.className = `accent-${S.accent}` + (S.scanlines ? " scanlines" : "") + (S.glitch ? " glitch" : "")
    + (S.advanced_osint ? " adv-on" : "");
  initMap();
  applyAdvanced();
}
/* Advanced OSINT (GHunt): hidden unless switched on in SETTINGS. The server enforces it too. */
function applyAdvanced() {
  const on = !!S.advanced_osint;
  $$(".adv-only").forEach((el) => el.classList.toggle("hidden", !on));
  if (!on && $(".tab.active")?.classList.contains("adv-only")) $('.tab[data-tab="scan"]').click();
}
$("#adv-toggle").addEventListener("change", async (e) => {
  const el = e.target;
  if (el.checked && !confirm("Turn on Advanced OSINT tools?\n\nGHunt can profile a real person from their Google account. "
      + "Use it only on yourself, with the person's consent, or under an authorised engagement. "
      + "Profiling someone without consent is illegal in most places.")) { el.checked = false; return; }
  try {
    S = await api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ advanced_osint: el.checked }) });
    applyLook();
    if ($('.tab[data-tab="osint"]').classList.contains("active")) loadTools();
    log(`advanced OSINT tools ${el.checked ? "ON" : "OFF"}`, "inf");
  } catch (err) { el.checked = !el.checked; log(`settings: ${err.message}`, "err"); }
});
function fillSettings() {
  $$("[data-k]").forEach((el) => {
    const v = S[el.dataset.k];
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
  });
}
const PACKS = ["latin", "cyrillic", "arabic", "chinese", "japanese", "korean", "thai", "devanagari"];
$("#packs").innerHTML = PACKS.map((p) => `<label class="chk"><input type="checkbox" data-pack="${p}"> ${p}</label>`).join("");
$("#packs").addEventListener("change", () => {
  $('[data-k="ocr_packs"]').value = $$("[data-pack]").filter((x) => x.checked).map((x) => x.dataset.pack).join(",");
});
function fillPacks() {
  const on = (S.ocr_packs || "").split(",");
  $$("[data-pack]").forEach((x) => (x.checked = on.includes(x.dataset.pack)));
}
async function loadSettings() { S = await api("/api/settings"); fillSettings(); fillPacks(); applyLook(); }
function collect() {
  const o = {};
  $$("[data-k]").forEach((el) => (o[el.dataset.k] = el.type === "checkbox" ? el.checked : el.type === "number" || el.type === "range" ? +el.value : el.value));
  return o;
}
$("#save").addEventListener("click", async () => {
  S = await api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(collect()) });
  applyLook(); $("#save-msg").textContent = "// settings written to ~/.config/ghostgrid/settings.json";
});
$("#reset").addEventListener("click", async () => {
  S = await api("/api/settings/reset", { method: "POST" }); fillSettings(); fillPacks(); applyLook(); $("#save-msg").textContent = "// defaults restored";
});
// live preview of look-and-feel
$$('[data-k="accent"],[data-k="scanlines"],[data-k="glitch"],[data-k="map_style"],[data-k="map_enabled"]').forEach((el) => el.addEventListener("change", () => { Object.assign(S, collect()); applyLook(); }));
async function refreshSysinfo() {
  await refreshStatus();
  const s = lastStatus;
  $("#sysinfo").textContent = [
    `device ........ ${s.device}`, `gpu ........... ${s.gpu || "none"}`,
    `vram .......... ${s.vram_total ? (s.vram_used / 2 ** 30).toFixed(2) + " / " + (s.vram_total / 2 ** 30).toFixed(2) + " GiB" : "n/a"}`,
    `models loaded . ${(s.loaded || []).join(", ") || "none"}`, `ollama ........ ${s.ollama ? "online" : "OFFLINE (run: ollama serve)"}`,
    `ollama models . ${(s.ollama_models || []).join(", ") || "none"}`,
    `exiftool ...... ${s.exiftool ? "v" + s.exiftool : "not found"}`,
  ].join("\n");
  $("#exiftool-ver").textContent = s.exiftool ? `ExifTool ${s.exiftool} installed (~/.local/share/exiftool)` : "ExifTool not found: install with  sudo pacman -S perl-image-exiftool";
}

/* ---------------------------------------------------------------- osint */
let curTool = null, tools = [];
async function loadTools() {
  tools = await api("/api/osint/tools");
  $("#tools").innerHTML = tools.map((t) => `
    <div class="tool ${curTool?.id === t.id ? "sel" : ""}" data-id="${t.id}">
      <div><span class="name">${esc(t.cmd)}</span><span class="badge ${t.installed ? "in" : "out"}">${t.installed ? "INSTALLED" : "NOT INSTALLED"}</span></div>
      <div class="desc">${esc(t.desc)}</div>
      <div class="acts">
        ${t.installed
          ? `<button class="btn small primary" data-act="use">USE</button><button class="btn small danger" data-act="uninstall">✕</button>`
          : `<button class="btn small" data-act="install">INSTALL</button>`}
      </div>
    </div>`).join("");
}
$("#tools").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act]"); if (!b) return;
  const t = tools.find((x) => x.id === b.closest(".tool").dataset.id);
  if (b.dataset.act === "use") selectTool(t);
  if (b.dataset.act === "install") stream(`/api/osint/install/${t.id}`, null, t, `installing ${t.pkg} via uv tool…`);
  if (b.dataset.act === "uninstall" && confirm(`Uninstall ${t.cmd}?`)) stream(`/api/osint/uninstall/${t.id}`, null, t);
});
function selectTool(t) {
  curTool = t;
  $("#term-tool").textContent = "// " + t.cmd;
  $("#term-prompt").textContent = `$ ${t.cmd}`;
  $("#term-args").disabled = $("#term-run").disabled = false;
  $("#term-args").placeholder = "e.g. " + t.example;
  $("#term-args").focus();
  loadTools();
}
function termWrite(txt, cls = "") {
  const el = $("#term");
  el.insertAdjacentHTML("beforeend", cls ? `<span class="${cls}">${esc(txt)}</span>` : esc(txt));
  el.scrollTop = el.scrollHeight;
}
let streaming = null;
async function stream(url, body, t, banner) {
  if (streaming) return termWrite("\n[busy, stop the running job first]\n", "err");
  streaming = t;
  $("#term-stop").disabled = false; $("#term-run").disabled = true;
  if (banner) termWrite(`\n>> ${banner}\n`, "inf");
  try {
    const r = await fetch(url, { method: "POST", headers: H, body });
    if (!r.ok) throw new Error((await r.text()) || r.statusText);
    const rd = r.body.getReader(), dec = new TextDecoder();
    for (;;) { const { done, value } = await rd.read(); if (done) break; termWrite(dec.decode(value, { stream: true })); }
  } catch (e) { termWrite(`\n[error] ${e.message}\n`, "err"); }
  streaming = null;
  $("#term-stop").disabled = true; $("#term-run").disabled = !curTool;
  loadTools();
}
function runTool() {
  if (!curTool) return;
  const fd = new FormData(); fd.append("args", $("#term-args").value);
  stream(`/api/osint/run/${curTool.id}`, fd, curTool);
}
$("#term-run").addEventListener("click", runTool);
$("#term-args").addEventListener("keydown", (e) => e.key === "Enter" && runTool());
$("#term-stop").addEventListener("click", () => streaming && api(`/api/osint/stop/${streaming.id}`, { method: "POST" }));
$("#term-clear").addEventListener("click", () => ($("#term").textContent = ""));

/* ---------------------------------------------------------------- consensus */
let ringLayer = null, lastConsensus = null;
function setConsensusPending(engines) {
  if (ringLayer && map) map.removeLayer(ringLayer);
  ringLayer = null;
  const el = $("#r-consensus");
  el.className = "res muted";
  el.innerHTML = engines.filter((e) => e !== "exif").length < 2
    ? "only one model engine selected, so the consensus will be weak. Enable more engines for cross-checking."
    : `<span class="spin">collecting evidence </span>`;
}
async function runConsensus() {
  const el = $("#r-consensus");
  if (imgs[active]) { imgs[active].regions = regions; imgs[active].results = lastResults; }
  const sets = [];
  imgs.forEach((im, i) => {
    if (im.results) sets.push({ results: im.results, weight: 1, group: i });
    im.regions.filter((r) => r.results).forEach((r) => sets.push({ results: r.results, weight: +S.region_weight || 0.7, group: i, region: true }));
  });
  if (!sets.length) sets.push({ results: lastResults || {}, weight: 1, group: 0 });
  if (!sets.some((st) => Object.keys(st.results).some((k) => k !== "exif") || st.results.exif?.gps)) { el.textContent = "no engine output to fuse"; return; }
  if (ringLayer && map) { map.removeLayer(ringLayer); ringLayer = null; }
  candidates = candidates.filter((c) => c.kind !== "consensus");
  log(`consensus: fusing engine outputs${sets.length > 1 ? ` (+${sets.length - 1} region${sets.length > 2 ? "s" : ""})` : ""}…`);
  let c;
  try { c = await api("/api/consensus", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sets }) }); }
  catch (e) { el.innerHTML = `<span class="err">${esc(e.message)}</span>`; return log("consensus: " + e.message, "err"); }
  el.className = "res";
  const lvl = c.level.toLowerCase();
  const b = c.best;
  const badge = (e) => `<span class="eng eng-${e}">${e.toUpperCase()}</span>`;
  let h = `<div class="verdict">
    <div class="meter lvl-${lvl}"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="52" class="trk"/><circle cx="60" cy="60" r="52" class="val"
      style="stroke-dasharray:${(c.confidence / 100) * 326.7} 326.7"/></svg><div class="pct">${c.confidence}<small>%</small></div><div class="lvl">${c.level}</div></div>
    <div class="vbody">`;
  if (c.exif) {
    h += `<div class="vplace">${esc(c.exif.place || "EXIF GPS")}</div>
      <div class="muted">exact coordinates from file metadata · ${c.exif.lat.toFixed(6)}, ${c.exif.lon.toFixed(6)}
      ${c.exif.model_distance_km != null ? ` · models' best guess was ${c.exif.model_distance_km} km away` : ""}</div>`;
  }
  if (b) {
    h += `${c.exif ? `<div class="c muted" style="margin-top:8px">MODEL CONSENSUS</div>` : ""}
      <div class="vplace hit" data-lat="${b.lat}" data-lon="${b.lon}" style="display:block;border:0">${esc(b.place || "unnamed area")}</div>
      <div class="muted">${b.lat.toFixed(4)}, ${b.lon.toFixed(4)} · ±${b.radius_km} km · ${(b.support * 100).toFixed(0)}% of evidence
        · <a href="${gmaps(b.lat, b.lon)}" target="_blank" rel="noopener">MAPS↗</a> · <a class="cmp-link" data-cmp="CONSENSUS: ${esc(b.place || "")}" data-lat="${b.lat}" data-lon="${b.lon}">⇄ COMPARE</a></div>
      <div class="engs">agreeing: ${b.engines.map(badge).join(" ") || "<span class='muted'>none</span>"}
        <span class="muted"> / ${c.engines_used.length} engines with coordinates</span></div>`
      + (c.images ? `<div class="engs">images: ${Array.from({ length: c.images.total }, (_, i) =>
          `<span class="eng ${c.images.agree.includes(i) ? "img-yes" : "img-no"}" title="${c.images.agree.includes(i) ? "points here" : "points elsewhere"}">IMG${i + 1}</span>`).join(" ")}
          <span class="muted"> ${c.images.agree.length}/${c.images.total} agree</span></div>` : "");
  }
  h += `</div><div class="vside">`;
  if (c.countries.length) {
    h += `<div class="c muted">COUNTRY VOTE</div>` + c.countries.slice(0, 4).map((k, i) => `
      <div class="hit" style="cursor:default"><span class="n">${i + 1}</span><span>${esc(k.name)} ${k.engines.map(badge).join(" ")}</span>
      <span>${(k.score * 100).toFixed(0)}%</span><div class="bar"><i style="width:${k.score * 100}%"></i></div></div>`).join("");
  }
  if (c.alternatives.length) {
    h += `<div class="c muted" style="margin-top:8px">ALTERNATIVE AREAS</div>` + c.alternatives.map((a, i) =>
      hitRow("ALT" + (i + 1), a.place || "unnamed", `±${a.radius_km} km · ${a.engines.join(", ")}`, a.support, a.lat, a.lon)).join("");
  }
  h += `</div></div>`;
  if (c.notes.length) h += `<div class="notes">${c.notes.map((n) => `⚠ ${esc(n)}`).join("<br>")}</div>`;
  el.innerHTML = h;

  if (b) {
    candidates.unshift({ kind: "consensus", lat: b.lat, lon: b.lon, label: `CONSENSUS: ${b.place}` });
    c.alternatives.forEach((a, i) => candidates.push({ kind: "consensus", lat: a.lat, lon: a.lon, label: `ALT${i + 1}: ${a.place}` }));
  }
  if (map && b) {
    const col = getComputedStyle(document.body).getPropertyValue("--accent").trim();
    ringLayer = L.layerGroup([
      L.circle([b.lat, b.lon], { radius: b.radius_km * 1000, color: col, weight: 2, dashArray: "6 6", fillColor: col, fillOpacity: 0.08, className: "ring-pulse" }),
      L.circleMarker([b.lat, b.lon], { radius: 6, color: "#fff", weight: 2, fillColor: col, fillOpacity: 1 })
        .bindPopup(`<b>CONSENSUS ${c.confidence}% ${c.level}</b><br>${esc(b.place)}<br>±${b.radius_km} km`),
      ...c.alternatives.map((a) => L.circle([a.lat, a.lon], { radius: a.radius_km * 1000, color: col, weight: 1, dashArray: "2 6", fillOpacity: 0.02 })),
    ]).addTo(map);
    if (!c.exif) map.flyToBounds(L.latLng(b.lat, b.lon).toBounds(Math.max(b.radius_km * 2500, 20000)), { duration: 1.2 });
  }
  log(`consensus: ${c.level} ${c.confidence}% → ${b ? b.place : c.exif?.place || "?"}`, "inf");
  lastConsensus = c; caseTouched();
  sfx("lock", c.level);
}

/* ---------------------------------------------------------------- mapillary verify */
/* street-view matcher: rank spots by how much nearby Mapillary photos look like the target(s).
   cands: [{lat, lon, label, ...}] · files: File/Blob[] · onProgress({stage, done, total}) → result */
async function streetMatch(files, cands, { radius = 250, per = 20, onProgress } = {}) {
  const fd = new FormData();
  files.forEach((f, i) => fd.append("files", f, f.name || `frame${i}.jpg`));
  fd.append("candidates", JSON.stringify(cands)); fd.append("radius", radius); fd.append("per", per);
  const r = await fetch("/api/streetmatch", { method: "POST", body: fd, headers: H });
  if (!r.ok) { let m = r.statusText; try { const j = await r.json(); m = j.detail || j.error || m; } catch {} throw new Error(m); }
  const rd = r.body.getReader(), dec = new TextDecoder();
  let buf = "", result = null;
  for (;;) {
    const { value, done } = await rd.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (!line) continue;
      const ev = JSON.parse(line);
      if (ev.error) throw new Error(ev.error);
      if (ev.result) result = ev.result; else onProgress && onProgress(ev);
    }
  }
  if (!result) throw new Error("street match ended without a result");
  return result;
}
const smPct = (s) => (s == null ? "—" : `${(s * 100).toFixed(1)}%`);
function smProgress(ev) { return `${ev.stage}${ev.total ? ` ${ev.done}/${ev.total}` : ""}`; }
async function scanStreetMatch() {
  const out = $("#r-mly");
  if (!file) { out.innerHTML = `<span class="err">load a target image first</span>`; return; }
  // de-duplicate pins closer than ~150 m; keep the first (consensus first, then engines in scan order)
  const pts = [];
  for (const c of candidates) if (!pts.some((p) => Math.hypot(p.lat - c.lat, (p.lon - c.lon) * Math.cos(c.lat * Math.PI / 180)) < 0.00135)) pts.push(c);
  if (!pts.length) { out.innerHTML = `<span class="err">no pins yet: run a scan (or open a case with markers) first</span>`; return; }
  const btn = $("#sm-run"); btn.disabled = true;
  out.innerHTML = `<span class="spin muted">street match · ${Math.min(pts.length, 40)} spots </span>`;
  try {
    const r = await streetMatch([file], pts.slice(0, 40).map((p) => ({ lat: p.lat, lon: p.lon, label: `${p.kind}: ${p.label}` })),
      { radius: +$("#sm-rad").value || 250, onProgress: (ev) => { out.innerHTML = `<span class="spin muted">${esc(smProgress(ev))} </span>`; } });
    out.innerHTML = `<div class="muted small">${r.photos} street photos within ${r.radius_m} m of ${r.candidates.length} spot(s) · ${r.strength === "clear" ? "clear lead: best match first" : r.decisive ? "weak lead only: check the photos before trusting #1" : "⚠ scores too close to call: treat as a tie"}</div>`
      + r.candidates.map((c, i) => `<div class="hit sm-hit" data-lat="${c.lat}" data-lon="${c.lon}"><span class="n">${i + 1}</span>
        <div>${esc(c.label)}<div class="c">${c.score == null ? esc(c.error || "no photos") : `${smPct(c.score)} match · ${c.photos} photos`}</div>
        ${c.best.length ? `<div class="mly sm-best">${c.best.map((b) => `<a href="${esc(b.url)}" target="_blank" rel="noopener"><img src="${esc(b.thumb)}" loading="lazy" alt=""><span>${smPct(b.sim)} · ${b.dist_m} m</span></a>`).join("")}</div>` : ""}</div>
        <span class="c">${c.rel != null && r.decisive ? `${c.rel}` : ""}</span></div>`).join("");
    $$(".sm-hit", out).forEach((h) => h.addEventListener("click", (e) => { if (!e.target.closest("a")) flyTo(+h.dataset.lat, +h.dataset.lon); }));
    log(`street match: ${r.candidates[0]?.label || "?"} best (${smPct(r.candidates[0]?.score)})${r.decisive ? "" : " · too close to call"}`, "inf");
  } catch (e) { out.innerHTML = `<span class="err">${esc(e.message)}</span>`; log(`street match: ${e.message}`, "err"); }
  finally { btn.disabled = false; }
}
let mlyReq = 0;
async function mapillary(lat, lon) {
  if (!keyState.mapillary) return;
  const id = ++mlyReq, out = $("#r-mly");
  out.className = "res"; out.innerHTML = `<span class="spin">scanning street-level imagery near ${lat.toFixed(4)}, ${lon.toFixed(4)} </span>`;
  try {
    let r = await api(`/api/mapillary?lat=${lat}&lon=${lon}&radius=300`);
    if (!r.images.length) r = await api(`/api/mapillary?lat=${lat}&lon=${lon}&radius=2000`);
    if (id !== mlyReq) return;
    out.innerHTML = r.images.length
      ? `<div class="mly">${r.images.map((m) => `<a href="${esc(m.url)}" target="_blank" rel="noopener"><img src="${esc(m.thumb)}" loading="lazy" alt=""><span>${esc(m.captured)} · ${m.lat.toFixed(4)}, ${m.lon.toFixed(4)}</span></a>`).join("")}</div>
         <div class="row"><button class="btn small" data-cmp="street-level check" data-lat="${lat}" data-lon="${lon}">⇄ COMPARE WITH MY PHOTO</button></div>`
      : `<span class="muted">no Mapillary coverage within 2 km</span>`;
  } catch (e) { if (id === mlyReq) out.innerHTML = `<span class="err">${esc(e.message)}</span>`; }
}

/* ---------------------------------------------------------------- api keys */
let keyState = {};
async function loadKeys() {
  const keys = await api("/api/keys");
  keyState = Object.fromEntries(keys.map((k) => [k.id, k.set]));
  $("#keys").innerHTML = keys.map((k) => `
    <div class="key" data-id="${k.id}">
      <div class="hd"><b>${esc(k.label)}</b><span class="st ${k.set ? "ok" : ""}">${k.set ? "● " + esc(k.masked) : "○ not set"}</span>
        <a href="${esc(k.url)}" target="_blank" rel="noopener">get key ↗</a></div>
      <div class="muted small">${esc(k.desc)}</div>
      <div class="row">
        <input type="password" class="input grow" autocomplete="off" placeholder="${k.set ? "paste to replace" : "paste key"}">
        <button class="btn small primary" data-act="save">SAVE</button>
        ${k.set ? `<button class="btn small" data-act="test">TEST</button><button class="btn small danger" data-act="clear">✕</button>` : ""}
      </div>
      <div class="st res-line small"></div>
    </div>`).join("");
  const g = $("#en-geoseer");
  g.disabled = !keyState.geoseer; if (g.disabled) g.checked = false;
  $("#lbl-geoseer").classList.toggle("disabled", g.disabled);
  syncPanels();
  $("#box-mly").classList.toggle("hidden", !keyState.mapillary);
}
$("#keys").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]"); if (!b) return;
  const row = b.closest(".key"), id = row.dataset.id, line = $(".res-line", row);
  const post = (v) => api("/api/keys", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [id]: v }) });
  if (b.dataset.act === "save") {
    const v = $("input", row).value.trim(); if (!v) return (line.textContent = "paste a key first");
    await post(v); await loadKeys(); log(`api key saved: ${id}`);
  } else if (b.dataset.act === "clear") {
    if (!confirm(`Delete the ${id} key?`)) return;
    await post(""); await loadKeys(); log(`api key removed: ${id}`);
  } else if (b.dataset.act === "test") {
    line.className = "st res-line small"; line.textContent = "testing…";
    const r = await api(`/api/keys/test/${id}`, { method: "POST" });
    line.className = `st res-line small ${r.ok ? "ok" : "bad"}`; line.textContent = (r.ok ? "✓ valid · " : "✗ ") + r.msg;
  }
});

/* ---------------------------------------------------------------- EXIF: embedded previews + tag filter */
$("#r-exif").addEventListener("input", (e) => {
  if (!e.target.matches("[data-exfilter]")) return;
  const q = e.target.value.trim().toLowerCase(), box = e.target.nextElementSibling;
  box.querySelectorAll(".row2").forEach((r) => (r.style.display = !q || r.dataset.t.includes(q) ? "" : "none"));
  box.querySelectorAll("[data-g]").forEach((g) => {
    let n = g.nextElementSibling, any = false;
    while (n && !n.hasAttribute("data-g")) { if (n.style.display !== "none") any = true; n = n.nextElementSibling; }
    g.style.display = any ? "" : "none";
  });
});
$("#r-exif").addEventListener("click", async (e) => {
  const ex = imgs[active]?.results?.exif;
  const v = e.target.dataset.emb ?? e.target.dataset.embAdd;
  if (v == null || !ex?.embedded?.[+v]?.data) return;
  const emb = ex.embedded[+v];
  if (e.target.dataset.emb != null) { const w = window.open(); if (w) w.document.write(`<body style="margin:0;background:#000"><img src="${emb.data}" style="max-width:100%">`); return; }
  const blob = await (await fetch(emb.data)).blob();
  const base = (imgs[active].name || "image").replace(/\.[^.]+$/, "");
  setFiles([new File([blob], `${base}_${emb.tag}.jpg`, { type: blob.type || "image/jpeg" })], true);
  log(`exif: embedded ${emb.tag} (${emb.w}×${emb.h}) added to batch. EXECUTE SCAN to analyse it`, "inf");
});

/* ---------------------------------------------------------------- METADATA TOOLS: sweep + scrub */
let sw = { rows: [], src: "" };
const FLAGCLS = { GPS: "ok", EDITED: "warn", PREVIEW: "warn", "FB/IG": "warn", STRIPPED: "muted" };
$("#mt-sweep-dir").addEventListener("click", () => $("#mt-dir").click());
$("#mt-sweep-files").addEventListener("click", () => $("#mt-files").click());
$("#mt-scrub").addEventListener("click", () => $("#mt-scrub-files").click());
const relName = (f) => f.webkitRelativePath || f.name;
for (const id of ["#mt-dir", "#mt-files"]) $(id).addEventListener("change", async (e) => {
  const fs = [...e.target.files].filter((f) => !/^\.|\/\./.test(relName(f)) && f.size > 0);
  e.target.value = "";
  if (!fs.length) return;
  const src = fs[0].webkitRelativePath ? fs[0].webkitRelativePath.split("/")[0] + "/" : `${fs.length} files`;
  log(`sweep: reading metadata of ${fs.length} file(s) from ${src}…`, "inf");
  const fd = new FormData(); fs.forEach((f) => fd.append("files", f, relName(f)));
  try {
    const r = await api("/api/exif/sweep", { method: "POST", body: fd });
    sw = { rows: r.rows, src };
    log(`sweep: ${r.rows.length} files · ${r.rows.filter((x) => x.gps).length} with GPS · ${r.seconds}s`, "inf");
    $("#sw-title").textContent = src; $("#sw-detail").classList.add("hidden");
    renderSweep(); $("#sw-modal").classList.remove("hidden");
  } catch (err) { log(`sweep: ${err.message}`, "err"); }
});
function swFiltered() {
  const q = $("#sw-q").value.trim().toLowerCase(), g = $("#sw-gps").checked;
  return sw.rows.filter((r) => (!g || r.gps) && (!q || [r.file, r.device, r.lens, r.software, r.iptc, r.serial, r.owner, r.gps?.place, r.flags.join(" ")].join(" ").toLowerCase().includes(q)));
}
function renderSweep() {
  const rows = swFiltered(), R = sw.rows;
  const cnt = (f) => R.filter((x) => x.flags.includes(f)).length;
  const devs = new Set(R.map((x) => x.device).filter(Boolean)), serials = new Set(R.map((x) => x.serial).filter(Boolean));
  $("#sw-stats").innerHTML = [`<span><b>${R.length}</b> files</span>`, `<span class="gps">◉ <b>${cnt("GPS")}</b> with GPS</span>`,
    `<span><b>${cnt("EDITED")}</b> edited</span>`, `<span><b>${cnt("PREVIEW")}</b> with embedded previews</span>`, `<span><b>${cnt("STRIPPED")}</b> stripped</span>`,
    `<span><b>${devs.size}</b> device(s)${devs.size && devs.size <= 4 ? ": " + esc([...devs].join(", ")) : ""}</span>`,
    serials.size ? `<span><b>${serials.size}</b> camera serial(s)</span>` : "", rows.length !== R.length ? `<span>showing <b>${rows.length}</b></span>` : ""].join("");
  $("#sw-body").innerHTML = rows.map((r) => `<tr data-i="${R.indexOf(r)}">
    <td>${esc(r.file)}</td><td>${r.flags.map((f) => `<span class="exflag ${FLAGCLS[f] || "muted"}">${esc(f)}</span>`).join("")}</td>
    <td>${r.gps ? `<span class="g">${r.gps.lat.toFixed(5)}, ${r.gps.lon.toFixed(5)}</span>${r.gps.direction != null ? ` · ${r.gps.direction}°` : ""}<br><span class="muted">${esc(r.gps.place || "")}</span> <a href="${gmaps(r.gps.lat, r.gps.lon)}" target="_blank" rel="noopener">MAPS↗</a>` : `<span class="muted">-</span>`}</td>
    <td>${esc(r.taken)}</td><td>${esc(r.device)}${r.lens ? `<br><span class="muted">${esc(r.lens)}</span>` : ""}</td><td>${esc(r.software)}</td>
    <td>${esc(r.iptc)}</td><td>${esc(r.serial)}${r.owner ? `<br><span class="muted">${esc(r.owner)}</span>` : ""}</td><td>${r.tag_count}</td></tr>`).join("")
    || `<tr><td colspan="9" class="muted">no matching files</td></tr>`;
}
$("#sw-q").addEventListener("input", renderSweep);
$("#sw-gps").addEventListener("change", renderSweep);
$("#sw-close").addEventListener("click", () => $("#sw-modal").classList.add("hidden"));
$("#sw-body").addEventListener("click", (e) => {
  if (e.target.closest("a")) return;
  const tr = e.target.closest("tr[data-i]"); if (!tr) return;
  document.querySelectorAll("#sw-body tr.on").forEach((x) => x.classList.remove("on")); tr.classList.add("on");
  const r = sw.rows[+tr.dataset.i], d = $("#sw-detail");
  d.innerHTML = `<div class="grp">${esc(r.file)} // ALL ${r.tag_count} TAGS</div>` + Object.entries(r.tags).map(([k, v]) => `<div class="row2"><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("");
  d.classList.remove("hidden"); d.scrollIntoView({ block: "nearest" });
});
$("#sw-pin").addEventListener("click", () => {
  const g = swFiltered().filter((r) => r.gps);
  if (!g.length) return log("sweep: no GPS in these files", "err");
  if (!map) initMap();
  g.forEach((r) => { pin("exif", r.gps.lat, r.gps.lon, `${r.file}${r.taken ? " · " + r.taken : ""}`, 0.4); if (r.gps.direction != null) viewCone(r.gps.lat, r.gps.lon, r.gps.direction, r.gps.accuracy_m); });
  fitPins(); $("#sw-modal").classList.add("hidden");
  log(`sweep: ${g.length} GPS location(s) pinned on the map`, "inf");
});
function saveFile(name, text, type) {
  sfx("chime");
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
const csvCell = (v) => { v = String(v ?? ""); if (/^[=+\-@\t\r]/.test(v)) v = "'" + v; return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
const stamp = () => new Date().toISOString().slice(0, 19).replace(/[T:]/g, "-");
$("#sw-csv").addEventListener("click", () => {
  const head = ["file", "flags", "lat", "lon", "place", "direction", "accuracy_m", "maps_link", "taken", "device", "lens", "serial", "software", "iptc_place", "owner", "tag_count"];
  const lines = swFiltered().map((r) => [r.file, r.flags.join(" "), r.gps?.lat, r.gps?.lon, r.gps?.place, r.gps?.direction, r.gps?.accuracy_m, r.gps ? gmaps(r.gps.lat, r.gps.lon) : "", r.taken, r.device, r.lens, r.serial, r.software, r.iptc, r.owner, r.tag_count].map(csvCell).join(","));
  saveFile(`ghostgrid_sweep_${stamp()}.csv`, [head.join(","), ...lines].join("\n"), "text/csv");
});
$("#sw-csvall").addEventListener("click", () => {
  const lines = ["file,tag,value"];
  swFiltered().forEach((r) => { Object.entries(r.tags).forEach(([k, v]) => lines.push([r.file, k, v].map(csvCell).join(","))); if (r.gps) lines.push([r.file, "Google Maps Link", gmaps(r.gps.lat, r.gps.lon)].map(csvCell).join(",")); });
  saveFile(`ghostgrid_sweep_alltags_${stamp()}.csv`, lines.join("\n"), "text/csv");
});
$("#sw-txt").addEventListener("click", () => {
  const out = [`GHOSTGRID METADATA SWEEP · ${sw.src} · ${new Date().toISOString()}`, ""];
  swFiltered().forEach((r) => {
    out.push("_".repeat(20) + ` ${r.file} ` + "_".repeat(20));
    if (!r.tag_count) out.push("no metadata");
    Object.entries(r.tags).forEach(([k, v]) => out.push(`${k} - ${v}`));
    if (r.gps) out.push(`Google Maps Link - ${gmaps(r.gps.lat, r.gps.lon)}`);
    out.push("");
  });
  saveFile(`ghostgrid_sweep_${stamp()}.txt`, out.join("\n"), "text/plain");
});
$("#sw-json").addEventListener("click", () => saveFile(`ghostgrid_sweep_${stamp()}.json`, JSON.stringify({ source: sw.src, created: new Date().toISOString(), files: swFiltered() }, null, 1), "application/json"));

$("#mt-scrub-files").addEventListener("change", async (e) => {
  const fs = [...e.target.files]; e.target.value = "";
  if (!fs.length) return;
  log(`scrub: removing metadata from ${fs.length} file(s)… (originals are not modified)`, "inf");
  const fd = new FormData(); fs.forEach((f) => fd.append("files", f, f.name));
  try {
    const r = await fetch("/api/exif/scrub", { method: "POST", body: fd, headers: { "X-GG-Token": window.GG_TOKEN } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    const rep = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(r.headers.get("X-Scrub-Report") || "W10="), (c) => c.charCodeAt(0))));
    const blob = await r.blob(), a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = `ghostgrid_scrubbed_${stamp()}.zip`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    rep.forEach((x) => log(`scrub: ${x.file} → ${x.out} · ${x.before} → ${x.after} tags${x.left.length ? " · ⚠ still has " + x.left.join(", ") : ""}`, x.left.length ? "err" : ""));
    log(`scrub: done. Clean copies saved as a zip in your Downloads folder`, "inf");
  } catch (err) { log(`scrub: ${err.message}`, "err"); }
});

/* ---------------------------------------------------------------- VIDEO: frame picker */
const VIDEO_EXT = /\.(mp4|m4v|mov|webm|mkv|avi|wmv|flv|3gp|mts|m2ts|ts|mpg|mpeg|ogv)$/i;
const isVideo = (f) => f.type.startsWith("video/") || VIDEO_EXT.test(f.name || "");
const fmtT = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = (t - m * 60).toFixed(1); return `${m}:${s.padStart(4, "0")}`; };
let vid = null;   // { id, name, meta, cands, sel:Set }

async function openVideo(f) {
  if (busy) return log("wait for the current scan to finish", "err");
  log(`video: uploading & analysing ${f.name} (${(f.size / 1e6).toFixed(1)} MB)…`, "inf");
  drop.classList.add("scanning");
  const fd = new FormData(); fd.append("file", f, f.name); fd.append("candidates", "48");
  try {
    const r = await api("/api/video/analyze", { method: "POST", body: fd });
    vid = { id: r.id, name: r.name, meta: r.meta, cands: r.candidates, sel: new Set() };
    log(`video: ${r.candidates.length} candidate frames scored in ${r.seconds}s${r.meta.gps ? " · GPS found in metadata" : ""}`, "inf");
    autoPick(+$("#vid-k").value || 8);
    $("#vid-replace").checked = imgs.length === 0;
    renderVideo();
    $("#vid-modal").classList.remove("hidden");
  } catch (e) { log(`video: ${e.message}`, "err"); }
  drop.classList.remove("scanning");
}
const hamming = (a, b) => { let x = BigInt("0x" + a) ^ BigInt("0x" + b), n = 0; while (x) { n += Number(x & 1n); x >>= 1n; } return n; };
function autoPick(k) {
  const c = vid.cands, maxS = Math.max(...c.map((x) => x.sharp)) || 1;
  const ok = c.filter((x) => x.sharp >= 0.15 * maxS && x.bright >= 18);
  const chosen = [];
  const distinct = (x) => chosen.every((y) => hamming(x.hash, y.hash) >= 10);
  // one per time segment (sharpest that differs from what we have), then fill by sharpness
  for (let s = 0; s < k; s++) {
    const lo = (s * c.length) / k, hi = ((s + 1) * c.length) / k;
    const seg = ok.filter((x) => x.i >= lo && x.i < hi && distinct(x)).sort((a, b) => b.sharp - a.sharp);
    if (seg[0]) chosen.push(seg[0]);
  }
  for (const x of [...ok].sort((a, b) => b.sharp - a.sharp)) { if (chosen.length >= k) break; if (!chosen.includes(x) && distinct(x)) chosen.push(x); }
  vid.sel = new Set(chosen.map((x) => x.i));
  vid.note = chosen.length < k ? ` · only ${chosen.length} distinct sharp frames found (the rest are blurry, dark or near-duplicates)` : "";
}
function renderVideo() {
  const m = vid.meta, maxS = Math.max(...vid.cands.map((x) => x.sharp)) || 1;
  $("#vid-title").textContent = vid.name;
  const bits = [`<span><b>${fmtT(m.duration)}</b> long</span>`, m.width ? `<span><b>${m.width}×${m.height}</b> ${esc(m.codec || "")}</span>` : "",
    m.fps ? `<span><b>${m.fps}</b> fps</span>` : "", m.created ? `<span>recorded <b>${esc(m.created)}</b></span>` : "",
    m.make || m.model ? `<span>device <b>${esc([m.make, m.model].filter(Boolean).join(" "))}</b></span>` : "",
    m.gps ? `<span class="gps">◉ GPS in file: ${m.gps.lat.toFixed(5)}, ${m.gps.lon.toFixed(5)} ${m.gps.place ? "· " + esc(m.gps.place) : ""} <a href="${gmaps(m.gps.lat, m.gps.lon)}" target="_blank" rel="noopener" style="color:var(--ok)">MAPS↗</a></span>`
          : `<span>no GPS in file metadata</span>`];
  $("#vid-meta").innerHTML = bits.filter(Boolean).join("");
  $("#vid-grid").innerHTML = vid.cands.map((x) => `
    <div class="vf ${vid.sel.has(x.i) ? "sel" : ""} ${x.sharp < 0.15 * maxS ? "blurry" : x.bright < 18 ? "dark" : ""}" data-i="${x.i}" title="sharpness ${x.sharp}">
      <img src="${x.thumb}" alt=""><span class="vt">${fmtT(x.t)}</span><span class="vck">${vid.sel.has(x.i) ? "✓" : ""}</span>
      <div class="sb"><i style="width:${Math.max(3, (x.sharp / maxS) * 100)}%"></i></div>
    </div>`).join("");
  $("#vid-count").textContent = `${vid.sel.size} of ${vid.cands.length} frames selected${vid.note || ""}`;
  $("#vid-add").disabled = !vid.sel.size;
}
$("#vid-grid").addEventListener("click", (e) => {
  const c = e.target.closest(".vf"); if (!c) return;
  vid.note = "";
  const i = +c.dataset.i; vid.sel.has(i) ? vid.sel.delete(i) : vid.sel.add(i); renderVideo();
});
$("#vid-auto").addEventListener("click", () => { autoPick(+$("#vid-k").value || 8); renderVideo(); });
$("#vid-all").addEventListener("click", () => { vid.sel = new Set(vid.cands.map((x) => x.i)); renderVideo(); });
$("#vid-none").addEventListener("click", () => { vid.sel.clear(); renderVideo(); });
$("#vid-close").addEventListener("click", () => $("#vid-modal").classList.add("hidden"));
$("#vid-add").addEventListener("click", async () => {
  const picks = vid.cands.filter((x) => vid.sel.has(x.i)).sort((a, b) => a.t - b.t);
  $("#vid-add").disabled = true; $("#vid-add").innerHTML = `<span class="spin">LOADING FRAMES </span>`;
  const files = [];
  for (const [n, x] of picks.entries()) {
    const r = await fetch(`/api/video/${vid.id}/frame/${x.i}?t=${encodeURIComponent(window.GG_TOKEN)}`);
    if (!r.ok) { log(`video: frame ${fmtT(x.t)} failed (${r.status})`, "err"); continue; }
    const base = (vid.name || "video").replace(/\.[^.]+$/, "");
    const f = new File([await r.blob()], `${base}@${fmtT(x.t).replace(":", "m")}s.jpg`, { type: "image/jpeg" });
    f._video = { id: vid.id, name: vid.name, t: x.t, meta: vid.meta, first: n === 0 };
    files.push(f);
  }
  $("#vid-add").textContent = "⊕ ADD FRAMES TO BATCH";
  $("#vid-modal").classList.add("hidden");
  if (files.length) { setFiles(files, !$("#vid-replace").checked && imgs.length > 0); log(`video: ${files.length} frames added to batch. EXECUTE SCAN to analyse them`, "inf"); }
});

/* ---------------------------------------------------------------- REGIONS: crop, zoom & enhance */
let regions = [], lastResults = null, origImg = null, cropStart = null, regionSeq = 0, zmRegion = null;
const DEF_ENH = { zoom: 2, contrast: 1, brightness: 1, sharpen: 0, gray: false, invert: false };
const cropSvg = $("#crop-svg");

$("#crop-mode").addEventListener("click", () => {
  if (!file) return log("load an image first", "err");
  const on = drop.classList.toggle("cropping");
  $("#crop-mode").classList.toggle("on", on);
  $("#crop-hint").textContent = on ? "drag on the image · click ▭ again when done" : "drag a box around a sign, building or detail";
});
const natPt = (e) => {
  const r = $("#preview").getBoundingClientRect();
  return [Math.max(0, Math.min(origImg.naturalWidth, ((e.clientX - r.left) / r.width) * origImg.naturalWidth)),
          Math.max(0, Math.min(origImg.naturalHeight, ((e.clientY - r.top) / r.height) * origImg.naturalHeight))];
};
cropSvg.addEventListener("mousedown", (e) => { e.preventDefault(); e.stopPropagation(); cropStart = natPt(e); });
cropSvg.addEventListener("click", (e) => e.stopPropagation());
window.addEventListener("mousemove", (e) => {
  if (!cropStart) return;
  const [x, y] = natPt(e);
  drawCropRects({ x: Math.min(x, cropStart[0]), y: Math.min(y, cropStart[1]), w: Math.abs(x - cropStart[0]), h: Math.abs(y - cropStart[1]) });
});
window.addEventListener("mouseup", (e) => {
  if (!cropStart) return;
  const [x, y] = natPt(e), r = { x: Math.min(x, cropStart[0]), y: Math.min(y, cropStart[1]), w: Math.abs(x - cropStart[0]), h: Math.abs(y - cropStart[1]) };
  cropStart = null;
  const minSide = Math.max(12, origImg.naturalWidth * 0.01);
  if (r.w < minSide || r.h < minSide) return drawCropRects();
  const reg = { id: "R" + ++regionSeq, x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.w), h: Math.round(r.h), enh: { ...DEF_ENH }, results: null };
  reg.enh.zoom = Math.max(reg.w, reg.h) < 500 ? 3 : Math.max(reg.w, reg.h) < 1000 ? 2 : 1;
  regions.push(reg); renderRegions();
  log(`region ${reg.id} selected (${reg.w}×${reg.h}px)`);
});
function drawCropRects(live) {
  const fs = Math.max(14, (origImg?.naturalWidth || 1000) / 45);
  cropSvg.innerHTML = regions.map((r) => `<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}"/><text x="${r.x + 4}" y="${r.y + fs + 2}" style="font-size:${fs}px">${r.id}</text>`).join("")
    + (live ? `<rect class="live" x="${live.x}" y="${live.y}" width="${live.w}" height="${live.h}"/>` : "");
}

// render the (enhanced) crop at full resolution → canvas
function renderCrop(r, maxSide = 2048) {
  const e = r.enh, sc = Math.min(e.zoom, maxSide / Math.max(r.w, r.h));
  const W = Math.max(1, Math.round(r.w * sc)), H = Math.max(1, Math.round(r.h * sc));
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const x = c.getContext("2d", { willReadFrequently: true });
  x.imageSmoothingEnabled = true; x.imageSmoothingQuality = "high";
  x.filter = `contrast(${e.contrast}) brightness(${e.brightness}) grayscale(${e.gray ? 1 : 0}) invert(${e.invert ? 1 : 0})`;
  x.drawImage(origImg, r.x, r.y, r.w, r.h, 0, 0, W, H);
  x.filter = "none";
  if (e.sharpen > 0) sharpen(x, W, H, e.sharpen * 0.35);
  return { canvas: c, scale: sc };
}
function sharpen(x, W, H, a) {
  const src = x.getImageData(0, 0, W, H), d = src.data, o = new Uint8ClampedArray(d), k = 1 + 4 * a;
  for (let y = 1; y < H - 1; y++) for (let i = 1; i < W - 1; i++) {
    const p = (y * W + i) * 4;
    for (let ch = 0; ch < 3; ch++)
      o[p + ch] = k * d[p + ch] - a * (d[p - 4 + ch] + d[p + 4 + ch] + d[p - W * 4 + ch] + d[p + W * 4 + ch]);
  }
  src.data.set(o); x.putImageData(src, 0, 0);
}
function autoEnhance(r) {
  const c = document.createElement("canvas"), s = Math.min(1, 400 / Math.max(r.w, r.h));
  c.width = Math.max(1, r.w * s); c.height = Math.max(1, r.h * s);
  const x = c.getContext("2d"); x.drawImage(origImg, r.x, r.y, r.w, r.h, 0, 0, c.width, c.height);
  const d = x.getImageData(0, 0, c.width, c.height).data, L = [];
  for (let i = 0; i < d.length; i += 4) L.push(0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]);
  L.sort((a, b) => a - b);
  const lo = L[Math.floor(L.length * 0.02)], hi = L[Math.floor(L.length * 0.98)], mean = L.reduce((a, b) => a + b, 0) / L.length;
  r.enh.contrast = +Math.min(2.5, Math.max(1, 200 / Math.max(20, hi - lo))).toFixed(2);
  r.enh.brightness = +Math.min(1.8, Math.max(0.7, 120 / Math.max(20, mean))).toFixed(2);
  r.enh.sharpen = Math.max(r.w, r.h) < 800 ? 1.5 : 1;
  r.enh.zoom = Math.max(r.w, r.h) < 400 ? 4 : Math.max(r.w, r.h) < 800 ? 3 : Math.max(r.w, r.h) < 1200 ? 2 : 1;
}

function renderRegions() {
  drawCropRects();
  $("#crop-scan-all").disabled = !regions.length;
  $("#regions").innerHTML = regions.map((r) => `
    <div class="region" data-id="${r.id}">
      <canvas width="192" height="144" data-act="zoom" title="zoom & enhance"></canvas>
      <div>
        <div class="rh"><b>${r.id}</b><span class="muted small">${r.w}×${r.h}px · ${r.enh.zoom}× zoom</span>
          <button class="btn small" data-act="zoom">🔍</button><button class="btn small primary" data-act="scan">▶ SCAN</button>
          <button class="btn small danger" data-act="del">✕</button></div>
        <div class="rsum">${r.busy ? `<span class="spin">scanning </span>` : r.results ? regionSummary(r) : `<span class="muted">not scanned</span>`}</div>
      </div>
    </div>`).join("");
  regions.forEach((r) => {
    const cv = $(`.region[data-id="${r.id}"] canvas`), x = cv.getContext("2d"), { canvas } = renderCrop(r, 400);
    const s = Math.min(cv.width / canvas.width, cv.height / canvas.height);
    x.fillStyle = "#000"; x.fillRect(0, 0, cv.width, cv.height);
    x.drawImage(canvas, (cv.width - canvas.width * s) / 2, (cv.height - canvas.height * s) / 2, canvas.width * s, canvas.height * s);
  });
}
function regionSummary(r) {
  const R = r.results, out = [];
  if (R.ocr) out.push(`<span class="k">OCR</span> ${R.ocr.lines.length ? esc(R.ocr.lines.slice(0, 3).map((l) => l.text).join(" · ")) : "no text"}`
    + (R.ocr.clues.length ? ` <span class="k">→</span> ${esc(R.ocr.clues.map((c) => c.value).slice(0, 4).join(", "))}` : ""));
  if (R.geoclip?.[0]) out.push(`<span class="k">GEOCLIP</span> ${esc(R.geoclip[0].place)}`);
  if (R.streetclip) out.push(`<span class="k">STREETCLIP</span> ${esc(R.streetclip.countries[0]?.name || "?")}${R.streetclip.cities[0] ? " / " + esc(R.streetclip.cities[0].name) : ""}`);
  if (R.vlm?.final) out.push(`<span class="k">VLM</span> ${esc([R.vlm.final.city, R.vlm.final.country].filter((x) => x && x !== "unknown").join(", "))}`);
  if (R.geoseer?.locations?.[0]) out.push(`<span class="k">GEOSEER</span> ${esc(R.geoseer.locations[0].place)}`);
  return out.join("<br>") || `<span class="muted">no output</span>`;
}
function pinRegion(r, drawSvg = true) {
  const R = r.results, p = `${r.id} · `;
  (R.geoclip || []).slice(0, 3).forEach((x) => pin("geoclip", x.lat, x.lon, p + x.place, 0.5));
  (R.streetclip?.cities || []).slice(0, 2).forEach((x) => pin("streetclip", x.lat, x.lon, p + x.name, 0.5));
  if (R.vlm?.final?.lat != null) pin("vlm", R.vlm.final.lat, R.vlm.final.lon, p + R.vlm.final.matched, 0.6);
  (R.ocr?.places || []).slice(0, 3).forEach((x) => pin("ocr", x.lat, x.lon, `${p}"${x.match}" → ${x.name}`, 0.6));
  (R.geoseer?.locations || []).slice(0, 3).forEach((x) => pin("geoseer", x.lat, x.lon, p + x.place, 0.5));
  // map OCR boxes from the zoomed crop back onto the full image
  if (drawSvg && R.ocr?.lines?.length) {
    const svg = $("#ocr-svg");
    if (!svg.getAttribute("viewBox") || svg.getAttribute("viewBox").startsWith("0 0 0"))
      svg.setAttribute("viewBox", `0 0 ${origImg.naturalWidth} ${origImg.naturalHeight}`);
    svg.insertAdjacentHTML("beforeend", R.ocr.lines.map((l) =>
      `<polygon class="reg" points="${l.box.map(([bx, by]) => `${r.x + bx / r.scale},${r.y + by / r.scale}`).join(" ")}"><title>${esc(r.id + ": " + l.text)}</title></polygon>`).join(""));
  }
}
async function scanRegion(r, refresh = true) {
  if (busy) return log("wait for the current scan to finish", "err");
  const engines = ["ocr", "geoclip", "streetclip", "vlm", "geoseer"].filter((e) => $("#en-" + e).checked && !$("#en-" + e).disabled && (e !== "vlm" || S.vlm_enabled));
  if (!engines.length) return log("no engines ticked (EXIF doesn't apply to crops)", "err");
  busy = true; $("#run").disabled = true; r.busy = true; renderRegions();
  const { canvas, scale } = renderCrop(r);
  r.scale = scale;
  const blob = await new Promise((res) => canvas.toBlob(res, "image/jpeg", 0.95));
  log(`${r.id}: scanning ${canvas.width}×${canvas.height}px crop [${engines.join(", ")}]`, "inf");
  const res = {};
  for (const e of engines) {
    const fd = new FormData(); fd.append("file", blob, `region_${r.id}.jpg`);
    try { const out = await api("/api/analyze/" + e, { method: "POST", body: fd }); res[e] = out.result; log(`${r.id} ${e}: done in ${out.seconds}s`); }
    catch (err) { log(`${r.id} ${e}: ${err.message}`, "err"); }
  }
  r.results = res; r.busy = false; busy = false; $("#run").disabled = false;
  if (imgs[active]) imgs[active].regions = regions;
  renderRegions(); redrawAll(); fitPins();
  if (refresh) await runConsensus();
}
$("#crop-scan-all").addEventListener("click", async () => {
  for (const r of regions) await scanRegion(r, false);
  await runConsensus();
});
$("#regions").addEventListener("click", (e) => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const r = regions.find((x) => x.id === b.closest(".region").dataset.id);
  if (b.dataset.act === "zoom") openZoom(r);
  if (b.dataset.act === "scan") scanRegion(r);
  if (b.dataset.act === "del") {
    regions = regions.filter((x) => x !== r); if (imgs[active]) imgs[active].regions = regions; renderRegions();
    if (r.results) { log(`${r.id} removed; rescan the full image to clear its pins`); runConsensus(); }
  }
});

// zoom & enhance modal
function openZoom(r) {
  zmRegion = r; $("#zoom-modal").classList.remove("hidden"); $("#zm-title").textContent = r.id;
  syncZoomCtl(); drawZoom();
}
function syncZoomCtl() {
  $$(".zm-ctl [data-e]").forEach((el) => {
    const v = zmRegion.enh[el.dataset.e];
    if (el.type === "checkbox") el.checked = v; else el.value = v;
    const lab = $(`#zm-${el.dataset.e}-v`); if (lab) lab.textContent = el.dataset.e === "zoom" ? `${v}×` : v;
  });
}
function drawZoom() {
  const { canvas, scale } = renderCrop(zmRegion), z = $("#zm-canvas");
  z.width = canvas.width; z.height = canvas.height; z.getContext("2d").drawImage(canvas, 0, 0);
  $("#zm-size").textContent = `${zmRegion.w}×${zmRegion.h}px → ${canvas.width}×${canvas.height}px sent to engines`;
}
$$(".zm-ctl [data-e]").forEach((el) => el.addEventListener("input", () => {
  zmRegion.enh[el.dataset.e] = el.type === "checkbox" ? el.checked : +el.value;
  syncZoomCtl(); drawZoom();
}));
$("#zm-enhance").addEventListener("click", () => {
  autoEnhance(zmRegion); syncZoomCtl();
  const v = $(".zm-view"); v.classList.remove("enhancing"); void v.offsetWidth; v.classList.add("enhancing");
  setTimeout(drawZoom, 350);
});
$("#zm-reset").addEventListener("click", () => { zmRegion.enh = { ...DEF_ENH }; syncZoomCtl(); drawZoom(); });
const closeZoom = () => { $("#zoom-modal").classList.add("hidden"); renderRegions(); };
$("#zm-close").addEventListener("click", closeZoom);
$("#zoom-modal").addEventListener("click", (e) => e.target.id === "zoom-modal" && closeZoom());
document.addEventListener("keydown", (e) => e.key === "Escape" && !$("#zoom-modal").classList.contains("hidden") && closeZoom());
$("#zm-scan").addEventListener("click", () => { const r = zmRegion; closeZoom(); scanRegion(r); });

/* ---------------------------------------------------------------- INSTAGRAM */
const ig = { target: null, posts: [], dl: new Set(), sel: new Set(), session: "", lb: null };
const igImg = (u) => `/api/insta/img?u=${encodeURIComponent(u)}&t=${encodeURIComponent(window.GG_TOKEN)}`;
const igLog = (t, cls = "") => { const el = $("#ig-log"); el.insertAdjacentHTML("beforeend", cls ? `<span class="${cls}">${esc(t)}</span>` : esc(t)); el.scrollTop = el.scrollHeight; };

async function igStatus() {
  const s = await api("/api/insta/status");
  $("#ig-status").innerHTML = s.installed
    ? `<span class="st-ok">● instaloader ${esc(s.version)}</span> · saves to <code>${esc(s.dir)}</code>`
    : `<span class="st-mismatch">○ instaloader not installed</span>`;
  $("#ig-install").classList.remove("hidden");
  $("#ig-login-cmd").textContent = s.login_cmd;
  const cur = $("#ig-session").value || S.insta_session || "";
  $("#ig-session").innerHTML = `<option value="">anonymous (public posts, heavily rate-limited)</option>`
    + s.sessions.map((n) => `<option value="${esc(n)}">@${esc(n)}</option>`).join("");
  if (s.sessions.includes(cur)) $("#ig-session").value = cur;
  $("#ig-fetch").disabled = !s.installed;
}
$("#ig-session").addEventListener("change", () => {
  ig.session = $("#ig-session").value;
  api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ insta_session: ig.session }) });
});
$("#ig-install").addEventListener("click", async () => {
  igLog("installing instaloader…\n", "inf");
  const r = await fetch("/api/insta/install", { method: "POST", headers: H });
  const rd = r.body.getReader(), dec = new TextDecoder();
  for (;;) { const { done, value } = await rd.read(); if (done) break; igLog(dec.decode(value, { stream: true })); }
  igStatus();
});

async function igFetch(more = false) {
  const target = $("#ig-target").value.trim();
  if (!target) return;
  ig.session = $("#ig-session").value;
  const btn = more ? $("#ig-more") : $("#ig-fetch");
  btn.disabled = true; btn.dataset.t = btn.dataset.t || btn.textContent; btn.innerHTML = `<span class="spin">LOADING </span>`;
  igBusy("fetch", true, more);
  if (!more) { ig.posts = []; ig.sel.clear(); $("#ig-grid").innerHTML = `<div class="muted"><span class="spin">contacting Instagram </span></div>`; }
  try {
    const r = await api("/api/insta/profile", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target, limit: +$("#ig-limit").value || 24, more, session: ig.session }) });
    ig.target = r.profile.username; ig.dl = new Set(r.downloaded);
    ig.posts.push(...r.posts);
    igProfile(r.profile, r.locked);
    igGrid();
    $("#ig-more").classList.toggle("hidden", !r.has_more);
    if (r.stopped) igLog(`■ stopped: kept ${r.posts.length} post(s) loaded before stopping. LOAD MORE continues from here\n`, "inf");
    log(`instagram: @${r.profile.username} · ${ig.posts.length} posts previewed${r.stopped ? " (stopped)" : ""}`);
  } catch (e) {
    $("#ig-grid").innerHTML = more ? $("#ig-grid").innerHTML : `<div class="err">${esc(e.message)}</div>`;
    igLog(`${e.message.startsWith("stopped") ? "■" : "✗"} ${e.message}\n`, e.message.startsWith("stopped") ? "inf" : "err");
  }
  btn.disabled = false; btn.textContent = btn.dataset.t;
  igBusy("fetch", false);
}
function igBusy(kind, on, more = false) {
  if (kind === "fetch") {
    $("#ig-stop-fetch").disabled = !on;
    $("#ig-stop-more").classList.toggle("hidden", !(on && more));
    $("#ig-fetch").disabled = on; $("#ig-dl").disabled = on || !ig.sel.size;
  } else {
    $("#ig-stop-dl").disabled = !on;
    $("#ig-fetch").disabled = on; $("#ig-more").disabled = on;
  }
}
async function igStop(btn) {
  btn.disabled = true; btn.textContent = "■ STOPPING…";
  igLog("■ stop requested, finishing the current request…\n", "inf");
  try { await api("/api/insta/stop", { method: "POST" }); } catch (e) { igLog(`✗ ${e.message}\n`, "err"); }
  setTimeout(() => (btn.textContent = "■ STOP"), 400);
}
$("#ig-stop-fetch").addEventListener("click", (e) => igStop(e.currentTarget));
$("#ig-stop-more").addEventListener("click", (e) => igStop(e.currentTarget));
$("#ig-stop-dl").addEventListener("click", (e) => igStop(e.currentTarget));
$("#ig-fetch").addEventListener("click", () => igFetch(false));
$("#ig-target").addEventListener("keydown", (e) => e.key === "Enter" && igFetch(false));
$("#ig-more").addEventListener("click", () => igFetch(true));

function igProfile(p, locked) {
  $("#ig-profile-box").classList.remove("hidden");
  const n = (x) => (x == null ? "?" : x.toLocaleString());
  $("#ig-profile").innerHTML = `<div class="ig-prof"><img src="${igImg(p.pic)}" alt="">
    <div><div class="nm">@${esc(p.username)} ${p.verified ? "✔" : ""}</div><div class="muted">${esc(p.full_name || "")}</div>
    ${p.private ? `<div class="st-weak small">🔒 private${locked ? " · posts hidden (your session doesn't follow this account)" : ""}</div>` : ""}</div></div>
    <div class="ig-stats"><span><b>${n(p.posts)}</b> posts</span><span><b>${n(p.followers)}</b> followers</span><span><b>${n(p.following)}</b> following</span></div>
    ${p.bio ? `<div class="ig-bio">${esc(p.bio)}</div>` : ""}
    ${p.external_url ? `<div class="small"><a href="${esc(p.external_url)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(p.external_url)}</a></div>` : ""}`;
}
function igGrid() {
  const hide = $("#ig-hide-dl").checked;
  $("#ig-grid").innerHTML = ig.posts.length ? ig.posts.map((p, i) => `
    <div class="ig-cell ${ig.sel.has(p.shortcode) ? "sel" : ""} ${hide && ig.dl.has(p.shortcode) ? "hidden-dl" : ""}" data-i="${i}">
      <img src="${igImg(p.thumb)}" loading="lazy" alt="">
      <div class="ck" data-ck="1">${ig.sel.has(p.shortcode) ? "✓" : ""}</div>
      <div class="badges">${p.pinned ? "<span>📌</span>" : ""}${p.is_video ? "<span>▶ video</span>" : ""}${p.carousel ? "<span>❐ album</span>" : ""}${ig.dl.has(p.shortcode) ? `<span class="dl">✓ saved</span>` : ""}</div>
      <div class="foot"><span>${esc(p.date.slice(0, 10))}</span><span>♥ ${p.likes?.toLocaleString() ?? "?"}</span></div>
    </div>`).join("") : `<div class="muted">no posts visible</div>`;
  $("#ig-gal-info").textContent = ig.posts.length ? `${ig.posts.length} loaded · ${ig.dl.size} already downloaded` : "";
  igSelCount();
}
function igSelCount() {
  $("#ig-selcount").textContent = `${ig.sel.size} selected${ig.target ? " from @" + ig.target : ""}`;
  $("#ig-dl").disabled = !ig.sel.size;
}
function igToggle(sc) {
  ig.sel.has(sc) ? ig.sel.delete(sc) : ig.sel.add(sc);
  const i = ig.posts.findIndex((p) => p.shortcode === sc), cell = $(`.ig-cell[data-i="${i}"]`);
  if (cell) { cell.classList.toggle("sel", ig.sel.has(sc)); $(".ck", cell).textContent = ig.sel.has(sc) ? "✓" : ""; }
  igSelCount();
}
$("#ig-grid").addEventListener("click", (e) => {
  const cell = e.target.closest(".ig-cell"); if (!cell) return;
  const p = ig.posts[+cell.dataset.i];
  if (e.target.closest("[data-ck]") || e.shiftKey || e.ctrlKey) igToggle(p.shortcode); else igOpen(+cell.dataset.i);
});
$("#ig-all").addEventListener("click", () => { ig.posts.forEach((p) => ig.sel.add(p.shortcode)); igGrid(); });
$("#ig-none").addEventListener("click", () => { ig.sel.clear(); igGrid(); });
$("#ig-new").addEventListener("click", () => { ig.sel = new Set(ig.posts.filter((p) => !ig.dl.has(p.shortcode)).map((p) => p.shortcode)); igGrid(); });
$("#ig-hide-dl").addEventListener("change", igGrid);

// lightbox
async function igOpen(i) {
  const p = ig.posts[i]; if (!p) return;
  ig.lb = { i, page: 0, items: [{ url: p.thumb, is_video: p.is_video }], detail: null };
  $("#ig-lightbox").classList.remove("hidden");
  $("#ig-lb-title").textContent = `@${ig.target} · ${p.shortcode}`;
  $("#ig-lb-link").href = `https://www.instagram.com/p/${p.shortcode}/`;
  $("#ig-lb-meta").innerHTML = `${esc(p.date.replace("T", " "))} UTC · ♥ ${p.likes?.toLocaleString() ?? "?"} · 💬 ${p.comments?.toLocaleString() ?? "?"}`;
  $("#ig-lb-caption").textContent = p.caption || "";
  igLbSel(); igLbDraw();
  if (p.carousel || p.is_video) {
    $("#ig-lb-pages").innerHTML = `<span class="spin">loading full post </span>`;
    try {
      const d = await api(`/api/insta/post/${p.shortcode}?session=${encodeURIComponent(ig.session)}`);
      if (ig.lb?.i !== i) return;
      ig.lb.items = d.items; ig.lb.detail = d; $("#ig-lb-caption").textContent = d.caption; igLbDraw();
    } catch (e) { $("#ig-lb-pages").textContent = e.message; }
  }
}
function igLbDraw() {
  const it = ig.lb.items[ig.lb.page];
  $("#ig-lb-view").innerHTML = it.is_video && it.video_url
    ? `<video src="${igImg(it.video_url)}" controls autoplay muted loop poster="${igImg(it.url)}"></video>`
    : `<img src="${igImg(it.url)}" alt="">`;
  $("#ig-lb-pages").textContent = ig.lb.items.length > 1 ? `${ig.lb.page + 1} / ${ig.lb.items.length}` : "";
}
function igLbSel() {
  const sc = ig.posts[ig.lb.i].shortcode, on = ig.sel.has(sc);
  $("#ig-lb-sel").textContent = on ? "☑ SELECTED" : "☐ SELECT";
  $("#ig-lb-sel").classList.toggle("primary", !on);
}
function igStep(d) {
  const L = ig.lb;
  if (L.page + d >= 0 && L.page + d < L.items.length) { L.page += d; return igLbDraw(); }
  const n = L.i + d; if (n >= 0 && n < ig.posts.length) igOpen(n);
}
$("#ig-prev").addEventListener("click", () => igStep(-1));
$("#ig-next").addEventListener("click", () => igStep(1));
$("#ig-lb-sel").addEventListener("click", () => { igToggle(ig.posts[ig.lb.i].shortcode); igLbSel(); });
const igClose = () => { $("#ig-lightbox").classList.add("hidden"); $("#ig-lb-view").innerHTML = ""; ig.lb = null; };
$("#ig-lb-close").addEventListener("click", igClose);
$("#ig-lightbox").addEventListener("click", (e) => e.target.id === "ig-lightbox" && igClose());
document.addEventListener("keydown", (e) => {
  if (!ig.lb) return;
  if (e.key === "Escape") igClose();
  else if (e.key === "ArrowLeft") igStep(-1);
  else if (e.key === "ArrowRight") igStep(1);
  else if (e.key === " ") { e.preventDefault(); igToggle(ig.posts[ig.lb.i].shortcode); igLbSel(); }
});

// download
$("#ig-dl").addEventListener("click", async () => {
  if (!ig.sel.size) return;
  const codes = ig.posts.filter((p) => ig.sel.has(p.shortcode)).map((p) => p.shortcode);
  $("#ig-dl").disabled = true;
  igBusy("dl", true);
  igLog(`>> downloading ${codes.length} post(s) from @${ig.target}\n`, "inf");
  try {
    const r = await fetch("/api/insta/download", { method: "POST", headers: { ...H, "Content-Type": "application/json" },
      body: JSON.stringify({ target: ig.target, shortcodes: codes, videos: $("#ig-videos").checked, metadata: $("#ig-meta").checked, session: ig.session }) });
    if (!r.ok) throw new Error(await r.text());
    const rd = r.body.getReader(), dec = new TextDecoder();
    for (;;) {
      const { done, value } = await rd.read(); if (done) break;
      const t = dec.decode(value, { stream: true }); igLog(t);
      for (const m of t.matchAll(/✓ ([A-Za-z0-9_-]+)/g)) { ig.dl.add(m[1]); ig.sel.delete(m[1]); }
    }
  } catch (e) { igLog(`✗ ${e.message}\n`, "err"); }
  igBusy("dl", false);
  igGrid();
});
$("#ig-open").addEventListener("click", () => api("/api/insta/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target: ig.target || "" }) }));

/* ---------------------------------------------------------------- SUN / SHADOW */
let sunMap = null, sunLayer = null, sunImgDirty = true, sunImg = null, drawMode = null, extraCands = [];
const lines = { obj: null, sh: null };
const cv = $("#sun-canvas"), ctx = cv.getContext("2d");

function openSun() {
  if (!sunMap) {
    sunMap = L.map("sun-map", { worldCopyJump: true }).setView([20, 0], 2);
    L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}", { maxZoom: 16, attribution: "© Esri" }).addTo(sunMap);
    sunLayer = L.layerGroup().addTo(sunMap);
    sunMap.on("click", (e) => {
      const ll = e.latlng.wrap();
      extraCands.push({ kind: "manual", lat: ll.lat, lon: ll.lng, label: `manual ${ll.lat.toFixed(3)}, ${ll.lng.toFixed(3)}` });
      L.circleMarker(ll, { radius: 6, color: "#fff", weight: 2, fillOpacity: 0.2 }).addTo(sunLayer);
      $("#sun-hint").textContent = `${extraCands.length} manual candidate(s) added`;
    });
  }
  setTimeout(() => sunMap.invalidateSize(), 60);
  if (sunImgDirty && file) {
    sunImg = new Image();
    sunImg.onload = () => {
      const maxW = cv.parentElement.clientWidth - 2, scale = Math.min(1, maxW / sunImg.width, 520 / sunImg.height);
      cv.width = Math.round(sunImg.width * scale); cv.height = Math.round(sunImg.height * scale);
      cv.classList.add("on"); $("#sun-noimg").classList.add("hidden");
      lines.obj = lines.sh = null; redraw();
    };
    sunImg.src = $("#preview").src;
    sunImgDirty = false;
  }
}

function redraw() {
  if (!sunImg) return;
  ctx.drawImage(sunImg, 0, 0, cv.width, cv.height);
  const draw = (l, col, label) => {
    if (!l) return;
    ctx.strokeStyle = col; ctx.lineWidth = 3; ctx.shadowColor = col; ctx.shadowBlur = 8;
    ctx.beginPath(); ctx.moveTo(l[0], l[1]); ctx.lineTo(l[2], l[3]); ctx.stroke();
    ctx.shadowBlur = 0; ctx.fillStyle = col; ctx.font = "bold 13px monospace";
    ctx.fillText(label, l[2] + 6, l[3] - 6);
    [[l[0], l[1]], [l[2], l[3]]].forEach(([x, y]) => { ctx.beginPath(); ctx.arc(x, y, 4, 0, 7); ctx.fill(); });
  };
  draw(lines.obj, "#00f0ff", "OBJECT"); draw(lines.sh, "#ff2bd6", "SHADOW");
  if (lines.obj && lines.sh) {
    const len = (l) => Math.hypot(l[2] - l[0], l[3] - l[1]);
    const el = (Math.atan2(len(lines.obj), len(lines.sh)) * 180) / Math.PI;
    $("#sun-el").value = el.toFixed(1);
    ctx.fillStyle = "rgba(0,0,0,.7)"; ctx.fillRect(8, 8, 190, 26);
    ctx.fillStyle = "#ffe600"; ctx.font = "bold 14px monospace"; ctx.fillText(`SUN ELEVATION ≈ ${el.toFixed(1)}°`, 16, 26);
  }
}
const setMode = (m) => {
  drawMode = drawMode === m ? null : m;
  $("#draw-obj").classList.toggle("on", drawMode === "obj"); $("#draw-sh").classList.toggle("on", drawMode === "sh");
};
$("#draw-obj").addEventListener("click", () => setMode("obj"));
$("#draw-sh").addEventListener("click", () => setMode("sh"));
$("#draw-clr").addEventListener("click", () => { lines.obj = lines.sh = null; $("#sun-el").value = ""; redraw(); });
let dragging = null;
const cpos = (e) => { const r = cv.getBoundingClientRect(); return [(e.clientX - r.left) * (cv.width / r.width), (e.clientY - r.top) * (cv.height / r.height)]; };
cv.addEventListener("mousedown", (e) => {
  if (!drawMode) return;
  let [x, y] = cpos(e);
  // shadow starts at the object's base for accuracy
  if (drawMode === "sh" && lines.obj) [x, y] = [lines.obj[0], lines.obj[1]];
  dragging = [x, y]; lines[drawMode] = [x, y, x, y];
});
cv.addEventListener("mousemove", (e) => { if (!dragging) return; const [x, y] = cpos(e); lines[drawMode] = [...dragging, x, y]; redraw(); });
window.addEventListener("mouseup", () => {
  if (!dragging) return; dragging = null;
  if (drawMode === "obj") setMode("sh"); else setMode(null);
});

const STATUS = { ok: "FITS", weak: "WEAK", mismatch: "MISMATCH", impossible: "RULED OUT" };
const SCOL = { ok: "#39ff14", weak: "#ffb000", mismatch: "#ff3860", impossible: "#ff3860" };
function splitAntimeridian(pts) {
  const segs = [[]];
  pts.forEach((p, i) => { if (i && Math.abs(p[1] - pts[i - 1][1]) > 180) segs.push([]); segs[segs.length - 1].push(p); });
  return segs;
}
let lastSun = null;
$("#sun-run").addEventListener("click", async () => {
  const time = $("#sun-time").value.trim();
  if (!time) return ($("#sun-res").innerHTML = `<span class="err">enter the photo date &amp; time (from EXIF if the file has it)</span>`);
  // de-duplicate candidates that are within ~1 km of each other
  const all = [...candidates, ...extraCands], cands = [];
  all.forEach((c) => { if (!cands.some((d) => Math.abs(d.lat - c.lat) < 0.01 && Math.abs(d.lon - c.lon) < 0.01)) cands.push(c); });
  const num = (id) => ($(id).value === "" ? null : +$(id).value);
  const body = { time, mode: $("#sun-mode").value, offset: num("#sun-offset") || 0, elevation: num("#sun-el"),
    tolerance: num("#sun-tol") || 5, shadow_azimuth: num("#sun-az"), candidates: cands.slice(0, 60) };
  if (!cands.length && body.elevation == null) return ($("#sun-res").innerHTML = `<span class="err">no candidates: run a scan or click the map, and/or set a sun elevation</span>`);
  $("#sun-res").innerHTML = `<span class="spin">computing solar geometry </span>`;
  let r;
  caseTouched();
  try { r = lastSun = await api("/api/sun", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch (e) { return ($("#sun-res").innerHTML = `<span class="err">${esc(e.message)}</span>`); }
  sunLayer.clearLayers();
  const bounds = [];
  if (r.band) {
    const col = "#ffe600";
    for (const [k, style] of [["lo", { weight: 1, dashArray: "4 6" }], ["mid", { weight: 2 }], ["hi", { weight: 1, dashArray: "4 6" }]])
      splitAntimeridian(r.band.rings[k]).forEach((seg) => L.polyline(seg, { color: col, opacity: 0.85, ...style }).addTo(sunLayer));
    const [slat, slon] = r.band.subsolar;
    L.marker([slat, slon], { icon: L.divIcon({ className: "", html: `<div style="font-size:22px;color:#ffe600;text-shadow:0 0 10px #ffe600">☀</div>`, iconSize: [22, 22] }) })
      .bindPopup(`subsolar point at ${esc(r.band.utc)} UTC`).addTo(sunLayer);
  }
  r.candidates.forEach((c, i) => {
    bounds.push([c.lat, c.lon]);
    L.circleMarker([c.lat, c.lon], { radius: 7, color: SCOL[c.status], fillColor: SCOL[c.status], fillOpacity: 0.5, weight: 2 })
      .bindPopup(`<b>${STATUS[c.status]}</b> ${esc(c.label)}<br>sun ${c.sun_elevation}° el · ${c.sun_azimuth}° az<br>shadow points ${c.shadow_azimuth}°<br>${esc(c.utc)} (${esc(c.tz)})`)
      .on("click", () => shadowArrow(c)).addTo(sunLayer);
  });
  if (bounds.length) sunMap.fitBounds(L.latLngBounds(bounds).pad(0.3), { maxZoom: 6 });
  const counts = r.candidates.reduce((a, c) => ((a[c.status] = (a[c.status] || 0) + 1), a), {});
  $("#sun-res").className = "res";
  $("#sun-res").innerHTML = `<div class="muted small" style="margin-bottom:6px">${r.candidates.length} candidates · `
    + Object.entries(counts).map(([k, n]) => `<span class="st-${k}">${n} ${STATUS[k]}</span>`).join(" · ")
    + (body.elevation == null ? " · <span class='st-weak'>no elevation set: only day/night is checked</span>" : "") + `</div>
    <table class="sun"><tr><th></th><th>candidate</th><th>local tz → UTC</th><th>sun el</th><th>sun az</th><th>shadow →</th><th>why</th></tr>`
    + r.candidates.map((c, i) => `<tr data-i="${i}"><td class="st-${c.status}">${STATUS[c.status]}</td><td>${esc(c.label)}</td>
      <td class="muted">${esc(c.tz)}<br>${esc(c.utc.slice(0, 16).replace("T", " "))}</td><td>${c.sun_elevation}°</td><td>${c.sun_azimuth}°</td>
      <td>${c.shadow_azimuth}°</td><td class="muted">${esc(c.why.join("; "))}</td></tr>`).join("") + `</table>`;
});
$("#sun-res").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-i]"); if (!tr || !lastSun) return;
  const c = lastSun.candidates[+tr.dataset.i];
  sunMap.flyTo([c.lat, c.lon], 15); setTimeout(() => shadowArrow(c), 900);
});
let arrowLayer = null;
function shadowArrow(c) {
  if (arrowLayer) sunMap.removeLayer(arrowLayer);
  const p = sunMap.latLngToContainerPoint([c.lat, c.lon]), rad = (c.shadow_azimuth * Math.PI) / 180, len = 90;
  const tip = sunMap.containerPointToLatLng([p.x + Math.sin(rad) * len, p.y - Math.cos(rad) * len]);
  const sunTip = sunMap.containerPointToLatLng([p.x - Math.sin(rad) * len * 0.6, p.y + Math.cos(rad) * len * 0.6]);
  arrowLayer = L.layerGroup([
    L.polyline([[c.lat, c.lon], tip], { color: "#ff2bd6", weight: 4 }).bindTooltip(`shadow → ${c.shadow_azimuth}°`, { permanent: true, direction: "right" }),
    L.polyline([[c.lat, c.lon], sunTip], { color: "#ffe600", weight: 2, dashArray: "4 4" }).bindTooltip(`☀ ${c.sun_elevation}°`, { permanent: true, direction: "left" }),
  ]).addTo(sunMap);
}

/* ---------------------------------------------------------------- boot */
(async () => {
  const lines = ["GHOSTGRID kernel loaded", "binding 127.0.0.1 … ok", "token handshake … ok", "all inference local, no uploads", "ready. drop a target image."];
  for (const l of lines) { log(l, "inf"); await new Promise((r) => setTimeout(r, 120)); }
  await loadSettings();
  bootScreen();
  await loadKeys();
  refreshStatus();
})();


/* ---------------------------------------------------------------- CASE FILES */
let restoring = false, curCase = null, caseDirty = false, caseSaving = null, caseTimer = null, markers = [], markerLayer = null, marking = false;
function caseState(txt, cls) { const el = $("#case-state"); el.textContent = txt; el.className = "muted small " + (cls || ""); }
function caseTouched() {
  if (restoring) return;
  caseDirty = true;
  if (curCase) { caseState("unsaved changes · autosaving…", "dirty"); clearTimeout(caseTimer); caseTimer = setTimeout(() => saveCase(true), 2500); }
  else if (imgs.length) caseState("not saved · click SAVE to keep this investigation", "dirty");
}
function caseSnapshot() {
  if (imgs[active]) { imgs[active].regions = regions; imgs[active].results = lastResults; }
  const num = (id) => ($(id).value === "" ? null : +$(id).value);
  return {
    version: 1,
    images: imgs.map((im) => ({
      file: im.caseFile, name: im.name, status: im.status === "scanning" ? "queued" : im.status, results: im.results,
      regions: (im.regions || []).map((r) => ({ id: r.id, x: r.x, y: r.y, w: r.w, h: r.h, enh: r.enh, scale: r.scale, results: r.results })),
      video: im.video ? { name: im.video.name, t: im.video.t, first: im.video.first, meta: im.video.meta } : null,
      fx: im.fx ? { level: im.fx.level, verdict: im.fx.verdict, findings: im.fx.findings, format: im.fx.format, size: im.fx.size,
        jpeg_quality: im.fx.jpeg_quality, ai: im.fx.ai, copy_move: { clusters: im.fx.copy_move?.clusters || [] } } : null,
    })),
    active, consensus: lastConsensus, notes: $("#case-notes").value, markers,
    sun: { inputs: { time: $("#sun-time").value, mode: $("#sun-mode").value, offset: num("#sun-offset"), elevation: num("#sun-el"),
                     tolerance: num("#sun-tol"), azimuth: num("#sun-az") }, result: lastSun },
    weather: { observed: $$(".wx-o.on").map((c) => c.dataset.o), result: lastWx },
    sweep: sw.rows.length ? { src: sw.src, rows: sw.rows.map(({ tags, ...r }) => r) } : null,
    hunter: huLog,
    net: niLog,
  };
}
async function saveCase(auto = false) {
  if (caseSaving) { await caseSaving; if (!caseDirty && auto) return; }
  caseSaving = (async () => {
    try {
      const title = $("#case-title").value.trim() || `Case ${new Date().toISOString().slice(0, 16).replace("T", " ")}`;
      $("#case-title").value = title;
      if (!curCase) { curCase = await api("/api/cases", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) }); log(`case: created "${title}"`, "inf"); }
      caseState("saving…", "dirty");
      for (const im of imgs) {
        if (im.caseFile && im.caseId === curCase.id) continue;
        const fd = new FormData(); fd.append("file", im.file, im.name || "image.jpg");
        const r = await api(`/api/cases/${curCase.id}/files`, { method: "POST", body: fd });
        im.caseFile = r.file; im.caseId = curCase.id;
      }
      caseDirty = false;
      curCase = await api(`/api/cases/${curCase.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title, state: caseSnapshot() }) });
      caseState(`saved ${new Date().toTimeString().slice(0, 5)} · ${curCase.id}`, caseDirty ? "dirty" : "saved");
      if (!auto) { log(`case: saved "${title}" (${imgs.length} image(s))`, "inf"); sfx("chime"); }
    } catch (e) { caseState("save failed: " + e.message, "dirty"); log("case: save failed: " + e.message, "err"); }
  })();
  await caseSaving; caseSaving = null;
}
async function openCase(id) {
  if (busy) return log("wait for the current scan to finish", "err");
  if (caseDirty && curCase && curCase.id !== id) await saveCase(true);
  let data;
  try { data = await api(`/api/cases/${id}`); } catch (e) { return log("case: " + e.message, "err"); }
  const st = data.state || {};
  log(`case: opening "${data.title}"…`, "inf");
  restoring = true;
  try {
    const files = [];
    for (const im of st.images || []) {
      const r = await fetch(`/api/cases/${id}/files/${im.file}?t=${encodeURIComponent(window.GG_TOKEN)}`);
      if (!r.ok) { log(`case: image ${im.name} missing from case folder`, "err"); continue; }
      const f = new File([await r.blob()], im.name, { type: r.headers.get("content-type") || "image/jpeg" });
      if (im.video) f._video = im.video;
      f._case = im; files.push(f);
    }
    setFiles(files, false);
    if (!files.length) { drop.classList.remove("has"); $("#preview").removeAttribute("src"); file = null; }
    let maxR = 0;
    imgs.forEach((e) => {
      const src = e.file._case;
      e.results = src.results || null; e.status = src.status || (src.results ? "done" : "queued");
      e.regions = (src.regions || []).map((r) => ({ ...r, enh: r.enh || { ...DEF_ENH } }));
      e.regions.forEach((r) => (maxR = Math.max(maxR, +String(r.id).replace(/\D/g, "") || 0)));
      e.caseFile = src.file; e.caseId = id;
      e.fx = src.fx || null;
    });
    regionSeq = maxR;
    curCase = data; caseDirty = false;
    $("#case-title").value = data.title;
    $("#case-notes").value = st.notes || "";
    markers = st.markers || []; drawMarkers();
    const si = st.sun?.inputs || {};
    for (const [k, id2] of [["time", "#sun-time"], ["mode", "#sun-mode"], ["offset", "#sun-offset"], ["elevation", "#sun-el"], ["tolerance", "#sun-tol"], ["azimuth", "#sun-az"]])
      if (si[k] != null && $(id2)) $(id2).value = si[k];
    lastSun = st.sun?.result || null;
    lastWx = st.weather?.result || null;
    $$(".wx-o").forEach((c) => c.classList.toggle("on", (st.weather?.observed || []).includes(c.dataset.o)));
    wxRender(lastWx);
    sw = st.sweep ? { src: st.sweep.src, rows: st.sweep.rows.map((r) => ({ tags: {}, ...r })) } : { rows: [], src: "" };
    lastConsensus = st.consensus || null;
    huLog = st.hunter || [];
    niLog = st.net || [];
    active = -1;
    if (imgs.length) switchTo(Math.min(Math.max(0, st.active || 0), imgs.length - 1)); else { renderBatch(); redrawAll(); }
    if (imgs.some((x) => x.results)) await runConsensus(); else $("#r-consensus").textContent = "load images and run a scan";
    fitPins();
    document.querySelector('.tab[data-tab="scan"]').click();
    caseState(`opened · ${data.id}`, "saved");
    log(`case: "${data.title}" restored · ${imgs.length} image(s) · ${markers.length} marker(s)${sw.rows.length ? ` · sweep of ${sw.rows.length} files` : ""}`, "inf");
  } finally { restoring = false; caseDirty = false; caseState(`opened · ${data.id}`, "saved"); }
}
function newCase() {
  if (busy) return;
  if (caseDirty && curCase) saveCase(true);
  restoring = true;
  setFiles([], false); drop.classList.remove("has"); $("#preview").removeAttribute("src"); file = null; renderBatch(); redrawAll();
  if (ringLayer && map) { map.removeLayer(ringLayer); ringLayer = null; }
  $("#r-consensus").textContent = "load images and run a scan";
  curCase = null; lastConsensus = null; lastSun = null; lastWx = null; wxRender(null); $$(".wx-o").forEach((c) => c.classList.remove("on")); markers = []; huLog = []; niLog = []; drawMarkers(); sw = { rows: [], src: "" };
  $("#case-title").value = ""; $("#case-notes").value = "";
  restoring = false; caseDirty = false; caseState("new case · not saved");
  document.querySelector('.tab[data-tab="scan"]').click();
  log("case: new case started", "inf");
}
$("#case-save").addEventListener("click", () => saveCase(false));
$("#case-new").addEventListener("click", newCase);
$("#cases-new").addEventListener("click", newCase);
/* ---------------------------------------------------------------- CASE TIMELINE */
$("#case-tl").addEventListener("click", async () => {
  try {
    const now = Date.now() / 1000;
    const r = await api("/api/timeline", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ state: caseSnapshot(), created: curCase?.created || now, updated: curCase?.updated || now }) });
    const real = r.events.filter((e) => e.kind !== "case");
    $("#tl-flags").innerHTML = r.flags.map((f) => `<div class="tl-flag">⚠ ${esc(f)}</div>`).join("");
    $("#tl-body").innerHTML = !real.length
      ? `<div class="muted">No timestamps yet. Photos with EXIF times, videos, a metadata sweep or a time in SUN &amp; WEATHER all add to the timeline.</div>`
      : r.events.map((e) => `<div class="tl-ev tl-${e.kind}"><span class="tl-when">${esc(e.when)}</span>
          <span class="tl-clock" title="which clock this time is on">${esc(r.clocks[e.clock] || e.clock)}</span>
          <span class="tl-what">${esc(e.label)}</span><span class="tl-src">${esc(e.source)}</span></div>`).join("");
    $("#tl-modal").classList.remove("hidden");
  } catch (e) { log(`timeline: ${e.message}`, "err"); }
});
$("#tl-close").addEventListener("click", () => $("#tl-modal").classList.add("hidden"));
$("#case-report").addEventListener("click", async () => {
  if (!imgs.length && !curCase) return log("case: nothing to report yet", "err");
  const w = window.open("about:blank");
  await saveCase(true);
  if (!curCase) { w?.close(); return; }
  const url = `/api/cases/${curCase.id}/report?t=${encodeURIComponent(window.GG_TOKEN)}`;
  if (w) w.location = url; else window.open(url);
  log("case: report opened in a new tab (use its Print / Save as PDF button)", "inf");
});
$("#case-title").addEventListener("input", caseTouched);
$("#case-notes").addEventListener("input", () => { caseTouched(); updMoreN(); });

/* analyst map markers */
function updMoreN() { $("#case-more-n").textContent = [markers.length ? `${markers.length} marker(s)` : "", $("#case-notes").value.trim() ? "notes" : ""].filter(Boolean).join(" · "); }
function drawMarkers() {
  if (map) {
    if (!markerLayer) markerLayer = L.layerGroup().addTo(map);
    markerLayer.clearLayers();
    const VC = { match: "#39ff14", unsure: "#ffb000", nomatch: "#8a8f98" };
    markers.forEach((m, i) => L.circleMarker([m.lat, m.lon], { radius: 8, color: "#fff", weight: 2, fillColor: VC[m.verdict] || "#ff3860", fillOpacity: 1 })
      .bindTooltip(`M${i + 1} ${m.label}`, { permanent: true, direction: "right", className: "mk-tip" })
      .bindPopup(`<b>MARKER M${i + 1}</b><br>${esc(m.label)}<br><small>${m.lat.toFixed(6)}, ${m.lon.toFixed(6)}</small>`).addTo(markerLayer));
  }
  $("#case-markers").innerHTML = markers.map((m, i) => `<div class="mk" data-i="${i}"><b>M${i + 1}</b><span title="fly to">${esc(m.label)} <span class="muted">${m.lat.toFixed(5)}, ${m.lon.toFixed(5)}</span></span><a href="${gmaps(m.lat, m.lon)}" target="_blank" rel="noopener">MAPS↗</a><a class="cmp-link" data-cmp="M${i + 1} ${esc(m.label)}" data-lat="${m.lat}" data-lon="${m.lon}">⇄</a><span class="x" title="remove">✕</span></div>`).join("");
  updMoreN();
}
$("#case-markers").addEventListener("click", (e) => {
  const row = e.target.closest(".mk"); if (!row || e.target.closest("a")) return;
  const i = +row.dataset.i;
  if (e.target.classList.contains("x")) { markers.splice(i, 1); drawMarkers(); caseTouched(); }
  else flyTo(markers[i].lat, markers[i].lon);
});
$("#case-mark").addEventListener("click", () => {
  if (!map) return log("map is disabled in settings", "err");
  marking = !marking;
  $("#case-mark").classList.toggle("on", marking); $("#map").classList.toggle("marking", marking);
  if (marking && !map._ggMarkHook) {
    map._ggMarkHook = true;
    map.on("click", (e) => {
      if (!marking) return;
      const label = prompt("Marker label (e.g. 'matches the bus stop', 'ruled out')", `marker ${markers.length + 1}`);
      if (label === null) return;
      markers.push({ lat: +e.latlng.lat.toFixed(6), lon: +e.latlng.lng.toFixed(6), label: label.trim().slice(0, 120) || `marker ${markers.length + 1}`, created: Date.now() });
      drawMarkers(); caseTouched();
      marking = false; $("#case-mark").classList.remove("on"); $("#map").classList.remove("marking");
    });
  }
});

/* cases tab */
let caseList = [];
async function loadCases() {
  try { const r = await api("/api/cases"); caseList = r.cases; $("#cases-dir").textContent = "// " + r.dir; renderCases(); }
  catch (e) { $("#cases-grid").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}
function renderCases() {
  const q = $("#cases-q").value.trim().toLowerCase();
  const list = caseList.filter((c) => !q || [c.title, c.verdict?.place, c.notes, c.id].join(" ").toLowerCase().includes(q));
  const dt = (t) => new Date(t * 1000).toLocaleString([], { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  $("#cases-grid").innerHTML = list.map((c) => `
    <div class="box case-card ${curCase?.id === c.id ? "cur" : ""}" data-id="${esc(c.id)}">
      <div class="th" style="${c.thumb ? `background-image:url('/api/cases/${esc(c.id)}/files/${esc(c.thumb)}?t=${encodeURIComponent(window.GG_TOKEN)}')` : ""}">
        <span class="vb ${c.verdict?.level ? "lvl-" + c.verdict.level.toLowerCase() : "none"}">${c.verdict?.level ? `${esc(c.verdict.level)} ${c.verdict.confidence}%` : "NO VERDICT"}</span></div>
      <div class="cb"><h3>${esc(c.title)}</h3>
        <div class="meta">updated ${dt(c.updated)} · ${c.images} image(s), ${c.scanned} scanned${c.markers ? ` · ${c.markers} marker(s)` : ""}${curCase?.id === c.id ? " · <span style='color:var(--accent2)'>OPEN NOW</span>" : ""}</div>
        ${c.verdict?.place ? `<div class="pl">◉ ${esc(c.verdict.place)}</div>` : ""}
        ${c.notes ? `<div class="nt">${esc(c.notes)}</div>` : ""}</div>
      <div class="acts"><button class="btn small primary" data-a="open">OPEN</button><button class="btn small" data-a="report">📄 REPORT</button>
        <button class="btn small" data-a="rename">RENAME</button><button class="btn small danger" data-a="del">DELETE</button></div>
    </div>`).join("") || `<div class="muted">${caseList.length ? "no matching cases" : "no cases yet. Run a scan and press 💾 SAVE in the CASE FILE box on the SCAN tab"}</div>`;
}
$("#cases-q").addEventListener("input", renderCases);
$("#cases-refresh").addEventListener("click", loadCases);
$("#cases-folder").addEventListener("click", () => api("/api/cases/open-folder", { method: "POST" }));
$("#cases-grid").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-a]"), card = e.target.closest(".case-card"); if (!b || !card) return;
  const id = card.dataset.id, c = caseList.find((x) => x.id === id);
  if (b.dataset.a === "open") openCase(id);
  if (b.dataset.a === "report") window.open(`/api/cases/${id}/report?t=${encodeURIComponent(window.GG_TOKEN)}`);
  if (b.dataset.a === "rename") {
    const t = prompt("New case title", c.title); if (!t?.trim()) return;
    const full = await api(`/api/cases/${id}`);
    await api(`/api/cases/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: t.trim(), state: full.state }) });
    if (curCase?.id === id) { curCase.title = t.trim(); $("#case-title").value = t.trim(); }
    loadCases();
  }
  if (b.dataset.a === "del") {
    if (!confirm(`Delete case "${c.title}"?\n\nIt is moved to the .trash folder inside the cases folder (not erased).`)) return;
    await api(`/api/cases/${id}`, { method: "DELETE" });
    if (curCase?.id === id) { curCase = null; caseState("case deleted · current work not saved", "dirty"); }
    log(`case: "${c.title}" moved to trash`, "inf"); loadCases();
  }
});
window.addEventListener("beforeunload", (e) => {
  if ((caseDirty && imgs.some((x) => x.results)) || caseSaving) { e.preventDefault(); e.returnValue = ""; }
});


/* ---------------------------------------------------------------- COMPARE: photo vs street-level / satellite */
const cmp = { lat: 0, lon: 0, label: "", refs: [], sel: null, mode: "side", heading: null, sat: null, satLayer: null, view: { you: null, ref: null }, swipe: 0.5 };
const angDiff = (a, b) => Math.abs(((a - b + 540) % 360) - 180);
async function openCompare(lat, lon, label) {
  if (!imgs[active]) return log("compare: load and scan a photo first", "err");
  Object.assign(cmp, { lat, lon, label, refs: [], sel: null });
  const ex = imgs[active].results?.exif?.gps;
  cmp.heading = ex?.direction != null && Math.abs(ex.lat - lat) < 0.05 && Math.abs(ex.lon - lon) < 0.05 ? ex.direction : (ex?.direction ?? null);
  $("#cmp-title").textContent = `${label} · ${lat.toFixed(5)}, ${lon.toFixed(5)}`;
  $("#cmp-you-img").src = imgs[active].url; $("#cmp-you-lbl").textContent = `IMG${active + 1}`;
  $("#cmp-note").value = "";
  $("#cmp-gsv").href = `https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=${lat.toFixed(6)},${lon.toFixed(6)}${cmp.heading != null ? "&heading=" + Math.round(cmp.heading) : ""}`;
  $("#cmp-modal").classList.remove("hidden");
  setCmpMode(cmp.mode);
  $("#cmp-strip").innerHTML = `<span class="spin muted small">searching street-level imagery </span>`;
  if (keyState.mapillary) {
    try {
      let r = await api(`/api/mapillary?lat=${lat}&lon=${lon}&radius=250&limit=30`);
      if (r.images.length < 4) r = await api(`/api/mapillary?lat=${lat}&lon=${lon}&radius=1500&limit=30`);
      cmp.refs = r.images;
    } catch (e) { log("compare: Mapillary " + e.message, "err"); }
  }
  // best first: close, and facing the same way as the photo (if its heading is known)
  const score = (m) => m.dist_m + (cmp.heading != null && m.compass != null ? angDiff(m.compass, cmp.heading) * 4 : 0) + (m.pano ? 60 : 0);
  cmp.refs.sort((a, b) => score(a) - score(b));
  renderCmpStrip();
  selectRef(cmp.refs.length ? 0 : "sat");
}
function renderCmpStrip() {
  const hd = (m) => m.compass == null ? "" : cmp.heading == null ? `${Math.round(m.compass)}°` : `${Math.round(m.compass)}° Δ${Math.round(angDiff(m.compass, cmp.heading))}°`;
  $("#cmp-strip").innerHTML = `<div class="cmp-th sat ${cmp.sel === "sat" ? "on" : ""}" data-r="sat">🛰<br>SATELLITE<br><span>Esri imagery</span></div>` +
    cmp.refs.map((m, i) => `<div class="cmp-th ${cmp.sel === i ? "on" : ""}" data-r="${i}"><img src="${esc(m.thumb)}" loading="lazy" alt="">
      ${m.compass != null ? `<span class="hd ${cmp.heading != null && angDiff(m.compass, cmp.heading) < 35 ? "good" : "bad"}">${hd(m)}</span>` : ""}
      <span>${m.dist_m} m · ${esc(m.captured)}${m.pano ? " · 360°" : ""}</span></div>`).join("") +
    (keyState.mapillary ? (cmp.refs.length ? "" : `<span class="muted small" style="align-self:center">no Mapillary photos within 1.5 km. Try satellite or Google Street View ↗</span>`)
                        : `<span class="muted small" style="align-self:center">add a Mapillary token in SETTINGS → API KEYS for street-level photos</span>`);
}
$("#cmp-strip").addEventListener("click", (e) => { const t = e.target.closest("[data-r]"); if (t) selectRef(t.dataset.r === "sat" ? "sat" : +t.dataset.r); });
function selectRef(i) {
  cmp.sel = i;
  const sat = i === "sat", img = $("#cmp-ref-img");
  $("#cmp-sat").classList.toggle("hidden", !sat); img.classList.toggle("hidden", sat);
  if (sat) {
    $("#cmp-ref-lbl").textContent = "SATELLITE // ESRI";
    $("#cmp-src-info").textContent = `satellite view centred on the candidate${cmp.heading != null ? ` · cone = photo's camera heading ${cmp.heading}°` : ""} · drag/zoom the map to explore`;
    $("#cmp-ext").href = gmaps(cmp.lat, cmp.lon);
    if (!cmp.sat) {
      cmp.sat = L.map("cmp-sat", { zoomControl: true, attributionControl: true }).setView([cmp.lat, cmp.lon], 18);
      L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Imagery © Esri" }).addTo(cmp.sat);
      L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, opacity: 0.6 }).addTo(cmp.sat);
      cmp.satLayer = L.layerGroup().addTo(cmp.sat);
    }
    cmp.satLayer.clearLayers();
    L.circleMarker([cmp.lat, cmp.lon], { radius: 7, color: "#fff", weight: 2, fillColor: "#ff00aa", fillOpacity: 1 }).addTo(cmp.satLayer);
    if (cmp.heading != null) {
      const pts = [[cmp.lat, cmp.lon]], R = 6371000, d = 120 / R, p1 = cmp.lat * Math.PI / 180, l1 = cmp.lon * Math.PI / 180;
      for (let a = cmp.heading - 30; a <= cmp.heading + 30; a += 5) {
        const b = a * Math.PI / 180, p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(b));
        pts.push([p2 * 180 / Math.PI, (l1 + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p1), Math.cos(d) - Math.sin(p1) * Math.sin(p2))) * 180 / Math.PI]);
      }
      L.polygon(pts, { color: "#39ff14", weight: 1, fillOpacity: 0.2 }).addTo(cmp.satLayer);
    }
    cmp.refs.forEach((m) => L.circleMarker([m.lat, m.lon], { radius: 3, color: "#00e5ff", weight: 1, fillOpacity: 0.8 }).addTo(cmp.satLayer));
    cmp.sat.setView([cmp.lat, cmp.lon], 18);
    setTimeout(() => cmp.sat.invalidateSize(), 60);
  } else {
    const m = cmp.refs[i];
    $("#cmp-ref-lbl").textContent = `MAPILLARY · ${m.captured} · ${m.dist_m} m away${m.compass != null ? ` · facing ${Math.round(m.compass)}°` : ""}`;
    $("#cmp-src-info").textContent = `street-level photo ${m.dist_m} m from the candidate${m.pano ? " (360° panorama: open the source for the interactive view)" : ""}${cmp.heading != null && m.compass != null ? ` · direction differs from your photo by ${Math.round(angDiff(m.compass, cmp.heading))}°` : ""}`;
    $("#cmp-ext").href = m.url;
    img.onload = () => fitCmp("ref");
    img.src = m.big || m.thumb;
  }
  renderCmpStrip();
}
/* pan & zoom */
function fitCmp(which) {
  const img = $(which === "ref" ? "#cmp-ref-img" : "#cmp-you-img"), pane = img.parentElement;
  if (!img.naturalWidth) return;
  const W = pane.clientWidth, H = pane.clientHeight, s = Math.min(W / img.naturalWidth, H / img.naturalHeight);
  cmp.view[which] = { s, x: (W - img.naturalWidth * s) / 2, y: (H - img.naturalHeight * s) / 2 };
  applyCmp(which);
}
function applyCmp(which) {
  const v = cmp.view[which]; if (!v) return;
  const img = $(which === "ref" ? "#cmp-ref-img" : "#cmp-you-img");
  img.style.left = "0"; img.style.top = "0";
  img.style.transform = `translate(${v.x}px, ${v.y}px) scale(${v.s})`;
}
$("#cmp-you-img").addEventListener("load", () => fitCmp("you"));
for (const which of ["ref", "you"]) {
  const img = $(which === "ref" ? "#cmp-ref-img" : "#cmp-you-img");
  img.addEventListener("wheel", (e) => {
    e.preventDefault();
    const v = cmp.view[which]; if (!v) return;
    const r = img.parentElement.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    const k = Math.exp(-e.deltaY * 0.0015), ns = Math.max(0.05, Math.min(20, v.s * k));
    v.x = mx - ((mx - v.x) * ns) / v.s; v.y = my - ((my - v.y) * ns) / v.s; v.s = ns; applyCmp(which);
  }, { passive: false });
  img.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const v = cmp.view[which]; if (!v) return;
    const sx = e.clientX - v.x, sy = e.clientY - v.y;
    const mv = (ev) => { v.x = ev.clientX - sx; v.y = ev.clientY - sy; applyCmp(which); };
    const up = () => { window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
  });
}
$("#cmp-reset").addEventListener("click", () => { fitCmp("you"); fitCmp("ref"); if (cmp.sel === "sat" && cmp.sat) cmp.sat.setView([cmp.lat, cmp.lon], 18); });
/* modes */
function setCmpMode(m) {
  cmp.mode = m;
  const st = $("#cmp-stage");
  st.className = "cmp-stage " + m;
  document.querySelectorAll("#cmp-mode .btn").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
  $("#cmp-op-l").classList.toggle("hidden", m !== "overlay");
  $("#cmp-handle").classList.toggle("hidden", m !== "swipe");
  const you = $("#cmp-you");
  you.style.opacity = m === "overlay" ? $("#cmp-op").value / 100 : 1;
  you.style.clipPath = m === "swipe" ? `inset(0 0 0 ${cmp.swipe * 100}%)` : "none";
  $("#cmp-handle").style.left = cmp.swipe * 100 + "%";
  setTimeout(() => { fitCmp("you"); fitCmp("ref"); cmp.sat?.invalidateSize(); }, 30);
}
$("#cmp-mode").addEventListener("click", (e) => { const b = e.target.closest("[data-m]"); if (b) setCmpMode(b.dataset.m); });
$("#cmp-op").addEventListener("input", () => ($("#cmp-you").style.opacity = $("#cmp-op").value / 100));
$("#cmp-handle").addEventListener("mousedown", (e) => {
  e.preventDefault();
  const st = $("#cmp-stage").getBoundingClientRect();
  const mv = (ev) => { cmp.swipe = Math.max(0, Math.min(1, (ev.clientX - st.left) / st.width)); $("#cmp-handle").style.left = cmp.swipe * 100 + "%"; $("#cmp-you").style.clipPath = `inset(0 0 0 ${cmp.swipe * 100}%)`; };
  const up = () => { window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); };
  window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
});
/* verdict → case marker */
document.querySelectorAll("#cmp-modal [data-v]").forEach((b) => b.addEventListener("click", () => {
  const v = b.dataset.v, tag = { match: "✓ MATCH", unsure: "? UNSURE", nomatch: "✗ NO MATCH" }[v];
  const src = cmp.sel === "sat" ? "satellite" : cmp.refs[cmp.sel] ? `Mapillary ${cmp.refs[cmp.sel].id}` : "visual check";
  const note = $("#cmp-note").value.trim();
  const label = `${tag}: ${cmp.label.replace(/^CONSENSUS: /, "")} (IMG${active + 1} vs ${src})${note ? " · " + note : ""}`.slice(0, 200);
  markers.push({ lat: +cmp.lat.toFixed(6), lon: +cmp.lon.toFixed(6), label, verdict: v, created: Date.now() });
  drawMarkers(); caseTouched();
  log(`compare: ${label}`, v === "match" ? "inf" : v === "nomatch" ? "err" : "");
  $("#cmp-modal").classList.add("hidden");
}));
$("#cmp-close").addEventListener("click", () => $("#cmp-modal").classList.add("hidden"));
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#cmp-modal").classList.contains("hidden")) $("#cmp-modal").classList.add("hidden"); });
window.addEventListener("resize", () => { if (!$("#cmp-modal").classList.contains("hidden")) { fitCmp("you"); fitCmp("ref"); } });


/* ---------------------------------------------------------------- HUNTER.IO */
let huLast = null, huLog = [];   // huLog = lookups saved into the current case
const huBusy = (on) => document.querySelectorAll("#hunter-box .btn.primary").forEach((b) => (b.disabled = on));
async function huUsage() {
  if (!keyState.hunter) { $("#hu-usage").textContent = "// no key: add one in SETTINGS → API KEYS"; return; }
  try {
    const a = await api("/api/hunter/account");
    const f = (x) => x?.available != null ? `${x.used ?? 0}/${x.available}` : "-";
    $("#hu-usage").textContent = `// ${a.plan || "plan"} · searches ${f(a.searches)} · verifications ${f(a.verifications)}${a.credits ? ` · credits ${f(a.credits)}` : ""}${a.reset ? ` · resets ${a.reset}` : ""}`;
  } catch (e) { $("#hu-usage").textContent = "// " + e.message; }
}
$("#hu-refresh").addEventListener("click", huUsage);
$("#hu-mode").addEventListener("click", (e) => {
  const b = e.target.closest("[data-m]"); if (!b) return;
  document.querySelectorAll("#hu-mode .btn").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll(".hu-f").forEach((f) => f.classList.toggle("hidden", f.dataset.f !== b.dataset.m));
});
document.querySelector('.tab[data-tab="osint"]').addEventListener("click", () => { if (!$("#hu-usage").textContent) huUsage(); });
const cfCls = (c) => (c >= 80 ? "hi" : c >= 50 ? "md" : "lo");
const vchip = (s) => s ? `<span class="vchip ${esc(String(s))}">${esc(String(s).toUpperCase().replace("_", " "))}</span>` : "";
const srcList = (src) => src?.length ? `<div class="src">found on: ${src.slice(0, 3).map((x) => `<a href="${esc(x.uri)}" target="_blank" rel="noopener noreferrer">${esc(x.domain || x.uri)}</a>`).join(", ")}${src.length > 3 ? ` +${src.length - 3} more` : ""}</div>` : "";
async function huRun(kind, body) {
  if (!keyState.hunter) return ($("#hu-out").innerHTML = `<span class="err">no Hunter.io key. Add it in SETTINGS → API KEYS</span>`);
  huBusy(true); $("#hu-out").innerHTML = `<span class="spin">querying Hunter.io </span>`;
  try {
    const r = await api(`/api/hunter/${kind}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (kind === "domain" && body.offset && huLast?.kind === "domain" && huLast.result.domain === r.domain) r.emails = huLast.result.emails.concat(r.emails);
    huLast = { kind, query: body, result: r };
    huRender();
    log(`hunter: ${kind} lookup done`, "inf");
  } catch (e) { $("#hu-out").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  huBusy(false); huUsage();
}
function huRender() {
  const { kind, result: r } = huLast;
  let h = "";
  if (kind === "domain") {
    const o = r.org || {}, rows = [["Organisation", o.organization], ["Industry", o.industry], ["Location", [o.city, o.state, o.country].filter(Boolean).join(", ")],
      ["Headcount", o.headcount], ["Type", o.company_type], ["Description", o.description], ["Accept-all mail server", o.accept_all == null ? null : o.accept_all ? "yes (any address may look valid)" : "no"],
      ["Social", [o.linkedin, o.twitter, o.facebook].filter(Boolean).join(" · ")]].filter(([, v]) => v != null && v !== "");
    h += `<div class="hu-big">${esc(r.domain)}</div>`;
    h += `<div>email pattern: <span class="hu-pat">${r.pattern ? esc(r.pattern) + "@" + esc(r.domain) : "unknown"}</span></div>`;
    if (rows.length) h += `<div class="hu-org">${rows.map(([k, v]) => `<b>${esc(k)}</b><span>${esc(v)}</span>`).join("")}</div>`;
    h += `<div class="muted small">${r.emails.length} of ${r.total ?? "?"} addresses shown</div>`;
    h += r.emails.length ? `<div class="sw-wrap"><table class="sw-tbl hu-tbl"><thead><tr><th>EMAIL</th><th>CONF.</th><th>NAME</th><th>POSITION / DEPT</th><th>TYPE</th><th>STATUS</th></tr></thead><tbody>${r.emails.map((e) => `
      <tr><td>${esc(e.email)}${srcList(e.sources)}</td><td><span class="cf ${cfCls(e.confidence)}">${e.confidence ?? "-"}%</span></td>
      <td>${esc([e.first, e.last].filter(Boolean).join(" "))}</td><td>${esc(e.position || "")}${e.department ? `<br><span class="muted">${esc(e.department)}${e.seniority ? " · " + esc(e.seniority) : ""}</span>` : ""}</td>
      <td>${esc(e.type || "")}</td><td>${vchip(e.verification)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="muted">no addresses found for this domain</div>`;
  } else if (kind === "finder") {
    h += r.email ? `<div class="hu-big">${esc(r.email)}</div><div>confidence <span class="cf ${cfCls(r.score)}">${r.score ?? "?"}%</span> ${vchip(r.verification)} ${r.position ? `· ${esc(r.position)}` : ""}</div>${srcList(r.sources)}`
                 : `<div class="muted">Hunter couldn't find an address for ${esc(r.first)} ${esc(r.last)} at ${esc(r.domain)}</div>`;
  } else {
    const yn = (v) => (v == null ? "-" : v ? "yes" : "no");
    h += `<div class="hu-big">${esc(r.email)}</div><div>${vchip(r.status)} ${r.result ? `result: ${esc(r.result)}` : ""} ${r.score != null ? `· score <span class="cf ${cfCls(r.score)}">${r.score}%</span>` : ""}</div>`;
    if (r.note) h += `<div class="muted">${esc(r.note)}</div>`;
    else h += `<div class="hu-org"><b>Valid format</b><span>${yn(r.regexp)}</span><b>Looks random/gibberish</b><span>${yn(r.gibberish)}</span><b>Disposable provider</b><span>${yn(r.disposable)}</span>
      <b>Webmail (gmail etc.)</b><span>${yn(r.webmail)}</span><b>MX records</b><span>${yn(r.mx_records)}</span><b>SMTP server reachable</b><span>${yn(r.smtp_server)}</span>
      <b>Mailbox accepted (SMTP)</b><span>${yn(r.smtp_check)}</span><b>Accept-all server</b><span>${yn(r.accept_all)}</span><b>Blocked check</b><span>${yn(r.block)}</span></div>${srcList(r.sources)}`;
  }
  h += `<div class="hu-acts">${kind === "domain" && r.total > r.emails.length ? `<button class="btn small" id="hu-more">LOAD MORE ▾ (uses quota)</button>` : ""}
    <button class="btn small" id="hu-csv">⬇ CSV</button><button class="btn small" id="hu-case">💾 SAVE TO CASE</button></div>`;
  $("#hu-out").innerHTML = h;
}
$("#hu-go-domain").addEventListener("click", () => huRun("domain", { domain: $("#hu-domain").value, type: $("#hu-type").value, limit: +$("#hu-limit").value, offset: 0 }));
$("#hu-go-finder").addEventListener("click", () => huRun("finder", { domain: $("#hu-fdomain").value, first: $("#hu-first").value, last: $("#hu-last").value }));
$("#hu-go-verify").addEventListener("click", () => huRun("verify", { email: $("#hu-email").value }));
for (const [inp, btn] of [["#hu-domain", "#hu-go-domain"], ["#hu-fdomain", "#hu-go-finder"], ["#hu-email", "#hu-go-verify"]])
  $(inp).addEventListener("keydown", (e) => { if (e.key === "Enter") $(btn).click(); });
$("#hu-out").addEventListener("click", (e) => {
  if (!huLast) return;
  const { kind, result: r, query } = huLast;
  if (e.target.id === "hu-more") huRun("domain", { ...query, offset: r.emails.length });
  if (e.target.id === "hu-csv") {
    let lines;
    if (kind === "domain") lines = [["email", "confidence", "first", "last", "position", "department", "seniority", "type", "verification", "sources"].join(","),
      ...r.emails.map((x) => [x.email, x.confidence, x.first, x.last, x.position, x.department, x.seniority, x.type, x.verification, x.sources.map((s) => s.uri).join(" ")].map(csvCell).join(","))];
    else if (kind === "finder") lines = ["first,last,domain,email,score,verification,position", [r.first, r.last, r.domain, r.email, r.score, r.verification, r.position].map(csvCell).join(",")];
    else lines = ["email,status,result,score,disposable,webmail,mx_records,smtp_check,accept_all", [r.email, r.status, r.result, r.score, r.disposable, r.webmail, r.mx_records, r.smtp_check, r.accept_all].map(csvCell).join(",")];
    saveFile(`ghostgrid_hunter_${kind}_${(r.domain || r.email || "").replace(/[^\w.@-]/g, "_")}_${stamp()}.csv`, lines.join("\n"), "text/csv");
  }
  if (e.target.id === "hu-case") {
    huLog.push(JSON.parse(JSON.stringify(huLast)));
    caseTouched();
    log(`hunter: ${kind} result saved to ${curCase ? `case "${curCase.title}"` : "this investigation (press 💾 SAVE on the SCAN tab to keep it)"}`, "inf");
    e.target.textContent = "✓ SAVED TO CASE"; e.target.disabled = true;
  }
});


/* ---------------------------------------------------------------- NET INTEL (IP & phone) */
let niLast = null, niLog = [];   // niLog = lookups saved into the current case
$("#ni-mode").addEventListener("click", (e) => {
  const b = e.target.closest("[data-m]"); if (!b) return;
  $$("#ni-mode .btn").forEach((x) => x.classList.toggle("on", x === b));
  $$(".ni-f").forEach((f) => f.classList.toggle("hidden", f.dataset.f !== b.dataset.m));
});
async function niRun(kind, body) {
  $$("#net-box .btn.primary").forEach((b) => (b.disabled = true));
  $("#ni-out").innerHTML = `<span class="spin">${kind === "ip" ? "querying ipwho.is " : "parsing "}</span>`;
  try {
    const r = await api(`/api/net/${kind}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    niLast = { kind, query: body, result: r };
    niRender();
    log(`net intel: ${kind} ${kind === "ip" ? r.ip : r.e164} done`, "inf");
  } catch (e) { $("#ni-out").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  $$("#net-box .btn.primary").forEach((b) => (b.disabled = false));
}
function niRender() {
  const { kind, result: r } = niLast;
  const rows = (list) => `<div class="hu-org">${list.filter(([, v]) => v != null && v !== "").map(([k, v]) => `<b>${esc(k)}</b><span>${esc(v)}</span>`).join("")}</div>`;
  let h = "", acts = "";
  if (kind === "phone") {
    h += `<div class="hu-big">${esc(r.international)}</div>`;
    h += `<div>${r.valid ? `<span class="vchip valid">VALID</span>` : r.possible ? `<span class="vchip unknown">POSSIBLE, NOT ASSIGNED</span>` : `<span class="vchip invalid">INVALID</span>`} · ${esc(r.type)}</div>`;
    h += rows([["Country", r.country ? `${r.country} (${r.region}, +${r.country_code})` : `+${r.country_code}`], ["Area", r.area], ["Original carrier", r.carrier],
      ["Time zone", r.timezones.join(", ")], ["E.164", r.e164], ["National format", r.national]]);
    if (r.carrier) h += `<div class="muted small">Carrier is the network the number was first issued on; the number may have been ported since.</div>`;
  } else if (r.local) {
    h += `<div class="hu-big">${esc(r.ip)}</div><div class="muted">${esc(r.note)}</div>`;
  } else {
    h += `<div class="hu-big">${esc(r.ip)}</div>`;
    h += rows([["Location", [r.city, r.region, r.country].filter(Boolean).join(", ")], ["Coordinates", r.lat != null ? `${(+r.lat).toFixed(4)}, ${(+r.lon).toFixed(4)} (approximate)` : null],
      ["ISP", r.isp], ["Organisation", r.org && r.org !== r.isp ? r.org : null], ["ASN", r.asn ? `AS${r.asn}` : null], ["Network domain", r.domain],
      ["Time zone", r.timezone ? `${r.timezone} (UTC${r.utc})` : null], ["Source", r.source]]);
    if (r.lat != null) acts += `<button class="btn small" id="ni-pin">⌖ PIN ON MAP</button>`;
  }
  if (!(kind === "ip" && r.local)) acts += `<button class="btn small" id="ni-case">💾 SAVE TO CASE</button>`;
  $("#ni-out").innerHTML = h + (acts ? `<div class="hu-acts">${acts}</div>` : "");
}
$("#ni-go-phone").addEventListener("click", () => niRun("phone", { number: $("#ni-phone").value, region: $("#ni-region").value }));
$("#ni-go-ip").addEventListener("click", () => niRun("ip", { ip: $("#ni-ip").value }));
for (const [inp, btn] of [["#ni-phone", "#ni-go-phone"], ["#ni-region", "#ni-go-phone"], ["#ni-ip", "#ni-go-ip"]])
  $(inp).addEventListener("keydown", (e) => { if (e.key === "Enter") $(btn).click(); });
$("#ni-out").addEventListener("click", (e) => {
  if (!niLast) return;
  const { kind, result: r } = niLast;
  if (e.target.id === "ni-pin") {
    const place = [r.city, r.country_code].filter(Boolean).join(", ");
    markers.push({ lat: +(+r.lat).toFixed(6), lon: +(+r.lon).toFixed(6), label: `IP ${r.ip} (approx. ${place})`.slice(0, 120), created: Date.now() });
    drawMarkers(); caseTouched();
    document.querySelector('.tab[data-tab="scan"]').click();
    setTimeout(() => flyTo(r.lat, r.lon), 120);
    log(`net intel: pinned IP ${r.ip} as marker M${markers.length}`, "inf");
  }
  if (e.target.id === "ni-case") {
    niLog.push(JSON.parse(JSON.stringify(niLast)));
    caseTouched();
    log(`net intel: ${kind} result saved to ${curCase ? `case "${curCase.title}"` : "this investigation (press 💾 SAVE on the SCAN tab to keep it)"}`, "inf");
    e.target.textContent = "✓ SAVED TO CASE"; e.target.disabled = true;
  }
});


/* ---------------------------------------------------------------- SOUND (Web Audio synth, no files) */
let actx = null, sfxBus = null, lastSfx = {};
function audio() {
  if (!actx) {
    const AC = window.AudioContext || window.webkitAudioContext; if (!AC) return null;
    actx = new AC();
    const comp = actx.createDynamicsCompressor(); comp.threshold.value = -18; comp.ratio.value = 4;
    sfxBus = actx.createGain(); sfxBus.connect(comp); comp.connect(actx.destination);
  }
  if (actx.state === "suspended") actx.resume().catch(() => {});
  sfxBus.gain.value = +S.sfx_volume || 0;
  return actx;
}
// unlock audio on the first interaction (browser autoplay rules)
["pointerdown", "keydown"].forEach((ev) => window.addEventListener(ev, () => { if (S.sfx_enabled) audio(); }, { once: true, capture: true }));
function tone(f, t0, dur, { type = "square", vol = 0.2, slide = null, attack = 0.004 } = {}) {
  const o = actx.createOscillator(), g = actx.createGain();
  o.type = type; o.frequency.setValueAtTime(f, t0);
  if (slide) o.frequency.exponentialRampToValueAtTime(slide, t0 + dur);
  g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(vol, t0 + attack); g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g); g.connect(sfxBus); o.start(t0); o.stop(t0 + dur + 0.02);
}
function noise(t0, dur, vol = 0.08, hp = 3000) {
  const b = actx.createBuffer(1, Math.ceil(actx.sampleRate * dur), actx.sampleRate), d = b.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length);
  const src = actx.createBufferSource(), f = actx.createBiquadFilter(), g = actx.createGain();
  f.type = "highpass"; f.frequency.value = hp; g.gain.value = vol;
  src.buffer = b; src.connect(f); f.connect(g); g.connect(sfxBus); src.start(t0);
}
function sfx(name, arg) {
  if (!S.sfx_enabled || !(+S.sfx_volume > 0)) return;
  const now = performance.now(), gap = { tick: 35, key: 25, error: 400, blip: 60 }[name] || 0;
  if (gap && now - (lastSfx[name] || 0) < gap) return;
  lastSfx[name] = now;
  const a = audio(); if (!a || a.state !== "running") return;
  const t = a.currentTime + 0.005;
  switch (name) {
    case "tick": tone(2400, t, 0.025, { type: "square", vol: 0.04 }); break;
    case "key": noise(t, 0.018, 0.05, 4500); tone(1700 + Math.random() * 500, t, 0.012, { vol: 0.02 }); break;
    case "blip": tone(1320, t, 0.06, { type: "triangle", vol: 0.12 }); tone(1980, t + 0.045, 0.05, { type: "triangle", vol: 0.08 }); break;
    case "ping": tone(1046, t, 0.9, { type: "sine", vol: 0.22, attack: 0.002 }); tone(1046 * 1.5, t + 0.002, 0.5, { type: "sine", vol: 0.05 }); tone(523, t + 0.35, 0.7, { type: "sine", vol: 0.05 }); break;
    case "lock": {
      const lv = String(arg || "").toUpperCase();
      const seq = lv === "EXACT" ? [523, 659, 784, 1046] : lv === "HIGH" ? [440, 554, 659, 880] : lv === "MEDIUM" ? [440, 440, 523] : [523, 415, 330];
      seq.forEach((f, i) => tone(f, t + i * 0.085, 0.16, { type: "square", vol: 0.09 }));
      tone(seq.at(-1) / 2, t + seq.length * 0.085, 0.5, { type: "sawtooth", vol: 0.05, slide: (seq.at(-1) / 2) * (lv === "LOW" ? 0.8 : 1.01) });
      break;
    }
    case "error": tone(110, t, 0.22, { type: "sawtooth", vol: 0.14 }); tone(116, t, 0.22, { type: "square", vol: 0.06 }); break;
    case "chime": [988, 1319].forEach((f, i) => tone(f, t + i * 0.07, 0.35, { type: "sine", vol: 0.12 })); break;
    case "boot": tone(55, t, 1.2, { type: "sawtooth", vol: 0.1, slide: 220, attack: 0.3 }); noise(t, 0.5, 0.03, 800); break;
    case "ready": [262, 392, 523, 784].forEach((f, i) => tone(f, t + i * 0.06, 0.6, { type: "triangle", vol: 0.1 })); break;
  }
}
document.addEventListener("click", (e) => { if (e.target.closest(".btn,.tab,.cmp-th,.bt")) sfx("tick"); }, true);
$$('[data-k="sfx_volume"],[data-k="sfx_enabled"]').forEach((el) => el.addEventListener("input", () => Object.assign(S, collect())));
$("#sfx-test").addEventListener("click", async () => {
  Object.assign(S, collect());
  const seq = [["key"], ["key"], ["key"], ["blip"], ["ping"], ["lock", "EXACT"], ["lock", "MEDIUM"], ["lock", "LOW"], ["error"], ["chime"]];
  for (const [n, a] of seq) { lastSfx = {}; sfx(n, a); await new Promise((r) => setTimeout(r, n === "lock" || n === "ping" ? 750 : 260)); }
});

/* ---------------------------------------------------------------- BOOT SEQUENCE */
const GG_LOGO = [" ██████╗ ██╗  ██╗ ██████╗ ███████╗████████╗ ██████╗ ██████╗ ██╗██████╗ ", "██╔════╝ ██║  ██║██╔═══██╗██╔════╝╚══██╔══╝██╔════╝ ██╔══██╗██║██╔══██╗", "██║  ███╗███████║██║   ██║███████╗   ██║   ██║  ███╗██████╔╝██║██║  ██║", "██║   ██║██╔══██║██║   ██║╚════██║   ██║   ██║   ██║██╔══██╗██║██║  ██║", "╚██████╔╝██║  ██║╚██████╔╝███████║   ██║   ╚██████╔╝██║  ██║██║██████╔╝", " ╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚══════╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝╚═╝╚═════╝ "];
let bootSkip = null;
async function bootScreen(force = false) {
  if (!force && (!S.boot_sequence || sessionStorage.getItem("ggBooted"))) return;
  if (bootSkip) return;   // already playing
  sessionStorage.setItem("ggBooted", "1");
  const box = $("#boot"), out = $("#boot-txt"), prog = $("#boot-prog");
  box.classList.remove("hidden", "out"); out.innerHTML = ""; prog.style.width = "0";
  let skip = false;
  const done = new Promise((res) => (bootSkip = () => { skip = true; res(); }));
  const onSkip = () => bootSkip && bootSkip();
  box.addEventListener("click", onSkip, { once: true }); window.addEventListener("keydown", onSkip, { once: true });
  const wait = (ms) => Promise.race([new Promise((r) => setTimeout(r, ms)), done]);
  const type = async (txt, cls = "", speed = 12) => {
    const span = document.createElement("span"); if (cls) span.className = cls; out.appendChild(span);
    for (const ch of txt) { if (skip) { span.textContent = txt; break; } span.textContent += ch; if (ch !== " " && ch !== ".") sfx("key"); await wait(speed); }
    out.appendChild(document.createTextNode("\n"));
  };
  // ASCII logo: each line "decodes" from scrambled glyphs, then a glitch flicker
  const logo = $("#boot-logo"), tag = $("#boot-tag"), GL = "█▓▒░╔╗╚╝═║#@$%&*<>/\\|";
  logo.textContent = ""; tag.textContent = ""; logo.classList.remove("glitch");
  sfx("boot");
  const lines = GG_LOGO.map(() => "");
  for (let step = 0; step <= 22 && !skip; step++) {
    lines.forEach((_, r) => {
      const row = GG_LOGO[r], reveal = Math.floor((step / 18) * row.length) - r * 4;
      lines[r] = [...row].map((ch, i) => (ch === " " ? " " : i < reveal ? ch : i < reveal + 10 ? GL[(Math.random() * GL.length) | 0] : " ")).join("");
    });
    logo.textContent = lines.join("\n");
    if (step % 2 === 0) sfx("key");
    await wait(32);
  }
  logo.textContent = GG_LOGO.join("\n");
  if (!skip) { logo.classList.add("glitch"); sfx("blip"); await wait(380); }
  const TAG = "// OFFLINE GEOLOCATION & OSINT TERMINAL";
  for (const ch of TAG) { if (skip) break; tag.textContent += ch; await wait(9); }
  tag.textContent = TAG;
  let st = {}, k = [];
  try { [st, k] = await Promise.all([api("/api/status"), api("/api/keys")]); } catch { /* server busy */ }
  const keysSet = (k || []).filter((x) => x.set).map((x) => x.label);
  const checks = [
    ["local build · 127.0.0.1 · session token verified", ""],
    ["", ""],
    [`[ OK ] compute ........ ${st.gpu || st.device || "cpu"}`, "ok"],
    [st.vram_total ? `[ OK ] vram ........... ${(st.vram_total / 2 ** 30).toFixed(1)} GiB` : "[ -- ] vram ........... n/a", st.vram_total ? "ok" : "wn"],
    [st.ollama ? `[ OK ] vision-llm ..... ollama online · ${(st.ollama_models || []).length} model(s)` : "[WARN] vision-llm ..... ollama offline", st.ollama ? "ok" : "wn"],
    [st.exiftool ? `[ OK ] exiftool ....... v${st.exiftool}` : "[WARN] exiftool ....... not found, basic EXIF only", st.exiftool ? "ok" : "wn"],
    ["[ OK ] engines ........ geoclip · streetclip · ocr · consensus · sun", "ok"],
    [keysSet.length ? `[ OK ] api keys ....... ${keysSet.join(", ")}` : "[ -- ] api keys ....... none set", keysSet.length ? "ok" : "wn"],
    ["[ OK ] case files ..... mounted", "ok"],
  ];
  for (let i = 0; i < checks.length && !skip; i++) { await type(...checks[i]); prog.style.width = ((i + 1) / (checks.length + 1)) * 100 + "%"; await wait(70); }
  if (!skip) {
    await wait(150);
    const big = document.createElement("span"); big.className = "big"; big.textContent = "\nSYSTEM READY"; out.appendChild(big);
    const cur = document.createElement("span"); cur.className = "cur"; out.appendChild(cur);
    prog.style.width = "100%"; sfx("ready"); await wait(900);
  }
  window.removeEventListener("keydown", onSkip); bootSkip = null;
  box.classList.add("out"); setTimeout(() => box.classList.add("hidden"), 480);
}
$("#boot-test").addEventListener("click", () => { Object.assign(S, collect()); bootScreen(true); });

$("#sm-run").addEventListener("click", scanStreetMatch);

/* ---------------------------------------------------------------- forensics */
const FX_SEV = { high: "HIGH", medium: "MED", low: "LOW", info: "INFO" };
let fxShown = null, fxView = "original";
async function fxStatus() {
  try {
    const r = await api("/api/forensics/ai-status");
    if (!$("#fx-ai").disabled) $("#fx-ai-note").textContent = r.cached ? "" : `(${r.size_mb} MB download on first use)`;
  } catch {}
}
function fxRender(force) {
  const im = imgs[active], fx = im?.fx, out = $("#r-fx");
  if (!force && fxShown && fxShown.im === im && fxShown.fx === fx) return;
  fxShown = { im, fx };
  if (!fx) { out.className = "res muted"; out.innerHTML = im ? "press ⚗ RUN FORENSICS to check this image" : "load an image first"; return; }
  out.className = "res";
  const views = { original: fx.original, ela: fx.ela?.image, copymove: fx.copy_move?.image };
  if (!views[fxView]) fxView = "original";
  const n = (fx.copy_move?.clusters || []).filter((c) => c.severity !== "info").length;
  out.innerHTML = `<div class="fx-head"><span class="fx-lvl fx-${esc(fx.level)}">${esc(fx.level.toUpperCase())}</span> <span>${esc(fx.verdict)}</span></div>
    <div class="muted small">${esc(fx.format || "?")} · ${fx.size ? fx.size.join("×") : "?"} px${fx.jpeg_quality ? ` · JPEG quality ~${fx.jpeg_quality}` : ""}${fx.seconds != null ? ` · ${fx.seconds}s` : ""}${fx.ai ? ` · AI classifier: ${(fx.ai.ai_prob * 100).toFixed(0)}% AI <span class="fx-weak">(weak signal)</span>` : ""}</div>
    <div class="fx-grid"><div>
      <div class="seg fx-seg">${[["original", "ORIGINAL"], ["ela", "ELA"], ["copymove", `COPY-MOVE${n ? ` (${n})` : ""}`]].map(([k, l]) =>
        `<button class="btn small${fxView === k ? " on" : ""}" data-v="${k}" ${views[k] ? "" : "disabled"}>${l}</button>`).join("")}</div>
      ${views[fxView] ? `<img class="fx-img" src="${views[fxView]}" alt="">` : `<div class="muted small fx-noimg">${fx.original ? "nothing to show for this view (no matches found)" : "views aren't saved in cases: run forensics again to see them"}</div>`}
      <div class="muted small fx-help">${fxView === "ela" ? "ELA: brightness = how much a pixel changes when re-saved. Edges and text are always bright; look for flat areas that are much brighter (or darker) than similar texture next to them."
        : fxView === "copymove" ? "Lines join matching points that share one offset: a cloned region shows as many parallel lines. Repeated letters, tiles and fence boards also match a little." : ""}</div>
    </div><div class="fx-find">${fx.findings.length ? fx.findings.map((f) => `<div class="fx-f"><span class="fx-sev fx-s-${f.severity}">${FX_SEV[f.severity]}</span><span class="muted small">${esc(f.signal)}</span><div>${esc(f.msg)}</div></div>`).join("") : `<div class="muted">no findings</div>`}</div></div>`;
  $$(".fx-seg .btn", out).forEach((b) => b.addEventListener("click", () => { fxView = b.dataset.v; fxRender(true); }));
}
$("#fx-run").addEventListener("click", async () => {
  const im = imgs[active];
  if (!im) return fxRender(true);
  const b = $("#fx-run"), ai = $("#fx-ai").checked;
  b.disabled = true; $("#r-fx").className = "res"; $("#r-fx").innerHTML = `<span class="spin muted">${ai && $("#fx-ai-note").textContent ? "downloading AI detector (first use) + analysing " : "analysing "}</span>`;
  fxShown = null;
  try {
    const fd = new FormData(); fd.append("file", im.file, im.name || "image.jpg"); fd.append("ai", ai ? "true" : "false");
    const r = await fetch("/api/forensics", { method: "POST", body: fd, headers: H });
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || j.detail || r.statusText);
    im.fx = j; fxView = j.level === "strong" && j.copy_move?.image ? "copymove" : "original";
    log(`forensics: ${j.level.toUpperCase()} · ${j.verdict}`, j.level === "strong" ? "err" : "inf");
    caseTouched();
    if (ai) fxStatus();
  } catch (e) { im.fx = null; $("#r-fx").innerHTML = `<span class="err">${esc(e.message)}</span>`; log(`forensics: ${e.message}`, "err"); b.disabled = false; return; }
  b.disabled = false; fxRender(true);
});
fxStatus();

/* ---------------------------------------------------------------- weather check */
const WX_STATUS = { ok: "FITS", weak: "WEAK", bad: "MISMATCH", info: "—" };
const WX_COL = { ok: "#39ff14", weak: "#ffb000", bad: "#ff3860", info: "#5c6a8a" };
let lastWx = null;
$$(".wx-o").forEach((c) => c.addEventListener("click", () => { c.classList.toggle("on"); caseTouched(); }));
function wxSpark(d) {
  if (!d?.cloud?.length) return "";
  return `<span class="wx-spark" title="±6 h: bar height = cloud %, blue = precipitation">${d.cloud.map((c, i) =>
    `<i class="${i === d.at ? "now" : ""}${(d.precip[i] || 0) > 0.1 ? " wet" : ""}" style="height:${Math.max(2, Math.round((c || 0) / 100 * 18))}px"></i>`).join("")}</span>`;
}
function wxRender(r) {
  if (!r) { $("#wx-res").className = "res muted"; $("#wx-res").textContent = "set the photo time above, tick what the photo shows, then check."; return; }
  const obs = r.observed.length ? r.observed.join(", ") : "nothing ticked: showing conditions only";
  $("#wx-res").className = "res";
  $("#wx-res").innerHTML = `<div class="muted small" style="margin-bottom:6px">${r.candidates.length} candidates · source: ${esc(r.source)} · photo shows: ${esc(obs)} · `
    + Object.entries(r.counts).filter(([, n]) => n).map(([k, n]) => `<span style="color:${WX_COL[k]}">${n} ${WX_STATUS[k]}</span>`).join(" · ") + `</div>
    <table class="sun wx"><tr><th></th><th>candidate</th><th>local tz → UTC</th><th>conditions</th><th>temp</th><th>cloud</th><th>precip ±1h / 12h</th><th>snow</th><th>±6 h</th><th>why</th></tr>`
    + r.candidates.map((c, i) => `<tr data-i="${i}"><td style="color:${WX_COL[c.status]}">${WX_STATUS[c.status]}</td><td>${esc(c.label || c.kind || "")}</td>
      <td class="muted">${esc(c.tz || "")}<br>${esc((c.utc || "").slice(0, 16).replace("T", " "))}</td><td>${esc(c.conditions || "?")}${c.is_day === 0 ? " · night" : ""}</td>
      <td>${c.temp_c != null ? `${c.temp_c.toFixed(0)}°C` : ""}</td><td>${c.cloud != null ? `${c.cloud}%` : ""}</td>
      <td>${c.precip_mm != null ? `${c.precip_mm} / ${c.precip_12h} mm` : ""}</td><td>${c.snow_depth ? `${Math.round(c.snow_depth * 100)} cm` : ""}</td>
      <td>${wxSpark(c.day)}</td><td class="muted">${esc((c.why || []).join("; "))}</td></tr>`).join("") + `</table>`;
}
$("#wx-run").addEventListener("click", async () => {
  const time = $("#sun-time").value.trim();
  if (!time) return ($("#wx-res").innerHTML = `<span class="err">enter the photo date &amp; time in PARAMETERS above</span>`);
  const all = [...candidates, ...extraCands], cands = [];
  all.forEach((c) => { if (!cands.some((d) => Math.abs(d.lat - c.lat) < 0.05 && Math.abs(d.lon - c.lon) < 0.05)) cands.push(c); });
  if (!cands.length) return ($("#wx-res").innerHTML = `<span class="err">no candidates: run a scan or click the solar map to add one</span>`);
  const body = { time, mode: $("#sun-mode").value, offset: +$("#sun-offset").value || 0,
    observed: $$(".wx-o.on").map((c) => c.dataset.o), candidates: cands.slice(0, 40).map(({ lat, lon, label, kind }) => ({ lat, lon, label: label || kind, kind })) };
  $("#wx-res").className = "res"; $("#wx-res").innerHTML = `<span class="spin">pulling historical weather </span>`;
  try { lastWx = await api("/api/weather", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch (e) { return ($("#wx-res").innerHTML = `<span class="err">${esc(e.message)}</span>`); }
  caseTouched(); wxRender(lastWx);
  log(`weather: ${lastWx.candidates.length} candidates · ${lastWx.counts.ok} fit · ${lastWx.counts.bad} mismatch`, "inf");
});
$("#wx-res").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-i]"); if (!tr || !lastWx || !sunMap) return;
  const c = lastWx.candidates[+tr.dataset.i]; sunMap.flyTo([c.lat, c.lon], 9);
});
