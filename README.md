# Lot Ahead

See yourself in tonight's pieces before the seller holds them up.

## For judges

- **Try it:** https://lot-ahead.onrender.com/try (no sign-up; your own five-lot test show for 3 hours).
  It runs on free hosting, so after a quiet spell the first page can take a while to wake up.
- **Video (2:20):** https://youtu.be/s4lGVG496bk
- **Devpost:** https://devpost.com/software/lot-ahead
- **Every claim on the Devpost page, with the file or test behind it:** [CLAIMS.md](CLAIMS.md)

**Two minutes:** open the viewer at phone size, heart a lot, tap "See it on a model" (no photo needed), heart two
more, open "Got a jacket that fits you?", type 21, 25, 24 and tap Compare. Every card gets a fit tag. Open the
seller console from the /try page (another tab, same browser) to see who hearted what. Add your own photo and the
previews come from the live Clothsy API; past the demo's 40-start cap the screens say so.

| Criterion (contest rules) | Where to look |
|---|---|
| Stage 1: fits the theme, uses the Clothsy try-on API | `lotahead/clothsy.py` (`POST /images`, `POST /tryons` with `consent: true` and an Idempotency-Key, `GET /tryons/{id}`); video 0:43–0:53 |
| Technological Implementation | `lotahead/scheduler.py` (12 starts in any 60 s, one key per heart so a retry never charges twice, credit ledger, `Retry-After`); `CachedClient` and `CreditCap` in `lotahead/clothsy.py`; 128 unit tests; benches in [BENCH.md](BENCH.md) |
| Design | /try: viewer at phone size plus the seller console; video 0:26–1:59 (viewer, seller check, live show) |
| Potential Impact | the problem: sizes on live clothing shows, where returns are rare (video 0:00–0:18); what is and isn't proven yet: "Status" below |
| Quality of the Idea | render before the lot goes up, plus her own jacket as the ruler: fit tags in `web/fit.js`, video 1:06–1:15 |
| Try-on result: latency and accuracy (overview page) | [Latency and accuracy](#latency-and-accuracy) below, raw numbers in `bench/render_times.csv` |

## Run it

    pip install -r requirements.txt     # one dependency: cryptography (Web Push)
    python3 -m unittest                 # 128 tests, fake API and fake time
    python3 -m bench.bench              # 120 adversarial runs, 8 classes (see bench/RESULTS.md, BENCH.md)
    SELLER_TOKEN=pick-one python3 -m lotahead.server shows/demo.json 8080

Open `http://localhost:8080/` (viewer) and `http://localhost:8080/seller#t=pick-one` (seller).
`GET /health` answers `{"ok": true}` without touching the try-on API, for uptime checks.

Public test mode: `LA_POOL=1` gives every visitor a fresh copy of the show at `/try` (own seller token, 3 h),
so one tester pressing End show never ends it for another. Real try-on starts are capped three ways: `LA_SHOW_STARTS=3`
per test show, `LA_CREDIT_CAP=40` across all test shows since the last restart, and `LA_CREDIT_FLOOR` on the account's
real balance (`GET /account`, read at most once a minute). Past any of them a start gets the API's own "insufficient
credits" answer and the screens say so. Only the shared sample model's renders are cached on disk; a viewer's own
render stays in memory and is wiped at End show. The demo show file starts with lot 3 hidden (see below). `render.yaml`
deploys exactly this.
Without `CLOTHSY_API_KEY` the server runs on a fake API and says "demo" on every screen.
With the key set, it calls the Clothsy API from the server; the key never reaches the browser.
If the Clothsy API is down, the sample model's previews still come from disk, and a viewer's own card says the service
isn't answering and that no credit was used (`tests/test_outage.py`).
Python 3.9+, standard library only.

## Latency and accuracy

**Latency, measured.** Eleven live try-ons, all from `bench/render_times.csv`:

| How it was timed | Runs | Range | Median |
|---|---|---|---|
| API: `POST /tryons` sent → `success` seen by a 3 s poll (10 Dec) | 9 | 19.7–53.3 s | 39.5 s |
| In the page: photo chosen → her preview visible on the card (film run, 13 Dec) | 2 | 28.2 s and 55.0 s | — |

So a render takes about 20 to 55 seconds. The first four API runs, on the first afternoon, were the slowest
(46–53 s); the five after them took 19.7–39.5 s. Eleven runs is a small sample, so read it as a range, not a
distribution. That range is why the scheduler starts renders before the show instead of when the lot goes up.
All eleven ended in `success`; none was rejected or failed.

**Accuracy: the person is kept, measured.** `python3 -m bench.accuracy` compares the sample model's photo with
her five live renders in the demo show, pixel to pixel (SSIM, `bench/accuracy.csv`):

| Region | Five renders | Same photo re-saved as JPEG q60 |
|---|---|---|
| Head and hair: a fixed box, top 20 % × middle 40 % of the frame | 0.965–0.972 | 0.961 |
| Background (side strips) | 0.984–0.987 | 0.985 |

So the try-on changes her head and the room about as much as JPEG compression does. That is pixel similarity in a
fixed box, not a face-identity score, and five renders of one model is a small set.

**Garment, checked by eye.** I compared each of the five renders with the seller's photo. Three are right (blazer,
bomber, shearling; the blazer's herringbone comes out flatter). Two aren't: the denim jacket came with the skirt from the mannequin photo, and the sweater swapped
her jeans for tan trousers. Both come from the input photo. The demo show ships with the denim hidden
(`"held": ["lot3"]` in `shows/demo.json`), so viewers get its real photo; the seller can unhide it to see why.
All five side by side, with the measured numbers and the verdicts (`bench/garment_check.csv`), from
`python3 -m bench.accuracy --sheet`, no API call:

![Five demo renders: real photo, Clothsy render, person similarity, garment verdict](bench/accuracy_sheet.jpg)

**Garment colour, texture and shape: no automatic score.** I tried a colour measure (the garment photo's palette against the
render's torso, CIEDE2000). On 2 of 5 pieces it scored her own clothes, before any try-on, about as close as the
render, so it could not tell a right colour from a wrong one, and I left it out. What the product does about
garment accuracy instead:

- Before going live the seller sees every piece on a test model and hides any render that looks wrong; viewers
  then get the real photo only (`Show.hold_lot`, `python3 -m bench.bench_hold`: a hidden render never reaches a viewer).
- Misses I saw in the live runs: on the denim jacket the model also got the skirt from the garment photo, and on
  the knit sweater the render swapped the model's jeans for tan trousers. A garment photo cut above the hem gave
  an invented knee-length coat, so the demo now uses a photo of the whole piece.
- Fit doesn't come from the image. The fit tag is arithmetic on two tape measurements, the seller's and the one
  from her own jacket (`web/fit.js`). A chest tighter than hers outranks any length or sleeve difference, because
  that's the one she can't wear; the rest are weighed by how much they change the fit, each with its own tolerance
  (half an inch across the chest, an inch on length). All within tolerance reads "Fits like yours". It is as good
  as the tapes.
- Every preview says "AI preview", and a saved image carries it in the pixels.

## How it works

- `lotahead/scheduler.py`: the pre-show queue. 12 starts in any 60 s window, the current and next lot first,
  retries reuse one Idempotency-Key per heart (show-lot-viewer) so a retry never charges twice, a credit ledger
  stops starts before the show's budget is spent, every state change is logged with a time.
- `lotahead/server.py`: JSON API for the viewer page and the seller console. Photo type and size are checked
  before upload. "See it on a model" renders each lot once and shares it with every viewer who picks it.
  "End show" wipes viewer photos from the server's memory. On Clothsy's side an image id stops working after 24 h and the file is deleted within 35 days; the API has no delete call.
- `web/`: the viewer page and the seller console.

What a viewer gets: her preview next to the seller's real photo at the same size, the tape measurements, and,
if she measured a piece she owns that fits, the difference on every lot ("+0.5 in vs yours"; kept on her phone only).
A saved or shared preview carries "AI preview" in the pixels. She can delete her photo at any time.

What the seller gets: a line-up link to post before going live, a running order that shows who hearted what and who
said "I'm in", and after "End show" a recap: share of previews ready before each lot went up, the strongest piece,
pieces that were hearted but never shown (bring them back next time), and credits used.

Status: core, bench, server and the web layer run on the fake API; the demo show uses five Wikimedia Commons photos
(`shows/demo/CREDITS.md`). The public demo (render.yaml) calls the live Clothsy API, capped at 3 real starts per test show and 40 in all.
So far it has run only in my test shows and the film's stand-in stream, not in a real seller's show.
