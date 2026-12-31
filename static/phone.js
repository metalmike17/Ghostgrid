"use strict";
/* Phone access. On the PC: the PHONE ACCESS box in SETTINGS. On a paired phone: the touch layout and camera button.
   Relies on app.js globals: $, $$, esc, api, log. */
(() => {
  if (window.GG_PHONE) phoneSide(); else pcSide();

  /* ------------------------------------------------------------ phone */
  function phoneSide() {
    document.documentElement.classList.add("phone");   // not body: applyLook() rewrites its classes
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

    // The page token changes when the PC app restarts, and a removed phone gets 401: reload instead of failing oddly.
    const plain = window.fetch.bind(window);
    window.fetch = async (...a) => {
      const r = await plain(...a);
      if (r.status === 401 || (r.status === 403 && (await r.clone().text()).includes('"bad token"'))) {
        const last = +sessionStorage.getItem("ggReload") || 0;
        if (Date.now() - last > 10000) { sessionStorage.setItem("ggReload", Date.now()); location.reload(); }
      }
      return r;
    };

    // Controls that only work at the PC. The server refuses them too (phone.py).
    ["#save", "#reset", "#cases-folder", "#ig-open", "#keys"].forEach((s) => $(s)?.classList.add("pc-only"));
    $(".keys-box")?.classList.add("pc-only");
    $("#adv-toggle")?.closest(".box").classList.add("pc-only");
    $$("#tab-settings [data-k]").forEach((el) => { el.disabled = true; });
    $("#tab-settings").insertAdjacentHTML("afterbegin", '<p class="ph-lock">Settings can only be changed on the PC.</p>');
    plain("/api/settings", { headers: { "X-GG-Token": window.GG_TOKEN } }).then((r) => r.json()).then((s) => {
      if (!s.phone_osint) $$('.tab[data-tab="osint"]').forEach((t) => t.classList.add("pc-only"));
    }).catch(() => {});

    $$(".tab").forEach((t) => t.addEventListener("click", () => {
      t.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    }));

    // Camera and gallery, feeding the same handler as the normal file box
    const file = $("#file"), cam = document.createElement("input");
    cam.type = "file"; cam.accept = "image/*"; cam.capture = "environment"; cam.hidden = true; cam.id = "ph-cam";
    const bar = document.createElement("div");
    bar.className = "ph-shoot";
    bar.innerHTML = '<button class="btn primary" id="ph-shoot">TAKE PHOTO</button><button class="btn" id="ph-pick">GALLERY</button>';
    $("#drop").after(bar); bar.after(cam);
    $("#ph-shoot").onclick = () => cam.click();
    $("#ph-pick").onclick = () => file.click();
    cam.onchange = () => { if (cam.files.length) { setFiles([...cam.files]); cam.value = ""; } };
    $(".drop-hint").innerHTML = "[ TAP TO ADD PHOTOS ]<br><small>Photos picked from the gallery may have their GPS removed by Android</small>";
  }

  /* ------------------------------------------------------------ PC */
  function pcSide() {
    const box = document.createElement("div");
    box.className = "box"; box.id = "phone-box";
    box.innerHTML = `<div class="box-title">PHONE ACCESS</div>
      <div id="ph-state" class="muted small">checking…</div>
      <div class="row"><button class="btn primary" id="ph-pin">MAKE A PIN</button><b id="ph-code" style="font-size:22px;letter-spacing:4px" aria-live="polite"></b></div>
      <div id="ph-left" class="muted small"></div>
      <div id="ph-devs"></div>
      <label class="chk"><input type="checkbox" id="ph-osint"> Let paired phones use the OSINT tools and GHunt</label>`;
    $(".keys-box").before(box);
    let timer = null;

    async function refresh() {
      let s;
      try { s = await api("/api/phone/status"); } catch (e) { $("#ph-state").textContent = e.message; return; }
      const t = s.tailscale;
      $("#ph-state").innerHTML = !s.listening ? "Off: another GHOSTGRID is already serving the phone."
        : !t.installed ? "Tailscale isn't installed on this PC yet. It makes the private connection to your phone."
        : !t.online ? "Tailscale is installed but not signed in. Run: <b>sudo tailscale up</b>"
        : !t.serving ? `One step left. Run: <b>sudo tailscale serve --bg ${s.port}</b>`
        : `Ready. On your phone, open <b>${esc(t.url)}</b>`;
      $("#ph-osint").checked = s.allow_osint;
      $("#ph-devs").innerHTML = s.devices.map((d) => `<div class="row"><span class="grow">${esc(d.name)} <span class="muted small">paired ${esc(d.paired)}</span></span>
        <button class="btn small" data-rm="${esc(d.id)}">REMOVE</button></div>`).join("") || '<p class="muted small">No phones paired.</p>';
      return s.devices.length;
    }
    $("#ph-pin").onclick = async () => {
      const r = await api("/api/phone/pin", { method: "POST" }), end = Date.now() + r.seconds * 1000, had = await refresh();
      $("#ph-code").textContent = r.pin.replace(/(\d{4})/, "$1 ");
      clearInterval(timer);
      timer = setInterval(async () => {
        const left = Math.round((end - Date.now()) / 1000), used = left % 3 === 0 && (await refresh()) > had;
        $("#ph-left").textContent = used ? "Phone paired." : left > 0 ? `Works once, for ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "PIN expired.";
        if (used || left <= 0) { clearInterval(timer); $("#ph-code").textContent = ""; }
      }, 1000);
    };
    $("#ph-devs").onclick = async (e) => {
      const id = e.target.dataset.rm;
      if (id) { await api(`/api/phone/devices/${id}`, { method: "DELETE" }); refresh(); }
    };
    $("#ph-osint").onchange = (e) => api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone_osint: e.target.checked }) }).catch((x) => log(x.message, "err"));
    $('.tab[data-tab="settings"]').addEventListener("click", refresh);
    refresh();
  }
})();
