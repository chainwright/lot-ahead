// Lot Ahead viewer page. Logic only; the look lives in style.css.
const $ = (s, el = document) => el.querySelector(s);
const MAX = 3;
let state = null;
let picked = new Set();          // lots chosen before a photo exists
let busy = false;

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts });
  let body = {};
  try { body = await r.json(); } catch (_) {}
  return { ok: r.ok, status: r.status, body };
}

// Shrink big phone photos before upload: the API takes up to 4 MB, JPEG or PNG.
async function shrink(file) {
  const img = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
  const c = document.createElement("canvas");
  c.width = Math.round(img.width * scale);
  c.height = Math.round(img.height * scale);
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  return await new Promise((res) => c.toBlob(res, "image/jpeg", 0.88));
}

let sayTimer = null;
function say(msg, kind = "info") {          // a toast at the bottom: the viewer is usually scrolled down
  const el = $("#notice");
  el.textContent = msg || "";
  el.dataset.kind = kind;
  el.hidden = !msg;
  clearTimeout(sayTimer);
  if (msg && kind !== "warn") sayTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

async function load() {
  const r = await api("/api/show");
  if (r.ok) { state = r.body; render(); }
}

async function saveHandle() {
  const h = $("#handle").value.trim();
  if (!h) return true;
  const r = await api("/api/handle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ handle: h }) });
  if (!r.ok) { say(r.body.message, "warn"); return false; }
  return true;
}

async function sendHearts() {
  for (const lot of picked) {
    const r = await api("/api/heart", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
    if (!r.ok) say(r.body.message || "Couldn't add that piece.", "warn");
  }
  picked.clear();
  await load();
}

async function onPhoto(file) {
  if (!file || busy) return;
  busy = true;
  if (!(await saveHandle())) { busy = false; return; }
  say("Checking your photo…");
  try {
    const blob = await shrink(file);
    const r = await api("/api/photo", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
    if (!r.ok) { say(r.body.message || "This photo didn't work.", "warn"); return; }
    say("");
    await sendHearts();
  } catch (_) {
    say("This file isn't a photo we can read. Try a JPEG or PNG.", "warn");
  } finally { busy = false; }
}

async function onSample() {
  if (!(await saveHandle())) return;
  const r = await api("/api/sample", { method: "POST" });
  if (!r.ok) { say(r.body.message || "The sample model isn't available.", "warn"); return; }
  await sendHearts();
}

async function toggle(lot) {
  const mine = state.lots.find((l) => l.id === lot).mine;
  if (state.viewer.has_photo) {
    if (mine && mine.state !== "queued") { say("This preview is already being made, so it stays.", "info"); return; }
    if (mine) {
      await api("/api/unheart", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
    } else {
      const r = await api("/api/heart", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
      if (!r.ok) say(r.body.message, "warn");
    }
    return load();
  }
  if (picked.has(lot)) picked.delete(lot);
  else if (picked.size < MAX) picked.add(lot);
  else say("Up to 3 pieces per show.", "warn");
  render();
}

async function imIn(lot) {
  const r = await api("/api/in", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
  if (r.ok && $("#dock").hidden) say("The seller sees you're in. Claim it in the stream.", "ok");
  load();
}

function measures(m) {
  return Object.entries(m || {}).map(([k, v]) => `<span class="m"><b>${esc(v)}</b> ${esc(k)}</span>`).join("");
}
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

// Lead time, not render time: the product is that the preview was ready before the piece went up.
function ago(s) { return s >= 90 ? `${Math.round(s / 60)} min` : `${Math.max(1, s)} s`; }
function leadText(lot) {
  const l = lot.lead_s;
  if (l == null) return "Ready";
  if (lot.lead_final) return l >= 0 ? `Ready ${ago(l)} before it went up` : "Ready after it went up";
  return "Ready · waiting for its turn";
}

function statusOf(lot) {
  const m = lot.mine;
  if (!m) return picked.has(lot.id) ? { cls: "picked", text: "Picked" } : null;
  if (m.in) return { cls: "isin", text: "You're in. Claim it in the stream." };
  if (m.preview) return { cls: "ready", text: leadText(lot) };
  if (m.state === "queued") return { cls: "pending", text: lot.ahead ? `In line · ${lot.ahead} ahead of you` : "In line · next to start" };
  if (m.state === "started") return { cls: "pending", text: "Making yours · usually 20–30 s" };
  return { cls: "none", text: m.message };
}

function card(lot) {
  const m = lot.mine, st = statusOf(lot);
  const up = state.show.current === lot.id, next = state.show.next === lot.id;
  const hearted = !!m || picked.has(lot.id);
  const preview = m && m.preview
    ? `<figure class="ai"><img src="${esc(m.preview)}" alt="Preview of you in ${esc(lot.title)}"><figcaption>AI · look only${m.demo ? " · demo" : ""}</figcaption></figure>`
    : "";
  return `<article class="lot ${up ? "up" : ""} ${next ? "next" : ""} ${lot.skipped ? "skipped" : ""}" data-lot="${esc(lot.id)}">
    <div class="pics ${preview ? "split" : ""}">
      <figure class="real"><img src="${esc(lot.photo)}" alt="${esc(lot.title)}, seller's photo"><figcaption>Real photo</figcaption></figure>
      ${preview}
    </div>
    <div class="meta">
      <div class="row1"><span class="pos">Lot ${lot.position}</span>${up ? '<span class="badge up">Up now</span>' : next ? `<span class="badge next">${state.show.current ? "Next" : "First up"}</span>` : ""}<span class="price">${esc(lot.price)}</span></div>
      <h3>${esc(lot.title)}</h3>
      <div class="size">${esc(lot.size)}</div>
      <div class="measures">${measures(lot.measurements)}</div>
      ${st ? `<div class="status ${st.cls}">${esc(st.text)}</div>` : ""}
      <div class="actions">
        ${lot.skipped ? '<span class="muted">Not in tonight\'s show</span>' :
          `<button class="heart ${hearted ? "on" : ""}" aria-pressed="${hearted}" data-act="heart">${hearted ? "♥ Hearted" : "♡ Heart"}</button>`}
${""}
      </div>
    </div>
  </article>`;
}

function render() {
  if (!state) return;
  const s = state.show, v = state.viewer;
  $("#title").textContent = s.title;
  $("#demo").hidden = !s.demo;
  const cur = state.lots.find((l) => l.id === s.current);
  $("#now").innerHTML = s.ended ? "This show has ended. Your photo is deleted."
    : cur ? `Up now: <b>Lot ${cur.position} · ${esc(cur.title)}</b>` : "The show hasn't started. Heart up to 3 pieces now.";
  const need = !v.has_photo && picked.size > 0;
  $("#photo-step").hidden = !need;
  $("#count").textContent = `${v.has_photo ? v.hearts : picked.size} of ${MAX}`;
  // up-now lot first, then next, then the rest in running order
  const order = [...state.lots].sort((a, b) => (b.id === s.current) - (a.id === s.current) || (b.id === s.next) - (a.id === s.next) || a.position - b.position);
  $("#lots").innerHTML = order.map(card).join("");
  renderDock(cur);
}

// On-stage dock: when her hearted lot is up, the decision lives at the bottom, under the thumb.
function renderDock(cur) {
  const dock = $("#dock");
  const m = cur && cur.mine;
  if (!m || state.show.ended) { dock.hidden = true; document.body.classList.remove("has-dock"); return; }
  const pv = m.preview
    ? `<figure class="ai"><img src="${esc(m.preview)}" alt="Preview of you in ${esc(cur.title)}"><figcaption>AI · look only</figcaption></figure>`
    : `<div class="dock-wait">${esc(m.state === "queued" || m.state === "started" ? "Still making yours. It will drop in here." : (m.message || "No preview for this one."))}</div>`;
  dock.innerHTML = `<div class="dock-head"><span class="badge up">On now</span> Lot ${cur.position} · ${esc(cur.title)}</div>
    <div class="dock-pics" data-lot="${esc(cur.id)}"><figure class="real"><img src="${esc(cur.photo)}" alt="${esc(cur.title)}, seller's photo"><figcaption>Real photo</figcaption></figure>${pv}</div>
    ${m.in ? '<div class="dock-in">You\'re in. Claim it in the stream.</div>'
           : `<button class="in big" data-act="in" data-lot="${esc(cur.id)}">I'm in${cur.price ? " · " + esc(cur.price) : ""}</button>`}`;
  dock.hidden = false;
  document.body.classList.add("has-dock");
}

// Compare sheet: real photo and preview stacked, full width, same size (the preview is the product).
function openCompare(lotId) {
  const lot = state.lots.find((l) => l.id === lotId);
  if (!lot) return;
  const m = lot.mine;
  const pv = m && m.preview
    ? `<figure class="ai"><img src="${esc(m.preview)}" alt="Preview of you in ${esc(lot.title)}"><figcaption>AI · look only${m.demo ? " · demo" : ""}</figcaption></figure>`
    : `<p class="cmp-none">${esc((m && m.message) || "No preview yet. Heart it to get one.")}</p>`;
  $("#compare").innerHTML = `<div class="cmp-head"><b>Lot ${lot.position} · ${esc(lot.title)}</b><button class="btn small" data-act="close">Close</button></div>
    <figure class="real"><img src="${esc(lot.photo)}" alt="${esc(lot.title)}, seller's photo"><figcaption>Real photo</figcaption></figure>
    ${pv}
    <div class="measures">${measures(lot.measurements)}</div>
    <p class="cmp-note">Colour and fit: trust the real photo and the measurements.</p>`;
  $("#compare").hidden = false;
  $("#compare").scrollTop = 0;
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-act=close]")) { $("#compare").hidden = true; return; }
  const fig = e.target.closest(".lot figure, .dock-pics figure");
  if (fig) { openCompare(fig.closest("[data-lot]").dataset.lot); return; }
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const lot = b.closest("[data-lot]").dataset.lot;
  if (b.dataset.act === "heart") toggle(lot);
  if (b.dataset.act === "in") imIn(lot);
});
$("#file").addEventListener("change", (e) => onPhoto(e.target.files[0]));
$("#sample").addEventListener("click", onSample);

load();
setInterval(load, 3000);
