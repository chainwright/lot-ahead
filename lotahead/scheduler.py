"""Pre-show render queue for Lot Ahead.

Viewers heart lots before (or during) a live show. Every heart becomes one try-on job.
The scheduler starts jobs under the account limit (12 starts in any 60 s window), polls
results every 3 s, and records every state change with a timestamp. That log is the
measurement table: share of hearted previews ready before their lot opens, heart-to-ready
seconds, held by the check.

Order of work (lowest key first):
  lane 0  the current lot and the next one ("next lot first")
  lane 1  everything else, by running-order position, then by heart time
A skipped lot drops its unstarted jobs. Retries reuse the same Idempotency-Key
(show-lot-viewer + hash of both images), so a retry after RATE_LIMITED or START_FAILED never charges twice,
and a reused show id with new photos never replays an old render.
Pure logic: the clock and the client are injected, so tests and the bench run in fake time.
"""
from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass, field

WINDOW_S = 60.0
STARTS_PER_WINDOW = 12
POLL_EVERY_S = 3.0
RETRY_502_S = 10.0
MAX_START_ATTEMPTS = 4
RENDER_EST_S = 50.0             # live probe 10.12: 46-53 s per render
POLL_DEADLINE_S = 180.0          # a render pending longer than this is marked timed_out

# What the viewer or the seller reads for each API outcome. No raw messages in the UI.
ERROR_TEXT = {
    "PERSON_PHOTO_REJECTED": "This photo didn't work. Try one of just you, head to mid-thigh, facing the camera.",
    "IMAGE_REJECTED": "This photo didn't work. Try a clearer, well-lit photo.",
    "GARMENT_REJECTED": "No preview for this piece. Its real photo and measurements are still here.",
    "RATE_LIMITED": "Busy for a moment. Your preview is still in line.",
    "START_FAILED": "Couldn't start this preview. Retrying, no credit used.",
    "INSUFFICIENT_CREDITS": "Previews are paused for this show.",
    "IMAGE_TOO_LARGE": "This photo is too big. Try one under 4 MB.",
    "UNSUPPORTED_IMAGE": "This file isn't a photo we can read. Try a JPEG or PNG.",
    "TIMED_OUT": "This preview took too long. Real photo and measurements are still here.",
    "FAILED": "No preview for this one. Real photo and measurements are still here.",
    "HELD": "No preview for this one: the picture didn't pass our check.",
}
# 25.12: Clothsy answered 503 for days and the card told viewers the piece "couldn't be placed on your photo".
OUTAGE_TEXT = "Clothsy's try-on service isn't answering right now. It isn't your photo, and no credit was used."
OUTAGE_CODES = {"UNAVAILABLE", "START_FAILED", "500", "502", "503", "504"}
FALLBACK_TEXT = "No preview for this one. Real photo and measurements are still here."


@dataclass
class Job:
    show: str
    lot: str
    viewer: str
    person_img: str
    garment_img: str
    hearted_at: float
    state: str = "queued"           # queued started ready check_passed held shown in failed rejected dropped timed_out
    tryon_id: str | None = None
    attempts: int = 0
    not_before: float = 0.0
    last_poll: float = -1e9
    result_url: str | None = None
    reason: str | None = None
    is_in: bool = False             # viewer tapped "I'm in"; a flag, never a state, so a running render still finishes
    log: list = field(default_factory=list)

    @property
    def idem(self) -> str:
        return f"{self.show}-{self.lot}-{self.viewer}"

    @property
    def wire_idem(self) -> str:
        """The Idempotency-Key sent to Clothsy: the job key plus a hash of the two images.
        10.12 live run: the key was show-lot-viewer only, so the shared model ("sample" viewer, same every run)
        replayed jobs from earlier runs: the seller's check showed lot 1 in last run's black bomber on last run's
        model photo. The same would happen to a seller who reuses a show id with new pieces. Retries of one job
        keep the same images, so they still reuse one key and are charged once."""
        h = hashlib.sha1(f"{self.person_img}|{self.garment_img}".encode()).hexdigest()[:10]
        return f"{self.idem}-{h}"

    def mark(self, state: str, t: float, note: str = ""):
        self.state = state
        self.log.append((round(t, 2), state, note))

    def t(self, state: str):
        for ts, s, _ in self.log:
            if s == state:
                return ts
        return None


class Scheduler:
    def __init__(self, client, clock, show: str, running_order: list[str], check=None,
                 credit_floor: int = 0, budget: int | None = None):
        self.client = client
        self.clock = clock
        self.show = show
        self.order = list(running_order)
        self.current_idx = -1                  # -1 = show not started
        self.jobs: dict[str, Job] = {}         # idem -> job
        self.start_times: deque = deque()
        self.paused_until = 0.0
        self.lot_opened: dict[str, float] = {}
        self.skipped: set[str] = set()
        self.check = check or (lambda job: (True, ""))
        self.credit_floor = credit_floor
        self.credits_stopped = False
        self.budget = budget                   # credits this show may spend (ledger, not memory of the API)
        self.stop_reason: str | None = None    # why starts stopped: budget, INSUFFICIENT_CREDITS, INVALID_API_KEY...

    # ---- input from viewers and seller -------------------------------------------------
    def heart(self, lot: str, viewer: str, person_img: str, garment_img: str, max_hearts: int = 3) -> Job:
        if lot not in self.order or lot in self.skipped:
            raise ValueError(f"lot {lot} not in tonight's running order")
        j = Job(self.show, lot, viewer, person_img, garment_img, self.clock())
        old = self.jobs.get(j.idem)
        if old and old.state != "dropped":
            return old                             # double tap: same job
        if old and old.tryon_id:                   # it ran once (and failed): the same key would only replay that
            raise ValueError("no preview possible for this piece tonight")
        hearts = sum(1 for x in self.jobs.values() if x.viewer == viewer and x.state != "dropped")
        if hearts >= max_hearts:
            raise ValueError("up to 3 pieces per viewer")
        if old:                                    # hearted again after an unheart: back in line, same key
            old.person_img, old.hearted_at = person_img, self.clock()
            old.mark("queued", old.hearted_at, "hearted again")
            return old
        j.mark("queued", j.hearted_at)
        self.jobs[j.idem] = j
        return j

    def unheart(self, lot: str, viewer: str):
        j = self.jobs.get(f"{self.show}-{lot}-{viewer}")
        if j and j.state in ("queued", "failed", "rejected", "timed_out"):   # a failed one frees her heart too
            j.mark("dropped", self.clock(), "unhearted")

    def skip_lot(self, lot: str):
        self.skipped.add(lot)
        for j in self.jobs.values():
            if j.lot == lot and j.state == "queued":
                j.mark("dropped", self.clock(), "lot skipped")

    def unskip(self, lot: str):
        """Undo a skip: the lot is back in tonight's order, and hearts it dropped are queued again."""
        if lot not in self.skipped:
            return
        self.skipped.discard(lot)
        for j in self.jobs.values():
            if j.lot == lot and j.state == "dropped" and j.log and j.log[-1][2] == "lot skipped":
                j.mark("queued", self.clock(), "skip undone")

    def reorder(self, running_order: list[str]):
        cur = self.current_lot
        self.order = list(running_order)
        self.current_idx = self.order.index(cur) if cur in self.order else self.current_idx

    def open_lot(self, lot: str):
        """Seller taps Next lot: lot is held up now."""
        self.current_idx = self.order.index(lot)
        self.lot_opened[lot] = self.clock()

    @property
    def current_lot(self):
        return self.order[self.current_idx] if 0 <= self.current_idx < len(self.order) else None

    # ---- the loop ----------------------------------------------------------------------
    def _priority(self, j: Job):
        pos = self.order.index(j.lot) if j.lot in self.order else 10 ** 6
        lane = 0 if self.current_idx >= 0 and pos in (self.current_idx, self.current_idx + 1) else 1
        if self.current_idx >= 0 and pos < self.current_idx:
            lane = 2                                # lot already passed: lowest
        return (lane, pos, j.hearted_at, j.idem)   # idem: a total order, so "N ahead" counts ties too

    def reserved(self) -> int:
        """Credits spent or about to be: started, ready, checked, shown or claimed renders."""
        return sum(1 for j in self.jobs.values()
                   if j.tryon_id and j.state != "failed")   # timed_out may still finish and charge

    def _can_start(self, now: float) -> bool:
        if self.budget is not None and self.reserved() >= self.budget - self.credit_floor:
            self.credits_stopped = True
            self.stop_reason = self.stop_reason or "BUDGET"
            return False
        while self.start_times and now - self.start_times[0] >= WINDOW_S:
            self.start_times.popleft()
        return now >= self.paused_until and len(self.start_times) < STARTS_PER_WINDOW

    def tick(self):
        now = self.clock()
        self._poll(now)
        if self.credits_stopped:
            return
        queue = sorted((j for j in list(self.jobs.values()) if j.state == "queued" and j.not_before <= now),
                       key=self._priority)
        for j in queue:
            if not self._can_start(now):
                break
            if self.current_idx >= 0 and self.order.index(j.lot) < self.current_idx:
                j.mark("dropped", now, "lot already passed")
                continue
            self._start(j, now)

    def _start(self, j: Job, now: float):
        j.attempts += 1
        self.start_times.append(now)             # every attempt counts against the window (taken before the call,
        r = self.client.start(j.person_img, j.garment_img, f"{self.show} {j.lot}", j.wire_idem)  # which may wait)
        if j.state != "queued":                  # dropped (unheart / delete photo / lot passed) while the call ran
            if r.http == 202:
                j.tryon_id = r.body.get("id")
            j.log.append((round(now, 2), "start_after_drop", str(r.http)))
            return
        if r.http == 202:
            j.tryon_id = r.body.get("id")
            j.mark("started", now)
            return
        code = r.code or str(r.http)
        if r.http == 429:
            self.paused_until = now + (r.retry_after or 5.0)
            j.attempts -= 1                       # not this job's fault
            j.log.append((round(now, 2), "rate_limited", code))
            return
        if r.http in (401, 403):                  # bad key or consent flag: nothing will start, stop and tell the seller
            self.credits_stopped = True
            self.stop_reason = code
            j.log.append((round(now, 2), "api_stop", code))
            return
        if r.http >= 500 and j.attempts < MAX_START_ATTEMPTS:
            j.not_before = now + RETRY_502_S
            j.log.append((round(now, 2), "retry", code))
            return
        if r.http == 402 or code == "INSUFFICIENT_CREDITS":
            self.credits_stopped = True
            self.stop_reason = "INSUFFICIENT_CREDITS"
            j.log.append((round(now, 2), "credit_stop", code))
            return
        j.reason = "UNAVAILABLE" if r.http >= 500 else code
        j.mark("rejected" if r.http == 422 else "failed", now, code)

    def _poll(self, now: float):
        for j in list(self.jobs.values()):
            if j.state != "started" or now - j.last_poll < POLL_EVERY_S:
                continue
            j.last_poll = now
            r = self.client.get(j.tryon_id)
            if j.state != "started":             # changed while the call ran (unheart, delete photo)
                continue
            st = r.body.get("status") if r.http == 200 else None
            if st == "success":
                j.result_url = r.body.get("resultUrl")
                j.mark("ready", now)
                ok, why = self.check(j)
                j.mark("check_passed" if ok else "held", now, why)
            elif st == "failed":
                j.reason = "FAILED"
                j.mark("failed", now, r.body.get("message", ""))
            elif now - (j.t("started") or now) > POLL_DEADLINE_S:
                j.reason = "TIMED_OUT"
                j.mark("timed_out", now)

    # ---- what screens read -------------------------------------------------------------
    def viewer_view(self, viewer: str):
        out = []
        for j in self.jobs.values():
            if j.viewer != viewer or j.state == "dropped":
                continue
            show = j.state in ("check_passed", "shown") and j.t("check_passed") is not None
            msg, outage = None, False
            if not show:
                key = "HELD" if j.state == "held" else (j.reason or "")
                outage = j.state == "failed" and key in OUTAGE_CODES
                msg = OUTAGE_TEXT if outage else ERROR_TEXT.get(key)
                if msg is None and j.state in ("failed", "rejected", "timed_out"):
                    msg = FALLBACK_TEXT            # unknown API code: still a sentence, never raw
            started = j.t("started") if j.state == "started" else None
            out.append({"lot": j.lot, "state": j.state, "in": j.is_in, "preview": j.result_url if show else None,
                        "message": msg, "outage": outage, "started_ago": round(self.clock() - started) if started is not None else None})
        return out

    def lot_row(self, lot: str, exclude=()):
        js = [j for j in self.jobs.values() if j.lot == lot and j.state != "dropped" and j.viewer not in exclude]
        opened = self.lot_opened.get(lot)
        ready_before = [j for j in js if j.t("check_passed") is not None and
                        (opened is None or j.t("check_passed") <= opened)]
        return {"lot": lot, "hearted": len(js), "ready": sum(1 for j in js if j.state in ("check_passed", "shown")),
                "ready_before_open": len(ready_before) if opened is not None else None,
                "held": sum(1 for j in js if j.state == "held"),
                "in": [j.viewer for j in js if j.is_in]}

    def ready_in(self, idem: str):
        """Rough seconds until this queued job's preview is ready: when the start window lets it go,
        given the jobs ahead of it, plus one render. None when it isn't waiting in the queue."""
        j = self.jobs.get(idem)
        if not j or j.state != "queued":
            return None
        now = self.clock()
        mine = self._priority(j)
        ahead = sorted(x.not_before for x in self.jobs.values()
                       if x.state == "queued" and self._priority(x) < mine)
        window = deque(t for t in self.start_times if now - t < WINDOW_S)
        t = max(now, self.paused_until)
        for nb in ahead + [j.not_before]:
            t = max(t, nb)
            if len(window) >= STARTS_PER_WINDOW:
                t = max(t, window.popleft() + WINDOW_S)
            window.append(t)
        return round(t - now + RENDER_EST_S)

    def queue_ahead(self, idem: str):
        """How many queued jobs start before this one (for an honest 'N ahead of you')."""
        j = self.jobs.get(idem)
        if not j or j.state != "queued":
            return None
        mine = self._priority(j)
        return sum(1 for x in self.jobs.values() if x.state == "queued" and self._priority(x) < mine)

    def forget(self, viewer: str):
        """Viewer deletes her photo now: unstarted jobs are dropped, nothing new starts for her."""
        for j in self.jobs.values():
            if j.viewer == viewer and j.state == "queued":
                j.mark("dropped", self.clock(), "viewer deleted photo")
            if j.viewer == viewer:
                j.person_img = "wiped"

    def tap_in(self, lot: str, viewer: str):
        j = self.jobs.get(f"{self.show}-{lot}-{viewer}")
        if j and j.state in ("queued", "started", "check_passed", "shown", "held", "failed", "rejected", "timed_out"):
            j.is_in = True
            j.log.append((round(self.clock(), 2), "in", ""))
            return True
        return False

    def tap_out(self, lot: str, viewer: str):
        """Undo of "I'm in" (a mis-tap): the seller's list drops her name."""
        j = self.jobs.get(f"{self.show}-{lot}-{viewer}")
        if j and j.is_in:
            j.is_in = False
            j.log.append((round(self.clock(), 2), "out", ""))
            return True
        return False

    def report(self, exclude=()):
        """After-show sheet. Headline: share of hearted previews ready before their lot opened.
        `exclude` leaves out shared renders (the sample model) so the share counts real viewers only."""
        rows = [self.lot_row(l, exclude) for l in self.order]
        opened = [r for r in rows if r["ready_before_open"] is not None]
        hearted_opened = sum(r["hearted"] for r in opened)
        ready_opened = sum(r["ready_before_open"] for r in opened)
        lat = sorted(j.t("ready") - j.hearted_at for j in self.jobs.values()
                     if j.t("ready") is not None and j.viewer not in exclude)
        return {"rows": rows,
                "ready_before_open_share": (ready_opened / hearted_opened) if hearted_opened else None,
                "ready_before_open_n": ready_opened, "hearted_opened_n": hearted_opened,   # r15: "2 of 2" below 3, no % on tiny n
                "heart_to_ready_median_s": lat[len(lat) // 2] if lat else None,
                "heart_to_ready_max_s": lat[-1] if lat else None,
                "starts": len([j for j in self.jobs.values() if j.tryon_id]),
                "shared_starts": len([j for j in self.jobs.values() if j.tryon_id and j.viewer in exclude])}
