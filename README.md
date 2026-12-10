# Lot Ahead

See yourself in tonight's pieces before the seller holds them up.

A companion page for live clothing sellers (Whatnot-style shows) built on the Clothsy try-on API.
Viewers heart up to three lots before the show and add one photo; previews render ahead of time
under the API limit, so when the seller holds a piece up, each viewer already sees herself in it,
next to the seller's real photo and tape measurements.

## Run it

    python3 -m unittest                 # 29 tests, fake API and fake time
    python3 -m bench.bench              # 200 hostile shows, 12 classes (see BENCH.md)
    SELLER_TOKEN=pick-one python3 -m lotahead.server shows/demo.json 8080

Open `http://localhost:8080/` (viewer) and `http://localhost:8080/seller#t=pick-one` (seller).
Without `CLOTHSY_API_KEY` the server runs on a fake API and says "demo" on every screen.
With the key set, it calls the Clothsy API from the server; the key never reaches the browser.
Python 3.9+, standard library only.

## How it works

- `lotahead/scheduler.py`: the pre-show queue. 12 starts in any 60 s window, the current and next lot first,
  retries reuse one Idempotency-Key per heart (show-lot-viewer) so a retry never charges twice, a credit ledger
  stops starts before the show's budget is spent, every state change is logged with a time.
- `lotahead/server.py`: JSON API for the viewer page and the seller console. Photo type and size are checked
  before upload. "See it on a model" renders each lot once and shares it with every viewer who picks it.
  "End show" wipes viewer photos from the server's memory; Clothsy deletes its uploads after 24 h.
- `web/`: the viewer page and the seller console.

Status: core, bench, server and a working web layer on the fake API. Final visual design and the live API run come next.
