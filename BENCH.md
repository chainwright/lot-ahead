# Adversarial bench (2026-12-10)

> Since 2026-12-12 `python3 -m bench.bench` is the server-level break-it bench: 120 runs, 8 classes, all pass (bench/RESULTS.md).
> The 260-seed scheduler bench below is from commit 7ff387c; it still passes 260/260 on the current code when run from that commit.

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

## Star, looks and added pieces (`python3 -m bench.bench_r15`, 120 seeds, 2026-12-11)

| class | pass | fail |
|---|---|---|
| star | 40 | 0 |
| looks | 40 | 0 |
| add | 40 | 0 |
total 120, failed 0

Invariants: one star per viewer, a star is always a want, moving or undoing it takes the want off the old piece, a star only on a piece she sees on herself, forget clears it, the seller's names match the stars; at most 2 live looks per viewer (the number the screen promises), every accepted look is one counted credit that survives End show, never a look on the shared model, nothing after End show or forget, a look is the garment rendered on her own try-on; pieces added only before Start, running order and lot list agree, every added piece has a garment id and a model check, a removed piece leaves no photo and no live job, bad input never adds a piece.

What it found on its first runs (all fixed): an added piece reused a removed piece's id, so the old render key blocked the new check (server error, piece half-added); repeating a look reused its Idempotency-Key, so the API would replay the old job while we counted a new credit; a removed piece's finished check kept counting against the model's quota, so later pieces got no check.

Mutation checks: moving the star without taking its want → 10/120 fail; look cap raised from 2 to 9 → 7/120 fail.

## Bell bench (r19, 2026-12-11; `python3 -m bench.bench_r15 160`, class `bell`, 40 seeds)
"Call me when it's up" under hostile shows: random bells on and off, un-hearts, "Not on me", deleted photos, the
seller hiding a piece's previews mid-show, Next and End show. Invariants B1–B7 are in the file's docstring.
First run: 4/40 failed on B7: after the seller hid a piece's previews, the console still told her to call the
viewers who had belled it (their previews were already taken down). Fixed in `Show.hold_lot` (bells and stars on
that piece are cleared); unit test `test_hold_takes_the_bells_off_that_piece`; the test fails with the fix removed.
After the fix: star 40/0, looks 40/0, add 40/0, bell 40/0.
An early B3 alarm ("un-heart kept the bell") was the bench's own mistake: un-hearting a piece whose preview is
already made keeps the preview (by design), so the bell stays legitimately; B3 now checks only hearts that went.
