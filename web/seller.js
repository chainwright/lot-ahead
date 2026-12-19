let lastRows = [];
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
let addOpen = false;   // r26: the live add form is open under the running order
const BELL = '<svg class="ic-bell" viewBox="0 0 24 24" width="1.05em" height="1.05em" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2.2 2.2 0 0 0 4 0"/></svg>';
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let lastLot;
async function load() {
  const r = await api("/api/console");
  if (r.status === 403) { $("#login").hidden = false; return; }
  const c = r.body, s = c.show;
  $("#demo").hidden = !s.demo;
  $("#stopped").hidden = !s.stopped;
  $("#title").textContent = s.title || "Running order";
  $("#stopped").textContent = STOP[s.stopped] || (s.stopped ? "Previews stopped: the try-on service refused our key. Check the API key." : "");
  $("#next").disabled = s.ended;
  // r26 (13 r25 ADV-13-5): before the show Start is quiet while the try-on checks still run and turns coral when
  // every piece is checked; it never blocks (one tap either way)
  const checking = !s.current && !s.ended ? c.rows.filter((r) => !r.held_by_seller && (r.model_state === "queued" || r.model_state === "started")).length : 0;
  const checkable = c.rows.filter((r) => !r.held_by_seller && (r.model_preview || r.model_state)).length;
  $("#next").classList.toggle("quiet", checking > 0);
  $("#next").textContent = s.current ? "Next lot →" : checking ? "Start now · checks finish live →" : "Start · put lot 1 on →";
  // 19.12 final judges: "All 5 checked" counted finished renders, not a person looking at them; say what is true
  const heldN = c.rows.filter((r) => r.held_by_seller).length;
  const checkLine = s.current || s.ended || !checkable ? "" : checking ? `Test renders: ${checkable - checking} of ${checkable} ready · ` : `${checkable} test render${checkable === 1 ? "" : "s"} ready to look at${heldN ? ` · ${heldN} hidden` : ""} · `;
  const after = c.rows.filter((r) => !r.skipped), ci = after.findIndex((r) => r.lot === s.current);
  const upNext = s.current ? after[ci + 1] : after[0];
  const pending = upNext ? Math.max(0, upNext.hearted - upNext.ready - (upNext.held || 0)) : 0;
  $("#upnext").textContent = s.ended ? "" : upNext ? `${checkLine}Next: ${upNext.title}${pending ? ` · ${pending} preview${pending === 1 ? "" : "s"} still rendering` : ""}` : s.current ? "This is the last lot." : "";
  // r25 (13 r24 ADV-10): on a laptop the column under Next lists what comes after, with hearts, ready and calls,
  // so the seller sees the next pieces without scrolling to the table
  const coming = s.current && !s.ended ? after.slice(ci + 1, ci + 5) : [];
  $("#side-order").hidden = !coming.length;
  $("#side-order ol").innerHTML = coming.map((r) => `<li><div class="thumb">${r.photo ? `<img src="${esc(small(r.photo, 120))}" alt="">` : ""}</div><div><b>Lot ${c.rows.indexOf(r) + 1} · ${esc(r.title)}</b><span>${r.hearted + (r.sample_hearted || 0) ? `♥ ${r.hearted + (r.sample_hearted || 0)}` : "no hearts yet"}${r.hearted ? ` · ${r.ready} of ${r.hearted} ready` : ""}${r.want ? ` · ${BELL} ${r.want} called` : ""}</span></div></li>`).join("");
  const rit = s.ready_in_time == null ? "" : ` · ready on time ${share(s.ready_in_time, s.ready_in_time_n)}`;
  document.body.classList.toggle("is-live", !!s.current && !s.ended);
  document.body.classList.toggle("pre-show", !s.current && !s.ended);
  // final round 02/14 (19.12): before the show the who-wants-which table sits right under the test-render check
  // (her first job), above the add-a-piece form, not at the bottom of a 5,500 px page; once live it goes back under
  // the stage, where Next is
  { const tbl = document.querySelector("table.order"), at = (!s.current && !s.ended) ? $("#check") : $("#recap");
    if (tbl && at && at.nextElementSibling !== tbl) at.after(tbl); }
  $("#live").hidden = !s.current || s.ended;
  const cur = c.rows.find((r) => r.lot === s.current);
  // a line the seller can say on camera
  $(".console-top").hidden = s.ended;
  $("#share").hidden = s.ended || !!s.current;
  // before the show: hearts are already in, so she can open with demand (one tap, stable order by hearts)
  const hearts = (r) => r.hearted + (r.sample_hearted || 0);
  const byHearts = [...c.rows].sort((a, b) => (b.want || 0) - (a.want || 0) || hearts(b) - hearts(a));
  const top = byHearts[0];
  const wants = (n) => `${n} asked to be called`;   // r19: the same word viewers tap
  // r21 (02 ADV-02-8, 03 ADV-03-3): two lines by design, never a pill that breaks after "· 1"
  $("#byhearts").innerHTML = top && hearts(top) ? `<b>Open with the ${esc(top.title.toLowerCase())}</b><small>${esc(top.want ? wants(top.want) : `${hearts(top)} hearted`)}</small>` : "Open with the most-wanted";
  $("#byhearts").hidden = !!s.current || s.ended || !c.rows.some(hearts) || byHearts.every((r, i) => r.lot === c.rows[i].lot)
    || (top && c.rows[0] && c.rows[0].lot === top.lot);   // r27 (02-10, 03-6, 13-10 r26): the most-wanted already opens, so the tap would do nothing she asked for
  // r29 (02 r28 ADV-02-5): demand on the first screen before Start, without scrolling past the check grid
  const hTot = c.rows.reduce((n, r) => n + hearts(r), 0), wTot = c.rows.reduce((n, r) => n + (r.want || 0), 0);
  $("#demand").hidden = !!s.current || s.ended || !hTot;
  if (hTot) $("#demand").innerHTML = `<div><b>${hTot}</b>${hTot === 1 ? "heart" : "hearts"}</div><div><b>${wTot}</b>asked to be called</div><div class="dm-top"><b>${esc(top.title)}</b>most wanted</div>`;
  $("#byhearts").onclick = async () => { await api("/api/reorder", { order: byHearts.map((r) => r.lot) }); load(); };
  // On stage (ADV-13-6): the lot that's up and who is in, big enough to read at arm's length; then a line to say.
  // the line follows the room: who is in > how many already see it on themselves; and one lot ahead,
  // the viewers with a ready preview are named, so the cue reaches them through the stream's own audio
  const nextRow = cur ? c.rows.filter((r) => !r.skipped)[c.rows.filter((r) => !r.skipped).indexOf(cur) + 1] : null;
  // r19: the call-out names exactly the viewers who tapped "🔔 Call me when it's up" on the next piece. A ready
  // preview alone no longer gets a name read out, or the bell would promise nothing the heart didn't already do.
  const callNames = nextRow ? (nextRow.want_names || []) : [];
  // r23 (13 r22 ADV-13-6): said aloud on an open auction, "your bomber" sounded already sold
  const callOut = callNames.length ? `${callNames.slice(0, 3).join(", ")}, the ${nextRow.title.toLowerCase()} you asked about is next.` : "";
  // r8 (seat 02): lines she can say without stumbling, aimed at the room, not at the viewer who is already in
  const holders = cur ? (cur.want_names || []).filter((n) => !cur.in.includes(n)) : [];
  // r15 (02 r14 §15): a viewer who picked this piece as her one bid before the show is the strongest line to say
  const pickers = cur ? (cur.pick_names || []) : [];
  // r19: one word on both sides. Viewers tap "Call me when it's up"; she reads out who asked (13 r18 ADV-13-5: name them)
  const called = cur ? [...new Set([...pickers, ...(cur.want_names || [])])] : [];
  // r26 (02 r25 ADV-02-1 P0): the try-on feeds what she says: a name whose own try-on is ready "already tried it on"
  const tried = new Set(cur ? (cur.ready_names || []) : []);
  // r30 (02 r29 ADV-02-5): her photo use is not announced on air; the green "tried it on" chip stays on the seller's screen only
  const sayLine = !cur ? "" : (called.length
    ? `${called.slice(0, 2).join(" and ")}${called.length > 2 ? ` and ${called.length - 2} more` : ""} asked for this one. Bids are open.`
    : cur.in.length
    ? `${cur.in.slice(0, 2).join(" and ")} ${cur.in.length === 1 ? "is" : "are"} in. Who else wants it? Bids are open.`
    : holders.length ? `${holders.slice(0, 2).join(" and ")}, you asked for this one. Bids are open.`
    : cur.want ? "Someone here asked for this one. Bids are open."
    : cur.ready ? "Who wants this one? Bids are open." : "");
  const live = c.rows.filter((r) => !r.skipped), pos = cur ? live.indexOf(cur) + 1 : 0;
  // r19: three real Whatnot usernames pushed SAY and the call-out under Next on a 390 px Big screen. On Big screen the
  // line is one row: the first name and "+N" (CSS); Normal view keeps the whole list.
  const who = (cur && cur.in.length ? `<p class="st-in${cur.in.length === 1 ? " one" : ""}">${cur.in.length} in: <span class="nm">${esc(cur.in[0])}</span>${tried.has(cur.in[0]) ? `<span class="tried" title="Saw it on her own photo">tried it on</span>` : ""}<span class="nm-rest">${esc(cur.in.slice(1).map((n) => ", " + n).join(""))}</span>${cur.in.length > 1 ? `<span class="nm-more"> +${cur.in.length - 1}</span>` : ""}</p>` : `<p class="st-in none">Nobody in yet</p>`)
    + (holders.length ? `<p class="st-hold">Asked to be called: ${esc(holders.join(", "))}</p>` : "")
  $("#stage").hidden = s.ended || !cur;
  const mu = cur && cur.model_preview && !cur.held_by_seller ? modelImg[cur.lot] : null;
  if (cur && cur.model_preview && !cur.held_by_seller && !mu) modelUrl(cur.lot).then((u) => { if (u) load(); });
  // r23 (03 r22 ADV-03-3/-6/-7, 13 r22 ADV-13-7 + top solution, 02 checklist d): one scene. The piece on a body and the
  // real piece sit side by side in the stage card, the same height, labels top-left, on every screen: the stand phone
  // (Big screen), Normal view and the laptop. No 4 s slate, no Whole-lot overlay, no choice at Start.
  const rp = cur && cur.photo ? small(cur.photo, 480) : "";
  const pics = !cur || !cur.photo ? "" : `<div class="st-pics${mu ? "" : " one"}">${mu ? `<figure class="ai"><img src="${mu}" alt="${esc(cur.title)} on the sample model"><span class="tag ai">AI preview</span></figure>` : ""}<figure class="real"><img class="bg" src="${esc(rp)}" alt="" aria-hidden="true"><img src="${esc(rp)}" alt="${esc(cur.title)}, real photo"><span class="tag real">Real</span></figure></div>${mu ? `<p class="st-cta"><span class="say-k">Tell the camera</span>“Link's in the title.”</p>` : ""}`;   // r24 (13 r23 ADV-13-2): this phone faces her, so it gives her the words; the viewer CTA lives on the stream overlay only
  $("#stage").innerHTML = s.ended || !cur ? "" : `<div class="st-top"><div><small>On stage · lot ${pos} of ${live.length}</small><h2>${esc(cur.title)}</h2></div></div>${who}
    ${s.stream_ahead && !s.ended ? `<p class="st-drift st-ahead" role="alert">${s.stream_ahead.n} viewers see Lot ${s.stream_ahead.position} in ${esc(s.platform || "Whatnot")}</p><button class="btn sync-btn" data-sync="${s.stream_ahead.position - pos}">Sync to Lot ${s.stream_ahead.position}</button>` : ""}${!s.stream_ahead && s.up_for_s >= 90 && !s.ended ? `<p class="st-drift">Lot ${pos} has been up ${Math.floor(s.up_for_s / 60)}:${String(s.up_for_s % 60).padStart(2, "0")} · ${esc((s.platform || "Whatnot"))} on the next piece? Tap Next.</p>` : ""}
    ${sayLine ? `<p class="st-say"><span class="say-k">Say</span>“${esc(sayLine).replace("\u0001", '<span class="say-tried">').replace("\u0002", "</span>")}”</p>` : ""}
    ${callOut ? `<p class="st-call st-after"><span class="say-k">After bids · next lot</span>“${esc(callOut)}”</p>` : ""}

    ${pics}
    <div class="st-tiles"><div><b>${cur.in.length}</b>in</div><div><b>${cur.want || 0}</b>called</div><div><b>${cur.ready}<small>/${cur.hearted}</small></b>try-ons ready</div></div>
    `;   // r18 (02 r18 ADV-02-6): the small grey stat line went; mid-sentence she can't use it, the recap has it
  fitStage();
  lastRows = c.rows; renderCheck(c.rows, s);
  if (s.current !== lastLot) {
    if (lastLot !== undefined) scrollTo(0, 0);
    lastLot = s.current;
  }   // the stage card is never left under the header
  $(".end-zone").hidden = s.ended || !s.current;   // nothing to end before the show starts
  if (s.ended) renderRecap(c.rows); else $("#recap").hidden = true;
  const noneYet = !s.current && !s.ended && !c.rows.some((r) => hearts(r));
  $("#rows").innerHTML = (noneYet ? `<tr class="hint"><td colspan="7">Hearts and ready previews show here as viewers join.</td></tr>` : "") + c.rows.map((r, i) => `<tr class="${r.lot === s.current && !s.ended ? "up" : ""} ${r.skipped ? "skipped" : ""}">
    <td>${i + 1}</td><td><div class="thumb">${r.photo ? `<img src="${esc(small(r.photo, 120))}" alt="">` : ""}</div></td>
    <td>${esc(r.title)}${r.lot === s.current && !s.ended ? ' <span class="live sm">On now</span>' : ""}${r.held_by_seller ? ' <span class="held-chip">previews hidden</span>' : ""}${r.in.length ? `<div class="in-sm">In: ${esc(r.in.join(", "))}</div>` : ""}${r.want ? `<div class="in-sm want">${BELL} ${r.want} called</div>` : ""}</td>
    <td>${r.hearted + (r.sample_hearted || 0) || (noneYet ? "" : "—")}</td><td>${r.hearted ? `${r.ready} of ${r.hearted}` : (noneYet ? "" : "—")}${r.held ? ` · ${r.held} held` : ""}</td>
    <td class="names">${r.in.length ? r.in.map((n) => `<span title="${esc(n)}">${esc(n)}</span>`).join("") : (noneYet ? "" : "—")}</td>
    <td>${s.ended ? "" : r.skipped ? `<button class="btn small" data-unskip="${esc(r.lot)}">Bring back</button>` : `<button class="btn small" data-skip="${esc(r.lot)}">Skip</button>`}</td></tr>`).join("");
}

// r19: on Big screen the stage card must end above Next, however long tonight's usernames are. Shrink the SAY line
// and the call-out step by step (never below 60% of their size) until the card's last line clears the Next panel.
function fitStage() {
  const st = $("#stage"), nx = $(".console-top");
  const parts = [...st.querySelectorAll(".st-say, .st-call, .st-in")];
  parts.forEach((e) => { e.style.fontSize = ""; });
  // r24: leaving Big screen kept the stand's inline pair height (110 px after a 360x640 stand), so Normal view showed a short, cropped pair
  const p0 = st.querySelector(".st-pics"); if (p0) { p0.style.height = ""; p0.classList.remove("short"); }
  if (!document.body.classList.contains("tele") || st.hidden || !nx) return;
  const over = () => {
    const top = nx.getBoundingClientRect().top;
    return [...st.querySelectorAll("*")].some((e) => e.offsetParent && e.getBoundingClientRect().bottom > top + 1);
  };
  const pics = st.querySelector(".st-pics"), MIN = innerHeight < 700 ? 110 : 150;   // 360x640: 150 ran the card 30 px under Next
  const wide = pics && innerWidth >= 900;   // laptop Big screen: the pair stands beside the words (CSS grid)
  if (pics) pics.style.height = MIN + "px";
  if (wide) {   // size the pair first (to Next, and never wider than half the card: two 3:4 photos are 1.5x their height), then fit the words
    const cta = st.querySelector(".st-cta"), ch = cta ? cta.getBoundingClientRect().height + 16 : 0;
    const byNext = nx.getBoundingClientRect().top - 24 - ch - pics.getBoundingClientRect().top, byWidth = (st.clientWidth * 0.5 - 6) / 1.5;
    pics.style.height = Math.round(Math.max(MIN, Math.min(byNext, byWidth))) + "px";
  }
  const base = parts.map((e) => parseFloat(getComputedStyle(e).fontSize));
  for (let k = 0.94; k >= 0.6 && over(); k -= 0.06) parts.forEach((e, i) => { e.style.fontSize = Math.round(base[i] * k) + "px"; });
  // r23: on a phone the pair then grows into the space left between the card's last line and Next (never past 62% of the screen)
  if (pics && !wide) {
    const last = Math.max(...[...st.querySelectorAll("*")].filter((e) => e.offsetParent).map((e) => e.getBoundingClientRect().bottom));
    const room = nx.getBoundingClientRect().top - 10 - last;
    pics.style.height = Math.round(Math.max(MIN, Math.min(MIN + room, innerHeight * 0.62))) + "px";
  }
  // r24 (03 r23 ADV-03-3): a short pair crops the try-on from the top, so the head stays in frame on a 360x640 stand
  if (pics) pics.classList.toggle("short", pics.getBoundingClientRect().height < 170);
}
addEventListener("resize", fitStage);

// After End show: what the seller takes away (what sold itself, what to bring back next time).
// r12 (02 ADV-02-2): the try-on's effect as a number the seller can act on: of the people who saw a piece
// on themselves, how many went in, next to those who hearted it with no preview of their own.
function inRate(rows, ins) {
  rows = rows.filter((r) => r.ready_before_open != null);   // r13: only pieces that went up count
  const sum = (k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
  const sawIn = sum("in_with_preview"), saw = sum("saw_preview"), modelIn = sum("in_model"), model = sum("sample_hearted");
  const noIn = Math.max(0, ins - sawIn - modelIn), no = sum("no_preview");
  const bellIn = sum("in_with_preview_bell");
  const part = (a, b, what, none) => b ? `<li${a ? "" : ' class="nil"'}><b>${a} of ${b}</b> ${what}${b >= 3 ? ` (${Math.round(100 * a / b)}%)` : ""}</li>` : `<li class="zero"><b>0</b> ${none}</li>`;
  return `<h3>Did seeing it on themselves help?</h3><p class="mut">Counted per try-on, on pieces that went up tonight.</p><ul class="inrate">${part(sawIn, saw, "try-ons on a viewer's own photo ended in an \u2018in\u2019", "try-ons on a viewer's own photo")}${sawIn ? `<li class="sub">${bellIn === sawIn ? (sawIn === 1 ? "That one" : `All ${sawIn}`) : `${bellIn} of them`} rang the bell before the show, so counted in automatically${sawIn - bellIn ? `; ${sawIn - bellIn} tapped \u2018I'm in\u2019 live` : ""}</li>` : ""}${part(modelIn, model, "try-ons on the model ended in an \u2018in\u2019", "try-ons on the model")}${part(noIn, no, "hearts without a preview ended in an \u2018in\u2019", "hearts without a preview")}</ul>${saw + model + no < 10 ? `<p class="mut">Small numbers tonight: read it as a hint, not a rate.</p>` : ""}`;
}
// r12 (03 ADV-03-9): equal counts are a tie, not a "strongest piece"
// r20 (02 ADV-02-4): every heart number on the recap is the same total as the ♥ column (own photo + model);
// the tie line used own-photo hearts only and read "1 hearted" next to a ♥ 2.
const allHearts = (r) => r.hearted + (r.sample_hearted || 0);
function strongest(opened, best) {
  const tied = opened.filter((r) => r.in.length === best.in.length && allHearts(r) === allHearts(best));
  const h = allHearts(best), hw = `${h} ${h === 1 ? "heart" : "hearts"}`;
  if (tied.length > 1) return `<p><b>Tied:</b> ${tied.map((r) => esc(r.title)).join(" and ")} (${hw}, ${best.in.length} in each).</p>`;
  return `<p><b>Strongest piece:</b> ${esc(best.title)}, ${hw}, ${best.in.length} in.</p>`;
}
let recapDone = false;
async function renderRecap(rows) {
  if (recapDone) return;
  const rep = (await api("/api/report")).body || {};
  const opened = rows.filter((r) => r.ready_before_open != null);
  const hearts = rows.reduce((a, r) => a + r.hearted + (r.sample_hearted || 0), 0);
  const upRows = rows.filter((r) => r.ready_before_open != null);
  const ins = upRows.reduce((a, r) => a + r.in.length, 0);
  const inPieces = upRows.filter((r) => r.in.length).length, inPeople = new Set(upRows.flatMap((r) => r.in)).size;
  const preIn = upRows.reduce((a, r) => a + (r.in_wanted || 0), 0);
  const pct = rep.ready_before_open_share == null ? "—" : share(rep.ready_before_open_share, [rep.ready_before_open_n, rep.hearted_opened_n]);
  const best = [...opened].sort((a, b) => b.in.length - a.in.length || allHearts(b) - allHearts(a))[0];
  const relist = rows.filter((r) => r.ready_before_open == null && (r.hearted + (r.sample_hearted || 0)) > 0);
  const cold = opened.filter((r) => r.hearted > 0 && !r.in.length);
  // r18 (02 r17 ADV-02-10): the pieces nobody hearted, named as a group (she bundles them next week)
  const quiet = rows.filter((r) => !(r.hearted + (r.sample_hearted || 0)) && !r.held_by_seller);
  const heldRows = rows.filter((r) => r.held_by_seller);   // r18 (02 r18 ADV-02-7): her own hide, not "reshoot" advice
  const list = (rs, f) => `<ul>${rs.map((r) => `<li>${esc(r.title)} <span>${f(r)}</span></li>`).join("")}</ul>`;
  $("#recap").innerHTML = `<h2>Show recap</h2>
    <div class="recap-nums">
      <div><b>${pct}</b>previews ready before the lot went up${rep.hearted_opened_n >= 3 ? ` (${rep.ready_before_open_n} of ${rep.hearted_opened_n})` : ""}</div>
      <div><b>${hearts}</b>hearts on ${rows.filter((r) => r.hearted + (r.sample_hearted || 0)).length} of ${rows.length} pieces</div>
      <div><b>${inPieces}</b>${inPieces === 1 ? "piece" : "pieces"} with someone in (${inPeople} ${inPeople === 1 ? "viewer" : "viewers"})${ins ? `<small>${preIn === ins ? (ins === 1 ? "asked to be called before the show" : "all asked to be called before the show") : `${preIn} asked to be called · ${ins - preIn} tapped "I'm in"`}</small>` : ""}</div>
    </div>
    ${ins ? inRate(rows, ins) : ""}
    ${best && (best.in.length || allHearts(best)) ? strongest(opened, best) : ""}
    ${relist.length ? `<h3>Bring these back next show</h3><p class="mut">Hearted, but never went up.</p>${list(relist, (r) => `${r.hearted + (r.sample_hearted || 0)} hearted`)}` : ""}
    ${heldRows.length ? `<h3>Previews you held</h3>${list(heldRows, () => "held")}` : ""}
    ${quiet.length ? `<h3>Nobody hearted</h3><p class="mut">Bundle these or reshoot them for next week.</p>${list(quiet, () => "0 hearts")}` : ""}
    ${cold.length ? `<h3>Hearted, nobody in</h3><p class="mut">People liked these on themselves but didn't commit. Worth a second look at price or fit notes.</p>${list(cold, (r) => `${r.hearted} hearted`)}` : ""}
    <p class="mut">${rep.starts || 0} try-on credits used${rep.shared_starts ? `, ${rep.shared_starts} of them for the shared model previews` : ""}. Viewer photos are deleted here; the try-on service deletes its copies within 35 days.</p>`;
  $("#recap").hidden = false;
  recapDone = true;
}

// r15 (02/03 r14 ADV-4): never print a loopback address to a seller
$("#ov-link").textContent = /^(localhost|127\.|\[?::1)/.test(location.hostname) ? "your page's address + /overlay (shows once the page is online)" : location.origin + "/overlay";
$("#copy").addEventListener("click", async () => {
  const link = location.origin + "/";
  try { await navigator.clipboard.writeText(link); $("#copy").textContent = "Copied"; }
  catch (_) { prompt("Copy this link", link); }
  setTimeout(() => { $("#copy").textContent = "Copy viewer link"; }, 2000);
});
$("#next").addEventListener("click", async () => {
  // r19 (13 r18 ADV-13-2): on a phone the first live screen is Big screen (SAY, names, Next), unless she chose Normal view
  const starting = !lastLot;   // lastLot = the lot on stage at the last load(); empty before the show
  await api("/api/next", {});
  let pref = null; try { pref = localStorage.getItem("la_tele"); } catch (_) {}
  if (starting && innerWidth < 700 && pref !== "0") setTele(true);
  load();
});
// hands full on camera: on a laptop, Space (or a foot pedal mapped to Space) is "Next lot"
document.addEventListener("keydown", (e) => {
  // r19 (02 r19 ADV-02-2): Bluetooth page-turners and presenter remotes send PageDown, ArrowRight or Enter, not Space
  if (!["Space", "PageDown", "ArrowRight", "Enter", "NumpadEnter"].includes(e.code) || e.repeat || e.target.closest("input, textarea, button, select, a, summary")) return;
  e.preventDefault();
  // a remote double-press would skip a whole lot on stream; one key-Next per 1.5 s
  if (Date.now() - (window.lastKeyNext || 0) < 1500) return;
  if (!$("#next").disabled && !$(".console-top").hidden) { window.lastKeyNext = Date.now(); $("#next").click(); }
});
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

// Big screen (ADV-02-3): a phone on a stand or a laptop 1-2 m away. The say line and names in large type,
// Next fills the bottom quarter; the running order moves out of the way. Space / foot pedal still works.
const teleBtn = $("#tele");
function setTele(on) {
  document.body.classList.toggle("tele", on);
  requestAnimationFrame(fitStage);
  teleBtn.setAttribute("aria-pressed", String(on));
  teleBtn.textContent = on ? (innerWidth < 430 ? "Normal" : "Normal view") : "Big screen";   // r20 (03-3, 13-12): at 390 "Normal view" ran to the edge
  try { localStorage.setItem("la_tele", on ? "1" : "0"); } catch (_) {}
}
teleBtn.addEventListener("click", () => setTele(!document.body.classList.contains("tele")));
try { if (localStorage.getItem("la_tele") === "1") setTele(true); } catch (_) {}

// Before Start (r6, seat 03): the seller sees each piece on the sample model and can hold the ones the
// render gets wrong (length, material). A held piece shows viewers the real photo and measurements only.
const modelImg = {};
async function modelUrl(lot) {
  if (modelImg[lot]) return modelImg[lot];
  const r = await fetch(`/api/model_preview?lot=${encodeURIComponent(lot)}`, { headers: { "X-Seller-Token": token || "" } });
  if (!r.ok) return null;
  modelImg[lot] = URL.createObjectURL(await r.blob());
  return modelImg[lot];
}
async function renderCheck(rows, s) {
  const box = $("#check");
  const show = !s.current && !s.ended && rows.some((r) => r.model_preview || r.model_state);
  const waiting = rows.filter((r) => r.model_state === "queued" || r.model_state === "started").length;
  // r15 (02/03/13): 30 words of process cut to one line
  $("#check-sub").textContent = waiting ? `Trying ${waiting === rows.length ? `all ${waiting}` : `${waiting} of ${rows.length}`} on a test model · about a minute. Hide any that look wrong.` : "Each piece on a test model. Hide any that look wrong; viewers then see the real photo only.";
  // r26 (02 r24 P0): once live, adding is one button under the running order; the form opens there, and a piece
  // added mid-show gets its own check tile there (hide it if the test try-on looks wrong) until it goes on stage
  const live = !!(s.current && !s.ended);
  if (live && $("#add").parentElement !== $("#late-add")) $("#add-late").after($("#add"));
  if (!live && !s.ended && $("#add").parentElement === $("#late-add")) $("#check").after($("#add"));
  $("#late-add").hidden = !live;
  $("#add-late").hidden = live && addOpen;
  $("#add").hidden = s.ended || (live && !addOpen);
  const lateRows = live ? rows.filter((r) => r.added_live && !r.opened && r.lot !== s.current) : [];
  $("#late-check").innerHTML = lateRows.length ? (await Promise.all(lateRows.map(ckCell))).join("") : "";
  if (!lateRows.length && !addOpen) $("#late-msg").textContent = "";   // r26: the "Added as lot 6" line goes with the piece
  box.hidden = !show;
  if (!show) return;
  const cells = await Promise.all(rows.map(ckCell));
  $("#check-row").innerHTML = cells.join("");
}
$("#add-late").addEventListener("click", () => { addOpen = true; $("#add-late").hidden = true; $("#add").hidden = false; $("#add-title").focus(); });
async function ckCell(r) {
  {
    const u = r.model_preview ? await modelUrl(r.lot) : null;
    const busy = r.model_state === "queued" || r.model_state === "started";
    const pic = u ? `<img src="${u}" alt="${esc(r.title)} on the sample model">`
      : `<div class="ck-wait" style="background-image:url('${esc(small(r.photo, 400))}')"><span>${busy ? "Trying on · ready in about a minute" : "No render"}</span>${busy ? "<i></i>" : ""}</div>`;
    return `<figure class="ck ${r.held_by_seller ? "held" : ""}"><div class="ck-pic">${pic}${u ? `<span class="tag ai">AI preview</span>` : ""}${u ? `<span class="ck-real"><img src="${esc(small(r.photo, 160))}" alt="${esc(r.title)}, real photo"><b>Real</b></span>` : ""}</div>
      <figcaption>${esc(r.title)}</figcaption>
      ${u ? `<button class="btn small" data-hold="${esc(r.lot)}" data-on="${r.held_by_seller ? "" : "1"}">${r.held_by_seller ? "Show previews" : "Doesn't match · hide"}</button>` : ""}${u && !r.held_by_seller ? `<div class="ck-warn"><span>Warn viewers</span><button class="btn small ghost${r.texture_note ? " on" : ""}" data-texture="${esc(r.lot)}" data-on="${r.texture_note ? "" : "1"}" aria-label="${r.texture_note ? "Fabric warned, tap to undo" : "Fabric flat: warn viewers"}">${r.texture_note ? "✓ Fabric" : "Fabric flat"}</button><button class="btn small ghost${r.colour_note ? " on" : ""}" data-texture="${esc(r.lot)}" data-kind="colour" data-on="${r.colour_note ? "" : "1"}" aria-label="${r.colour_note ? "Colour warned, tap to undo" : "Colour off: warn viewers"}">${r.colour_note ? "✓ Colour" : "Colour off"}</button></div>` : ""}${r.added ? `<button class="btn small ghost" data-remove="${esc(r.lot)}">Remove</button>` : ""}</figure>`;
  }
}
// r30 (13 r30 ADV-13-3): drift becomes one tap: Next as many times as the stream is ahead, viewers' reports say how far
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-sync]"); if (!b) return;
  const n = Math.max(1, Math.min(5, +b.dataset.sync || 1)); b.disabled = true;
  for (let i = 0; i < n; i++) await api("/api/next", {});
  load();
});
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-texture]");
  if (!b) return;
  await api("/api/texture", { lot: b.dataset.texture, on: !!b.dataset.on, kind: b.dataset.kind || "fabric" });
  load();
});
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-hold]");
  if (!b) return;
  await api("/api/hold", { lot: b.dataset.hold, hold: !!b.dataset.on });
  load();
});

// r15: add a piece from the phone. The photo is shrunk here (long side 1600 px) so a phone photo fits under 4 MB.
async function shrinkPhoto(file) {
  const img = await createImageBitmap(file).catch(() => null);
  if (!img) return file;
  const k = Math.min(1, 1600 / Math.max(img.width, img.height));
  const c = document.createElement("canvas"); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  return await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.88));
}
// r16 (03 r16 ADV-03-6): she sees the photo she is about to spend a try-on on, not its file name
const ADD_T = "Photo of the whole piece, laid flat or on a hanger";
$("#add-photo").addEventListener("change", () => {
  const f = $("#add-photo").files[0], t = $("#add-photo-t");
  if (t.dataset.url) { URL.revokeObjectURL(t.dataset.url); delete t.dataset.url; }
  if (!f) { t.textContent = ADD_T; return; }
  t.dataset.url = URL.createObjectURL(f);
  t.innerHTML = `<img class="add-thumb" src="${t.dataset.url}" alt="The photo you picked"><span>Change photo</span>`;
});
$("#add").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = $("#add-photo").files[0]; if (!f) return;
  const btn = $("#add button[type=submit]"); btn.disabled = true; btn.textContent = "Adding…";
  const q = new URLSearchParams({ title: $("#add-title").value, price: $("#add-price").value, size: $("#add-size").value, condition: $("#add-cond").value,
    pit: $("#add-pit").value, length: $("#add-length").value, sleeve: $("#add-sleeve").value });
  let r;
  try { r = await fetch(`/api/lot_add?${q}`, { method: "POST", headers: { "X-Seller-Token": token || "", "Content-Type": "application/octet-stream" }, body: await shrinkPhoto(f) }); }
  catch (_) { r = null; }
  const body = r ? await r.json().catch(() => ({})) : {};
  btn.disabled = false; btn.textContent = "Add and try it on the model";
  $("#add-msg").textContent = !r || !r.ok ? (body.message || "Couldn't add it. Try again.") : (body.message ? "✓ " + body.message : "✓ Added. Its try-on on the test model is on its way above.");
  $("#add-msg").classList.toggle("bad", !r || !r.ok);
  if (!r || !r.ok) return;
  // r26: mid-show the form closes after adding, so its message moves next to the button
  if ($("#add").parentElement === $("#late-add")) $("#late-msg").textContent = $("#add-msg").textContent;
  $("#add").reset(); $("#add-photo-t").textContent = ADD_T; addOpen = false;
  load();
});
// r30 list U2 (02 r30 ADV-02-1, P0): a whole line-up from one pasted list and one multi-photo pick, matched by order;
// each line goes through the same /api/lot_add as the form, so it gets the same checks and its own check render
$("#bulk-go").addEventListener("click", async () => {
  const lines = $("#bulk-text").value.split("\n").map((l) => l.trim()).filter(Boolean);
  const files = [...$("#bulk-photos").files];
  const msg = $("#bulk-msg");
  if (!lines.length) { msg.textContent = "Paste at least one line."; msg.classList.add("bad"); return; }
  if (files.length !== lines.length) { msg.textContent = `${lines.length} ${lines.length === 1 ? "line" : "lines"} but ${files.length} ${files.length === 1 ? "photo" : "photos"}: pick one photo per line, in the same order.`; msg.classList.add("bad"); return; }
  const btn = $("#bulk-go"); btn.disabled = true; let ok = 0; const bad = [];
  for (let i = 0; i < lines.length; i++) {
    const [title, price, size, pit, length, sleeve, ...rest] = lines[i].split(",").map((x) => x.trim());
    btn.textContent = `Adding ${i + 1} of ${lines.length}…`;
    const q = new URLSearchParams({ title: title || "", price: price || "", size: (size || "").toUpperCase(), pit: pit || "", length: length || "", sleeve: sleeve || "", condition: rest.join(", ") });
    let r = null; try { r = await fetch(`/api/lot_add?${q}`, { method: "POST", headers: { "X-Seller-Token": token || "", "Content-Type": "application/octet-stream" }, body: await shrinkPhoto(files[i]) }); } catch (_) {}
    const body = r ? await r.json().catch(() => ({})) : {};
    if (r && r.ok) ok++; else bad.push(`line ${i + 1}: ${body.message || "couldn't add it"}`);
  }
  btn.disabled = false; btn.textContent = "Add all and try them on the model";
  msg.classList.toggle("bad", bad.length > 0);
  msg.textContent = `✓ Added ${ok} of ${lines.length}.` + (bad.length ? " " + bad.join("; ") : " Their try-ons on the test model are on their way.");
  if (ok) { $("#bulk-text").value = ""; $("#bulk-photos").value = ""; load(); }
});
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-remove]"); if (!b) return;
  if (!confirm("Remove this piece from tonight's line-up?")) return;
  await fetch(`/api/lot_remove?lot=${encodeURIComponent(b.dataset.remove)}`, { method: "POST", headers: { "X-Seller-Token": token || "" } });
  load();
});

window.onSmall = () => { if (typeof load === 'function') load(); };

// r23: the full-screen body overlay (r9 slate, r19 Mirror, r20 one rule, r22 picture sheet) is gone; the stage card
// carries the try-on next to the real piece at all times (see the stage render above).

// r15 (03 r14 ADV-03-10): a percent only from 3 up, as the "Did seeing it help?" lines already do; below that "2 of 2"
function share(x, n) { return n && n[1] != null && n[1] < 3 ? `${n[0]} of ${n[1]}` : `${Math.round(x * 100)}%`; }
