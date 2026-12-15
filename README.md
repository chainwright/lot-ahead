# Lot Ahead

See yourself in tonight's pieces before the seller holds them up.

A companion page for live clothing sellers (shows streamed on live-shopping apps) built on the Clothsy try-on API.
Viewers heart up to three lots before the show and add one photo; previews render ahead of time
under the API limit, so when the seller holds a piece up, each viewer already sees herself in it,
next to the seller's real photo and tape measurements.

## Run it

    pip install -r requirements.txt     # one dependency: cryptography (Web Push)
    python3 -m unittest                 # 109 tests, fake API and fake time
    python3 -m bench.bench              # 120 adversarial runs, 8 classes (see bench/RESULTS.md, BENCH.md)
    SELLER_TOKEN=pick-one python3 -m lotahead.server shows/demo.json 8080

Open `http://localhost:8080/` (viewer) and `http://localhost:8080/seller#t=pick-one` (seller).

Public test mode: `LA_POOL=1` gives every visitor a fresh copy of the show at `/try` (own seller token, 3 h),
so one tester pressing End show never ends it for another. `LA_CREDIT_CAP=40` caps real try-on starts across all
test shows; past it a start gets the API's own "insufficient credits" answer and the screens say so. `render.yaml`
deploys exactly this.
Without `CLOTHSY_API_KEY` the server runs on a fake API and says "demo" on every screen.
With the key set, it calls the Clothsy API from the server; the key never reaches the browser.
Python 3.9+, standard library only.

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
(`shows/demo/CREDITS.md`). The public demo (render.yaml) calls the live Clothsy API, capped at 40 real starts.
