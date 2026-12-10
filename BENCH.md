# Adversarial bench (2026-12-10)

`python3 -m bench.bench 200` — fake API, fake time, one hostile show per seed.

| class | pass | fail |
|---|---|---|
| rate_limit_burst | 17 | 0 |
| start_failed | 17 | 0 |
| garment_rejected | 17 | 0 |
| render_failed | 17 | 0 |
| double_tap | 17 | 0 |
| unheart | 17 | 0 |
| skip_lot | 17 | 0 |
| reorder | 17 | 0 |
| late_hearts | 16 | 0 |
| small_budget | 16 | 0 |
| stuck_render | 16 | 0 |
| mixed | 16 | 0 |
total 200, failed 0

Mutation checks (the bench must fail when the scheduler is broken):
- 12/min window removed → fails (window exceeded)
- new Idempotency-Key per retry → fails (one heart rendered twice, via a 502 that actually started)
- credit ledger disabled → fails (budget overspent)

Invariants: ≤12 start attempts in any 60 s; one render per heart; a dropped heart never starts later; credits charged ≤ show budget; nothing left in 'started'; every held/failed/rejected/timed-out preview has a sentence for the viewer; no 'ready' without an image.
