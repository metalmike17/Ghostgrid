"use strict";
/* DUEL tab: five street photos, you against the AI. The server keeps the true location until a pin is locked.
   Uses app.js globals: $, $$, esc, api, sfx, log, baseTiles. */
(() => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const km = (d) => (d == null ? "no pin" : d < 1 ? `${Math.round(d * 1000)} m` : d < 100 ? `${d.toFixed(1)} km` : `${Math.round(d).toLocaleString("en-US")} km`);
  const num = (n) => n.toLocaleString("en-US");
  const COL = { you: "--accent", ai: "--accent2" };

  let mode = "easy", home = null, blocked = null;
  let match = null, round = 0, score = null, pinAt = null, phase = "setup";   // setup | wait | guess | locked | reveal
  let dmap = null, dtiles = null, marks = null, deadline = 0, ticker = null, lastTick = 0;
  let run = 0;                       // goes up whenever a match starts or ends, so stale replies are ignored

  /* ---------------------------------------------------------------- setup screen */
  async function loadStats() {
    let s;
    try { s = await api("/api/duel/stats"); } catch (e) { $("#du-msg").textContent = e.message; return; }
    home = s.home; blocked = s.blocked;
    $("#du-start").disabled = !!blocked;
    if (blocked) $("#du-msg").textContent = blocked;
    if (home && !$("#du-home-q").value) $("#du-home-q").value = home.label;
    const played = Object.values(s.record).some((r) => r.w + r.l + r.d);
    if (!played) { $("#du-stats").innerHTML = `<p class="muted">No matches finished yet.</p>`; return; }
    const miss = (rows) => rows.length ? rows.map((r) => `<div>${esc(r.country)} <span class="muted">missed ${r.missed} of ${r.seen}</span></div>`).join("") : `<div class="muted">none yet</div>`;
    $("#du-stats").innerHTML = `<table class="du-tbl"><tr><th>Mode</th><th>You won</th><th>AI won</th><th>Draws</th></tr>${
      Object.entries(s.record).map(([m, r]) => `<tr><td>${m.toUpperCase()}</td><td>${r.w}</td><td>${r.l}</td><td>${r.d}</td></tr>`).join("")}</table>
      <p>Win streak <b>${s.streak}</b> · best <b>${s.best_streak}</b></p>
      <div class="du-cols" style="grid-template-columns:1fr 1fr"><div><h4 class="du-you">COUNTRIES YOU MISS</h4>${miss(s.missed.you)}</div>
      <div><h4 class="du-ai">COUNTRIES THE AI MISSES</h4>${miss(s.missed.ai)}</div></div>`;
  }

  $$("#du-modes .btn").forEach((b) => b.addEventListener("click", () => {
    mode = b.dataset.m;
    $$("#du-modes .btn").forEach((x) => x.classList.toggle("on", x === b));
    $("#du-home").classList.toggle("hidden", mode !== "local");
    $("#du-msg").textContent = blocked || "";
  }));

  let homeTimer = null, homeReq = 0;
  $("#du-home-q").addEventListener("input", () => {
    clearTimeout(homeTimer);
    homeTimer = setTimeout(async () => {
      const q = $("#du-home-q").value.trim(), me = ++homeReq;
      if (q.length < 2) { $("#du-home-hits").innerHTML = ""; return; }
      try {
        const { results } = await api(`/api/places?limit=6&q=${encodeURIComponent(q)}`);
        if (me !== homeReq) return;
        const name = (p) => [p.name, p.admin, p.country].filter(Boolean).join(", ");
        $("#du-home-hits").innerHTML = results.length ? "" : `<span class="muted small">No town by that name.</span>`;
        for (const p of results) {
          const b = document.createElement("button");
          b.className = "btn small"; b.textContent = name(p);
          b.addEventListener("click", async () => {
            try {
              home = await post("/api/duel/home", { lat: p.lat, lon: p.lon, label: name(p) });
              $("#du-home-q").value = home.label; $("#du-home-hits").innerHTML = ""; $("#du-msg").textContent = "";
            } catch (e) { $("#du-msg").textContent = e.message; }
          });
          $("#du-home-hits").append(b);
        }
      } catch (e) { $("#du-msg").textContent = e.message; }
    }, 250);
  });

  /* ---------------------------------------------------------------- map + photo */
  function openMap() {
    if (!dmap) {
      dmap = L.map("du-map", { worldCopyJump: true });
      marks = L.layerGroup().addTo(dmap);
      dmap.on("click", (e) => { if (phase === "guess") { pinAt = e.latlng; drawPin(); sfx("blip"); } });
    }
    if (dtiles) dmap.removeLayer(dtiles);
    dtiles = baseTiles($("#du-map")).addTo(dmap);
    dmap.invalidateSize();
  }
  const icon = (who, txt) => L.divIcon({ className: `du-pin ${who}`, html: `<span><b>${txt}</b></span>`, iconSize: [30, 30], iconAnchor: [15, 36] });
  function drawPin() {
    marks.clearLayers();
    L.marker(pinAt, { icon: icon("you", "YOU"), interactive: false }).addTo(marks);
    $("#du-lock").disabled = false;
    $("#du-hint").textContent = "click again to move it";
  }

  const view = { z: 1, x: 0, y: 0 };
  const applyView = () => {
    const r = $("#du-view").getBoundingClientRect(), mx = (r.width * (view.z - 1)) / 2, my = (r.height * (view.z - 1)) / 2;
    view.x = Math.max(-mx, Math.min(mx, view.x)); view.y = Math.max(-my, Math.min(my, view.y));
    $("#du-img").style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.z})`;
  };
  $("#du-view").addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = $("#du-view").getBoundingClientRect(), cx = e.clientX - r.left - r.width / 2, cy = e.clientY - r.top - r.height / 2;
    const z = Math.max(1, Math.min(8, view.z * (e.deltaY < 0 ? 1.25 : 0.8))), k = z / view.z;
    view.x = cx - (cx - view.x) * k; view.y = cy - (cy - view.y) * k; view.z = z;
    applyView();
  }, { passive: false });
  let drag = null;
  $("#du-view").addEventListener("pointerdown", (e) => { drag = [e.clientX - view.x, e.clientY - view.y]; $("#du-view").setPointerCapture(e.pointerId); });
  $("#du-view").addEventListener("pointermove", (e) => { if (drag) { view.x = e.clientX - drag[0]; view.y = e.clientY - drag[1]; applyView(); } });
  ["pointerup", "pointercancel"].forEach((n) => $("#du-view").addEventListener(n, () => (drag = null)));

  /* ---------------------------------------------------------------- match flow */
  function show(playing) {
    $("#du-setup").classList.toggle("hidden", playing);
    $("#du-play").classList.toggle("hidden", !playing);
  }
  function leave(msg = "") {
    if (match) api(`/api/duel/match/${match.id}/quit`, { method: "POST" }).catch(() => {});   // frees the GPU
    run++; phase = "setup"; match = null;
    clearInterval(ticker);
    show(false); loadStats();
    $("#du-msg").textContent = msg;
  }

  $("#du-start").addEventListener("click", async () => {
    if (mode === "local" && !home) { $("#du-msg").textContent = "Pick your home spot first."; $("#du-home-q").focus(); return; }
    const b = $("#du-start"); b.disabled = true; $("#du-msg").textContent = "";
    try {
      match = await post("/api/duel/start", { mode });
      run++; score = { you: 0, ai: 0 }; round = 0;
      show(true); openMap(); nextRound();
    } catch (e) { $("#du-msg").textContent = e.message; } finally { b.disabled = !!blocked; }
  });
  $("#du-quit").addEventListener("click", () => {
    if (phase === "reveal" && round === match.rounds - 1) return leave();
    if (confirm("Quit this match? It won't count in your record.")) leave();
  });

  function drawBar() {
    $("#du-round").textContent = `ROUND ${round + 1}/${match.rounds}`;
    $("#du-you").textContent = num(score.you); $("#du-ai").textContent = num(score.ai);
  }

  async function nextRound() {
    const me = run;
    phase = "wait"; pinAt = null; marks.clearLayers();
    clearInterval(ticker); setClock(match.seconds);
    $("#du-res").classList.add("hidden"); $("#du-play").classList.remove("revealed"); dmap.invalidateSize();
    $("#du-lock").disabled = true; $("#du-lock").textContent = "⌖ LOCK PIN"; $("#du-lock").classList.remove("hidden");
    $("#du-hint").textContent = "click to place your pin";
    $("#du-wait").textContent = "finding a photo "; $("#du-wait").classList.remove("hidden");
    if (mode === "local" && home) dmap.setView([home.lat, home.lon], 10); else dmap.setView([20, 0], 2);
    drawBar();
    try {
      while (match.ready <= round) {
        if (match.error) return leave(match.error);
        await sleep(500);
        if (me !== run) return;
        match = await api(`/api/duel/match/${match.id}`);
        if (me !== run) return;
      }
      const img = $("#du-img");
      img.src = `/api/duel/match/${match.id}/photo/${round}?t=${encodeURIComponent(window.GG_TOKEN)}`;
      await img.decode();
    } catch (e) { if (me === run) leave(e.message || "The photo didn't load."); return; }
    if (me !== run) return;
    Object.assign(view, { z: 1, x: 0, y: 0 }); applyView();
    $("#du-wait").classList.add("hidden");
    phase = "guess"; sfx("ping");
    deadline = performance.now() + match.seconds * 1000; lastTick = 0;
    ticker = setInterval(tick, 100);
  }

  function setClock(left) {
    $("#du-clock").textContent = Math.ceil(left);
    $("#du-prog").style.width = `${(100 * left) / match.seconds}%`;
    $(".du-time").classList.toggle("low", left <= 10);
  }
  function tick() {
    const left = Math.max(0, (deadline - performance.now()) / 1000);
    setClock(left);
    if (left <= 10 && Math.ceil(left) !== lastTick) { lastTick = Math.ceil(left); sfx("key"); }
    if (left <= 0) lock();
  }

  async function lock() {
    if (phase !== "guess") return;
    const me = run, path = `/api/duel/match/${match.id}/round/${round}`;
    phase = "locked"; clearInterval(ticker);
    $("#du-lock").disabled = true; $("#du-lock").textContent = "LOCKED: WAITING FOR THE AI";
    try {
      let r = await post(path, pinAt ? { lat: pinAt.lat, lon: pinAt.lng } : {});
      while (r.pending) { await sleep(500); if (me !== run) return; r = await api(path); }
      if (me !== run) return;
      reveal(r);
      while (!r.clues_done) {                 // the vision model may still be busy: fill its notes in when they land
        await sleep(1500);
        if (me !== run || phase !== "reveal") return;
        const n = round, x = await api(path);
        if (me !== run || n !== round || phase !== "reveal") return;
        r = x; $("#du-clues").innerHTML = clues(r);
      }
    } catch (e) { if (me === run) leave(e.message); }
  }
  $("#du-lock").addEventListener("click", lock);

  /* ---------------------------------------------------------------- reveal */
  const clues = (r) => r.clues
    ? `<div class="du-clues">${esc(r.clues.text)}</div>${r.clues.country ? `<div class="muted">Its call: ${esc(r.clues.country)}</div>` : ""}`
    : r.clues_done ? `<span class="muted">No notes for this photo. The vision model is off or not running.</span>` : `<span class="spin muted">still looking </span>`;

  function reveal(r) {
    phase = "reveal";
    if (r.winner !== "void") { score.you += r.you.points; score.ai += r.ai.points; }
    drawBar(); marks.clearLayers();
    const t = r.truth, near = (lon) => t.lon + (((lon - t.lon + 540) % 360 + 360) % 360) - 180;   // draw the short way round
    const at = [[t.lat, t.lon]], css = getComputedStyle(document.body);
    for (const who of ["ai", "you"]) {
      const g = r[who];
      if (g.lat == null) continue;
      const p = [g.lat, near(g.lon)];
      at.push(p);
      const line = L.polyline([p, at[0]], { color: css.getPropertyValue(COL[who]).trim(), weight: 3, className: "du-line", interactive: false }).addTo(marks);
      line.getElement()?.setAttribute("pathLength", "1");
      L.marker(p, { icon: icon(who, who.toUpperCase()), interactive: false }).addTo(marks);
    }
    L.marker(at[0], { icon: icon("truth", "◎"), interactive: false, zIndexOffset: 1000 }).addTo(marks);
    $("#du-play").classList.add("revealed"); dmap.invalidateSize({ animate: false }); applyView();
    dmap.fitBounds(L.latLngBounds(at), { padding: [50, 50], maxZoom: 14, animate: false });
    $("#du-lock").classList.add("hidden");
    $("#du-hint").textContent = "green = the real spot";

    const last = round === match.rounds - 1, f = r.final;
    const head = { you: "YOU TAKE THE ROUND", ai: "THE AI TAKES THE ROUND", draw: "DEAD HEAT", void: "ROUND VOID" }[r.winner];
    const side = (g) => `<div class="big">${km(g.km)}</div><div>${num(g.points)} points</div>${g.km == null ? "" : `<div class="muted">${g.right_country ? "right country" : "wrong country"}</div>`}`;
    const end = !f ? "" : `<div class="du-head ${f.winner}" style="margin-top:14px">${
      { you: "YOU WIN THE MATCH", ai: "THE AI WINS THE MATCH", draw: "THE MATCH IS A DRAW" }[f.winner]} ${num(f.you)} : ${num(f.ai)}</div>${
      f.recorded ? "" : `<div class="muted">Not counted in your record, because the AI failed on a round.</div>`}`;
    const el = $("#du-res");
    el.innerHTML = `<div class="box-title">RESULT</div><div class="du-head ${r.winner}">${head}</div>
      <div>${esc(t.place || `${t.lat.toFixed(4)}, ${t.lon.toFixed(4)}`)} <span class="muted small">· photo${r.by ? ` by ${esc(r.by)}` : ""}${r.captured ? `, ${esc(r.captured)}` : ""} ·
        <a href="${esc(r.url)}" target="_blank" rel="noopener">Mapillary</a>, CC BY-SA</span></div>
      <div class="du-cols"><div><h4 class="du-you">YOU</h4>${side(r.you)}</div>
        <div><h4 class="du-ai">AI</h4>${r.ai_error ? `<span class="err">${esc(r.ai_error)}</span>` : side(r.ai)}</div>
        <div><h4>WHAT THE VISION MODEL SAW</h4><div id="du-clues">${clues(r)}</div></div></div>${end}
      <div class="row"><button class="btn primary" id="du-next">${last ? "▶ NEW DUEL" : "▶ NEXT ROUND"}</button></div>`;
    el.classList.remove("hidden");
    $("#du-next").addEventListener("click", () => { if (last) leave(); else { round++; nextRound(); } });
    el.scrollIntoView({ block: "nearest" });
    sfx("lock", r.winner === "you" ? (last && f.winner === "you" ? "EXACT" : "HIGH") : "LOW");
    if (f) log(`duel: ${f.winner === "you" ? "you beat the AI" : f.winner === "ai" ? "the AI won" : "draw"} ${num(f.you)} : ${num(f.ai)}`, "inf");
  }

  $('.tab[data-tab="duel"]').addEventListener("click", () => {
    if (phase === "setup") loadStats(); else setTimeout(() => dmap.invalidateSize(), 50);
  });
})();
