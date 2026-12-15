"""Adversarial bench for the r15-r17 additions (Show level, fake API, fake time): the star (first choice),
"Wear it with" looks, and pieces the seller adds from her phone.

Each seed is one hostile show. Invariants a viewer or the seller would notice if they broke:
  star   S1 at most one star per viewer; S2 a star is always also a want; S3 moving or undoing a star takes its
         want off the old piece; S4 a star only sits on a piece she sees on herself; S5 forget clears it;
         S6 the seller's pick_names match the stars of viewers who gave a name
  looks  L1 at most 2 live looks per viewer; L2 every accepted look is one counted credit (look_starts) and the
         count survives End show; L3 the shared model never gets a look; L4 nothing after End show or forget;
         L5 a look always puts a garment on her own try-on of another piece (person = uploaded try-on)
  bell   B1 a bell only lands on a piece she sees on herself that hasn't gone up; B2 the seller's want_names for a
         lot are exactly the named viewers whose bell is on it; B3 un-hearting or "Not on me" takes the bell off;
         B4 deleting her photo takes every bell off; B5 a bell's Undo keeps the heart; B6 no bell after End show;
         B7 nobody is called for a piece the seller held from previews
  add    A1 a piece added after Start is flagged added_live and joins the end of the line-up (live add, r26); A2 the running order and the lot list agree; A3 every added
         piece has a garment id and a model-check render; A4 a removed piece leaves no photo on disk and no
         live job; A5 bad input never adds a piece

    python3 -m bench.bench_r15 [n_seeds]
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

from lotahead.clothsy import FakeClothsy
from lotahead.server import ROOT, SAMPLE_VIEWER, Show

SPEC = json.loads((Path(__file__).resolve().parent.parent / "shows" / "demo.json").read_text())
JPEG = (ROOT / "shows" / "demo" / "lot5.jpg").read_bytes()
CLASSES = ["star", "looks", "add", "bell"]
LIVE = ("check_passed", "shown", "queued", "started")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def tick(s, c, n):
    for _ in range(n):
        s.tick(); c.t += 1


def mine(s, v, lot):
    return next((l["mine"] for l in s.view(v)["lots"] if l["id"] == lot), None) or {}


def star(seed, rnd, s, c, bad):
    lots = list(s.lots)
    vs = [f"v{seed}s{i:02d}" for i in range(rnd.randint(2, 12))]
    for v in vs:
        s.set_photo(v, JPEG)
        for lot in rnd.sample(lots, 3):
            s.heart(v, lot)
        if rnd.random() < 0.6:
            s.handles[v] = f"@n{v[-5:]}"
    tick(s, c, rnd.randint(0, 70))
    for _ in range(rnd.randint(10, 60)):
        v, lot, op = rnd.choice(vs), rnd.choice(lots), rnd.random()
        before = s.picks.get(v)
        if op < 0.45:
            code, _ = s.pick(v, lot)
            if code == 200 and not (mine(s, v, lot).get("preview")):
                bad.append(f"S4 star on {lot} without her preview")
            if code == 200 and before and before != lot and mine(s, v, before).get("want"):
                bad.append(f"S3 old star {before} kept its want")
        elif op < 0.6:
            s.pick(v, None)
            if before and mine(s, v, before).get("want"):
                bad.append(f"S3 undone star {before} kept its want")
        elif op < 0.75:
            s.react(v, lot, rnd.random() < 0.5)
        elif op < 0.85:
            s.forget(v)
            if v in s.picks:
                bad.append("S5 forget left a star")
            s.set_photo(v, JPEG)
        elif op < 0.95:
            tick(s, c, rnd.randint(1, 20))
        elif s.sched.current_idx < len(s.sched.order) - 1:
            s.next_lot()
        for w in vs:
            stars = [l["id"] for l in s.view(w)["lots"] if (l.get("mine") or {}).get("pick")]
            if len(stars) > 1:
                bad.append(f"S1 {len(stars)} stars")
            for l in stars:
                if not mine(s, w, l).get("want"):
                    bad.append(f"S2 star on {l} is not a want")
        for row in s.console()["rows"]:
            want = sorted(s.handles[w] for w, l in s.picks.items() if l == row["lot"] and w in s.handles)
            if row["pick_names"] != want:
                bad.append(f"S6 pick_names {row['pick_names']} != {want}")


def bell(seed, rnd, s, c, bad):
    lots = list(s.lots)
    vs = [f"v{seed}b{i:02d}" for i in range(rnd.randint(2, 12))]
    for v in vs:
        s.set_photo(v, JPEG)
        for lot in rnd.sample(lots, 3):
            s.heart(v, lot)
        if rnd.random() < 0.7:
            s.handles[v] = f"@n{v[-5:]}"
    tick(s, c, rnd.randint(0, 70))
    for _ in range(rnd.randint(10, 60)):
        v, lot, op = rnd.choice(vs), rnd.choice(lots), rnd.random()
        page = s.view(v); L = next(l for l in page["lots"] if l["id"] == lot)
        if op < 0.4:
            code, _ = s.callme(v, lot, True)
            if code == 200 and not (L.get("mine") or {}).get("preview"):
                bad.append(f"B1 bell on {lot} without her preview")
            if code == 200 and L.get("opened") and page["show"].get("current") != lot:
                bad.append(f"B1 bell on {lot} after it went up")
            if code == 200 and s.ended:
                bad.append("B6 bell after End show")
        elif op < 0.5:
            had = bool(L.get("mine"))
            s.callme(v, lot, False)
            if had and not mine(s, v, lot) and not s.ended:
                bad.append(f"B5 bell Undo dropped the heart on {lot}")
        elif op < 0.6:
            s.unheart(v, lot)
            if not mine(s, v, lot) and s.reactions.get(lot, {}).get(v) == "want":
                bad.append(f"B3 un-heart kept the bell on {lot}")
        elif op < 0.67:
            s.react(v, lot, False)
            if s.reactions.get(lot, {}).get(v) == "want":
                bad.append(f"B3 Not on me kept the bell on {lot}")
        elif op < 0.74:
            s.forget(v)
            if any(rx.get(v) == "want" for rx in s.reactions.values()):
                bad.append("B4 forget left a bell")
            s.set_photo(v, JPEG)
            if rnd.random() < 0.7:
                s.handles[v] = f"@n{v[-5:]}"
            for l2 in rnd.sample(lots, 2):
                s.heart(v, l2)
        elif op < 0.8:
            s.hold_lot(lot, rnd.random() < 0.7)
        elif op < 0.92:
            tick(s, c, rnd.randint(1, 20))
        elif op < 0.99 and s.sched.current_idx < len(s.sched.order) - 1:
            s.next_lot()
        elif op >= 0.99:
            s.end()
        if s.ended:
            break
        for row in s.console()["rows"]:
            exp = sorted(s.handles[w] for w, x in s.reactions.get(row["lot"], {}).items() if x == "want" and w in s.handles)
            if row["want_names"] != exp:
                bad.append(f"B2 want_names {row['want_names']} != {exp}")
            if row["lot"] in s.held_lots and row["want_names"]:
                bad.append(f"B7 {row['lot']} held but calls {row['want_names']}")


def looks(seed, rnd, s, c, bad, f):
    lots = list(s.lots)
    vs = [f"v{seed}l{i:02d}" for i in range(rnd.randint(2, 8))]
    for v in vs:
        s.set_photo(v, JPEG)
        for lot in rnd.sample(lots, 3):
            s.heart(v, lot)
    s.use_sample(f"v{seed}model")
    for lot in lots[:3]:
        s.heart(f"v{seed}model", lot)
    tick(s, c, 70)
    accepted = 0
    for _ in range(rnd.randint(8, 30)):
        v = rnd.choice(vs + [f"v{seed}model"])
        base, top = rnd.sample(lots, 2)
        n_jobs = len(f._jobs)
        code, body = s.combine(v, base, top)
        if v.endswith("model") and code == 200:
            bad.append("L3 the shared model got a look")
        if code == 200 and len(f._jobs) > n_jobs:
            accepted += 1
            job = f._jobs[f"t_{len(f._jobs)}"]
            if not job["person"].startswith(f"img_look-{base}") or job["garment"] != s.garment_ids[top]:
                bad.append("L5 look not rendered on her try-on")
        if rnd.random() < 0.2:
            tick(s, c, rnd.randint(1, 40))
        if rnd.random() < 0.05:
            w = rnd.choice(vs); s.forget(w)
            if any(k[0] == w for k in s.looks):
                bad.append("L4 forget left a look")
        for w in vs:
            live = [k for k, x in s.looks.items() if k[0] == w and x["state"] != "failed"]
            if len(live) > 2:          # the promise on screen ("2 per show"), not the constant under test
                bad.append(f"L1 {len(live)} live looks")
    if s.report()["look_starts"] != accepted:
        bad.append(f"L2 counted {s.report()['look_starts']} looks, accepted {accepted}")
    s.end()
    if s.looks or s.report()["look_starts"] != accepted:
        bad.append("L2/L4 after End show")
    if s.combine(vs[0], lots[0], lots[1])[0] == 200:
        bad.append("L4 look after End show")


def add(seed, rnd, s, c, bad):
    added, made = [], []
    for _ in range(rnd.randint(5, 25)):
        op = rnd.random()
        if op < 0.5:
            fields = {"title": rnd.choice(["Wool coat", "", "Denim vest", "x" * 90]),
                      "price": rnd.choice(["40", "$40", "", "abc"]), "size": rnd.choice(["M", "", "XL"]),
                      "pit": rnd.choice(["21", "", "twenty", "0", "200", "21.5"]),
                      "length": rnd.choice(["30", "", "-3"]), "sleeve": rnd.choice(["25", ""])}
            blob = rnd.choice([JPEG, JPEG, b"not an image", b""])
            started = s.sched.current_idx >= 0
            n = len(s.lots)
            code, body = s.add_lot(fields, blob)
            if code == 200:
                lid = body["lot"]; added.append(lid); made.append(ROOT / s.lots[lid]["photo"])
                if started and not (s.lots[lid].get("added_live") and s.sched.order[-1] == lid):
                    bad.append("A1 piece added live is not flagged or not at the end of the line-up")
                if not fields["title"].strip() or not blob.startswith(b"\xff\xd8"):
                    bad.append("A5 bad input added a piece")
                for v in (fields["pit"], fields["length"]):
                    try:
                        x = float(v) if v else 21
                    except ValueError:
                        bad.append("A5 non-number accepted"); x = 21
                    if not 1 <= x <= 80:
                        bad.append("A5 out-of-range measurement accepted")
                if lid not in s.garment_ids or f"{s.id}-{lid}-{SAMPLE_VIEWER}" not in s.sched.jobs:
                    bad.append("A3 no garment id or model check")
            elif len(s.lots) != n:
                bad.append("A5 refused but the list changed")
        elif op < 0.75 and added:
            lid = rnd.choice(added)
            photo = ROOT / s.lots[lid]["photo"] if lid in s.lots else None
            code, _ = s.remove_lot(lid)
            if code == 200:
                added.remove(lid)
                if photo and photo.is_file():
                    bad.append("A4 photo left on disk")
                j = s.sched.jobs.get(f"{s.id}-{lid}-{SAMPLE_VIEWER}")
                if j and j.state in ("queued", "started"):
                    bad.append("A4 live job for a removed piece")
        elif op < 0.85:
            tick(s, c, rnd.randint(1, 30))
        elif op < 0.9 and s.sched.current_idx < len(s.sched.order) - 1:
            s.next_lot()
        if list(s.lots) != list(s.sched.order) and set(s.lots) != set(s.sched.order):
            bad.append("A2 lots and running order disagree")
    for p in made:
        if p.is_file():
            p.unlink()


def scenario(seed):
    rnd = random.Random(seed)
    cls = CLASSES[seed % len(CLASSES)]
    c = Clock()
    f = FakeClothsy(clock=c, credits=5000, render_s=rnd.uniform(15, 45))
    s = Show(SPEC, f, clock=c, demo=True)
    s.prepare()
    bad: list[str] = []
    if cls == "star":
        star(seed, rnd, s, c, bad)
    elif cls == "looks":
        looks(seed, rnd, s, c, bad, f)
    elif cls == "bell":
        bell(seed, rnd, s, c, bad)
    else:
        add(seed, rnd, s, c, bad)
    return cls, sorted(set(bad))


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    res: dict[str, list[int]] = {k: [0, 0] for k in CLASSES}
    fails = []
    for seed in range(n):
        cls, bad = scenario(seed)
        res[cls][0 if not bad else 1] += 1
        if bad:
            fails.append((seed, cls, bad[:3]))
    print("| class | pass | fail |\n|---|---|---|")
    for k, (p, q) in res.items():
        print(f"| {k} | {p} | {q} |")
    print(f"total {n}, failed {len(fails)}")
    for x in fails[:8]:
        print("  FAIL", x)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
