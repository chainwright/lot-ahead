# Lot Ahead

See yourself in tonight's pieces before the seller holds them up.

A companion page for live clothing sellers (Whatnot-style shows) built on the Clothsy try-on API.
Viewers heart up to three lots before the show and add one photo; previews render ahead of time
under the API limit, so when the seller holds a piece up, each viewer already sees herself in it,
next to the seller's real photo and tape measurements.

Status: core scheduler (pre-show queue, 12 starts/min window, idempotent retries, credit ledger,
state log) with tests on a fake API. Web app and live API run come next.

    python3 -m unittest
