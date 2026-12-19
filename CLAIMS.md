# Claims on the Devpost page, and where each one is backed

Every factual sentence on https://devpost.com/software/lot-ahead, in page order, with the file, test or command
that backs it in this repo. Paths are relative to the repo root; line numbers are for the commit that added this file.
"Outside the repo" means the source exists but isn't something you can check from this repository alone.

Commands referred to below:

    python3 -m unittest          # Ran 124 tests ... OK
    python3 -m bench.bench       # 120 runs, 8 classes, 120/120
    python3 -m bench.bench_hold  # 100 seeds, failed 0
    python3 -m bench.bench_r15   # 120 seeds, failed 0

## Inspiration

| Claim | Backed by |
|---|---|
| The seller says "fits like M" | `shows/demo.json:13` (`"size": "fits like M"`, the demo show) |
| Every brand cuts its own M | Not backed here. General knowledge, said the same way in the video (0:08) |
| Vintage sizes don't match modern ones | Outside the repo: a vintage seller's buyer guide ("Vintage sizing is not modern sizing"), Time to Waste Vintage |
| On a live show you usually can't send it back | Outside the repo: the same seller's post on buyer protection and returns, timetowastevintage.com/blogs/news (read 16 Nov 2026) |
| A vintage seller's advice: "Compare against something you already own that fits." | Outside the repo: same post as above (read 16 Nov 2026, not re-checked since) |

## What it does

| Claim | Backed by |
|---|---|
| A link the seller posts in her show title, no app to install | `web/seller.html:24–25` ("Copy viewer link", "Paste it in your show title and pinned chat."); the viewer is a web page, `web/index.html` |
| Hearts up to three lots | `lotahead/server.py:309` (`len(mine) >= 3`); `tests/test_scheduler.py:87` `test_three_hearts_max` |
| Adds one photo | `web/index.html:61` ("One photo of you") |
| Measures three lines on a jacket: pit to pit, length, sleeve | `web/app.js:330` (the three keys), `web/app.js:703` ("Got a jacket that fits you?") |
| Before each piece goes up she already has a Clothsy try-on | `lotahead/scheduler.py` queue, current and next lot first: `tests/test_scheduler.py:51` `test_next_lot_first_during_show`; whether it is ready in time depends on how early she hearts (render times below) |
| Next to the seller's real photo and tape measurements | `web/app.js:579` ("AI preview" and "Real" side by side); measurements in `shows/demo.json` |
| Fit tags "Longer on you · hem +5 in", "A bit snug · chest −1 in", "Fits like yours" | `web/fit.js` (`fitTag()`: each difference past its tolerance × its weight, a tighter chest first; all within tolerance → "Fits like yours"). The exact tags come from typing 21, 25, 24 on the demo show: lot 1 Longer on you, 2 Fits like yours, 3 Snug, 4 A bit snug, 5 Roomier. `tests/test_fit_js.py` runs it under node (6 tests; with the weights removed 2 fail) and it was checked headless at 390 and 1440 |
| A chest tighter than hers outranks a bigger length difference | `web/fit.js` (`tight ? 1000`); `tests/test_fit_js.py::test_tight_chest_beats_a_bigger_length_difference` (denim: pit −2, length −4 → "Snug · chest −2 in", was "Shorter on you") |
| The picture shows the look; the inches show the fit | `web/app.js:696` (the same words on the cold screen: "AI shows the look · inches show the fit") |
| "I want this · call me" | `web/app.js:500` |
| With push on, her phone pings her one lot before | `lotahead/server.py:889` `_pings_for_next`; `tests/test_server.py:895` `test_ping_goes_out_once_when_the_lot_before_hers_goes_up`, `:921` `test_no_ping_without_bell_or_subscription` |
| Before going live the seller sees every piece on a test model and hides any that look wrong; viewers then get the real photo only | `lotahead/server.py:149–170` (`prepare`: every lot on the sample model), `:755` `hold_lot`; `web/seller.js:311`; `tests/test_server.py:427` `test_hold_hides_a_ready_preview_and_frees_the_heart`; `bench.bench_hold` |
| During the show she sees who hearted what and the line to read out ("… asked for this one. Bids are open.") | `web/seller.js:93–97` |
| After End show, a recap: share ready before their lot went up, strongest piece, hearted but never shown, credits used | `lotahead/server.py:822` `report()`; `tests/test_server.py:564` `test_recap_keeps_model_hearts_after_end`; README "What the seller gets" |

## How I built it

| Claim | Backed by |
|---|---|
| Python standard library server; one dependency, `cryptography`, for Web Push | `requirements.txt:1`; `lotahead/webpush.py` |
| The Clothsy key never leaves the server | `lotahead/clothsy.py:12`, `:43` (read from the environment on the server); `render.yaml` (`sync: false`, set in the dashboard) |
| Lot photos go to `POST /images` once per show | `lotahead/server.py:149–157` (`prepare`), `lotahead/clothsy.py:72–73` |
| The viewer's photo goes once, after a type and size check | `lotahead/server.py:57` (`MAX_PHOTO`, 4 MB), `:66` `sniff`, `:265–282` `set_photo`; `tests/test_server.py:51` `test_photo_type_and_size_checked_before_upload` |
| `POST /tryons` async with `consent: true` and an `Idempotency-Key` from show, lot, viewer and a hash of both images | `lotahead/clothsy.py:75–80`; `lotahead/scheduler.py:12–13`, `:72` |
| Retrying a 429 or 502 `START_FAILED` never charges twice | `tests/test_scheduler.py:71` `test_retry_429_and_502_same_key_one_charge`; `BENCH.md:27` (mutation: a new key per retry makes the bench fail) |
| `GET /tryons/{id}` polled every 3 seconds; every state change logged | `lotahead/scheduler.py:25` (`POLL_EVERY_S = 3.0`), `:240`; `:82` (log entry with time) |
| Each preview card says how long Clothsy took for it, or that the render was reused and cost no credit | `lotahead/server.py` (`render_s` = the job's started → ready, polled every 3 s; `reused` = a cache hit) and `web/app.js` `renderNote()`; `tests/test_server.py::test_render_time_on_screen`. Seen live 19.12 on /try with the sample model: "Ready · first up · reused render, no credit", balance 30 before and after |
| I timed eleven live try-ons, and they took about 20 to 55 seconds | **Yes.** `bench/render_times.csv`: nine API runs 19.7–53.3 s (median 39.5) and two in-page timings 28.2 and 55.0 s. See README "Latency and accuracy". |
| A fixed head-and-hair box scores 0.965–0.972 SSIM and the side strips 0.984–0.987 over the five demo renders; a JPEG q60 re-save scores 0.961 / 0.985 (pixel similarity, not face identity) | **Yes.** `python3 -m bench.accuracy` → `bench/accuracy.csv`; inputs `web/sample/model.jpg`, `shows/demo/lot1..5.jpg`, `shows/demo/tryon_seed/`. Garment colour is not scored (README says why). |
| An account gets 12 starts a minute | Outside the repo: the Clothsy API docs, rate-limit section (read 9 Dec 2026). In code: `lotahead/scheduler.py:23–24` |
| A scheduler queues renders before the show, current and next lot first, never more than 12 starts in any 60 seconds | `tests/test_scheduler.py:30` `test_rate_window_never_exceeded`, `:51` `test_next_lot_first_during_show`; `bench.bench` |
| Waits out `Retry-After` | `lotahead/scheduler.py:217`. No test checks the wait itself |
| A 422 becomes a plain sentence | `lotahead/scheduler.py:32–40` (`ERROR_TEXT`); `tests/test_server.py:57` `test_rejected_person_photo_has_plain_message`; `tests/test_scheduler.py:94` |
| Each show has a credit ledger | `lotahead/scheduler.py:107`, `:179`; `tests/test_scheduler.py:143` `test_budget_ledger_never_overspends` |
| The public demo allows 3 real starts per test show and stops when the account balance runs out | `render.yaml` (`LA_SHOW_STARTS` 3, `LA_CREDIT_FLOOR` 0, `LA_CREDIT_CAP` 40); `lotahead/clothsy.py` `CreditCap`; `tests/test_server.py` `TestCreditCap.test_per_show_limit_and_balance_floor` |
| A cache keyed by image bytes makes a repeated photo and garment pair free | `lotahead/clothsy.py:185–262` (`CachedClient`, sha256 of the bytes); `tests/test_cache.py` |
| "See it on a model" renders each lot once for everyone | `lotahead/server.py:166–169`; `tests/test_server.py:108` `test_sample_mode_renders_each_lot_once_for_everyone` |

## Photos and consent

| Claim | Backed by |
|---|---|
| The button says "Use my photo (I'm 18+)" | `web/index.html:80` |
| Deleted when the show ends or any time; the seller never sees it; it goes only to Clothsy | `web/index.html:73–75`; `lotahead/server.py:926–943` (`end`), `:777–781` (forget) |
| Clothsy's copy stops working after 24 h and is deleted within 35 days | Outside the repo: `POST /images` returns `expiresAt` +24 h; https://clothsyai.fabricvton.com/docs/api/images, "Privacy and deletion": "Uploaded files are deleted automatically, at the latest 35 days after upload" (re-read 2026-12-19) |
| End show wipes viewer photos, previews and push subscriptions | `lotahead/server.py:926–943`; `tests/test_server.py:81` `test_end_wipes_photos_and_stops_starts`, `:926` `test_subscription_is_wiped_with_her_photo_and_at_end` |
| Every preview carries an "AI preview" tag, painted into the pixels of any saved image | `web/app.js:260–282`, `:579` |
| The sample model is AI-generated | git commit `005ce59` ("Sample model is an AI-generated adult (no real person)") |

## Challenges, accomplishments

| Claim | Backed by |
|---|---|
| 50 viewers × 3 pieces = 150 renders, over 12 minutes at 12 a minute | arithmetic: 150 / 12 = 12.5 min |
| A test checks 150 renders finish inside 15 minutes | `tests/test_scheduler.py:42` `test_150_renders_finish_within_15_minutes` |
| The bench caught a real bug: "I'm in" before the preview was done could leave it stuck | git commit `7ff387c`; `BENCH.md:29` (mutation check that brings the bug back fails 40/260) |
| On the current commit, 124 unit tests pass | **Yes.** `python3 -m unittest` → `Ran 124 tests … OK` |
| A 120-run adversarial bench across 8 classes passes | `python3 -m bench.bench` → 120/120; `bench/RESULTS.md` |
| A render the seller hid never reaches a viewer | `BENCH.md:34` invariant; `python3 -m bench.bench_hold` → failed 0; `tests/test_scheduler.py:161` `test_held_preview_never_shown_after_im_in` |

## What's next, new in the period, try it

| Claim | Backed by |
|---|---|
| So far it has only run in test shows and the film's stand-in stream | README "Status"; `web/stand-in-stream.html` (the film's stand-in page) |
| iPhone push needs "Add to Home Screen" first | `web/app.js:512`; `web/manifest.webmanifest` |
| All of it is new; first commit 10 December 2026, two days into the period | `git log --reverse` → `570eb27`, 2026-12-10; the contest rules give 8 Dec 2026 as the start |
| Built with: standard library, cryptography, Service Worker, Web Push, Render, unittest | `requirements.txt`, `web/sw.js`, `lotahead/webpush.py`, `render.yaml`, `tests/` |
| /try gives you your own five-lot test show for 3 hours | `lotahead/server.py:1245` (`TTL_S = 3 * 3600`), `ShowPool`; `shows/demo.json` (lot1–lot5); `tests/test_server.py` `TestShowPool` |
| "See it on a model" needs no photo; 21, 25, 24 gives every card a fit tag | `web/index.html:81`; fit tags as above, tested under node and checked headless |
| Past the 40-start cap the screens say so | `lotahead/scheduler.py:38` (`INSUFFICIENT_CREDITS` → "Previews are paused for this show."), `:230` |
| Code public, MIT | `LICENSE` |

## Added 19.12 (final judge round)
| Claim | Backing |
|---|---|
| The seller looks at every piece on a test model and hides any whose render is wrong; a viewer's own render is checked only by her | `lotahead/server.py` `hold_lot`, seller check tiles show the shared model's render only; the seller never receives a viewer's photo |
| Three of the five demo renders are right; the denim brought the mannequin's skirt, the sweater swapped jeans for trousers | By eye: `shows/demo/tryon_seed/` against `shows/demo/lot1..5.jpg` |
| The demo ships with lot 3 hidden | `shows/demo.json` `"held": ["lot3"]`; `tests/test_server.py` `TestShowFileHeldLots` |
| End show wipes viewer previews | Viewer renders are never written to the disk cache (`server.py` `_fetch_preview`, sample only); `TestViewerRendersStayOffDisk`, `TestPreviewCache` |
| Idempotency-Key = show, lot, viewer and a hash of the two image ids | `lotahead/scheduler.py` `Job.wire_idem` |
| Five demo renders side by side with person similarity and garment verdicts | `bench/accuracy_sheet.jpg` from `python3 -m bench.accuracy --sheet`; verdicts by eye in `bench/garment_check.csv` |
