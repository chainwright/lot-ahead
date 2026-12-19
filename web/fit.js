// The fit tag: which difference against her own piece decides the line on the card.
// Final round 13 ADV-13-6 (19.12): the old rule took the largest raw difference, so the denim jacket
// (pit 19 against her 21, length 21 against her 25) read "Shorter on you" while it is 2 in tighter across
// the chest flat, about 4 in round her. A tight chest is the dealbreaker; a hem 4 in shorter is a look.
// Each dimension is scored by the fit problem it causes: inches past its tolerance, times its weight,
// and a chest or pit that is tighter than hers outranks any length or sleeve difference.
// Pure function, no DOM: web/app.js calls it, tests/test_fit_js.py runs it under node.
const FIT_WEIGHT = { "pit to pit": 2, "chest": 2, "bust": 2, "shoulder": 2, "sleeve": 1, "length": 0.7 };
const FIT_TOL = { "pit to pit": 0.5, "chest": 0.5, "bust": 0.5, "shoulder": 0.5, "sleeve": 0.75, "length": 1 };
const FIT_CHEST = ["pit to pit", "chest", "bust"];
const fitNum = (v) => { const x = parseFloat(String(v).replace(",", ".")); return Number.isFinite(x) ? x : null; };
const fitTol = (k) => FIT_TOL[k] != null ? FIT_TOL[k] : 0.5;

function fitTag(meas, mine) {
  let best = null, any = false;
  for (const [k, v] of Object.entries(meas || {})) {
    const a = fitNum((mine || {})[k]), b = fitNum(v);
    if (a == null || b == null) continue;
    any = true;
    const signed = b - a, d = Math.abs(signed), over = d - fitTol(k);
    if (over <= 0) continue;
    const tight = FIT_CHEST.includes(k) && signed < 0;
    const score = over * (FIT_WEIGHT[k] || 1) + (tight ? 1000 : 0);
    if (!best || score > best.score) best = { k, v, d, signed, score };
  }
  if (!any) return null;
  if (!best) return { ok: true, v: "Fits like yours", text: "every measure close to your own piece" };
  const { k, d, signed } = best, n = Math.round(d * 10) / 10;
  const unit = (String(best.v).match(/[a-z]+/i) || ["in"])[0], q = `${n} ${unit}`, small_ = d <= 1.5;
  // pit to pit is measured flat, so round the body it is twice that
  const round = k === "pit to pit" ? ` (about ${Math.round(d * 2 * 10) / 10} ${unit} round you)` : "";
  const vt = {
    "length": signed > 0 ? [small_ ? "A bit longer" : "Longer on you", `hem ${q} below yours`] : [small_ ? "A bit shorter" : "Shorter on you", `hem ${q} above yours`],
    "sleeve": signed > 0 ? [small_ ? "Sleeves a bit long" : "Long sleeves", `cuffs ${q} past yours`] : [small_ ? "Sleeves a bit short" : "Short sleeves", `cuffs ${q} short of yours`],
    "shoulder": signed > 0 ? ["Wider shoulders", `${q} wider than yours`] : ["Narrower shoulders", `${q} narrower than yours`],
  }[k] || (FIT_CHEST.includes(k)
    ? (signed > 0 ? [small_ ? "A bit roomier" : "Roomier", `${q} more across the chest than yours${round}`]
                  : [small_ ? "A bit snug" : "Snug", `${q} tighter across the chest than yours${round}`])
    : null);
  const sh = { "length": "hem", "sleeve": "cuffs", "shoulder": "shoulders" }[k] || "chest";
  if (vt) return { ok: false, k, v: vt[0], s: `${sh} ${signed > 0 ? "+" : "\u2212"}${q}`, text: vt[1].replace(/ (\S+) yours( \(|$)/, "\u00a0$1\u00a0yours$2") };
  return { ok: false, k, v: "Check it", text: `${q} ${signed > 0 ? "more" : "less"} than yours` };
}
if (typeof module !== "undefined") module.exports = { fitTag, fitTol };
