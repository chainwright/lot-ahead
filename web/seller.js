// Seller console. The token arrives once in the link (#t=...), then lives in this tab only.
const $ = (s) => document.querySelector(s);
const m = location.hash.match(/t=([A-Za-z0-9_-]+)/);
let token = null;
try {
  if (m) { sessionStorage.setItem("la_t", m[1]); history.replaceState(null, "", location.pathname); }
  token = sessionStorage.getItem("la_t");
} catch (_) { token = m ? m[1] : null; }

const STOP = {
  BUDGET: "Preview budget for this show is used up. New hearts won't get previews.",
  INSUFFICIENT_CREDITS: "Try-on credits ran out. New hearts won't get previews.",
};

async function api(path, body) {
  const r = await fetch(path, { method: body ? "POST" : "GET", headers: { "X-Seller-Token": token || "", "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  let j = {};
  try { j = await r.json(); } catch (_) {}
  return { ok: r.ok, status: r.status, body: j };
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function load() {
  const r = await api("/api/console");
  if (r.status === 403) { $("#login").hidden = false; return; }
  const c = r.body, s = c.show;
  $("#demo").hidden = !s.demo;
  $("#stopped").hidden = !s.stopped;
  $("#title").textContent = s.title || "Running order";
  $("#stopped").textContent = STOP[s.stopped] || (s.stopped ? "Previews stopped: the try-on service refused our key. Check the API key." : "");
  $("#next").disabled = s.ended;
  $("#rit").textContent = s.ready_in_time == null ? "—" : `${Math.round(s.ready_in_time * 100)}%`;
  $("#live").hidden = !s.current || s.ended;
  const cur = c.rows.find((r) => r.lot === s.current);
  // a line the seller can say on camera
  $("#say").textContent = cur ? (cur.ready ? `Lot on now: ${cur.ready} of you already saw it on yourselves.${cur.in.length ? " In: " + cur.in.join(", ") : ""}` : "") : "";
  $("#rows").innerHTML = c.rows.map((r, i) => `<tr class="${r.lot === s.current ? "up" : ""} ${r.skipped ? "skipped" : ""}">
    <td>${i + 1}</td><td><div class="thumb">${r.photo ? `<img src="${esc(r.photo)}" alt="">` : ""}</div></td>
    <td>${esc(r.title)}${r.lot === s.current ? ' <span class="live sm">On now</span>' : ""}</td>
    <td>${r.hearted + (r.sample_hearted || 0) || "—"}</td><td>${r.hearted ? `${r.ready} of ${r.hearted}` : "—"}${r.held ? ` · ${r.held} held` : ""}</td>
    <td class="names">${r.in.length ? esc(r.in.join(", ")) : "—"}</td>
    <td>${r.skipped ? `<button class="btn small" data-unskip="${esc(r.lot)}">Bring back</button>` : `<button class="btn small" data-skip="${esc(r.lot)}">Skip</button>`}</td></tr>`).join("");
}

$("#next").addEventListener("click", async () => { await api("/api/next", {}); load(); });
// End show wipes every viewer photo and cannot be undone: press and hold 1.5 s, far from Next lot.
let holdTimer = null;
const endBtn = $("#end");
function holdStart(e) {
  e.preventDefault();
  endBtn.classList.add("holding");
  holdTimer = setTimeout(async () => { endBtn.classList.remove("holding"); await api("/api/end", {}); load(); }, 1500);
}
function holdStop() { clearTimeout(holdTimer); endBtn.classList.remove("holding"); }
endBtn.addEventListener("pointerdown", holdStart);
["pointerup", "pointerleave", "pointercancel"].forEach((t) => endBtn.addEventListener(t, holdStop));
endBtn.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") holdStart(e); });
endBtn.addEventListener("keyup", holdStop);
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-skip]");
  if (b) {
    const lot = b.dataset.skip;
    await api("/api/skip", { lot });
    const u = $("#undo");
    u.innerHTML = `Skipped. <button class="btn small" data-unskip="${esc(lot)}">Undo</button>`;
    u.hidden = false;
    clearTimeout(u._t); u._t = setTimeout(() => { u.hidden = true; }, 5000);
    load();
  }
  const un = e.target.closest("[data-unskip]");
  if (un) { await api("/api/unskip", { lot: un.dataset.unskip }); $("#undo").hidden = true; load(); }
});
load();
setInterval(load, 2000);
