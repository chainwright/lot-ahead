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
