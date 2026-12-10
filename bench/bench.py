"""Adversarial bench for the pre-show scheduler (fake API, fake time).

Each seed builds one hostile show: rate-limit bursts, START_FAILED, rejected garments,
rejected renders, double taps, unhearts, skipped and reordered lots, late hearts during the
show, a small credit budget, polls that never finish. After the show it checks invariants
a viewer or the seller would notice if they broke. Output: class -> pass/fail table.

    python3 -m bench.bench [n_seeds]
"""
from __future__ import annotations

import random
import sys

from lotahead.clothsy import FakeClothsy
from lotahead.scheduler import Scheduler, STARTS_PER_WINDOW, WINDOW_S, POLL_DEADLINE_S


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


CLASSES = ["rate_limit_burst", "start_failed", "garment_rejected", "render_failed", "double_tap",
           "unheart", "skip_lot", "reorder", "late_hearts", "small_budget", "stuck_render", "in_early", "mixed"]


def scenario(seed: int):
    rnd = random.Random(seed)
    cls = CLASSES[seed % len(CLASSES)]
    clock = Clock()
    n_lots = rnd.randint(4, 12)
    lots = [f"L{i}" for i in range(1, n_lots + 1)]
    viewers = [f"v{i}" for i in range(rnd.randint(3, 60))]
    fake = FakeClothsy(clock=clock, credits=1000, render_s=rnd.uniform(15, 30))
    budget = None
    if cls in ("small_budget", "mixed"):
        budget = rnd.randint(5, 40)
    s = Scheduler(fake, clock, "S", lots, budget=budget)
    if cls in ("render_failed", "mixed"):
        s.check = lambda j, r=rnd.random(): (hash(j.idem) % 5 != 0, "face changed")
    hearts = []
    for v in viewers:
        for l in rnd.sample(lots, k=min(3, len(lots), rnd.randint(1, 3))):
            idem = f"S-{l}-{v}"
            if cls in ("rate_limit_burst", "mixed") and rnd.random() < 0.3:
                fake.script[idem] = [429] * rnd.randint(1, 3) + [202]
            if cls in ("start_failed", "mixed") and rnd.random() < 0.3:
                fake.script[idem] = [502] * rnd.randint(1, 3) + (["ghost502"] if rnd.random() < 0.5 else []) + [202]
            if cls in ("garment_rejected", "mixed") and rnd.random() < 0.15:
                fake.script[idem] = [422]
            if cls in ("render_failed", "mixed") and rnd.random() < 0.15:
                fake.fail_render.add(idem)
            if cls in ("stuck_render", "mixed") and rnd.random() < 0.1:
                fake.fail_render.discard(idem)
            hearts.append((l, v))
    if cls == "stuck_render":
        fake.render_s = POLL_DEADLINE_S + 100            # renders never finish in time
    rnd.shuffle(hearts)
    dropped_at = {}
    pre = hearts if cls != "late_hearts" else hearts[: len(hearts) // 2]
    late = [] if cls != "late_hearts" else hearts[len(hearts) // 2:]
    for l, v in pre:
        try:
            s.heart(l, v, f"{v}.jpg", f"{l}.jpg")
            if cls in ("double_tap", "mixed") and rnd.random() < 0.3:
                s.heart(l, v, f"{v}.jpg", f"{l}.jpg")
        except ValueError:
            pass
        clock.t += rnd.uniform(0, 3)
        s.tick()
        if cls in ("unheart", "mixed") and rnd.random() < 0.1:
            s.unheart(l, v)
            dropped_at[f"S-{l}-{v}"] = clock.t
    # pre-show time
    for _ in range(rnd.randint(0, 900)):
        s.tick(); clock.t += 1
    # the show
    order = list(lots)
    if cls in ("reorder", "mixed"):
        rnd.shuffle(order)
        s.reorder(order)
    for i, l in enumerate(order):
        if cls in ("skip_lot", "mixed") and rnd.random() < 0.2 and l not in s.lot_opened:
            s.skip_lot(l)
            dropped_at.update({k: clock.t for k, j in s.jobs.items() if j.lot == l and j.state == "dropped"})
            continue
        s.open_lot(l)
        if cls in ("in_early", "mixed"):               # viewers tap I'm in before their preview is done
            for j in list(s.jobs.values()):
                if j.lot == l and rnd.random() < 0.6:
                    s.tap_in(l, j.viewer)
        for lv in late[i::len(order)] if late else []:
            try:
                s.heart(lv[0], lv[1], f"{lv[1]}.jpg", f"{lv[0]}.jpg")
            except ValueError:
                pass
        for _ in range(rnd.randint(20, 120)):
            s.tick(); clock.t += 1
    for _ in range(400):
        s.tick(); clock.t += 1
    return cls, s, fake, dropped_at


def check(s, fake, dropped_at):
    bad = []
    ts = [t for t, _ in fake.starts]
    # attempts include rejected starts; the window is enforced on our side for every attempt
    for i in range(len(ts)):
        if sum(1 for x in ts if ts[i] <= x < ts[i] + WINDOW_S) > STARTS_PER_WINDOW:
            bad.append("window exceeded"); break
    triples = ["-".join(i.split("-")[:3]) for _, i in fake.starts]   # show-lot-viewer
    if len(triples) != len(set(triples)):
        bad.append("one heart rendered twice")
    for idem, t in dropped_at.items():
        if any(i == idem and st > t for st, i in fake.starts):
            bad.append(f"dropped job started later {idem}"); break
    charged = 1000 - fake.credits                      # failed renders are refunded, only success charges
    if s.budget is not None and charged > s.budget:
        bad.append(f"budget overspent {charged}>{s.budget}")
    for j in s.jobs.values():
        if j.state == "started":
            bad.append(f"stuck in started {j.idem}"); break
        if j.state in ("held", "failed", "rejected", "timed_out"):
            v = [x for x in s.viewer_view(j.viewer) if x["lot"] == j.lot][0]
            if not v["message"]:
                bad.append(f"no viewer message for {j.state} ({j.reason})"); break
        terminal = ("check_passed", "held", "failed", "rejected", "timed_out", "dropped")
        if j.state not in terminal and not (j.state == "queued" and s.credits_stopped):
            bad.append(f"never finished ({j.state}) {j.idem}"); break
        if j.state == "check_passed" and not j.result_url:
            bad.append("ready without image"); break
    return bad


def main(n=260):
    table = {c: [0, 0] for c in CLASSES}
    fails = []
    for seed in range(n):
        cls, s, fake, dropped = scenario(seed)
        bad = check(s, fake, dropped)
        table[cls][0 if not bad else 1] += 1
        if bad:
            fails.append((seed, cls, bad[:2]))
    print("| class | pass | fail |\n|---|---|---|")
    for c, (p, f) in table.items():
        print(f"| {c} | {p} | {f} |")
    print(f"total {n}, failed {len(fails)}")
    for f in fails[:15]:
        print("FAIL", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 260))
