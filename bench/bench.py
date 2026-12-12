"""Break-it bench for the Lot Ahead show server: 120 generated adversarial runs, 8 classes, a fresh show per case.

Each case is a seeded random sequence of viewer and seller actions against the real `Show` (fake try-on API, fake
clock). After every step the bench checks invariants that must hold whatever the order of events:

  I1  no viewer has more than 3 own hearts
  I2  a held lot has no bells on it
  I3  the lot on stage is never a skipped lot that was skipped before it went up
  I4  "stream_ahead" is None, or names a lot later than the one on stage, reported by >= 2 viewers
  I5  no (viewer, lot) ping is sent twice; a ping says "try-on is ready" only if her try-on was ready
  I6  after End: no photos, previews, push subscriptions or stream reports are left; later actions change nothing
  I7  after Forget: the viewer is gone from bells, names, push subscriptions and stream reports
  I8  console(), view(v) and the recap never raise
  H   (HTTP class) malformed input never produces a 5xx

Usage: python3 bench/bench.py            (prints the class table, exit 1 on any failure)
"""
from __future__ import annotations

import json
import random
import sys
import threading
import traceback
import urllib.request
from collections import Counter, defaultdict
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lotahead.clothsy import FakeClothsy                    # noqa: E402
from lotahead.server import Show, make_handler, SAMPLE_PERSON, SAMPLE_VIEWER  # noqa: E402

SPEC = json.loads((ROOT / "shows" / "demo.json").read_text())
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc",
       "keys": {"p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                "auth": "BTBZMqHH6r4Tts7J_aSIgg"}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Case:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.c = Clock()
        self.s = Show(dict(SPEC), FakeClothsy(clock=self.c, credits=1000), clock=self.c, demo=True)
        self.s.prepare()
        self.sent = []                      # (viewer, lot, payload, ready_at_send)
        s = self.s

        def fake_send(vap, sub, payload):
            return 201
        s.push_send = fake_send

        def send_now(pings):
            for viewer, sub, payload in pings:
                lot = payload["url"].split("lot=")[-1]
                pv = SAMPLE_VIEWER if s.person_ids.get(viewer) == SAMPLE_PERSON else viewer   # same key rule as the server
                j = s.sched.jobs.get(f"{s.id}-{lot}-{pv}")
                ready = bool(j and j.state in ("check_passed", "shown") and j.result_url) and lot not in s.held_lots
                self.sent.append((viewer, lot, payload, ready))
        s._send_pings = send_now
        self.viewers = [f"v{i}" for i in range(self.rng.randint(2, 6))]
        self.lots = list(s.lots)
        self.skipped_before_up = set()
        self.ended = False
        self.forgotten = set()
        # a realistic pre-show: most viewers have a photo (some the shared model), 1-3 hearts, and time to render
        for v in self.viewers:
            if self.rng.random() < 0.85:
                (s.use_sample(v) if self.rng.random() < 0.2 else s.set_photo(v, JPEG))
                for lot in self.rng.sample(self.lots, self.rng.randint(1, 3)):
                    s.heart(v, lot)
        self.tick(90)
        for v in self.viewers:                     # half of them ring a bell on a ready piece, a third turn pings on
            mine = [l["id"] for l in s.view(v)["lots"] if (l.get("mine") or {}).get("preview")]
            if mine and self.rng.random() < 0.6:
                s.callme(v, self.rng.choice(mine), True)
            if self.rng.random() < 0.4:
                s.push_subscribe(v, dict(SUB, endpoint=SUB["endpoint"] + v))

    # ---- actions -------------------------------------------------------------------------------------------------
    def tick(self, n=None):
        for _ in range(n or self.rng.randint(1, 30)):
            self.s.tick(); self.c.t += 1

    def any_viewer(self):
        return self.rng.choice(self.viewers)

    def any_lot(self):
        return self.rng.choice(self.lots + ["nope", "lot99"])

    def act(self, kind):
        s, v, lot = self.s, self.any_viewer(), self.any_lot()
        if kind == "photo": s.set_photo(v, JPEG)
        elif kind == "sample": s.use_sample(v)
        elif kind == "heart": s.heart(v, lot)
        elif kind == "unheart": s.unheart(v, lot)
        elif kind == "bell":                       # mostly on her own pieces that have a preview, so bells really land
            mine = [l["id"] for l in s.view(v)["lots"] if (l.get("mine") or {}).get("preview")]
            s.callme(v, self.rng.choice(mine) if mine and self.rng.random() < 0.85 else lot, self.rng.random() < 0.85)
        elif kind == "name":
            with s.lock: s.handles[v] = "@" + v
        elif kind == "in": s.tap_in(v, lot)
        elif kind == "out": s.tap_out(v, lot)
        elif kind == "hold": s.hold_lot(lot, self.rng.random() < 0.7) if lot in s.lots else None
        elif kind == "push": s.push_subscribe(v, dict(SUB, endpoint=SUB["endpoint"] + v), self.rng.random() < 0.85)
        elif kind == "report": s.report_stream_lot(v, lot)
        elif kind == "next":
            s.next_lot()
        elif kind == "skip":
            if lot in s.lots:
                with s.lock:
                    if s.sched.current_lot != lot and lot not in s.sched.lot_opened:
                        self.skipped_before_up.add(lot)
                    s.sched.skip_lot(lot)
        elif kind == "unskip":
            if lot in s.lots:
                with s.lock:
                    s.sched.unskip(lot); self.skipped_before_up.discard(lot)
        elif kind == "reorder":
            order = list(s.lots); self.rng.shuffle(order)
            with s.lock: s.sched.reorder(order)
        elif kind == "forget":
            s.forget(v); self.check_forgotten(v)
        elif kind == "end":
            s.end(); self.ended = True
        elif kind == "tick": self.tick(self.rng.randint(20, 90))
        elif kind == "bounce":                     # seller moves the next lot one place later, then back: it is "next" twice
            with s.lock:
                o = list(s.sched.order); i = s.sched.current_idx + 1
                if 0 <= i < len(o) - 1:
                    o[i], o[i + 1] = o[i + 1], o[i]; s.sched.reorder(o)
        elif kind == "addlot":
            s.add_lot({"title": "Bench piece", "price": "$10", "size": "M", "pit": "20", "length": "25", "sleeve": "24"}, JPEG)
            self.lots = list(s.lots)
        elif kind == "removelot":
            added = [l for l in s.lots if l not in SPEC.get("lots", {}) and not str(l).startswith("lot")] or list(s.lots)
            s.remove_lot(self.rng.choice(added)); self.lots = list(s.lots)

    # ---- invariants ----------------------------------------------------------------------------------------------
    def check(self):
        s, bad = self.s, []
        con = s.console()                                                    # I8
        for v in self.viewers:
            vw = s.view(v)                                                   # I8
            if vw["viewer"]["hearts"] > 3:
                bad.append(f"I1 {v} has {vw['viewer']['hearts']} hearts")
        with s.lock:
            for lot in s.held_lots:
                if any(x == "want" for x in s.reactions.get(lot, {}).values()):
                    bad.append(f"I2 bell on held {lot}")
            cur = s.sched.current_lot
            if cur and cur in self.skipped_before_up and cur in s.sched.skipped:
                bad.append(f"I3 skipped {cur} on stage")
        a = con["show"].get("stream_ahead")
        if a:
            order = s.sched.order
            if a["n"] < 2 or not cur or order.index(a["lot"]) <= order.index(cur):
                bad.append(f"I4 stream_ahead {a} with current {cur}")
        pairs = Counter((v, l) for v, l, _, _ in self.sent)
        for p, n in pairs.items():
            if n > 1:
                bad.append(f"I5 ping {p} sent {n} times")
        for v, l, payload, ready in self.sent:
            if ("try-on is ready" in payload["body"]) and not ready:
                bad.append(f"I5 'ready' ping for {v}/{l} that was not ready")
        if self.ended:
            with s.lock:
                left = [n for n, x in (("photos", s.person_ids), ("previews", s.preview_cache), ("push", s.push_subs),
                                        ("reports", s.stream_reports)) if x]
            if left:
                bad.append(f"I6 left after End: {left}")
        return bad

    def check_forgotten(self, v):
        s = self.s
        with s.lock:
            where = [n for n, hit in (("bells", any(v in r for r in s.reactions.values())), ("name", v in s.handles),
                                      ("push", v in s.push_subs), ("reports", v in s.stream_reports)) if hit]
        if where:
            raise AssertionError(f"I7 {v} still in {where} after Forget")


# class -> weighted action mix
MIX = {
    "A hearts churn":        {"photo": 3, "sample": 1, "heart": 8, "unheart": 4, "tick": 3, "next": 1},
    "B bells and holds":     {"photo": 3, "heart": 5, "bell": 8, "name": 2, "hold": 3, "tick": 4, "next": 1},
    "C skip/reorder/next":   {"photo": 2, "heart": 4, "bell": 2, "skip": 4, "unskip": 2, "reorder": 2, "next": 5, "tick": 2},
    "D pings":               {"photo": 3, "heart": 5, "bell": 6, "push": 4, "next": 3, "bounce": 3, "hold": 1, "tick": 4},
    "E stream reports":      {"photo": 2, "heart": 3, "report": 8, "next": 3, "tick": 4, "skip": 1},
    "F forget/end":          {"photo": 3, "heart": 4, "bell": 3, "push": 2, "report": 2, "forget": 3, "next": 2, "end": 1, "tick": 2},
    "G live add/remove":     {"photo": 2, "heart": 4, "addlot": 3, "removelot": 2, "next": 3, "skip": 1, "tick": 3},
}


def run_case(cls, seed, steps=60):
    case = Case(seed)
    kinds, weights = zip(*MIX[cls].items())
    for step in range(steps):
        k = case.rng.choices(kinds, weights)[0]
        try:
            case.act(k)
            bad = case.check()
        except AssertionError as e:
            return f"step {step} {k}: {e}"
        except Exception:
            return f"step {step} {k}: crash {traceback.format_exc(limit=2).splitlines()[-1]}"
        if bad:
            return f"step {step} {k}: {bad[0]}"
    try:                                                               # end every case: the wipe must hold too
        case.s.end(); case.ended = True
        bad = case.check()
        if bad:
            return f"final end: {bad[0]}"
        case.s.recap() if hasattr(case.s, "recap") else case.s.console()
    except Exception:
        return f"final: crash {traceback.format_exc(limit=2).splitlines()[-1]}"
    return None


def http_fuzz(seed):
    """Class H: malformed requests to a live handler never answer 5xx."""
    rng = random.Random(seed)
    c = Clock()
    show = Show(dict(SPEC), FakeClothsy(clock=c, credits=1000), clock=c, demo=True); show.prepare()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(show, seller_token="tok"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    paths = ["/api/heart", "/api/callme", "/api/stream_lot", "/api/handle", "/api/push", "/api/react", "/api/look",
             "/api/pick", "/api/photo", "/api/next", "/api/skip", "/api/reorder", "/api/hold", "/api/texture"]
    bodies = [b"", b"{", b"null", b"[]", b'{"lot": 5}', b'{"lot": "../etc"}', b'{"lot": "lot1", "on": "yes"}',
              b'{"handle": "a b<script>"}', b'{"order": ["lot1"]}', b'{"sub": {"endpoint": "http://127.0.0.1:1/x"}}',
              json.dumps({"lot": "x" * 5000}).encode(), b"\xff\xfe\x00", b'{"lot": "lot2", "on": true}']
    cookie = rng.choice(["", "la_v=v0123456789abcdef", "la_v=../../x", "la_v=" + "v" * 400])
    try:
        for _ in range(25):
            path, body = rng.choice(paths), rng.choice(bodies)
            hdr = {"Content-Type": "application/json", "Cookie": cookie}
            if rng.random() < 0.3:
                hdr["X-Seller-Token"] = rng.choice(["tok", "nope"])
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST", headers=hdr)
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    code = r.status
            except urllib.error.HTTPError as e:
                code = e.code
            if code >= 500:
                return f"{path} {body[:40]!r} -> {code}"
        return None
    finally:
        srv.shutdown()


def main():
    rows, fails = [], []
    for cls in MIX:
        res = [run_case(cls, 1000 * (i + 1) + sum(map(ord, cls)) % 997) for i in range(15)]
        f = [r for r in res if r]
        rows.append((cls, len(res) - len(f), len(res))); fails += [(cls, r) for r in f]
    res = [http_fuzz(i) for i in range(15)]
    f = [r for r in res if r]
    rows.append(("H http input fuzz", len(res) - len(f), len(res))); fails += [("H", r) for r in f]
    total = sum(n for _, _, n in rows); ok = sum(p for _, p, _ in rows)
    print("| class | pass | cases |\n|---|---|---|")
    for cls, p, n in rows:
        print(f"| {cls} | {p} | {n} |")
    print(f"| **total** | **{ok}** | **{total}** |")
    for cls, r in fails[:20]:
        print(f"FAIL {cls}: {r}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
