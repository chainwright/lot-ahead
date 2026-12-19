// Lot Ahead viewer page. Logic only; the look lives in style.css.
const $ = (s, el = document) => el.querySelector(s);
const MAX = 3;
let state = null;
// r19 (03 ADV-03-9, 13 ADV-13-4 r19): a drawn bell in the stroke of the heart, not the system colour emoji
const BELL = '<svg class="ic-bell" viewBox="0 0 24 24" width="1.05em" height="1.05em" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2.2 2.2 0 0 0 4 0"/></svg>';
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

// r27: the ping opens /?lot=<id>; the page lands on that card (her try-on, the fit chip, "back to the show")
let landLot = new URLSearchParams(location.search).get("lot");
async function load() {
  const r = await api("/api/show");
  if (r.ok) { state = r.body; if (state.show && state.show.ended) dropPreviews(); render(); }
  if (landLot) { const c = document.querySelector(`.pc[data-lot="${CSS.escape(landLot)}"]`); if (c) { toTop(c, true); landLot = null; history.replaceState(null, "", "/"); } }
}

function thumbOf(blob, px = 64) {
  return createImageBitmap(blob).then((bm) => { const c = document.createElement("canvas"), s = px / Math.max(bm.width, bm.height);
    c.width = Math.round(bm.width * s); c.height = Math.round(bm.height * s); c.getContext("2d").drawImage(bm, 0, 0, c.width, c.height); return c.toDataURL("image/jpeg", 0.7); });
}
try { const u = sessionStorage.getItem("la_me"); if (u) $("#me").src = u; } catch (_) {}
// r9 (03 P0): while her preview renders, the card shows HER photo, then the render lands in the same frame.
let meBig = "";
try { meBig = sessionStorage.getItem("la_me_big") || ""; } catch (_) {}
// The name is a separate, optional ask (ADV-13-7): not on the photo sheet, only after her first preview is ready.
let nameSkipped = false;
try { nameSkipped = localStorage.getItem("la_noname") === "1"; } catch (_) {}
async function saveHandle() {
  const h = $("#handle").value.trim();
  if (!h) return true;
  const r = await api("/api/handle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ handle: h }) });
  if (!r.ok) { say(r.body.message, "warn"); return false; }
  return true;
}
$("#ask-name").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!$("#handle").value.trim()) { $("#handle").focus(); return; }
  if (await saveHandle()) { say(""); await load(); }   // r9 (02 P2): confirmation is a line under her pieces, not a toast over the card
});
$("#no-name").addEventListener("click", () => {
  nameSkipped = true;
  try { localStorage.setItem("la_noname", "1"); } catch (_) {}
  render();
});

async function sendHearts() {
  for (const lot of picked) {
    const r = await api("/api/heart", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
    if (!r.ok) say(r.body.message || "Couldn't add that piece.", "warn");
  }
  picked.clear();
  await load();
}

// r9 (13 P1, ADV-13-7): check the photo in the browser before anything is sent. Winners "refuse to judge poor photos".
// Only what pixels can tell honestly: sideways (no room for a jacket's length), small, dark.
async function photoProblems(file) {
  const img = await createImageBitmap(file);
  const out = [];
  if (img.width > img.height * 1.05) out.push("It's sideways, so we can't see where a jacket would end. Hold the phone upright, head to mid-thigh.");
  if (Math.min(img.width, img.height) < 480) out.push("It's small, so the fabric will look soft. Use the camera's full size.");
  const c = document.createElement("canvas"); c.width = 48; c.height = 64;
  const g = c.getContext("2d"); g.drawImage(img, 0, 0, 48, 64);
  const d = g.getImageData(0, 0, 48, 64).data; let y = 0;
  for (let i = 0; i < d.length; i += 4) y += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
  if (y / (d.length / 4) < 45) out.push("It's dark, so colours will be guessed. Face a window or a lamp.");
  return out;
}
let pendingPhoto = null;
async function pickPhoto(file) {
  if (!file || busy) return;
  let why = [];
  try { why = await photoProblems(file); } catch (_) { return onPhoto(file); }   // unreadable: onPhoto says so
  if (!why.length) { $("#photo-check").hidden = true; return onPhoto(file); }
  pendingPhoto = file;
  $("#pc-why").innerHTML = why.map((w) => `<li>${esc(w)}</li>`).join("");
  $("#pc-img").src = URL.createObjectURL(file);
  $("#photo-check").hidden = false;
  $("#photo-check").scrollIntoView({ block: "nearest" });
}
async function onPhoto(file, reused = false) {
  if (!file || busy) return;
  $("#photo-check").hidden = true;
  busy = true;
  say("Checking your photo…");
  try {
    const blob = reused ? file : await shrink(file);
    const r = await api("/api/photo", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
    if (!r.ok) { say(r.body.message || "This photo didn't work.", "warn"); return; }
    if (!reused && $("#keep").checked) { kept.put(blob); keptPhoto = blob; }
    try { thumbOf(blob).then((u) => { $("#me").src = u; try { sessionStorage.setItem("la_me", u); } catch (_) {} }); } catch (_) {}
    try { thumbOf(blob, 480).then((u) => { meBig = u; try { sessionStorage.setItem("la_me_big", u); } catch (_) {} render(); }); } catch (_) {}   // a 64 px thumbnail, kept in this tab only
    say("");
    await sendHearts();
  } catch (_) {
    say("This file isn't a photo we can read. Try a JPEG or PNG.", "warn");
  } finally { busy = false; }
}

// r14 (02 ADV-02-1): she watches 2-3 shows a week; re-uploading every show is the friction. With her opt-in the
// shrunk photo stays in this browser (IndexedDB, per site = per seller's page), never on our server. Next show she
// gets "Your photo from last time" on the photo sheet. It is still sent to the try-on service only when she taps.
const KEEP = { db: null };
function keepDb() {
  if (KEEP.db) return KEEP.db;
  KEEP.db = new Promise((ok, no) => { const r = indexedDB.open("lotahead", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("photo"); r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
  return KEEP.db;
}
async function keepOp(mode, fn) { const db = await keepDb(); return new Promise((ok, no) => { const t = db.transaction("photo", mode), q = fn(t.objectStore("photo")); t.oncomplete = () => ok(q && q.result); t.onerror = () => no(t.error); }); }
const kept = { get: () => keepOp("readonly", (st) => st.get("me")).catch(() => null), put: (b) => keepOp("readwrite", (st) => st.put({ blob: b, at: Date.now() }, "me")).catch(() => {}), del: () => keepOp("readwrite", (st) => st.delete("me")).catch(() => {}) };
let keptPhoto = null;
kept.get().then((k) => { if (k && k.blob) { keptPhoto = k.blob; $("#reuse-img").src = URL.createObjectURL(k.blob); $("#reuse").hidden = false; } });
$("#reuse-go").addEventListener("click", () => { if (keptPhoto) onPhoto(keptPhoto, true); });
$("#reuse-del").addEventListener("click", async () => { await kept.del(); keptPhoto = null; $("#reuse").hidden = true; say("Forgotten on this phone.", "ok"); });

async function onSample() {
  const r = await api("/api/sample", { method: "POST" });
  if (!r.ok) { say(r.body.message || "The sample model isn't available.", "warn"); return; }
  await sendHearts();
  showResult(".pc");
}

// 19.12 final judges (01/02/03): after "See it on a model" and after Compare the result was rendered off-screen at 390,
// so the tap looked like it did nothing. Bring the first of her pieces (or its fit tag) under the header and pulse it.
function showResult(sel) {
  requestAnimationFrame(() => {
    const el = document.querySelector(sel);
    const card = el && (el.closest(".pc") || el);
    if (!card) return;
    toTop(card, true);
    card.classList.remove("pulse"); void card.offsetWidth; card.classList.add("pulse");
  });
}

async function toggle(lot) {
  const mine = state.lots.find((l) => l.id === lot).mine;
  if (state.viewer.has_photo) {
    if (mine && !["queued", "failed", "rejected", "timed_out"].includes(mine.state)) { say("This preview is already being made, so it stays.", "info"); return; }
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
  else say('You have 3 hearted. Tap "Not on me" on one of your pieces, or un-heart one, to try this one.', "warn");
  render();
}

const inAt = {};               // lot -> when she tapped "I'm in" (Undo shows for 10 s)
async function imOut(lot) {
  await api("/api/out", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
  delete inAt[lot];
  load();
}
async function imIn(lot) {
  inAt[lot] = Date.now();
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
  // r8 (02): "made in 72 s" counted the queue too and read as jargon to a shopper; say when it goes up instead
  const e = eta(lot);
  return `Ready · ${e ? (e === "First up" || e === "Up next" ? e.toLowerCase() : "goes up in " + e.replace("~", "about ")) : "waiting for its turn"}`;
}

function mmss(sec) { sec = Math.max(0, Math.round(sec)); return sec < 60 ? `${sec} s` : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; }
const RENDER_S = 50;          // same as the server (scheduler.RENDER_EST_S); live probe 10.12: 20.9-53.3 s. r9: 60 here vs 50 there showed two numbers
const seen = new Set();       // previews already shown once: only a new arrival fades in
function statusOf(lot) {
  const m = lot.mine;
  if (!m) return picked.has(lot.id) ? { cls: "picked", text: "Picked" } : null;
  const sh = state.show, gone = lot.skipped || lot.opened && (sh.ended || lot.id !== sh.current);
  if (m.in) return { cls: "isin", text: gone ? "You were in on this one." : `You're in. Now bid in ${PF()}.` };  // r9: not "now bid" after it went
  if (m.preview) return { cls: "ready", text: leadText(lot) };
  if (m.state === "queued") {
    const r = lot.ready_eta_s, up = lot.eta_s;
    const when = r == null ? "" : ` · ready in ~${mmss(r)}`;
    const vs = r == null || up == null ? "" : r <= up ? " · ✓ before it goes up" : " · after it goes up, still yours to see";
    return { cls: "pending", text: (lot.ahead ? `In line · ${lot.ahead} ahead` : "Starting in a moment") + when + vs, pct: 0 };
  }
  if (m.state === "started") {
    const left = RENDER_S - (m.started_ago || 0);
    // r19 (13 r18 ADV-13-9): past the estimate never count down to "0 s left"; say it's slow and sweep instead
    if (left <= 5) return { cls: "pending", text: "Almost there · taking longer than usual", pct: 100, slow: true };
    return { cls: "pending", text: `Making yours · about ${left} s left`, pct: Math.min(95, Math.round(100 * (m.started_ago || 0) / RENDER_S)) };
  }
  return { cls: "none", text: m.message };
}

// Previews come from our own origin, so the page can draw them with the label burned in.
// Each preview is downloaded once and kept in this tab as a blob: the page re-renders every 3 s, and a fresh <img>
// each time cancelled a slow first download again and again (10.12 live run: "Ready" next to an empty frame).
const PV = {};
function pv_url(lot) {
  const key = lot.id + "|" + ((lot.mine && lot.mine.preview) || "");
  const c = PV[lot.id];
  if (c && c.key === key) return c.url;
  PV[lot.id] = { key, url: "" };
  fetch(`/api/preview?lot=${encodeURIComponent(lot.id)}`, { credentials: "same-origin" })
    .then((r) => (r.ok ? r.blob() : null))
    .then((b) => {
      if (!b || !PV[lot.id] || PV[lot.id].key !== key) { if (PV[lot.id] && PV[lot.id].key === key) delete PV[lot.id]; return; }
      PV[lot.id] = { key, url: URL.createObjectURL(b) };
      render();
    })
    .catch(() => { if (PV[lot.id] && PV[lot.id].key === key) delete PV[lot.id]; });
  return "";
}
function dropPreviews() { for (const k in PV) { if (PV[k].url) URL.revokeObjectURL(PV[k].url); delete PV[k]; } }

// r18: XMP packet (APP1) right after the JPEG's APP0, so any viewer that reads metadata sees "made with AI".
const XESC = (t) => String(t).replace(/[<>&"]/g, (ch) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;" }[ch]));
async function withXmp(blob, lot) {
  try {
    const b = new Uint8Array(await blob.arrayBuffer());
    if (b[0] !== 0xFF || b[1] !== 0xD8) return blob;
    let at = 2;
    if (b[2] === 0xFF && b[3] === 0xE0) at = 4 + ((b[4] << 8) | b[5]);   // keep JFIF first
    const xmp = `<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmlns:dc="http://purl.org/dc/elements/1.1/" Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia"><dc:description><rdf:Alt><rdf:li xml:lang="x-default">${XESC(`Lot ${lot.position} · ${lot.title}. AI try-on preview made with Clothsy AI (the full image); fit, colour and drape may differ. The tag top-right holds the seller's real photo. Lot Ahead.`)}</rdf:li></rdf:Alt></dc:description></rdf:Description></rdf:RDF></x:xmpmeta>`;
    const body = new TextEncoder().encode("http://ns.adobe.com/xap/1.0/\0" + xmp), len = body.length + 2;
    if (len > 65535) return blob;
    const seg = new Uint8Array(4 + body.length); seg.set([0xFF, 0xE1, len >> 8, len & 255]); seg.set(body, 4);
    return new Blob([b.slice(0, at), seg, b.slice(at)], { type: "image/jpeg" });
  } catch (_) { return blob; }
}

// Save/share: real photo and preview side by side in one image, "AI preview" painted into the pixels.
async function saveWithLabel(lot) {
  const load = (src) => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = src; });
  try {
    const [a, b] = await Promise.all([load(lot.photo), load(pv_url(lot))]);
    // r31 list A1 (02-5, 03-1, 13-1 P0): the file that leaves the app is drawn in the Hang tag look, the same object as
    // her card: the try-on fills the frame, the real photo hangs on it as a kraft tag, the label and AI mark are painted in.
    try { await Promise.all([document.fonts.load('400 44px "Young Serif"'), document.fonts.load('700 28px "Instrument Sans"')]); } catch (_) {}
    const BG = "#2B1D2C", KR = "#C9A26B", INK = "#23161F", TX = "#F3E9F0", MUT = "#CDBBC9";
    const SANS = '"Instrument Sans", system-ui, sans-serif', SERIF = '"Young Serif", Georgia, serif';
    const W = 960, H = 1200, pad = 24, cap = 210, c = document.createElement("canvas");
    c.width = W + pad * 2; c.height = H + pad + cap;
    const g = c.getContext("2d");
    g.fillStyle = BG; g.fillRect(0, 0, c.width, c.height);
    const cover = (img, x, y, w0, h0) => { const r = Math.max(w0 / img.width, h0 / img.height), w = img.width * r, h = img.height * r;
      g.save(); g.beginPath(); g.rect(x, y, w0, h0); g.clip(); g.drawImage(img, x + (w0 - w) / 2, y + (h0 - h) / 2, w, h); g.restore(); };
    const contain = (img, x, y, w0, h0) => { const r = Math.min(w0 / img.width, h0 / img.height), w = img.width * r, h = img.height * r;
      g.drawImage(img, x + (w0 - w) / 2, y + (h0 - h) / 2, w, h); };
    cover(b, pad, pad, W, H);                                    // her try-on, the whole frame
    // "AI preview" chip top-left, as on screen (kraft on ink)
    g.font = `700 30px ${SANS}`; const lw = g.measureText("AI preview").width;
    g.fillStyle = INK; g.fillRect(pad + 20, pad + 20, lw + 32, 50); g.strokeStyle = KR; g.lineWidth = 2; g.strokeRect(pad + 21, pad + 21, lw + 30, 48);
    g.fillStyle = KR; g.fillText("AI preview", pad + 36, pad + 56);
    // the real piece: a kraft tag on a string, top-right, the real photo whole on it (no crop, so colour can be compared)
    const tw = 380, th = 500, tx = pad + W - tw - 28, ty = pad + 70;
    g.strokeStyle = "#E9DCC5"; g.lineWidth = 2.5; g.beginPath(); g.moveTo(tx + tw / 2 + 40, pad); g.lineTo(tx + tw / 2, ty + 14); g.stroke();
    g.save(); g.translate(tx + tw / 2, ty + th / 2); g.rotate(-4 * Math.PI / 180); g.translate(-tw / 2, -th / 2);
    g.shadowColor = "rgba(0,0,0,.45)"; g.shadowBlur = 24; g.shadowOffsetY = 10;
    g.fillStyle = KR; g.beginPath(); g.roundRect(0, 0, tw, th, [8, 8, 22, 22]); g.fill(); g.shadowColor = "transparent";
    g.fillStyle = "#3B2A3D"; g.fillRect(12, 34, tw - 24, th - 92); contain(a, 12, 34, tw - 24, th - 92);
    g.fillStyle = BG; g.beginPath(); g.arc(tw / 2, 16, 8, 0, Math.PI * 2); g.fill();          // the punched hole
    g.fillStyle = INK; g.font = `700 28px ${SANS}`; g.fillText("Real", 16, th - 22);
    g.font = `500 22px ${SANS}`; const pr = lot.price ? `$${String(lot.price).replace(/^\$/, "")}` : `Lot ${lot.position}`;
    g.fillText(pr, tw - 16 - g.measureText(pr).width, th - 22);
    g.restore();
    // r18 (13 r17 ADV-13-3) kept: a square "AI" mark in the try-on's corner, now kraft, with "AI-generated" under it,
    // and the file says what it is in its own metadata (IPTC digital source type in XMP). Not a signed C2PA manifest.
    const mx = pad + 20, my = pad + H - 130;
    g.fillStyle = KR; g.fillRect(mx, my, 76, 76); g.fillStyle = INK; g.font = `700 40px ${SANS}`;
    g.fillText("AI", mx + 38 - g.measureText("AI").width / 2, my + 53);
    g.fillStyle = "rgba(35,22,31,.82)"; g.font = `700 22px ${SANS}`; const gw = g.measureText("AI-generated").width;
    g.fillRect(mx, my + 84, gw + 20, 34); g.fillStyle = TX; g.fillText("AI-generated", mx + 10, my + 108);
    // caption strip: lot name in Young Serif, show and the honest line in Instrument Sans
    const fit1 = (t, px, face) => { let f = px; g.font = `${face.w} ${f}px ${face.f}`; while (g.measureText(t).width > W - 8 && f > 20) { f -= 2; g.font = `${face.w} ${f}px ${face.f}`; } };
    const wrap = (t, x, y, lh) => { const out = []; let line = ""; for (const w of t.split(" ")) { const tst = line ? line + " " + w : w;
      if (g.measureText(tst).width > W - 8 && line) { out.push(line); line = w; } else line = tst; } if (line) out.push(line);
      out.slice(0, 3).forEach((l, i) => g.fillText(l, x, y + i * lh)); };
    g.fillStyle = TX; fit1(lot.title, 44, { w: 400, f: SERIF }); g.fillText(lot.title, pad + 4, pad + H + 60);
    g.fillStyle = MUT; fit1(`Lot ${lot.position} · ${(state.show && state.show.title) || "Lot Ahead"}`, 26, { w: 500, f: SANS });
    g.fillText(`Lot ${lot.position} · ${(state.show && state.show.title) || "Lot Ahead"}`, pad + 4, pad + H + 100);
    g.font = `500 24px ${SANS}`;
    wrap(`AI preview: fit, colour and drape may differ${lot.texture_note ? "; the real fabric has more texture" : ""}${lot.colour_note ? "; the real colour differs" : ""}. · Lot Ahead`, pad + 4, pad + H + 138, 32);
    const blob = await withXmp(await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.9)), lot);
    const file = new File([blob], `lot-${lot.position}-ai-look-only.jpg`, { type: "image/jpeg" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) { await navigator.share({ files: [file], title: lot.title }); return; }
    const a2 = document.createElement("a"); a2.href = URL.createObjectURL(blob); a2.download = file.name; a2.click();
  } catch (_) { say("Couldn't make the image. Try again in a moment.", "warn"); }
}

function eta(lot) {
  const s = state.show;
  if (lot.skipped) return "Not tonight";
  if (s.ended) return lot.opened ? "Shown" : "Not shown";
  if (lot.id === s.current) return "On now";
  if (lot.id === s.next) return s.current ? "Up next" : "First up";
  if (lot.opened) return "Shown";
  return lot.eta_s != null ? `~${Math.max(1, Math.round(lot.eta_s / 60))} min` : "";
}
// r30 list P6 (02-13 r30): one fixed line on a grid tile, "21 · 30 · 25 in", with the key said once above the grid
function tileMeas(m) {
  const order = ["pit to pit", "length", "sleeve"], v = order.map((k) => num((m || {})[k])).filter((x) => x != null);
  return v.length === 3 ? `${v.join(" · ")} in` : measLine(m);
}
function measLine(m) {
  const short = { "pit to pit": "Pit", "length": "Len", "sleeve": "Sleeve", "shoulder": "Shldr", "bust": "Bust", "waist": "Waist" };
  return Object.entries(m || {}).map(([k, v]) => `${esc(short[k] || k)} ${esc(v)}`).join(" · ");
}
// "Your own piece": a garment the viewer owns that fits well, measured once. Kept on this phone only
// (never sent to us); each lot's measurements then show the difference, which is how resellers' buyers decide fit.
function loadMine() { try { return JSON.parse(localStorage.getItem("la_mine") || "{}"); } catch (_) { return {}; } }
function saveMine(o) { try { localStorage.setItem("la_mine", JSON.stringify(o)); } catch (_) {} }
const num = (v) => { const x = parseFloat(String(v).replace(",", ".")); return Number.isFinite(x) ? x : null; };
function vsMine(k, v) {
  const mine = num(loadMine()[k]), theirs = num(v);
  if (mine == null || theirs == null) return "";
  const d = Math.round((theirs - mine) * 10) / 10, unit = (String(v).match(/[a-z]+/i) || [""])[0];
  const word = { "pit to pit": ["roomier", "tighter"], "chest": ["roomier", "tighter"], "bust": ["roomier", "tighter"], "waist": ["roomier", "tighter"],
                 "length": ["longer", "shorter"], "sleeve": ["longer sleeve", "shorter sleeve"], "shoulder": ["wider", "narrower"] }[k] || ["more", "less"];
  const q = `${Math.abs(d)}${unit ? " " + esc(unit) : ""}`;
  // r18 (02 r18 ADV-02-10): the same words as the card's fit line ("Hem lands 5 in lower than yours"), on every surface
  // r23: the same reason words as the card's verdict line ("Longer on you · hem 5 in below yours")
  const lands = { "length": d > 0 ? `hem ${q} below yours` : `hem ${q} above yours`,
                  "sleeve": d > 0 ? `cuffs ${q} past yours` : `cuffs ${q} short of yours`,
                  "shoulder": d > 0 ? `shoulders sit ${q} wider than yours` : `shoulders sit ${q} narrower than yours` }[k];
  const txt = d === 0 ? "same as yours" : lands || `${q} ${d > 0 ? word[0] : word[1]} than yours`;
  return `<span class="vs ${Math.abs(d) <= 0.5 ? "same" : ""}">${txt}</span>`;
}
// r8 (02 P0): the fit answer on the card face and in the live strip, not one tap deep.
// The biggest difference against her own piece wins the line; none saved yet -> an invitation to add one.
function worst(lot) {
  const mine = loadMine(); let best = null;
  for (const [k, v] of Object.entries(lot.measurements || {})) {
    const a = num(mine[k]), b = num(v);
    if (a == null || b == null) continue;
    const d = Math.abs(b - a);
    if (!best || d > best.d) best = { k, v, d };
  }
  if (!best) return null;
  if (best.d <= 0.5) return { ok: true, v: "Fits like yours", text: "within half an inch of your own piece" };
  // r23 (02 r22 ADV-02-1 P0): a verdict word first, then where it lands; she shouldn't have to judge "5 in lower" herself
  const signed = num(best.v) - num(mine[best.k]), n = Math.round(best.d * 10) / 10;
  const unit = (String(best.v).match(/[a-z]+/i) || ["in"])[0], q = `${n} ${unit}`, small_ = best.d <= 1.5;
  const vt = {
    "length": signed > 0 ? [small_ ? "A bit longer" : "Longer on you", `hem ${q} below yours`] : [small_ ? "A bit shorter" : "Shorter on you", `hem ${q} above yours`],
    "sleeve": signed > 0 ? [small_ ? "Sleeves a bit long" : "Long sleeves", `cuffs ${q} past yours`] : [small_ ? "Sleeves a bit short" : "Short sleeves", `cuffs ${q} short of yours`],
    "shoulder": signed > 0 ? ["Wider shoulders", `${q} wider than yours`] : ["Narrower shoulders", `${q} narrower than yours`],
  }[best.k] || (["pit to pit", "chest", "bust"].includes(best.k)
    ? (signed > 0 ? [small_ ? "A bit roomier" : "Roomier", `${q} more across the chest than yours`] : [small_ ? "A bit snug" : "Snug", `${q} tighter across the chest than yours`])
    : null);
  // r24 (02 r23 ADV-02-1 P0): the verdict also sits on the render as a chip, with the number in short form
  const sh = { "length": "hem", "sleeve": "cuffs", "shoulder": "shoulders" }[best.k] || "chest";
  if (vt) return { ok: false, v: vt[0], s: `${sh} ${signed > 0 ? "+" : "\u2212"}${q}`, text: vt[1].replace(/ (\S+) yours$/, "\u00a0$1\u00a0yours") };   // no lone "yours" on its own row
  const t = vsMine(best.k, best.v).replace(/<[^>]+>/g, "");
  return { ok: false, v: "Check it", text: t };
}
// r24 (02 r23 ADV-02-1 P0): "the image says fits, the words say snug, and she believes the image". The verdict goes
// onto the render, bottom-left, mirroring the "AI preview" tag; the line under the image keeps only the reason.
function fitVerdict(lot) {
  if (!Object.keys(lot.measurements || {}).length) return null;
  const w = worst(lot);
  if (w) return { ok: w.ok, v: w.v, s: w.ok ? "" : w.s || "" };
  const ls = sizeOf(lot.size), me = usualSize();
  if (ls < 0 || !me) return null;
  const d = ls - SIZES.indexOf(me);
  return d === 0 ? { ok: true, v: "Your size", s: "" } : { ok: false, v: d > 0 ? "Roomier" : "Likely snug", s: `${SIZES[ls]} vs your ${me}` };
}
// r25 (02/03/13 r24, checklist g): the source of the verdict is one tap on the chip, not a second grey line on every card
const whyOpen = new Set();
// r26 (13 r25 ADV-13-2): "Hold to see the real piece" is a one-time hint; after her first hold it never shows again
function heldOnce() { try { return localStorage.getItem("la_held") === "1"; } catch (_) { return false; } }
const onModel = new Set();   // r25 (13 r24 P0): lots she chose to see on the sample model while hers is made
// r31 A9: what is printed on the stage tag: the price, then the fit verdict from inches (or her usual size)
function stageMeta(lot) {
  const f = fitVerdict(lot);
  return `<figcaption class="st-meta"><b>${esc(lot.price || "")}</b>${f ? `<span class="fv ${f.ok ? "same" : ""}">${esc(f.v)}</span>${f.s ? `<span class="fs">${esc(f.s)} on you</span>` : ""}` : (lot.size ? `<span class="fs">${esc(lot.size)}</span>` : "")}</figcaption>`;
}
function fitChip(lot) {
  const f = fitVerdict(lot);
  if (!f) return "";
  const why = whyOpen.has(lot.id) ? `<small>${worst(lot) ? "From your own piece's measurements, not the picture." : "From the size you gave, not the picture."}</small>` : "";
  return `<button type="button" class="fitchip ${f.ok ? "same" : ""}" data-act="fitwhy" aria-expanded="${whyOpen.has(lot.id)}" aria-label="Fit: ${esc(f.v)}. Where this comes from"><b>${esc(f.v)}</b>${f.s ? ` <span class="fs">· ${esc(f.s)} <i aria-hidden="true">ⓘ</i></span>` : ` <i aria-hidden="true">ⓘ</i>`}${why}</button>`;
}
// r24 (13 r23 ADV-13-1, KROMA's "comes from the measurement"): where she decides, the line says which to trust
function fitLine(lot, chip, src) {
  if (!Object.keys(lot.measurements || {}).length) return "";
  const w = worst(lot);
  if (w) return chip ? "" : `<p class="fit ${w.ok ? "same" : ""}"><b class="fv">${esc(w.v)}</b> · ${esc(w.text)}</p>`;
  // r9 (02 P1, ADV-02-5): most viewers won't measure tonight. Her usual size first (one tap, kept on this phone),
  // the tape measure as the exact path.
  // r17 (03 r15 ADV-03-5, 13 r16 §16): one line under the image. The tape measure lives in the detail view only, and
  // her usual size is asked in this line (chips) instead of a separate row above the cards.
  const tape = "";
  const ls = sizeOf(lot.size), me = usualSize();
  if (ls < 0) return tape;
  if (!me) return "";   // r19 (03 r19 ADV-03-3): asked once, in one row above the cards; the card keeps image, fit line, one action
  const d = ls - SIZES.indexOf(me);
  const [fv, ft] = d === 0 ? ["Your size", `fits like ${SIZES[ls]}`] : d > 0 ? ["Roomier", `fits like ${SIZES[ls]}, you're ${me}`] : ["Likely snug", `fits like ${SIZES[ls]}, you're ${me}`];   // r20 (03 ADV-03-4) one line; r23 verdict first
  // r25 (02/03 r24 repeated lines): with the chip on the image the line only keeps the way to change her size
  return chip ? `<p class="fit"><button class="link" data-act="usual" data-size="">Change your size (${esc(me)})</button></p>` : `<p class="fit ${d === 0 ? "same" : ""}"><b class="fv">${fv}</b> · ${esc(ft)} <button class="link" data-act="usual" data-size="">change</button></p>${tape}`;
}
const SIZES = ["XS", "S", "M", "L", "XL", "XXL"];
function firstSizedId() { const l = state.lots.find((x) => !x.skipped && x.mine && x.mine.preview && sizeOf(x.size) >= 0); return l ? l.id : null; }
function sizeOf(t) { const m = String(t || "").toUpperCase().match(/\b(XXL|XL|XS|S|M|L)\b/); return m ? SIZES.indexOf(m[1]) : -1; }
function usualSize() { try { return localStorage.getItem("la_size") || ""; } catch (_) { return ""; } }
function mineForm(lot) {
  const mine = loadMine(), keys = Object.keys(lot.measurements || {});
  if (!keys.length) return "";
  return `<details class="mine"><summary>Compare with a piece you own that fits</summary>
    <p class="cmp-note">Lay it flat and measure it the same way. Saved on this phone only.</p>
    <div class="mine-grid">${keys.map((k) => `<label>${esc(k)}<input inputmode="decimal" data-mine="${esc(k)}" value="${esc(mine[k] || "")}" placeholder="${esc(num(lot.measurements[k]) ?? "")}"></label>`).join("")}</div></details>`;
}
function measTable(lot) {
  return `<dl class="mt">${Object.entries(lot.measurements || {}).map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}${vsMine(k, v)}</dd></div>`).join("")}
    ${lot.size ? `<div><dt>fits like</dt><dd>${esc(lot.size.replace(/^fits like /, ""))}</dd></div>` : ""}</dl>`;
}

// Grid tile: tonight's lots, heart on the photo (44 px), lot number, measurements in one line.
function tile(lot) {
  const m = lot.mine, s = state.show;
  const hearted = !!m || picked.has(lot.id);
  const cls = s.ended ? "" : lot.id === s.current ? "on" : lot.id === s.next ? "nx" : "";
  return `<article class="tile ${cls} ${lot.skipped || lot.opened && (s.ended || lot.id !== s.current) ? "past" : ""}" data-lot="${esc(lot.id)}">
    <figure class="real"><img src="${esc(small(lot.photo, 400))}" alt="${esc(lot.title)}, seller's photo" loading="lazy"><span class="lotno">${lot.position}</span>
      ${lot.skipped || s.ended ? "" : `<button class="heart ${hearted ? "on" : ""}" aria-pressed="${hearted}" aria-label="${hearted ? "Trying on" : "Try on"} ${esc(lot.title)}" data-act="heart">${hearted ? "♥" : "♡"}</button>`}</figure>
    <div class="tm"><div class="tt">${esc(lot.title)}</div><div class="tl" title="${esc(measLine(lot.measurements))}">${tileMeas(lot.measurements)}</div>
      ${(() => { const w = worst(lot); return w ? `<div class="tfit ${w.ok ? "same" : ""}">${esc(w.v)}</div>` : ""; })()}
      <div class="tp"><b>${esc(lot.price)}</b><small>${esc(eta(lot))}</small></div></div>
  </article>`;
}

// Your pieces: real photo and preview as two equal halves, each labelled on the image.
// The moment a preview lands is the product's best moment: fade it in once, with a coral flash.
function arrived(lot) {
  const k = lot.id + "|" + lot.mine.preview;
  if (seen.has(k)) return "";
  if (!pv_url(lot)) return "";          // not loaded yet: fade when the image is actually there
  seen.add(k); return "fresh";
}
// two equal pages (try-on, real photo): swipe, or tap the tab; the real photo is never the small one
function pager() { return `<div class="pager" role="tablist"><button data-page="0" class="on">Try-on</button><button data-page="1">Real</button></div>`; }
document.addEventListener("click", (e) => {
  const b = e.target.closest(".pager button"); if (!b) return;
  const snap = b.parentElement.previousElementSibling; const f = snap && snap.children[+b.dataset.page];
  if (f) snap.scrollTo({ left: f.offsetLeft - snap.offsetLeft, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
}, true);
document.addEventListener("scroll", (e) => {
  const snap = e.target; if (!snap.classList || !snap.classList.contains("snap")) return;
  const i = snap.scrollLeft > snap.clientWidth / 3 ? 1 : 0, p = snap.nextElementSibling;
  if (p && p.classList.contains("pager")) p.querySelectorAll("button").forEach((x, k) => x.classList.toggle("on", k === i));
}, true);
// After seeing it on herself: keep the piece or let it go. The seller's line-up counts these.
function react(lot, named) {   // named: on the two-lot look card, say which lot the bell is for (02/03/13 r22)
  const id = esc(lot.id);
  // r9 (02): after her lot had gone up the card still promised "the seller calls you when it's next".
  const s = state.show, gone = lot.skipped || lot.opened && (s.ended || lot.id !== s.current);
  // r12 (03 r11): when she was in, the status line above already says so; one line, not two
  if (lot.mine.passed) return `<div class="react done"><span>You passed on this one.</span></div>`;
  if (lot.mine.want && gone) return lot.mine.in ? "" : `<div class="react done"><span>✓ You wanted this one · it has gone up.</span></div>`;
  if (lot.mine.want && lot.id === s.current) return `<div class="react done"><span>✓ You're on the list for this one. Bid in ${PF()} to win it.</span></div>`;
  // r19 (02 ADV-02-3, 13 ADV-13-6, 03 §17; all three r18): ONE word for "I want this one", the same before and
  // r20 (13 ADV-13-10): a failed card shows the garment photo dimmed, never her own photo. During the show: 🔔 I want this · call me (r20, 02 ADV-02-2: the heart is "try it on", the bell says "want"). Any number of pieces; Undo keeps the heart. The heart stays "try it on".
  if (lot.mine.want && !state.viewer.handle && !nameSkipped && lot.id === firstWantedId())
    // r18 (02 r18 ADV-02-2 P0): it must be her Whatnot username, or the seller calls a name she can't match to a bidder
    return `<form class="react ask-inline"><span class="ok-l">${BELL} The seller calls you one lot before it's up. What name should the seller say?</span>
      <label class="ask-l" for="h-${id}">Your ${PF()} username</label>
      <div class="ask-row"><input id="h-${id}" name="h" type="text" maxlength="31" placeholder="@your.username" autocomplete="username" autocapitalize="off" spellcheck="false" aria-describedby="hs-${id}"><button class="pill acc" type="submit">Save</button></div>
      <small class="ask-echo" id="hs-${id}">Read out as you type it. Bid in ${PF()} to win it.</small>
      <div class="ask-foot"><button class="link" type="button" data-act="noname">No thanks</button></div></form>`;
  return lot.mine.want
    ? `<div class="react done"><span>${BELL} ${state.viewer.handle ? `Seller calls ${esc(state.viewer.handle)}` : "Seller calls you"}${named ? ` for Lot ${lot.position}` : ""}</span><button class="link" data-act="callme" data-on="0" data-lot="${id}">Undo</button></div>${named ? "" : pingRow(lot)}`
    : `<div class="react one"><button class="pill acc" data-act="callme" data-on="1" data-lot="${id}">${BELL} ${named ? `I want Lot ${lot.position}` : "I want this"} · call me</button></div>`;
}

// r27 (02 ADV-02-1, 13 ADV-13-1 r26, P0): inside the Whatnot app she never sees this page's buzz. One row under her
// first bell turns on a lock-screen ping, sent when the lot before hers goes up. iPhone: push reaches a page only
// once it is on the Home Screen (iOS 16.4+), so there the row says how, in two steps.
const pushOk = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window && window.isSecureContext;
const isIOS = () => /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const standalone = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
function pingRow(lot) {
  if (state.show.ended || lot.id !== firstWantedId() || (lot.opened && lot.id !== state.show.current)) return "";
  if (state.viewer.push) return `<div class="ping on"><span>Ping on · your phone buzzes one lot before Lot ${lot.position}</span><button class="link" data-act="ping" data-on="0">Turn off</button></div>`;
  if (isIOS() && !standalone()) return `<div class="ping ios"><b>Stay in ${PF()}, get a ping one lot before</b><span>On iPhone: tap Share <svg class="ic-share" viewBox="0 0 24 24" width="1.05em" height="1.05em" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12M8 7l4-4 4 4"/><path d="M6 11H5v10h14V11h-1"/></svg> → Add to Home Screen, open Lot Ahead from there, then tap the ping here.</span></div>`;
  if (!pushOk() || Notification.permission === "denied") return "";
  return `<div class="ping"><button class="pill ghost" data-act="ping" data-on="1">Ping me one lot ahead</button></div>`;
}
const b64uBytes = (s) => Uint8Array.from(atob((s + "===".slice((s.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
async function setPing(on) {
  try {
    const reg = await navigator.serviceWorker.register("/sw.js");
    let sub = await reg.pushManager.getSubscription();
    if (!on) { if (sub) await sub.unsubscribe(); await api("/api/push", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on: false }) }); load(); return; }
    if ((await Notification.requestPermission()) !== "granted") { say("Pings are off for this page in your phone's settings.", "warn"); load(); return; }
    sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64uBytes(state.viewer.push_key) });
    const r = await api("/api/push", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ subscription: sub.toJSON() }) });
    if (!r.ok) { say(r.body.message || "Couldn't turn the ping on. The seller still calls your name.", "warn"); return; }
    say("Ping on. Your phone buzzes one lot before your piece.", "ok"); load();
  } catch (_) { say("This browser can't ping. The seller still calls your name.", "warn"); }
}
function firstReadyId() { const l = state.lots.filter((x) => x.mine && x.mine.preview && !x.skipped).sort((a, b) => a.position - b.position)[0]; return l ? l.id : null; }
function firstWantedId() { const l = state.lots.filter((x) => x.mine && x.mine.want && !x.skipped).sort((a, b) => a.position - b.position)[0]; return l ? l.id : null; }
async function pickOne(lot, undo) {
  const r = await api("/api/pick", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot: undo ? null : lot }) });
  if (!r.ok) { say(r.body.message || "Try again in a moment.", "warn"); return; }
  load();
}
// r28 (13 ADV-13-8 r27): a bell rung while her piece is already next came after the console's call-out moment, so
// the page can't promise she'll hear her name; it says what it knows: the seller sees it now
const lateBell = new Set();
const streamTold = new Set();   // r29: lots during which she already said the stream moved on
async function streamAhead(lot) {
  const cur = state.show.current;
  const r = await api("/api/stream_lot", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot }) });
  if (!r.ok) { say(r.body.message || "Try again in a moment.", "warn"); return; }
  streamTold.add(cur); load();
}
async function callMe(lot, on) {
  const dk = deck();
  if (on && dk && dk.lot.id === lot && dk.away === 1) lateBell.add(lot); else if (!on) lateBell.delete(lot);
  const r = await api("/api/callme", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot, on }) });
  if (!r.ok) { say(r.body.message || "Try again in a moment.", "warn"); return; }
  load();
}
async function reactTo(lot, want) {
  const r = await api("/api/react", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lot, want }) });
  if (!r.ok) { say(r.body.message || "Try again in a moment.", "warn"); return; }
  if (!want) { picked.delete(lot); say(r.body.message || "Heart freed.", "ok"); }
  load();
}
// r28 (02 ADV-02-8 r27; contest rules: no third-party trademarks in the video): the stream platform's name comes
// from the show set-up ("platform"), so a demo can run with a neutral name; default Whatnot
function PF() { return (typeof state !== "undefined" && state.show && state.show.platform) || "Whatnot"; }
const cdFilled = new Set();   // r27: lots whose 'you're next' fill has run
function lotClock(away) {
  const n = Math.min(away, 5), C = 2 * Math.PI * 16, gap = n > 1 ? 5 : 0;
  const ring = `<circle cx="18" cy="18" r="16" pathLength="${C.toFixed(2)}" stroke-dasharray="${(C / n - gap).toFixed(2)} ${gap}" />`;
  return `<span class="lclock${away === 1 ? " nx" : ""}" aria-hidden="true"><svg viewBox="0 0 36 36">${ring}</svg>${away === 1 ? "<b class=\"w\">NEXT</b>" : `<b>${away}</b><small>lots</small>`}</span>`;
}
function piece(lot) {
  const m = lot.mine, st = statusOf(lot), s = state.show;
  const on = lot.id === s.current && !(m && m.passed);
  const late = m && !m.preview && (m.state === "queued" || m.state === "started") && lot.ready_eta_s != null && lot.eta_s != null && lot.ready_eta_s > lot.eta_s;
  // r31 list B7 (13-8): a failed try-on also offers the seller's checked render on the sample model, so the card is not a dead end
  const failedMine = !!(m && !m.preview && ["failed", "rejected", "timed_out"].includes(m.state));
  const canModel = !!(m && !m.preview && (m.state === "queued" || m.state === "started" || failedMine) && lot.model_ok && !s.ended);
  const modelBtn = canModel ? `<button class="pill ${late ? "acc" : "ghost"} onmodel" data-act="onmodel">${onModel.has(lot.id) ? (failedMine ? "Back" : "Back to yours") : "See it on the sample model now"}</button>` : "";
  const ai = canModel && onModel.has(lot.id)
    ? `<figure class="ai model"><img src="/api/onmodel?lot=${encodeURIComponent(lot.id)}" alt="${esc(lot.title)} on the sample model"><span class="tag ai">${lot.model_demo ? "Demo · not a try-on" : "AI preview · sample model"}</span><p class="mcap">${failedMine ? "Yours couldn't be made · no credit used" : `Yours: ${esc(st.text.replace(/^Making yours · /, ""))}`}</p>${modelBtn}</figure>`
    : m && m.preview
    ? `<figure class="ai ${arrived(lot)}"><img src="${esc(pv_url(lot) && !(lot.id === state.show.current) ? small(pv_url(lot), 480) : pv_url(lot))}" alt="${state.viewer.sample ? `${esc(lot.title)} on the sample model` : `Preview of you in ${esc(lot.title)}`}"><span class="tag ai">${m.demo ? "Demo · not a try-on" : `AI preview${state.viewer.sample ? " · sample model" : ""}`}</span></figure>`
    : m && (m.state === "queued" || m.state === "started")
      ? (meBig && !state.viewer.sample
        ? `<figure class="ai wait trying me${m.state === "queued" ? " inline" : ""}" style="background-image:url('${meBig}')"><div class="tc"><span class="tk">${m.state === "queued" ? "In line" : "Putting it on you"}</span><b>${esc(lot.title)}</b><p>${esc(st.text)}</p>${modelBtn}</div><i class="prog${st.slow ? " slow" : ""}" style="width:${st.pct}%"></i></figure>`
        : `<figure class="ai wait trying" style="background-image:url('${esc(lot.photo)}')"><div class="tc"><span class="tk">${m.state === "queued" ? "In line" : "Trying on"}</span><b>${esc(lot.title)}</b><p>${esc(st.text)}</p>${modelBtn}</div><i class="prog${st.slow ? " slow" : ""}" style="width:${st.pct}%"></i></figure>`)
      : `<figure class="ai wait trying failed" style="background-image:url('${esc(lot.photo)}')"><div class="tc"><span class="tk">No preview</span><b>${esc(lot.title)}</b><p>The try-on couldn't place this piece on your photo.${m && ["failed", "rejected", "timed_out"].includes(m.state) ? " No credit used." : ""}</p>${canModel ? `<button class="pill acc onmodel" data-act="onmodel">See it on the sample model</button>` : ""}${m && !s.ended ? `<button class="${canModel ? "link" : "pill ghost"} free" data-act="heart" data-lot="${esc(lot.id)}">Use this heart elsewhere</button>` : ""}</div></figure>`;
  // r13: a ready card says when it goes up in the header; no separate status line under the image
  const lead = m && m.preview && !m.in && !on ? `<span class="early">${esc(leadText(lot))}</span>` : "";
  const meta = (m && m.want && !lot.opened ? `<span class="star" aria-label="The seller calls you">${BELL}</span> · ` : "") + [lot.price, lot.size].filter(Boolean).map(esc).join(" · ") + (lead ? " · " + lead : eta(lot) ? " · " + esc(eta(lot)) : "");
  // r12 (03 ADV-03-3, 13 ADV-13-4): a preview on its way uses the ready card's 60/40 frame and folded
  // measurements, so the render lands in place instead of the card changing shape
  const coming = !!(m && !m.preview && (m.state === "queued" || m.state === "started"));
  const dk = deck(), isDeck = !!(dk && dk.lot.id === lot.id);
  const strip = isDeck ? (dk.away === 1
    // r19: only a called piece promises her name; otherwise it just says it's next
    ? `<div class="deck hot" role="status"><b>You're next</b> · ${m && m.want && state.viewer.handle ? (lateBell.has(lot.id) ? `the seller sees ${esc(state.viewer.handle)} now` : `listen for ${esc(state.viewer.handle)} in ${PF()}`) : "your piece is up after this one"}</div>`
    : `<div class="deck">On deck · ${dk.away} lots away${"<i></i>".repeat(Math.min(dk.away, 5))}</div>`) : "";
  // r27 (03 r26 top solution, "countdown frame"): one frame around her try-on tells time in every live state:
  // grey segments = lots to go, coral filling = she is next, solid red = on now
  let cd = on && m && m.preview && !s.ended ? " cd-now" : isDeck && m && m.preview ? (dk.away === 1 ? " cd-next" : " cd-deck") : "";
  if (cd === " cd-next" && !cdFilled.has(lot.id)) { cdFilled.add(lot.id); cd += " cd-fill"; }
  // r28 (03 ADV-03-3, 13 ADV-13-2 r27: the segment ring was a faint border on a white garment photo): a lot clock on
  // her try-on, a number she reads at a glance while the stream plays: "2 lots" -> "NEXT"; the ring is decoration
  const clock = isDeck && m && m.preview ? lotClock(dk.away) : "";
  return `<article class="pc ${on ? "onstage" : ""}${isDeck ? " ondeck" : ""}${cd}" data-lot="${esc(lot.id)}"${isDeck ? ` style="--away:${Math.min(dk.away, 6)}"` : ""}>${strip}
    <header class="ph"><div><b>Lot ${lot.position} · ${esc(lot.title)}</b><small>${on && m && m.preview && !s.ended ? `${esc([lot.price, lot.size].filter(Boolean).join(" · "))} · <span class="early">Ready before it went up</span>` : meta}</small></div></header>
    ${on && m && m.preview && !s.ended
      // r31 list A9 (02 §12, 03 §10, 13 §18: all three top solutions): the bid moment is one object. Her try-on fills the
      // frame; the real piece hangs on it as one large kraft tag, the photo whole (no blur bands), price and fit printed on it.
      ? `<div class="stagetag">${ai}<figure class="real st-tag"><img src="${esc(lot.photo)}" alt="${esc(lot.title)}, seller's photo"><span class="tag real">Real</span>${stageMeta(lot)}</figure></div>`
      : m
        // r13 (03 ADV-03-2, 13 ADV-13-8 "Mirror card"): the try-on fills a 4:5 card; the real piece is an inset
        // and a press-and-hold away at the same size, so the texture/colour gap is seen, not read
        ? `<div class="mirror${m.preview ? " can-peek" : ""}${m.preview && (swapped.has(lot.id) || peekLot === lot.id) ? " peeking" : ""}${m.preview && swapped.has(lot.id) ? " swapped" : ""}">${ai}${m.preview ? `<figure class="real peek" aria-hidden="true"><img src="${esc(small(lot.photo, 720))}" alt=""><span class="tag real">Real</span></figure>` : ""}<figure class="real inset"><img src="${esc(small(lot.photo, 240))}" alt="${esc(lot.title)}, seller's photo"><span class="tag real">Real</span></figure>${m.preview && lot.id === firstReadyId() && !fitChip(lot) && !heldOnce() ? `<span class="hold-hint">Hold to see the real piece</span>` : ""}${m.preview ? fitChip(lot) : ""}${clock}${m.preview && (lot.texture_note || lot.colour_note) ? `<span class="texnote">${lot.texture_note && lot.colour_note ? "Real colour and fabric differ" : lot.colour_note ? "Real colour differs" : "Real fabric has more texture"}</span>` : ""}</div>`
        : `<div class="halves">${ai}<figure class="real"><img src="${esc(lot.photo)}" alt="${esc(lot.title)}, seller's photo"><span class="tag real">Real</span></figure></div>`}
    <div class="pb">${m && m.preview ? fitLine(lot, !!fitChip(lot), lot.id === firstReadyId() || isDeck) : ""}${m && m.preview && !on && st.cls !== "ready" ? `<p class="st ${st.cls}">${esc(st.text)}</p>` : ""}${m && (m.preview || ["failed", "rejected"].includes(m.state)) && !on && !s.ended ? react(lot) : ""}${m && !on && (isDeck || (m.preview && fitChip(lot))) ? "" : m && !on ? `<details class="mx"><summary>${measLine(lot.measurements)}${lot.size ? ` · ${esc(lot.size)}` : ""}</summary>${measTable(lot)}</details>` : measTable(lot)}</div>
  </article>`;
}

function rail() {
  const s = state.show;
  return state.lots.filter((l) => !l.skipped).map((l) => {
    const cls = s.ended ? "past" : l.id === s.current ? "on" : l.id === s.next ? "nx" : l.opened ? "past" : "";
    return `<a class="rt ${cls}" href="#lot-${esc(l.id)}" data-jump="${esc(l.id)}" style="background-image:url('${esc(small(l.photo, 120))}')"><span>${l.position}</span>${!s.ended && (l.mine || picked.has(l.id)) ? "<i></i>" : ""}</a>`;
  }).join("");
}

function pdots(row) {
  const w = row.firstElementChild ? row.firstElementChild.offsetWidth + 12 : 1, i = Math.round(row.scrollLeft / w);
  row.nextElementSibling && [...row.nextElementSibling.children].forEach((d, k) => d.classList.toggle("on", k === i));
}
// She is typing the three lines in the top form: the 3 s poll must not hide it after the first number.
let uaFilling = false;
function render() {
  if (!state) return;
  const s = state.show, v = state.viewer;
  const cur = state.lots.find((l) => l.id === s.current);
  // r31 list A4 (02-10, 03-6, 13-4): once live, the start time is past and wrapped "· 8:00 PM" onto its own line
  // beside the Live pill; live, the line says where it is now and drops the time.
  // Live, the red pill already says it; the line keeps only who (r31 capture: "· on Whatnot now" still wrapped at 390).
  const onAir = !!cur && !s.ended;
  $("#host").textContent = s.seller ? `with ${s.seller}${s.where && !s.ended && !onAir ? ` · live ${s.where}` : ""}` : "";
  $("#title").textContent = s.title;
  $("#demo").hidden = !s.demo;
  $("#live").hidden = !cur || s.ended;
  document.body.classList.toggle("is-live", !!cur && !s.ended);
  document.body.classList.toggle("is-ended", !!s.ended);
  const nx = cur && !s.ended ? nextMine(cur) : null;
  // r20 (02 ADV-02-9, 13 ADV-13-3): "● Live · Lot 1 of 5" alone repeats the header pill; the line stays only when it says more
  const live = cur && !s.ended && (mineCur(cur) || (nx && nx.away > 1)) ? `● Live · Lot ${cur.position} of ${state.lots.length}${mineCur(cur) ? " · this one is yours" : ` · your Lot ${nx.lot.position} is ${nx.away} away`}` : "";   // r19: "next" is said once, on her card
  $("#now").textContent = s.ended ? "Show's over. Thanks for watching." : live ? live
    : "";   // r20: live with nothing of hers near → no line (the header pill and the bottom bar already say it)   // r19 (02 r19 ADV-02-4): the third step says it now
  $("#rail").innerHTML = rail();
  $(".rail-h span").textContent = s.ended ? "Tonight's line-up" : "Coming up";
  const need = !v.has_photo && picked.size > 0;
  $("#photo-step").hidden = !need;
  const n = v.has_photo ? v.hearts : picked.size;
  $("#count").textContent = `${n} of ${MAX} hearted`;
  const mine = s.ended ? [] : state.lots.filter((l) => l.mine);
  if (s.ended) { picked.clear(); $("#photo-step").hidden = true; }
  $("#count").hidden = !!s.ended;
  // r9 (03 P1, ADV-03-4): before the show and before her first heart, the first screen has one action, not a strip
  // that repeats the grid. The strip comes back once she has hearted (it carries her count) and during the show.
  const cold = !cur && !s.ended && n === 0 && !mine.length;
  // r19 (02 r18 ADV-02-1 P0): late joiner. The show is live, she has no photo and no hearts. The first screen says
  // where the show is and offers the next two pieces on the sample model in one tap (no upload); her own photo is second.
  const upNext = cur && !s.ended ? state.lots.filter((l) => !l.skipped && !l.held && !l.opened && l.id !== cur.id).sort((a, b) => a.position - b.position).slice(0, 2) : [];
  const late = !!cur && !s.ended && !v.has_photo && !mine.length && upNext.length > 0;
  document.body.classList.toggle("is-late", late);
  $("#late").hidden = !late;
  if (late) {
    const chosen = upNext.filter((l) => picked.has(l.id));
    $("#late").innerHTML = `<p class="late-h">Lot ${cur.position} of ${state.lots.length} is on now.</p>
      <p class="late-s">${upNext.some((l) => l.model_ok)   // r27 (02 r26 ADV-02-3): the tiles already show them on a body; say what is next, not that again
        ? `Up next, already on the sample model. Add ${upNext.length === 2 ? "them" : "it"} with no upload, or use your photo (about 50 s).`
        : `Up next. See ${upNext.length === 2 ? "them" : "it"} on a body before ${upNext.length === 2 ? "they go" : "it goes"} up · about 50 s.`}</p>
      <div class="late-row">${upNext.map((l) => `<div class="lt${l.model_ok ? " onm" : ""}" data-lot="${esc(l.id)}">${l.model_ok
        // r26 (03 r25 ADV-03-2): the late joiner's first screen holds a try-on: the piece on the sample model, Real inset
        ? `<div class="lt-pic"><img src="/api/onmodel?lot=${encodeURIComponent(l.id)}" alt="${esc(l.title)} on the sample model"><span class="tag ai">AI preview · sample model</span><span class="lt-real"><img src="${esc(small(l.photo, 120))}" alt="${esc(l.title)}, seller's photo"><b>Real</b></span></div>`
        : `<img src="${esc(small(l.photo, 360))}" alt="${esc(l.title)}, seller's photo">`}<button class="heart${picked.has(l.id) ? " on" : ""}" data-act="heart" aria-pressed="${picked.has(l.id)}" aria-label="${picked.has(l.id) ? "Hearted" : "Heart"} ${esc(l.title)}">${picked.has(l.id) ? "♥" : "♡"}</button>
        <div class="lt-t"><b>Lot ${l.position} · ${esc(l.title)}</b>${esc([l.price, l.size].filter(Boolean).join(" · "))}</div></div>`).join("")}</div>
      ${upNext.some((l) => l.model_ok) ? `<p class="late-key">AI shows the look · inches show the fit · Real is the piece</p>` : ""}
      <button class="pill acc late-go" data-late="model">${upNext.some((l) => l.model_ok) ? `Add ${chosen.length === 1 || upNext.length === 1 ? "it" : "both"} to my pieces` : `See ${chosen.length === 1 ? "it" : "them"} on the sample model`}</button>
      <button class="link late-own" data-late="own">Use my own photo (about 50 s)</button>`;
  }
  document.body.classList.toggle("is-cold", cold);
  // r29 (03 ADV-03-3, 13 ADV-13-4 r28): once she has hearted, the hero line and the steps give way to her own pieces
  document.body.classList.toggle("has-mine", !cold && !s.ended && (n > 0 || mine.length > 0));
  document.querySelectorAll(".pf-name").forEach((e) => { e.textContent = PF(); });
  $("#go-lots").hidden = !cold;
  const sc = cold && s.showcase ? state.lots.find((l) => l.id === s.showcase) : null;
  $("#showcase").hidden = !sc;
  if (sc) {
    if ($("#sc-ai").getAttribute("src") !== `/api/showcase?lot=${sc.id}`) { $("#sc-ai").src = `/api/showcase?lot=${sc.id}`; $("#sc-real").src = small(sc.photo, 360); }
    $("#showcase .tag.ai").textContent = s.showcase_demo ? "Demo · not a try-on" : "AI preview · sample model";   // r29 (13 ADV-13-9 r28): a garment photo is never called AI   // r28 (02 r27 ADV-02-2): same words as the late-join and model views   // r25 (03 r24 ADV-03-3): a fake image says so
    $("#sc-ai").alt = `${sc.title} on the sample model`; $("#sc-real").alt = `${sc.title}, seller's photo`;
    // r25 (02/03/13 r24): the 3-line grey caption became a 1-line key in white and 1 short grey line with the inches
    $("#sc-cap").innerHTML = `<b>AI shows the look · inches show the fit · Real is the piece</b><span>Lot ${sc.position} · ${esc(Object.entries(sc.measurements || {}).map(([k, v]) => `${({ "pit to pit": "Pit", length: "Len", sleeve: "Sleeve" })[k] || k} ${String(v).replace(/ in$/, "")}`).join(" · "))}${sc.size ? ` · ${esc(sc.size)}` : ""}</span>`;   // r23 (02/03/13 r22): the inches the key points at are on screen   // r18 (03 ADV-03-8, 02 ADV-02-5): said once, and the reading key on the first screen
  }
  const sizedLot = !s.ended && !usualSize() && (uaFilling || !Object.keys(loadMine()).length) ? state.lots.find((l) => l.id === firstSizedId()) : null;
  // r19 (03 r19 ADV-03-3): one row above the cards, asked once, instead of the same chips in every card
  $("#usual-ask").hidden = !sizedLot || !mine.some((l) => l.mine.preview);
  // r30 (02 r29 ADV-02-3): vintage labels lie, so the exact path comes first: three numbers off a jacket that fits her,
  // typed right here; her usual size is the fallback under it
  if (sizedLot && !$("#usual-ask").childElementCount) $("#usual-ask").innerHTML = `<details class="ua-measure"><summary><b>Got a jacket that fits you?</b> Measure 3 lines →</summary><small>Lay it flat and measure it the same way. Every card then says how tonight's pieces compare. Kept on this phone.</small>
    <div class="mine-grid">${Object.keys(sizedLot.measurements || {}).map((k) => `<label>${esc(k)}<input inputmode="decimal" data-mine="${esc(k)}" placeholder="${esc(num(sizedLot.measurements[k]) ?? "")}"></label>`).join("")}</div>
    <button class="pill acc ua-done" data-act="mine-done">Compare</button></details>
    <div class="ua-size"><span>No tape? Your usual size:</span>${SIZES.slice(1, 5).map((z) => `<button class="chip" data-act="usual" data-size="${z}">${z}</button>`).join("")}</div>`;
  // r15 (02 r14 ADV-02-2 "Which one?"): her budget is usually one piece. With two or more try-ons ready, the
  // three renders side by side answer the question only they can: which one looks right on her. The tape stays
  // for fit; the pick tells the seller whose name to call first.
  const cand = s.ended || s.current ? [] : mine.filter((l) => l.mine.preview && !l.skipped && !(l.opened && l.id !== s.current)).sort((a, b) => a.position - b.position);
  const pk = cand.find((l) => l.mine.pick);
  $("#pick").hidden = true;   // r17 (02/13 r16): the row repeated the cards; the cards themselves are the pager now
  if (cand.length >= 2) $("#pick").innerHTML = `<h3>${pk ? "Your first choice" : "Which one would you bid on?"}</h3>
    <div class="pick-row">${cand.map((l) => `<button class="pick-t${l.mine.pick ? " on" : pk ? " dim" : ""}" data-act="pick" data-lot="${esc(l.id)}" aria-pressed="${l.mine.pick ? "true" : "false"}">
      <span class="pick-img"><img src="${esc(pv_url(l) ? small(pv_url(l), 320) : "")}" alt="You in ${esc(l.title)}"><span class="tag ai">AI</span><img class="pick-real" src="${esc(small(l.photo, 120))}" alt=""></span>
      <b>${l.mine.want ? BELL + " " : ""}Lot ${l.position}</b><small>${esc(l.title)}${l.price ? " · " + esc(l.price) : ""}</small></button>`).join("")}</div>
    <p class="mut">${pk ? "The others stay hearted." : "Tap the one you'd bid on first. The others stay hearted."}</p>`;
  $("#yours").hidden = mine.length === 0;
  $("#me").hidden = !v.has_photo || v.sample || !$("#me").getAttribute("src");
  $("#ask-name").hidden = true;   // r16 (02 r16): the star asks for the name in place; a second ask under the cards was a duplicate
  $("#name-ok").hidden = s.ended || !v.handle || !mine.length || mine.some((l) => l.mine.want);   // r19: a called card already says it (${BELL} The seller calls …)
  $("#name-ok").textContent = v.handle ? `✓ The seller sees ${v.handle} and says it on stream one lot before your piece.` : "";
  const dk = deck(), gone = (l) => l.skipped || (l.opened && l.id !== s.current);
  const rank = (l) => l.id === s.current && !(l.mine && l.mine.passed) ? 0 : dk && l.id === dk.lot.id ? 1 : gone(l) ? 3 : 2;
  const cards = mine.sort((a, b) => rank(a) - rank(b) || a.position - b.position).map(piece);
  // r20 (03 ADV-03-2): a ready 2-piece look is the first page of the pre-show pager, not a picture under the measurements
  const lookCards = !cur && !s.ended ? (v.looks || []).filter((x) => x.state === "ready").map((x) => {
    const t = state.lots.find((l) => l.id === x.top), b = state.lots.find((l) => l.id === x.base);
    if (!t || !b) return "";
    return `<article class="pc look-card" data-lot="${esc(t.id)}"><header class="ph"><div><b>Your look · Lot ${t.position} over Lot ${b.position}</b><small>${esc(t.title)} over your Lot ${b.position} try-on</small></div></header>
      <div class="mirror"><figure class="ai"><img src="/api/look?base=${esc(b.id)}&top=${esc(t.id)}" alt="You in ${esc(t.title)} over ${esc(b.title)}"><span class="tag ai">AI preview · 2 pieces</span></figure>
      <div class="insets2"><figure><img src="${esc(small(t.photo, 240))}" alt="${esc(t.title)}, seller's photo"><span class="tag real">Real</span></figure><figure><img src="${esc(small(b.photo, 240))}" alt="${esc(b.title)}, seller's photo"><span class="tag real">Real</span></figure></div></div>
      <div class="pb">${react(t, true)}</div></article>`;   // r21 (02-9, 03-7): the look ends in the same one action as every card
  }).filter(Boolean) : [];
  cards.unshift(...lookCards);
  $("#forget-t").textContent = v.sample ? "Stop using the model" : "Delete my photo";
  // r13: the name ask can be typed into inside a card; don't redraw the cards under her thumb while she types
  const typing = document.activeElement && document.activeElement.matches("#pieces input, #pieces-rest input");
  if (!typing) {
    // r17 (02 r16 §12, 13 r16 §16): before the show her try-ons are one pager, one card a screen, the next one peeking
    const pre = !cur && !s.ended && cards.length > 1;
    const old = $("#pieces .pager-row"), x = old ? old.scrollLeft : 0;
    const top = pre ? `<div class="pager-row">${cards.join("")}</div><div class="pdots" aria-hidden="true">${cards.map((_, i) => `<i${i === 0 ? ' class="on"' : ""}></i>`).join("")}</div>` : cards.slice(0, 1).join("");
    const rest = pre ? "" : cards.slice(1).join("");
    // r17: the cards were rebuilt every 3 s even when nothing changed, so a tap landing on a redraw was lost
    // (the capture's star tap missed this way). Only touch the DOM when the markup changed.
    if ($("#pieces").dataset.html !== top) {
      $("#pieces").innerHTML = top; $("#pieces").dataset.html = top;
      const row = $("#pieces .pager-row");
      if (row) { row.scrollLeft = x; pdots(row); row.addEventListener("scroll", () => pdots(row), { passive: true }); }
    }
    if ($("#pieces-rest").dataset.html !== rest) { $("#pieces-rest").innerHTML = rest; $("#pieces-rest").dataset.html = rest; }
  }
  const night = s.ended ? state.lots.filter((l) => l.mine) : [];
  $("#night").hidden = !night.length;
  $("#night").innerHTML = night.length ? `<h2 class="sec">Your night</h2><ul>${night.map((l) => `<li><img src="${esc(small(l.photo, 160))}" alt="${esc(l.title)}, real photo" loading="lazy"><div><b>Lot ${l.position} · ${esc(l.title)}</b><span class="${l.mine.in ? "ok" : ""}">${
    l.mine.in ? `You were in. If you won it, it's in your ${PF()} orders.` : l.mine.passed ? "You passed on this one." : l.opened ? (l.mine.want ? "You wanted this one and it went up. If you didn't win it, ask the seller in chat." : "Went up while you watched.") : l.skipped ? "Seller skipped it tonight." : "Didn't go up tonight. Ask the seller in chat to bring it back."}</span></div></li>`).join("")}</ul>
    <p class="mut">Your photo and previews are deleted here, so only the real photos stay. The try-on service's copy stops working after 24&nbsp;h and is deleted within 35&nbsp;days.</p>` : "";
  $("#lots").innerHTML = state.lots.map(tile).join("");
  if (!$("#compare").hidden && $("#cmp-look")) {
    const cl = state.lots.find((l) => l.id === $("#compare").dataset.lot), html = cl ? lookBlock(cl) : "";
    if ($("#cmp-look").dataset.html !== html) { $("#cmp-look").innerHTML = html; $("#cmp-look").dataset.html = html; }
  }
  renderDock(cur);
}

// On-stage dock: when her hearted lot is up, the decision lives at the bottom, under the thumb.
// Her next hearted lot after the one on stage (for the status row and the between-lots bar).
// Film check 12.12: after "Not now" on the lot that is up, that lot is no longer hers to watch; her next piece leads
function mineCur(cur) { return !!(cur && cur.mine && !cur.mine.passed); }
function nextMine(cur) {
  const pos = cur ? cur.position : 0;
  const ahead = state.lots.filter((l) => !l.skipped && l.position > pos);
  const i = ahead.findIndex((l) => l.mine || picked.has(l.id));
  return i < 0 ? null : { lot: ahead[i], away: i + 1 };
}
// r15 (03 r14 §15 "On deck"): during someone else's lot her next hearted piece is the hero of her screen. The page is
// named for being one lot ahead; between lots it used to show a piece already gone and a grey disabled bar.
function deck() {
  const s = state.show, cur = state.lots.find((l) => l.id === s.current);
  if (!cur || s.ended || mineCur(cur)) return null;
  const nx = nextMine(cur);
  return nx && nx.lot.mine ? nx : null;
}
// Second screen: she watches the stream in another app. When her lot comes up the phone buzzes once and the tab
// title says so; between her lots the bar stays, disabled, like Whatnot's "Awaiting Next Item".
let lastCur = null;
function cueIfMine(cur) {
  const nx = cur && !mineCur(cur) && !state.show.ended ? nextMine(cur) : null;
  // r20 (13 ADV-13-3): a late joiner hearts or takes the model AFTER the lot went up, so the lot did not change but
  // the next one became hers; key on both, or her "You're next" card stays halfway down (viewer_late_model.png y≈405)
  const id = cur ? `${cur.id}|${nx && nx.lot.mine ? nx.lot.id : ""}` : null;
  if (id === lastCur) return;
  lastCur = id;
  // same rule as the seller's "Call out · next lot": her preview of the next lot is ready and she gave a name
  // the seller's console calls her when her preview is ready and she gave a name; her card says "You're next" either way
  if (nx && nx.away === 1 && nx.lot.mine && nx.lot.mine.preview) requestAnimationFrame(() => callout(nx.lot));
  else if (nx && nx.lot.mine) requestAnimationFrame(() => { const c = document.querySelector(".pc.ondeck"); if (c) toTop(c); });
  if (mineCur(cur) && !state.show.ended) {
    try { if (navigator.vibrate) navigator.vibrate([80, 60, 80]); } catch (_) {}
    requestAnimationFrame(() => { const c = document.querySelector(".pc.onstage"); if (c) { c.classList.remove("arrive"); void c.offsetWidth; c.classList.add("arrive"); } });
    document.title = `● Lot ${cur.position} is up · Lot Ahead`;
    // her card (full-size preview + real photo + measurements) comes to the top; the dock stays a slim strip
    requestAnimationFrame(() => { const c = document.querySelector(".pc.onstage"); if (c) toTop(c, true); });
  } else document.title = "Lot Ahead";
}
function renderDock(cur) {
  const dock = $("#dock");
  const m = mineCur(cur) ? cur.mine : null;
  cueIfMine(cur);
  if (state.show.ended || !cur) { dock.hidden = true; document.body.classList.remove("has-dock"); return; }
  if (!m) {
    const nx = nextMine(cur);
    if (!nx) { dock.hidden = true; document.body.classList.remove("has-dock"); return; }
    const nl = nx.lot;
    // r19 (03 r19 ADV-03-2): her card's coral strip already says "You're next"; the dock no longer repeats it with a
    // second card. One row: what's on, and a small jump back to her card if she scrolled away.
    const sn = state.lots.find((l) => l.id === state.show.next);
    // r29 (02 ADV-02-1, 13 ADV-13-2 r28, P0): she sees the stream; if it is already on the next lot, one tap tells the seller
    const ahead = sn ? (streamTold.has(cur.id) ? `<small class="sa-done">Thanks · the seller sees it</small>` : `<button class="link sa" data-act="streamahead" data-lot="${esc(sn.id)}">${PF()} already on Lot ${sn.position}?</button>`) : "";
    dock.innerHTML = `<div class="dock-next one"><span class="dn-l"><span>Lot ${cur.position} is on · ${cur.mine && cur.mine.passed ? `you passed <button class="link" data-act="unpass" data-lot="${esc(cur.id)}">Undo</button>` : "not one of yours"}</span>${ahead}</span><a class="deck-jump" href="#lot-${esc(nl.id)}" data-jump-card="${esc(nl.id)}" aria-label="Back to your Lot ${nl.position}">Lot ${nl.position} ↑</a></div>`;
    dock.hidden = false; document.body.classList.add("has-dock");
    requestAnimationFrame(() => document.body.style.setProperty("--dock-h", dock.offsetHeight + "px"));
    return;
  }
  const pv = m.preview
    ? `<figure class="ai"><img src="${esc(pv_url(cur) ? small(pv_url(cur), 460) : "")}" alt="Preview of you in ${esc(cur.title)}"><span class="tag ai" title="AI preview"><span class="tl">AI preview</span><span class="ts">AI</span></span></figure>`
    : `<figure class="ai none"><span>${esc(m.state === "queued" || m.state === "started" ? "Making it" : "No preview")}</span></figure>`;
  const su = state.show.stream_url;
  const back = (txt) => su ? `<a class="bid-now out" href="${esc(su)}" target="_blank" rel="noopener">${txt} →</a>` : `<b class="bid-now">${txt}</b>`;
  dock.innerHTML = `<div class="dock-strip"><div class="dock-pics" data-lot="${esc(cur.id)}">${pv}<figure class="real"><img src="${esc(small(cur.photo, 300))}" alt="${esc(cur.title)}, seller's photo"><span class="tag real">Real</span></figure></div>
    <div class="dock-txt"><div class="dock-head"><span class="live sm">On now</span> Lot ${cur.position}</div><b>${esc(cur.title)}</b>
    <div class="dock-vs">${worst(cur) ? `<span class="vs ${worst(cur).ok ? "same" : ""}"><b class="fv">${esc(worst(cur).v)}</b><span class="fr">${esc(worst(cur).text)}</span></span>` : `<span class="mut">${esc(cur.price || "")}${cur.size ? " · " + esc(cur.size) : ""}</span>`}</div></div></div>
    ${m.in && m.want && !inAt[cur.id]
      // r9 (13 P0, 02): she held it before the show, so she is already in. Nothing to tap during Whatnot's timer.
      ? `<div class="dock-in">${back(su ? `${BELL} You asked · bid in ${PF()}` : `${BELL} You asked for this one. Bid in ${PF()} to win it`)}<span class="dock-in-sub">${state.viewer.handle ? `Seller sees ${esc(state.viewer.handle)}` : "Seller sees someone is in"} <button class="btn small" data-act="out" data-lot="${esc(cur.id)}">Not now</button></span></div>`
      : m.in ? (Date.now() - (inAt[cur.id] || 0) < 10000
             ? `<div class="dock-in">${back(su ? `You're in · bid in ${PF()}` : `You're in. Now bid in ${PF()}`)}<span class="dock-in-sub">The seller sees your name. <button class="btn small undo" data-act="out" data-lot="${esc(cur.id)}" style="--left:${Math.max(0, 10000 - (Date.now() - (inAt[cur.id] || 0)))}ms">Undo<i></i></button></span></div>`
             : `<div class="dock-in">${back(su ? `You're in · bid in ${PF()}` : `You're in. Now bid in ${PF()}`)}</div>`)
           : `<button class="in big" data-act="in" data-lot="${esc(cur.id)}">I'm in${cur.price ? " · from " + esc(cur.price) : ""}</button>`}`;
  dock.hidden = false;
  document.body.classList.add("has-dock");
  requestAnimationFrame(() => document.body.style.setProperty("--dock-h", dock.offsetHeight + "px"));
  document.body.classList.toggle("dock-hero", !!m.preview);
}

// Compare sheet: the preview full width, the real photo as a tap-to-swap inset (the preview is the product).
// r15 (02 r14 ADV-02-3, 03 §14 "Wear it with"): this piece put on over her try-on of another one, as one look.
// The second render starts from the first render's output, so it is one more credit; two per show.
function lookBlock(top) {
  const v = state.viewer, s = state.show;
  if (s.ended || v.sample || !top.mine || !top.mine.preview) return "";
  // r16 (02 r16 ADV-02-3): it offered a blazer over a leather bomber. A look is an outer piece over something that
  // isn't one; titles are all we know about a piece, so the rule reads them.
  const OUTER = /jacket|blazer|bomber|coat|shearling|parka|trench|cardigan/i;
  if (!OUTER.test(top.title)) return "";
  const bases = state.lots.filter((l) => l.id !== top.id && l.mine && l.mine.preview && !l.skipped && !OUTER.test(l.title)).sort((a, b) => a.position - b.position);
  if (!bases.length) return "";
  const looks = v.looks || [], used = looks.filter((x) => x.state !== "failed").length;
  const row = (b) => {
    const x = looks.find((k) => k.base === b.id && k.top === top.id);
    if (x && x.state === "ready") return `<figure class="look"><img src="/api/look?base=${esc(b.id)}&top=${esc(top.id)}" alt="You in ${esc(top.title)} over ${esc(b.title)}"><span class="tag ai">AI preview · 2 pieces</span><figcaption>${esc(top.title)} over your Lot ${b.position} try-on</figcaption></figure>`;
    // r30 list P3 (03-7 r30): the look's wait uses the same 4:5 frame as every other wait: her base try-on dimmed, the cause, a line
    if (x && x.state === "rendering") return `<figure class="ai wait trying look-making" style="background-image:url('${esc(small(pv_url(b), 480))}')"><div class="tc"><span class="tk">Putting it on you</span><b>${esc(top.title)} over your Lot ${b.position}</b><p>About a minute</p></div><i class="prog slow"></i></figure>`;
    if (x && x.state === "failed") return `<p class="look-wait bad">${esc(x.msg)}</p>`;
    return used >= 2 ? "" : `<button class="pill ghost look-go" data-act="look" data-base="${esc(b.id)}" data-lot="${esc(top.id)}">Wear it over your Lot ${b.position}</button>`;   // r21 (03-3): one line; the section names the piece underneath
  };
  return `<section class="look-box"><h3>Wear it with</h3><p class="mut">On over another of your try-ons. The piece underneath may change · 2 per show.</p>${bases.map(row).join("")}</section>`;
}
async function makeLook(base, top) {
  const r = await api("/api/look", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ base, top }) });
  if (!r.ok) { say(r.body.message || "Try again in a moment.", "warn"); return; }
  load();
}
function openCompare(lotId) {
  const lot = state.lots.find((l) => l.id === lotId);
  if (!lot) return;
  const m = lot.mine;
  const pv = m && m.preview
    ? `<figure class="ai"><img src="${esc(pv_url(lot))}" alt="${state.viewer.sample ? `${esc(lot.title)} on the sample model` : `Preview of you in ${esc(lot.title)}`}"><span class="tag ai">${m.demo ? "Demo · not a try-on" : `AI preview${state.viewer.sample ? " · sample model" : ""}`}</span></figure>`
    : `<p class="cmp-none">${esc((m && m.message) || "No preview yet. Heart it to get one.")}</p>`;
  const real = `<figure class="real"><img src="${esc(lot.photo)}" alt="${esc(lot.title)}, seller's photo"><span class="tag real">Real</span></figure>`;
  const hero = m && m.preview
    ? `<div class="snap" aria-label="Swipe for the real photo">${pv}${real}</div>${pager()}`
    : `${real}${pv}`;
  $("#compare").innerHTML = `<button class="cmp-x" data-act="close" aria-label="Close">×</button><div class="cmp-head"><b>Lot ${lot.position} · ${esc(lot.title)}</b></div>
    ${hero}
    <div id="cmp-mt">${measTable(lot)}</div>
    ${lot.condition ? `<p class="cond"><b>Condition</b>${esc(lot.condition)}<small>In the seller's words</small></p>` : ""}
    ${state.show.ended ? "" : `<button class="link ask-back" data-act="askback" data-lot="${esc(lot.id)}">Only the front here? Ask for the back in ${PF()} chat</button>`}
    <div id="cmp-look">${lookBlock(lot)}</div>
    ${mineForm(lot)}
    ${m && m.preview ? `<button class="pill ghost" data-act="save" data-lot="${esc(lot.id)}">Save or share (label stays on the image)</button>` : ""}`;
  $("#compare").dataset.lot = lot.id;
  $("#compare").hidden = false;
  $("#compare").scrollTop = 0;
}

// r13 (13 ADV-13-8): press and hold a ready card to see the real piece at the same size; let go to come back.
// A tap on the small "Real" inset swaps the two until the next tap. A hold never opens the detail view.
let holdT = null, held = false, peekLot = null;
const swapped = new Set();      // lots whose card shows the real piece (tap on the inset); kept across the 3-s redraw
document.addEventListener("pointerdown", (e) => {
  const mr = e.target.closest(".mirror.can-peek"); if (!mr || e.target.closest("button, .inset")) return;
  held = false; clearTimeout(holdT);
  const id = mr.closest("[data-lot]").dataset.lot;
  holdT = setTimeout(() => { held = true; peekLot = id; mr.classList.add("peeking"); try { localStorage.setItem("la_held", "1"); } catch (_) {} }, 220);
});
const letGo = () => { clearTimeout(holdT); peekLot = null; if (held) setTimeout(() => { held = false; }, 60); document.querySelectorAll(".mirror.peeking:not(.swapped)").forEach((x) => x.classList.remove("peeking")); };
["pointerup", "pointercancel", "pointerleave"].forEach((t) => document.addEventListener(t, letGo, true));
document.addEventListener("contextmenu", (e) => { if (e.target.closest(".mirror")) e.preventDefault(); });
// r18: show the exact words the seller will say while she types her username
document.addEventListener("input", (e) => {
  const i = e.target.closest(".ask-inline input"); if (!i) return;
  const v = i.value.trim().replace(/^@?/, "@"), echo = i.closest("form").querySelector(".ask-echo");
  if (echo) echo.textContent = v.length > 1 ? `The seller will say “${v}, your piece is next.” Bid in ${PF()} to win it.` : `Read out as you type it. Bid in ${PF()} to win it.`;
});
document.addEventListener("submit", async (e) => {
  const f = e.target.closest(".ask-inline"); if (!f) return;
  e.preventDefault();
  const h = f.querySelector("input").value.trim();
  if (!h) { f.querySelector("input").focus(); return; }
  if (/\s/.test(h)) { say(`${PF()} usernames have no spaces. Type it as it shows on your ${PF()} profile.`, "warn"); f.querySelector("input").focus(); return; }
  const r = await api("/api/handle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ handle: h }) });
  if (!r.ok) { say(r.body.message, "warn"); return; }
  f.querySelector("input").blur(); await load();
});

// r13 (03 ADV-03-3): the moment the seller says her name. When the lot before hers goes up, the seller's console
// tells them to call her; the page says so at the same time, once, with one short buzz.
// Bring a card to the top under the sticky header. The header is one or two lines tall depending on the shop name,
// so a fixed scroll-margin (76 px) left the On-deck strip half under it at 390 px (r15 capture).
function toTop(card, smooth) {
  const b = $(".bar"), top = b && getComputedStyle(b).display !== "none" ? b.getBoundingClientRect().bottom : 0;
  window.scrollTo({ top: Math.max(0, card.getBoundingClientRect().top + scrollY - top - 8), behavior: smooth && !matchMedia("(prefers-reduced-motion: reduce)").matches ? "smooth" : "auto" });
}
function callout(lot) {
  // r15 (03 r14 ADV-03-2): the moment lives in her card's own strip (coral "You're next"), not in a banner over the
  // image, so the "AI preview" label is never covered and nothing slides over the header
  const card = document.querySelector(`.pc[data-lot="${lot.id}"]`);
  if (card) {
    toTop(card);
    card.classList.remove("pulse"); void card.offsetWidth; card.classList.add("pulse");
  }
  try { if (navigator.vibrate) navigator.vibrate(80); } catch (_) {}
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-act=close]")) { $("#compare").hidden = true; return; }
  // r17: a hold that ended without a click (the peek layer changes the element under the finger) left `held` on, and
  // it swallowed her NEXT tap anywhere: the star after a peek did nothing. Only a click on the image itself is eaten.
  if (held && e.target.closest(".mirror")) { held = false; e.preventDefault(); return; }
  held = false;
  const ins = e.target.closest(".mirror.can-peek .inset");
  if (ins) { const mr = ins.parentElement, id = mr.closest("[data-lot]").dataset.lot, on = !swapped.has(id);
    on ? swapped.add(id) : swapped.delete(id); mr.classList.toggle("swapped", on); mr.classList.toggle("peeking", on); return; }
  const hero = e.target.closest(".hero");
  if (hero) { hero.classList.toggle("swapped"); return; }
  const jc = e.target.closest("[data-jump-card]");
  if (jc) { e.preventDefault(); const c = document.querySelector(`.pc[data-lot="${jc.dataset.jumpCard}"]`); if (c) toTop(c, true); return; }
  const j = e.target.closest("[data-jump]");
  if (j) { e.preventDefault(); const t = document.querySelector(`.tile[data-lot="${j.dataset.jump}"]`); if (t) t.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" }); return; }
  if (e.target.closest("button[data-act]")) { /* buttons first */ }
  else {
    const fig = e.target.closest(".pc figure, .tile figure, .dock-pics figure");
    if (fig) { openCompare(fig.closest("[data-lot]").dataset.lot); return; }
  }
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  if (b.dataset.act === "mine-done") { if (Object.keys(loadMine()).length) { uaFilling = false; $("#usual-ask").innerHTML = ""; render(); showResult(".pc .fitchip, .pc .fit"); } else say("Type at least one measurement, or tap your usual size.", "info"); return; }
  if (b.dataset.act === "usual") { try { b.dataset.size ? localStorage.setItem("la_size", b.dataset.size) : localStorage.removeItem("la_size"); } catch (_) {} $("#usual-ask").innerHTML = ""; render(); return; }
  if (b.dataset.act === "onmodel") { const id = b.closest("[data-lot]").dataset.lot; onModel.has(id) ? onModel.delete(id) : onModel.add(id); render(); return; }
  if (b.dataset.act === "fitwhy") { const id = b.closest("[data-lot]").dataset.lot; whyOpen.has(id) ? whyOpen.delete(id) : whyOpen.add(id); render(); return; }
  if (b.dataset.act === "noname") { nameSkipped = true; try { localStorage.setItem("la_noname", "1"); } catch (_) {} render(); return; }
  const lot = b.closest("[data-lot]").dataset.lot;
  if (b.dataset.act === "heart") toggle(lot);
  if (b.dataset.act === "in") imIn(lot);
  if (b.dataset.act === "want") reactTo(lot, true);
  if (b.dataset.act === "look") { b.disabled = true; makeLook(b.dataset.base, lot); return; }
  if (b.dataset.act === "pick") pickOne(lot, b.getAttribute("aria-pressed") === "true");
  if (b.dataset.act === "callme") callMe(lot, b.dataset.on === "1");
  if (b.dataset.act === "streamahead") streamAhead(b.dataset.lot);
  if (b.dataset.act === "ping") setPing(b.dataset.on === "1");
  if (b.dataset.act === "notme") reactTo(lot, false);
  if (b.dataset.act === "out") imOut(lot);
  if (b.dataset.act === "unpass") callMe(lot, true).then(() => imIn(lot));
  if (b.dataset.act === "fit") { openCompare(lot); const d = document.querySelector("#compare details.mine"); if (d) { d.open = true; d.scrollIntoView({ block: "center" }); } return; }
  if (b.dataset.act === "save") saveWithLabel(state.lots.find((l) => l.id === lot));
  // r18 (13 r17 ADV-13-8): the photos show the front only; the chat question viewers already type, ready to paste
  if (b.dataset.act === "askback") {
    const l = state.lots.find((x) => x.id === lot), q = `Can you show the back of lot ${l.position}, the ${l.title.toLowerCase()}?`;
    (navigator.clipboard ? navigator.clipboard.writeText(q) : Promise.reject()).then(() => say(`Copied: "${q}" Paste it in ${PF()} chat.`, "ok"), () => say(`Ask in ${PF()} chat: "${q}"`, "info"));
  }
});
document.addEventListener("input", (e) => {
  const f = e.target.closest("[data-mine]");
  if (!f) return;
  if (f.closest("#usual-ask")) uaFilling = true;   // keep the 3-line form up while she types; Compare closes it
  const o = loadMine(), v = f.value.trim();
  if (v && num(v) != null) o[f.dataset.mine] = v; else delete o[f.dataset.mine];
  saveMine(o);
  const cmp = f.closest("#compare"), lot = cmp && state.lots.find((l) => l.id === cmp.dataset.lot);
  if (lot) $("#cmp-mt").innerHTML = measTable(lot);
});
$("#go-lots").addEventListener("click", () => $("#lots-h").scrollIntoView({ behavior: "smooth", block: "start" }));
$("#file").addEventListener("change", (e) => { pickPhoto(e.target.files[0]); e.target.value = ""; });
$("#file2").addEventListener("change", (e) => { pickPhoto(e.target.files[0]); e.target.value = ""; });
$("#pc-use").addEventListener("click", () => { const f = pendingPhoto; pendingPhoto = null; onPhoto(f); });
$("#sample").addEventListener("click", onSample);
// r19: late joiner's one default action. Nothing hearted yet → the next two pieces; then the sample model, no upload.
$("#late").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-late]");
  if (!b) return;
  e.stopPropagation();
  const cur = state.lots.find((l) => l.id === state.show.current);
  const upNext = state.lots.filter((l) => !l.skipped && !l.held && !l.opened && (!cur || l.id !== cur.id)).sort((a, b) => a.position - b.position).slice(0, 2);
  if (!upNext.some((l) => picked.has(l.id))) upNext.forEach((l) => picked.size < MAX && picked.add(l.id));
  if (b.dataset.late === "model") onSample();
  else render();   // picked → the photo sheet opens
});
$("#forget").addEventListener("click", async () => {
  const smp = state && state.viewer && state.viewer.sample;
  if (!confirm(smp ? "Stop using the sample model? Your hearts are cleared, so you can add your own photo." : "Delete your photo now? Previews not made yet are cancelled.")) return;
  const r = await api("/api/forget", { method: "POST" });
  if (keptPhoto && confirm("Also forget the copy kept on this phone for next time?")) { await kept.del(); keptPhoto = null; $("#reuse").hidden = true; }
  dropPreviews();
  try { if ($("#me").src) URL.revokeObjectURL($("#me").src); } catch (_) {}
  $("#me").removeAttribute("src"); $("#me").hidden = true; meBig = ""; try { sessionStorage.removeItem("la_me"); sessionStorage.removeItem("la_me_big"); } catch (_) {}
  say(r.body.message || "Deleted.", "ok");
  load();
});

window.onSmall = () => render();
load();
setInterval(load, 3000);

// r24 (03 r23 ADV-03-2 P0): judges open the link on a laptop, where the page was a phone column with black on both sides.
// At >= 1000 px: left, the hero and her pieces; right, the running order and tonight's lots. Below: the original order.
(() => {
  const main = document.querySelector("main.wrap"), order = [...main.children], side = ["rail-h", "rail", "lots-h", "lots"];
  const isSide = (n) => side.includes(n.id) || n.classList.contains("rail-h");
  const mq = matchMedia("(min-width:1000px)");
  function lay() {
    if (mq.matches && !main.classList.contains("two")) {
      const a = document.createElement("div"), b = document.createElement("aside");
      a.className = "col-main"; b.className = "col-side";
      order.forEach((n) => (isSide(n) ? b : a).appendChild(n));
      main.append(a, b); main.classList.add("two");
    } else if (!mq.matches && main.classList.contains("two")) {
      order.forEach((n) => main.appendChild(n));
      main.querySelectorAll(":scope > .col-main, :scope > .col-side").forEach((n) => n.remove());
      main.classList.remove("two");
    }
  }
  mq.addEventListener("change", lay); lay();
})();

// r25 (03 r24 ADV-03-4): on stage the try-on is letterboxed (object-fit: contain) on short phones, so a tag pinned to the
// figure's corner sat on the grey band at 360x640. Pin each tag to the drawn image's own top-left corner instead.
function pinTags() {
  document.querySelectorAll("body.has-dock .pc.onstage .snap figure").forEach((fig) => {
    const img = fig.querySelector("img"), tag = fig.querySelector(".tag");
    if (!img || !tag || !img.naturalWidth) return;
    // r30: the on-stage pair is cropped (cover) now, so the image fills the figure and the CSS corner is right
    if (getComputedStyle(img).objectFit === "cover") { tag.style.left = ""; tag.style.top = ""; return; }
    const fw = fig.clientWidth, fh = fig.clientHeight, r = img.naturalWidth / img.naturalHeight;
    const w = Math.min(fw, fh * r), h = Math.min(fh, fw / r);
    tag.style.left = Math.round((fw - w) / 2 + 8) + "px"; tag.style.top = Math.round((fh - h) / 2 + 8) + "px";
  });
}
addEventListener("resize", pinTags);
document.addEventListener("load", (e) => { if (e.target.tagName === "IMG") pinTags(); }, true);
new MutationObserver(() => requestAnimationFrame(pinTags)).observe(document.body, { childList: true, subtree: true });
