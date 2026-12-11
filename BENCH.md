# Adversarial bench (2026-12-10)

`python3 -m bench.bench` (260 seeds, 13 classes) — fake API, fake time, one hostile show per seed.

| class | pass | fail |
|---|---|---|
| rate_limit_burst | 20 | 0 |
| start_failed | 20 | 0 |
| garment_rejected | 20 | 0 |
| render_failed | 20 | 0 |
| double_tap | 20 | 0 |
| unheart | 20 | 0 |
| skip_lot | 20 | 0 |
| reorder | 20 | 0 |
| late_hearts | 20 | 0 |
| small_budget | 20 | 0 |
| stuck_render | 20 | 0 |
| in_early | 20 | 0 |
| mixed | 20 | 0 |
total 260, failed 0

Mutation checks (the bench must fail when the scheduler is broken):
- 12/min window removed → fails (window exceeded)
- new Idempotency-Key per retry → fails (one heart rendered twice, via a 502 that actually started)
- credit ledger disabled → fails (budget overspent)
- "I'm in" as a state instead of a flag → fails (40/260: a preview that was queued or rendering never finishes)

Invariants: ≤12 start attempts in any 60 s; one render per heart; a dropped heart never starts later; credits charged ≤ show budget; nothing left in 'started'; every held/failed/rejected/timed-out preview has a sentence for the viewer; no 'ready' without an image; every heart ends in a final state (ready, held, failed, rejected, timed out, dropped) unless starts were stopped by the budget.

## Seller hold bench (`python3 -m bench.bench_hold`, 100 seeds)
The seller can hold a lot whose try-on misses the garment (before Start or during the show). 3-40 viewers heart, unheart and re-heart while the seller holds and releases lots at random moments: before any hearts, while renders are queued, after they are ready, flapping on and off, during the show. Invariants: a held lot never shows a preview to anyone; no render starts for a held lot; every held card has a sentence; a viewer never has more than 3 hearts and unhearting a held lot frees the heart; releasing lets hearts through again.

| class | pass | fail |
|---|---|---|
| hold_before_hearts | 20 | 0 |
| hold_while_queued | 20 | 0 |
| hold_after_ready | 20 | 0 |
| hold_release_flap | 20 | 0 |
| hold_during_show | 20 | 0 |

Mutation check (10.12): with the page-side hiding removed, 59 of 100 fail; with the heart refusal removed, 97 of 100 fail.
