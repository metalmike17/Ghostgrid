"use strict";
/* GHUNT box (OSINT tab): log GHunt in with a GHunt Companion code, look up a Google account by email,
   and pin its public Maps reviews/photos on the SCAN map. Uses app.js globals: $, $$, esc, api, H, log,
   markers, drawMarkers, caseTouched, flyTo. */
(() => {
  let last = null;

  async function status() {
    let st;
    try { st = await api("/api/ghunt/status"); } catch (e) { $("#gh-state").textContent = `· ${e.message}`; return; }
    $("#gh-state").textContent = !st.installed ? "· not installed: INSTALL ghunt in ARSENAL first"
      : st.logged_in ? "· session saved" : "· not logged in";
    $("#gh-setup").classList.toggle("hidden", !st.installed || st.logged_in);
    $("#gh-main").classList.toggle("hidden", !st.installed || !st.logged_in);
  }

  $("#gh-login").addEventListener("click", async () => {
    const blob = $("#gh-blob").value.trim();
    if (!blob) return;
    const b = $("#gh-login"); b.disabled = true;
    $("#gh-res").className = "res"; $("#gh-res").innerHTML = `<span class="spin muted">logging GHunt in </span>`;
    try {
      const fd = new FormData(); fd.append("blob", blob);
      const r = await api("/api/ghunt/login", { method: "POST", body: fd });
      $("#gh-blob").value = "";
      $("#gh-res").innerHTML = r.ok
        ? `<span class="st-ok">logged in${r.account.email ? ` as ${esc(r.account.name)} &lt;${esc(r.account.email)}&gt;` : ""}</span>`
        : `<span class="err">login failed: ${esc(r.hint || "")}</span><details class="small"><summary class="muted">GHunt output</summary><pre class="term">${esc(r.log)}</pre></details>`;
      log(`ghunt: ${r.ok ? "logged in" : "login failed"}`, r.ok ? "inf" : "err");
    } catch (e) { $("#gh-res").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
    finally { b.disabled = false; status(); }
  });

  $("#gh-logout").addEventListener("click", async () => {
    try { await api("/api/ghunt/logout", { method: "POST" }); $("#gh-res").textContent = "GHunt session deleted."; log("ghunt: logged out", "inf"); }
    catch (e) { $("#gh-res").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
    status();
  });

  function render(s, email) {
    if (s.error) return `<span class="err">${esc(s.error)}: GHunt may have found no Google account for ${esc(email)} (see TERMINAL)</span>`;
    const pl = s.places || [];
    return `<div class="gh-card">${s.photos[0] ? `<img class="gh-av" src="${esc(s.photos[0])}" alt="" referrerpolicy="no-referrer">` : ""}
      <div class="kv"><b>email</b><span>${esc(email)}</span><b>name</b><span>${esc(s.names.join(" / ") || "—")}</span>
        <b>Gaia ID</b><span>${esc(s.person_id || "—")}${s.person_id ? ` · <a href="https://www.google.com/maps/contrib/${encodeURIComponent(s.person_id)}" target="_blank" rel="noopener">Maps profile ↗</a>` : ""}</span>
        ${s.last_edit ? `<b>last edit</b><span>${esc(s.last_edit)}</span>` : ""}
        ${s.services.length ? `<b>services</b><span>${esc(s.services.join(", "))}</span>` : ""}
        <b>calendar</b><span>${s.calendar ? `public · ${s.calendar.events} recent event(s)` : "not public"}</span>
        <b>Maps places</b><span>${pl.length}${pl.length ? ` · <button class="btn small" id="gh-pin">⌖ PIN ALL ON SCAN MAP</button>` : ""}</span></div></div>`
      + (pl.length ? `<div class="gh-places">${pl.map((p, i) => `<div class="hit gh-pl" data-i="${i}"><span class="n">${p.kind === "review" ? "★" : "▣"}</span>
        <div>${esc(p.name || "?")} <span class="c">${esc(p.address)}</span>${p.comment ? `<div class="c">“${esc(p.comment)}”</div>` : ""}</div>
        <span class="c">${esc(p.date.slice(0, 10))}${p.rating ? ` · ${p.rating}★` : ""}</span></div>`).join("")}</div>` : "");
  }

  $("#gh-run").addEventListener("click", async () => {
    const email = $("#gh-email").value.trim();
    if (!email) return;
    const b = $("#gh-run"); b.disabled = true;
    $("#gh-res").className = "res"; $("#gh-res").innerHTML = `<span class="spin muted">hunting ${esc(email)} (live output in TERMINAL) </span>`;
    const term = $("#term"); term.textContent = ""; $("#term-tool").textContent = "· ghunt";
    try {
      const fd = new FormData(); fd.append("email", email);
      const r = await fetch("/api/ghunt/email", { method: "POST", body: fd, headers: H });
      if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
      const rd = r.body.getReader(), dec = new TextDecoder();
      let buf = "", summ = null;
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i + 1); buf = buf.slice(i + 1);
          if (line.startsWith("@@GHUNT@@ ")) summ = JSON.parse(line.slice(10));
          else { term.textContent += line; term.scrollTop = term.scrollHeight; }
        }
      }
      last = { email, s: summ || { error: "no result" } };
      $("#gh-res").innerHTML = render(last.s, email);
      log(`ghunt: ${email} · ${summ?.person_id ? `Gaia ${summ.person_id} · ${summ.places.length} Maps place(s)` : "no account data"}`, "inf");
      $("#gh-pin")?.addEventListener("click", () => {
        last.s.places.forEach((p) => markers.push({ lat: +(+p.lat).toFixed(6), lon: +(+p.lon).toFixed(6),
          label: `GHunt ${p.kind}: ${p.name || "?"}${p.date ? ` (${p.date.slice(0, 10)})` : ""}`.slice(0, 120), created: Date.now() }));
        drawMarkers(); caseTouched();
        log(`ghunt: ${last.s.places.length} place(s) pinned on the SCAN map as case markers`, "inf");
      });
      $$(".gh-pl").forEach((row) => row.addEventListener("click", () => {
        const p = last.s.places[+row.dataset.i];
        $('.tab[data-tab="scan"]').click(); setTimeout(() => flyTo(+p.lat, +p.lon), 150);
      }));
    } catch (e) { $("#gh-res").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
    finally { b.disabled = false; }
  });

  $("#gh-email").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#gh-run").click(); });
  $('.tab[data-tab="osint"]').addEventListener("click", status);
  // the ARSENAL install/uninstall buttons change GHunt's state: refresh when the terminal reports an exit
  new MutationObserver(() => { if (/\[exit \d+\]\s*$/.test($("#term").textContent)) status(); })
    .observe($("#term"), { childList: true, characterData: true, subtree: true });
})();
