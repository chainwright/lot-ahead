"""Adversarial bench for the seller's "hold this lot's previews" control (Show level, fake API, fake time).

Each seed: 3-40 viewers heart, unheart and re-heart at random; the seller holds and releases random lots
before and during the show, while renders are queued, running or finished. Invariants a viewer or the
seller would notice if they broke:
  A  a held lot never shows a preview (page data or preview bytes) to any viewer
  B  no render starts for a lot while it is held
  C  every held card carries a sentence, never a blank
  D  a viewer never holds more than 3 hearts, and unhearting a held lot frees the heart
  E  releasing a lot lets new hearts through again

    python3 -m bench.bench_hold [n_seeds]
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

from lotahead.clothsy import FakeClothsy
from lotahead.server import Show

SPEC = json.loads((Path(__file__).resolve().parent.parent / "shows" / "demo.json").read_text())
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
CLASSES = ["hold_before_hearts", "hold_while_queued", "hold_after_ready", "hold_release_flap", "hold_during_show", "react_flap"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def scenario(seed):
    rnd = random.Random(seed)
    cls = CLASSES[seed % len(CLASSES)]
    c = Clock()
    f = FakeClothsy(clock=c, credits=5000, render_s=rnd.uniform(15, 45))
    s = Show(SPEC, f, clock=c, demo=False)
    s.prepare()
    lots = list(s.lots)
    viewers = [f"v{seed}x{i:03d}" for i in range(rnd.randint(3, 40))]
    for v in viewers:
        s.set_photo(v, JPEG)
    bad, held_since = [], {}

    def hold(lot, on):
        s.hold_lot(lot, on)
        if on:
            held_since.setdefault(lot, c.t)
        else:
            held_since.pop(lot, None)

    def tick(n):
        for _ in range(n):
            s.tick(); c.t += 1
            starts_now = [(t, i) for t, i in f.starts if t == c.t - 1]
            for _, idem in starts_now:
                parts = idem.split("-")
                lot = parts[1] if len(parts) > 2 else None
                if lot in held_since and not idem.endswith("-sample"):
                    bad.append(f"B start while held {idem}")

    def hearts_round():
        for v in rnd.sample(viewers, k=max(1, len(viewers) // 2)):
            for lot in rnd.sample(lots, k=rnd.randint(1, 4)):
                code, obj = s.heart(v, lot)
                if lot in held_since and code == 200:
                    bad.append(f"E/B heart accepted on held {lot}")
                if lot in held_since and code == 409 and not obj.get("message"):
                    bad.append("C refusal without sentence")
            if rnd.random() < 0.3:
                s.unheart(v, rnd.choice(lots))

    if cls == "hold_before_hearts":
        hold(rnd.choice(lots), True)
    hearts_round()
    tick(rnd.randint(1, 8))
    if cls == "hold_while_queued":
        hold(rnd.choice(lots), True)
    tick(rnd.randint(30, 90))
    if cls == "hold_after_ready":
        hold(rnd.choice(lots), True)
    if cls == "hold_release_flap":
        for _ in range(rnd.randint(2, 6)):
            lot = rnd.choice(lots)
            hold(lot, lot not in held_since)
            hearts_round(); tick(rnd.randint(1, 20))
    hearts_round()
    tick(rnd.randint(10, 60))
    if cls == "react_flap":                       # viewers say "Still want it" / "Not on me", some twice, some on held lots
        for _ in range(rnd.randint(10, 80)):
            v, lot = rnd.choice(viewers), rnd.choice(lots)
            if rnd.random() < 0.15:
                hold(lot, True)
            before = [l for l in s.view(v)["lots"] if l["id"] == lot][0]["mine"]
            want = rnd.random() < 0.6
            code, obj = s.react(v, lot, want)
            if code == 200 and not (before and before.get("preview")):
                bad.append("R reaction accepted without a preview")
            if code == 200 and not want:
                after = [l for l in s.view(v)["lots"] if l["id"] == lot][0]["mine"]
                if after:
                    bad.append(f"R 'Not on me' left the heart on {lot}")
            if code != 200 and not obj.get("message"):
                bad.append("C refusal without sentence")
        for row in s.console()["rows"]:
            n = len(s.reactions.get(row["lot"], {}))
            if row["want"] + row["not_on_me"] != n:
                bad.append("R counts disagree")
    for i in range(len(lots)):
        s.next_lot()
        if cls == "hold_during_show" and rnd.random() < 0.4:
            hold(rnd.choice(lots), True)
        hearts_round()
        tick(rnd.randint(5, 40))

    for v in viewers:
        page = s.view(v)
        n = 0
        for l in page["lots"]:
            m = l["mine"]
            if not m:
                continue
            n += 1
            if l["id"] in held_since:
                if m["preview"] or s.preview_bytes(v, l["id"]):
                    bad.append(f"A preview shown on held {l['id']}")
                if not m.get("message"):
                    bad.append("C held card without sentence")
                s.unheart(v, l["id"])
                after = [x for x in s.view(v)["lots"] if x["id"] == l["id"]][0]["mine"]
                if after and not after.get("in"):
                    bad.append(f"D heart not freed on held {l['id']}")
        if n > 3:
            bad.append(f"D {n} hearts")
    for lot in list(held_since):
        hold(lot, False)
        v = viewers[0]
        s.forget(v); s.set_photo(v, JPEG)
        if s.heart(v, lot)[0] != 200 and not s.ended:
            code, obj = s.heart(v, lot)
            if "held" in (obj.get("message") or ""):
                bad.append(f"E release did not let hearts through {lot}")
    return cls, bad


def main(n=100):
    table = {c: [0, 0] for c in CLASSES}
    fails = []
    for seed in range(n):
        cls, bad = scenario(seed)
        table[cls][0 if not bad else 1] += 1
        if bad:
            fails.append((seed, cls, bad[:2]))
    print("| class | pass | fail |\n|---|---|---|")
    for k, (p, f) in table.items():
        print(f"| {k} | {p} | {f} |")
    print(f"total {n}, failed {len(fails)}")
    for x in fails[:15]:
        print("FAIL", x)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
