"""Lot Ahead web server: viewer page, seller console, JSON API. Standard library only.

    CLOTHSY_API_KEY=... SELLER_TOKEN=... python3 -m lotahead.server shows/demo.json [port]

Without CLOTHSY_API_KEY it runs on the fake API (demo mode, says so on every screen).
One process = one show. Viewer photos live in memory only and are wiped by "End show"
(and by process exit). On Clothsy's side an uploaded image id stops working after 24 h and the file is
deleted within 35 days; the API has no delete call (docs/api/images, checked 2026-12-10).

API (viewer, identified by the random `la_v` cookie):
  GET  /api/show                     lots, current lot, this viewer's hearts and previews
  POST /api/photo                    body = JPEG/PNG bytes (<= 4 MB)
  POST /api/sample                   use the sample model instead of an own photo
  POST /api/heart    {"lot": id}     up to 3
  POST /api/unheart  {"lot": id}
  POST /api/in       {"lot": id}     "I'm in" when the lot is up
  POST /api/lot_add?title=&price=&size=&pit=&length=&sleeve=  (seller, body = photo) a piece before Start
  POST /api/lot_remove?lot=  (seller) a piece added here, before Start
  POST /api/look     {"base", "top"} put top on over her try-on of base (1 credit); GET /api/look?base=&top= image
  POST /api/pick     {"lot"} the one piece she will bid on (null clears)
  POST /api/callme   {"lot", "on"} "Call me when it's up": the want, for any number of her pieces; off keeps the heart
  POST /api/react    {"lot", "want"} after seeing the preview: "Still want it" / "Not on me" (frees the heart)
API (seller, header X-Seller-Token):
  GET  /api/console                  running order with per-lot counts, stop reason
  POST /api/out {"lot"}              undo "I'm in"
  POST /api/next | /api/skip {"lot"} | /api/reorder {"order": [...]} | /api/end
  GET  /api/report                   after-show sheet (the measurement table)
  GET  /api/model_preview?lot=id     the shared model's preview of a lot (seller's check before Start)
  GET  /api/stage | /api/stage_image  the lot on stage and its shared-model try-on, for /overlay (stream overlay)
  GET  /api/onmodel?lot=ID           the shared model's checked render of a lot, while her own is still being made
  GET  /api/showcase                 the first checked shared-model preview, for the viewer's cold screen
  POST /api/hold {"lot", "hold"}     hold a lot's previews (render missed the garment) or release it
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request

from . import webpush
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .clothsy import CachedClient, ClothsyClient, FakeClothsy
from .scheduler import ERROR_TEXT, Scheduler

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ID_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
MAX_PHOTO = 4 * 1024 * 1024
MAX_PREVIEW = 12 * 1024 * 1024
HANDLE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,30}$")
MAX_JSON = 16 * 1024
SAMPLE_PERSON = "sample_model"
SAMPLE_VIEWER = "sample"
HELD_BY_SELLER = "The seller held try-on previews for this piece tonight. Its real photo and measurements are still here."


def sniff(blob: bytes) -> str | None:
    if blob[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


class Show:
    """Holds one show: lots, the scheduler, viewer photo ids. All access under self.lock."""

    def __init__(self, spec: dict, client, clock=time.time, demo: bool = False):
        self.id = spec["id"]
        self.title = spec.get("title", "Tonight's show")
        self.seller = spec.get("seller", "")
        self.platform = str(spec.get("platform") or "Whatnot")[:24]   # r28: the stream app's name on viewer copy (rules: no trademark in the video)
        self.stream_reports: dict[str, tuple] = {}   # r29: viewer -> (lot she says Whatnot is on, when)
        self.where = spec.get("where")          # e.g. "on Whatnot · 8:00 PM": where and when the stream is
        su = str(spec.get("stream_url") or "")
        self.stream_url = su if su.startswith("https://") else None   # r13 (13 ADV-13-5): a way back to the show
        self.lots = {l["id"]: l for l in spec["lots"]}
        for lid in [self.id, *self.lots]:
            if not ID_RE.match(lid):
                raise ValueError(f"bad id {lid!r}: use letters, digits, underscore")
        if len(self.id) < 6:
            raise ValueError("show id must be at least 6 characters (Idempotency-Key needs 8+)")
        self.client = client
        self.clock = clock
        self.demo = demo
        self.lock = threading.RLock()
        # The scheduler's network calls (start, poll) let go of the show lock while they wait on the API.
        # 10.12 live run: with the lock held, every page request waited 2-4.5 s while renders were running.
        self.sched = Scheduler(_Unlocked(client, self.lock), clock, self.id, [l["id"] for l in spec["lots"]],
                               budget=spec.get("budget"))
        self.garment_ids: dict[str, str] = {}
        self.person_ids: dict[str, str] = {}        # viewer -> uploaded image id (memory only)
        self.handles: dict[str, str] = {}           # viewer -> stream username she typed, so the seller can call her
        self.ended = False
        self.sample_id = None
        self.sample_hearts: dict[str, list] = {}    # viewer -> lots, no render of their own
        self.sample_hearted_at_end: dict[str, int] | None = None   # lot -> count, kept for the recap after End show
        self.sample_in: dict[str, set] = {}         # lot -> viewers in sample mode who tapped I'm in
        # r6 (seat 03): before Start the seller checks each lot's model preview; a lot whose render misses the
        # garment (wrong length, wrong material) is held, so no viewer is shown it and no credit is spent on it.
        # 19.12 final judges (all five seats): the demo's denim render came with the skirt from the garment photo and sat
        # unhidden under "All 5 checked". A show file can now ship with lots already held ("held": ["lot3"]); the seller
        # can still unhide one to see why.
        self.held_lots: set = {l for l in (spec.get("held") or []) if l in self.lots}
        # r26 (02 r25 ADV-02-4, 13 ADV-13-7): lots whose try-on visibly flattens the fabric (tweed, knit, print);
        # the seller marks it on the check tile and every viewer card of that lot says so
        self.texture_lots: set = set()
        self.colour_lots: set = set()          # r30 (02 r30 ADV-02-3): the render drifts in colour too (lilac vs warm grey)
        # r24 (03 r23 ADV-03-1): a saved shared-model render of one lot (a real try-on from an earlier check run),
        # shown on the viewer's cold screen until tonight's own check render of that lot is in. Never a blank first screen.
        # r26 (03 r25 ADV-03-3, 02 r25 texture): several saved renders (lot -> file), and "showcase" names the lot
        # that leads the cold screen (the most faithful render: the sweater keeps its pattern, the tweed loses it)
        st = spec.get("showcase_still") or {}
        saved = dict(spec.get("saved_renders") or {})
        if st.get("lot") and st.get("file"):
            saved.setdefault(st["lot"], st["file"])
        self.saved_renders = {l: ROOT / str(f) for l, f in saved.items() if (ROOT / str(f)).is_file()}
        pref = spec.get("showcase") or st.get("lot")
        self.showcase_still = (pref, self.saved_renders[pref]) if pref in self.saved_renders else None
        # r7 (seat 02): after seeing a piece on herself the viewer says "Still want it" or "Not on me".
        # lot -> viewer -> "want" | "not". The seller's line-up and call-outs read it; "Not on me" frees the heart.
        self.reactions: dict[str, dict[str, str]] = {}
        # r15 (02 r14 ADV-02-2 "Which one?"): with three try-ons ready she picks the one she will bid on.
        # viewer -> lot. A pick is also a "want"; the seller's console names her for it before the others.
        self.picks: dict[str, str] = {}
        # job key -> (bytes, type) of a finished preview, memory only. 10.12 live run: re-downloading the result
        # from the API on every page refresh (every 3 s) left "Ready" next to an empty frame. Wiped with the photos.
        self.preview_cache: dict[str, tuple] = {}
        self._warming: set = set()
        # r15 (02 ADV-02-3, 03 §14 "Wear it with"): one piece put on over her try-on of another, as one look. Her
        # finished preview of `base` is uploaded as the person image and `top` is rendered on it (1 credit).
        # (viewer, base, top) -> {"state": rendering|ready|failed, "tid", "url", "blob", "msg", "polled"}
        self.looks: dict[tuple, dict] = {}
        self.look_starts = 0     # survives End show (which wipes the looks), so the recap's credit count stays true
        # r27 (02 ADV-02-1, 13 ADV-13-1 r26, P0): a viewer inside the Whatnot app never sees this page's buzz. After her
        # first bell she can turn on one lock-screen ping per piece, sent when the lot before it goes up.
        # viewer -> browser push subscription (memory only; wiped with her photo and at End show)
        self.vapid = webpush.Vapid(sub=str(spec.get("push_contact") or "https://example.com/lot-ahead"))
        self.push_subs: dict[str, dict] = {}
        self.pushed: set = set()                    # (viewer, lot): one ping per piece, never two
        self.push_send = webpush.send               # tests swap in a recorder

    def prepare(self):
        """Upload garment photos (and the sample model) before the show. Rejected garments are listed."""
        problems = []
        for lid, lot in self.lots.items():
            blob = (ROOT / lot["photo"]).read_bytes() if (ROOT / lot["photo"]).is_file() else b""
            r = self.client.upload(f"{self.id}_{lid}.jpg", blob, sniff(blob) or "image/jpeg")
            if r.http == 201:
                self.garment_ids[lid] = r.body["id"]
            else:
                problems.append((lid, r.code or r.http))
        sample = next((p for p in (ROOT / "web" / "sample" / "model.jpg", ROOT / "web" / "sample" / "model.png")
                       if p.is_file()), None)
        if sample:
            blob = sample.read_bytes()
            r = self.client.upload("sample_model.jpg", blob, sniff(blob) or "image/jpeg")
            if r.http == 201:
                self.sample_id = r.body["id"]
                with self.lock:                       # N credits once, shared by every sample viewer
                    for lid in self.garment_ids:
                        self.sched.heart(lid, SAMPLE_VIEWER, self.sample_id, self.garment_ids[lid],
                                         max_hearts=len(self.lots))
        return problems

    # r15 (02 r15 ADV-02-1, 03 r15 ADV-03-1): a show was a hand-written JSON file. Before Start the seller adds a
    # piece from her phone: one photo, title, price, size, three measurements. The photo is the garment image
    # for every try-on, and the model check starts at once, so she sees the render before viewers do.
    MEAS = (("pit to pit", "pit"), ("length", "length"), ("sleeve", "sleeve"))

    def add_lot(self, fields: dict, blob: bytes):
        title = str(fields.get("title", "")).strip()[:60]
        if not title:
            return 400, {"message": "Give the piece a name."}
        kind = sniff(blob or b"")
        if not kind:
            return 400, {"message": "That file isn't a JPEG or PNG photo."}
        if len(blob) > MAX_PHOTO:
            return 413, {"message": "That photo is too large (4 MB at most)."}
        meas = {}
        for label, key in self.MEAS:
            v = str(fields.get(key, "")).strip()
            if v:
                try:
                    x = float(v.replace(",", "."))
                except ValueError:
                    return 400, {"message": f"Write {label} as a number of inches, e.g. 21."}
                if not 1 <= x <= 80:
                    return 400, {"message": f"{label.capitalize()} looks wrong: {v} in."}
                meas[label] = f"{x:g} in"
        with self.lock:
            # r26 (02 r24 P0): a piece found mid-show joins the end of the line-up; viewers can heart it at once
            if self.ended:
                return 409, {"message": "This show has ended."}
            live = self.sched.current_idx >= 0
            if len(self.lots) >= 40:
                return 409, {"message": "40 pieces a show at most."}
            # bench_r15: a removed piece's id came back for the next one, and its old render key blocked the new
            # check (ValueError → 500, piece half-added). Ids are never reused.
            self._added_n = getattr(self, "_added_n", 0) + 1
            while f"add{self._added_n}" in self.lots:
                self._added_n += 1
            lid = f"add{self._added_n}"
        folder = ROOT / "shows" / "added"
        folder.mkdir(parents=True, exist_ok=True)
        ext = "png" if kind == "image/png" else "jpg"
        (folder / f"{self.id}_{lid}.{ext}").write_bytes(blob)
        r = self.client.upload(f"{self.id}_{lid}.{ext}", blob, kind)
        if r.http != 201 or not isinstance(r.body, dict) or not r.body.get("id"):
            return 422, {"message": ERROR_TEXT.get(r.code or "", "The try-on service didn't take that photo. Try a clearer one of the whole piece.")}
        price = str(fields.get("price", "")).strip()[:12]
        if price and price[0].isdigit():
            price = "$" + price
        size = str(fields.get("size", "")).strip()[:16]
        cond = " ".join(str(fields.get("condition", "")).split())[:90]   # r30 (02 r30 ADV-02-2): the seller's own words on wear and flaws
        lot = {"id": lid, "title": title, "price": price, **({"condition": cond} if cond else {}), "size": f"fits like {size}" if size and not size.startswith("fits") else size,
               "measurements": meas, "photo": f"shows/added/{self.id}_{lid}.{ext}", "added": True,
               **({"added_live": True} if live else {})}
        with self.lock:
            self.lots[lid] = lot
            self.sched.order.append(lid)
            self.garment_ids[lid] = r.body["id"]
            note = None
            if self.sample_id:
                try:
                    self.sched.heart(lid, SAMPLE_VIEWER, self.sample_id, r.body["id"], max_hearts=len(self.lots))
                except ValueError:
                    note = "Added. Its test try-on couldn't start tonight; viewers who heart it still get their own."
            pos = len(self.sched.order)
        if live and not note:
            note = f"Added as lot {pos}, last in tonight's line-up. Its test try-on is on its way below."
        return 200, {"ok": True, "lot": lid, **({"message": note} if note else {})}

    def remove_lot(self, lid):
        with self.lock:
            lot = self.lots.get(lid)
            if not lot or not lot.get("added"):
                return 400, {"message": "Only pieces added here can be removed here."}
            if self.ended:
                return 409, {"message": "This show has ended."}
            if lid in self.sched.lot_opened or lid == self.sched.current_lot:
                return 409, {"message": "It has already been on stage."}
            del self.lots[lid]
            cur = self.sched.current_lot
            self.sched.order.remove(lid)
            if cur:                                   # a skipped piece before the one on stage shifts the index
                self.sched.current_idx = self.sched.order.index(cur)
            try:
                (ROOT / lot["photo"]).unlink()           # her photo of a piece she took back: not kept
            except OSError:
                pass
            self.garment_ids.pop(lid, None)
            for j in self.sched.jobs.values():       # bench_r15: finished checks too, or they kept counting
                if j.lot == lid and j.state != "dropped":
                    j.mark("dropped", self.clock(), "removed by seller")
        return 200, {"ok": True}

    # ---- viewer -------------------------------------------------------------------------
    def set_photo(self, viewer: str, blob: bytes):
        # r29 bench (class F): after End a photo was still uploaded to the try-on service and kept here, against
        # "deleted when the show ends". Nothing is sent or kept once the show has ended.
        if self.ended:
            return 409, {"message": "This show has ended."}
        if len(blob) > MAX_PHOTO:
            return 413, {"code": "IMAGE_TOO_LARGE", "message": ERROR_TEXT["IMAGE_TOO_LARGE"]}
        ctype = sniff(blob)
        if not ctype:
            return 400, {"code": "UNSUPPORTED_IMAGE", "message": ERROR_TEXT["UNSUPPORTED_IMAGE"]}
        r = self.client.upload(f"{viewer}.jpg", blob, ctype)
        if r.http != 201:
            code = r.code or "IMAGE_REJECTED"
            return 422, {"code": code, "message": ERROR_TEXT.get(code, ERROR_TEXT["IMAGE_REJECTED"])}
        with self.lock:
            if self.ended:                     # ended while the upload ran
                return 409, {"message": "This show has ended."}
            self.person_ids[viewer] = r.body["id"]
        return 200, {"ok": True}

    def use_sample(self, viewer: str):
        if not self.sample_id:
            return 503, {"message": "The sample model isn't set up for this show."}
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
            self.person_ids[viewer] = SAMPLE_PERSON
        return 200, {"ok": True}

    def heart(self, viewer: str, lot: str):
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
            person = self.person_ids.get(viewer)
            if not person:
                return 409, {"code": "NEED_PHOTO", "message": "Add a photo first, or see it on a model."}
            if lot not in self.garment_ids:
                return 409, {"message": ERROR_TEXT["GARMENT_REJECTED"]}
            if lot in self.held_lots:
                return 409, {"code": "HELD_BY_SELLER", "message": HELD_BY_SELLER}
            if person == SAMPLE_PERSON:
                mine = self.sample_hearts.setdefault(viewer, [])
                if lot in mine:
                    return 200, {"ok": True}
                if len(mine) >= 3:
                    return 409, {"message": "You have 3 hearted. Tap \"Not on me\" on one of your pieces, or un-heart one, to try this one."}
                if lot not in self.sched.order or lot in self.sched.skipped:
                    return 409, {"message": "This piece isn't in tonight's show."}
                mine.append(lot)
                return 200, {"ok": True}
            pid = person
            try:
                self.sched.heart(lot, viewer, pid, self.garment_ids[lot])
            except ValueError as e:
                msg = ("You have 3 hearted. Tap \"Not on me\" on one of your pieces, or un-heart one, to try this one." if "3" in str(e) else
                       "This piece didn't work with the try-on tonight. Its real photo and measurements are still here."
                       if "no preview" in str(e) else "This piece isn't in tonight's show.")
                return 409, {"message": msg}
        return 200, {"ok": True}

    def view(self, viewer: str | None):
        showcase = self.showcase_lot()
        with self.lock:
            s = self.sched
            sample = bool(viewer and self.person_ids.get(viewer) == SAMPLE_PERSON)
            if sample:
                picked = self.sample_hearts.get(viewer, [])
                mine = {x["lot"]: x for x in s.viewer_view(SAMPLE_VIEWER) if x["lot"] in picked}
                for lid, x in mine.items():
                    if viewer in self.sample_in.get(lid, set()):
                        x["in"] = True
            else:
                mine = {x["lot"]: x for x in s.viewer_view(viewer)} if viewer else {}
            for lid, x in mine.items():
                x["want"] = self.reactions.get(lid, {}).get(viewer) == "want"
                x["passed"] = self.reactions.get(lid, {}).get(viewer) == "passed"
                x["pick"] = self.picks.get(viewer) == lid
                if lid in self.held_lots:
                    x.update(preview=None, state="held", message=HELD_BY_SELLER)
            if self.demo:
                for lid, x in mine.items():
                    if x["preview"]:
                        x["preview"] = "/" + self.lots[lid]["photo"]
                        x["demo"] = True
            # seller's pace from lots already opened -> rough "up in ~N min" for the rest
            opened_ts = sorted(s.lot_opened.values())
            gaps = [b - a for a, b in zip(opened_ts, opened_ts[1:])]
            pace = sum(gaps) / len(gaps) if gaps else None
            cur_i = s.current_idx
            lots = []
            for i, lid in enumerate(s.order):
                eta_s = None
                if pace and cur_i >= 0 and i > cur_i and lid not in s.skipped:
                    ahead_lots = sum(1 for k in range(cur_i + 1, i + 1) if s.order[k] not in s.skipped)
                    eta_s = max(0, round(ahead_lots * pace - (self.clock() - s.lot_opened[s.order[cur_i]])))
                lot = self.lots[lid]
                j = s.jobs.get(f"{self.id}-{lid}-{SAMPLE_VIEWER if sample else viewer}") if viewer else None
                ready_s = lead_s = None
                if j and j.t("check_passed") is not None:
                    ready_s = round(j.t("check_passed") - j.hearted_at)
                    opened = s.lot_opened.get(lid)
                    # lead time: how long before the lot went up the preview was ready (negative = after)
                    lead_s = round((opened if opened is not None else self.clock()) - j.t("check_passed"))
                # final round 01 ADV-01-3 (19.12): the try-on latency on screen, per preview. Clothsy's own time is
                # started -> ready (polled every 3 s); a cache hit is a render made earlier and reused, no credit.
                render_s = reused = None
                if j and j.t("ready") is not None:
                    reused = bool(j.tryon_id and str(j.tryon_id).startswith("cache:"))
                    if not reused and j.t("started") is not None:
                        render_s = round(j.t("ready") - j.t("started"))
                ahead = s.queue_ahead(j.idem) if j else None
                # r25 (13 r24 P0): while her own try-on is still being made, the shared model's checked render of
                # this lot can be shown now, so a late preview never leaves her without a picture on a body
                mj = s.jobs.get(f"{self.id}-{lid}-{SAMPLE_VIEWER}")
                model_ok = bool(not sample and not self.ended and mj and mj.state in ("check_passed", "shown")
                                and mj.result_url and lid not in self.held_lots and lid not in s.skipped)
                model_demo = bool(model_ok and self.demo and lid not in self.saved_renders)
                ready_eta = s.ready_in(j.idem) if j else None
                lots.append({"id": lid, "title": lot.get("title"), "price": lot.get("price"), "ahead": ahead, "ready_eta_s": ready_eta,
                             "size": lot.get("size"), "measurements": lot.get("measurements", {}), "condition": lot.get("condition"),
                             "photo": "/" + lot["photo"], "position": i + 1,
                             "skipped": lid in s.skipped, "opened": lid in s.lot_opened, "held": lid in self.held_lots,
                             "mine": mine.get(lid), "texture_note": lid in self.texture_lots, "colour_note": lid in self.colour_lots, "model_ok": model_ok, "model_demo": model_demo, "ready_in_s": ready_s, "lead_s": lead_s, "eta_s": eta_s, "render_s": render_s, "reused": reused,
                             "lead_final": bool(j and lid in s.lot_opened)})
            return {"show": {"id": self.id, "title": self.title, "seller": self.seller, "where": self.where, "platform": self.platform,
                             "current": s.current_lot,
                             "next": s.order[s.current_idx + 1] if s.current_idx + 1 < len(s.order) else None,
                             "ended": self.ended, "demo": self.demo, "showcase": showcase, "showcase_demo": bool(showcase and self.demo and showcase not in self.saved_renders),
                             "stream_url": self.stream_url},
                    "viewer": {"has_photo": bool(viewer and viewer in self.person_ids),
                               "sample": sample,
                               "handle": self.handles.get(viewer) if viewer else None,
                               "hearts": len(mine),
                               "push": bool(viewer and viewer in self.push_subs),
                               "push_key": self.vapid.public_b64,
                               "looks": [{"base": k[1], "top": k[2], "state": x["state"], "msg": x["msg"],
                                          "t0": x["t0"]} for k, x in self.looks.items() if k[0] == viewer]},
                    "lots": lots}

    # ---- seller -------------------------------------------------------------------------
    def console(self):
        with self.lock:
            s = self.sched
            rep = s.report(exclude=(SAMPLE_VIEWER,))
            return {"show": {"id": self.id, "title": self.title, "current": s.current_lot, "ended": self.ended,
                             "demo": self.demo, "stopped": s.stop_reason,
                             "ready_in_time": rep["ready_before_open_share"],
                             "ready_in_time_n": [rep["ready_before_open_n"], rep["hearted_opened_n"]],
                             # r15 (13 r15 ADV-13-2): she presses Next here and in Whatnot; how long this lot has been up
                             "up_for_s": round(self.clock() - s.lot_opened[s.current_lot]) if s.current_lot in s.lot_opened else None,
                             "stream_ahead": self._stream_ahead(), "platform": self.platform},
                    "rows": [self._row(l) for l in s.order]}

    def _row(self, lot):
        s = self.sched
        r = dict(s.lot_row(lot, exclude=(SAMPLE_VIEWER,)), title=self.lots[lot].get("title"), skipped=lot in s.skipped,
                 photo="/" + self.lots[lot]["photo"], added=bool(self.lots[lot].get("added")),
                 added_live=bool(self.lots[lot].get("added_live")), opened=lot in s.lot_opened)
        n_sample = (self.sample_hearted_at_end.get(lot, 0) if self.sample_hearted_at_end is not None else
                    sum(1 for v, ls in self.sample_hearts.items() if lot in ls and self.person_ids.get(v) == SAMPLE_PERSON))
        r["sample_hearted"] = n_sample
        js = [j for j in s.jobs.values() if j.lot == lot and j.state in ("check_passed", "shown") and j.viewer != SAMPLE_VIEWER]
        # who can be called by name before the lot goes up: ready preview AND a nickname she chose to show the seller
        r["ready_names"] = sorted(self.handles[j.viewer] for j in js if j.viewer in self.handles)
        ready_v = {j.viewer for j in js}
        r["in_with_preview"] = sum(1 for v in r["in"] if v in ready_v)
        # r12 (02 ADV-02-2): denominators, so the seller sees whether seeing it on yourself moves people.
        # Hearted viewers only: the app never knows who just watched the stream.
        r["saw_preview"] = len(ready_v)
        r["no_preview"] = max(0, r["hearted"] - len(ready_v))
        r["in_model"] = len(self.sample_in.get(lot, set()))
        # r13 (02 ADV-02-6): of those in, how many wanted it before the show (held, nothing to tap) vs tapped "I'm in"
        r["in_wanted"] = sum(1 for v in r["in"] if self.reactions.get(lot, {}).get(v) == "want")
        # r26 (13 r25 ADV-13-8): of those in with their own preview, how many were "in" by the bell (no tap), so the
        # recap can show the auto part instead of a 3-of-3 that proves itself
        r["in_with_preview_bell"] = sum(1 for v in r["in"] if v in ready_v and self.reactions.get(lot, {}).get(v) == "want")
        r["in"] = [self.handles.get(v, "viewer " + v[-4:]) for v in r["in"] + sorted(self.sample_in.get(lot, set()))]
        mj = s.jobs.get(f"{self.id}-{lot}-{SAMPLE_VIEWER}")
        r["model_preview"] = bool(mj and mj.state in ("check_passed", "shown") and mj.result_url)
        r["model_state"] = mj.state if mj else None
        r["held_by_seller"] = lot in self.held_lots
        r["texture_note"] = lot in self.texture_lots
        r["colour_note"] = lot in self.colour_lots
        rx = self.reactions.get(lot, {})
        r["want"] = sum(1 for x in rx.values() if x == "want")
        r["not_on_me"] = sum(1 for x in rx.values() if x == "not")
        r["want_names"] = sorted(self.handles[v] for v, x in rx.items() if x == "want" and v in self.handles)
        r["picked"] = sum(1 for v, l in self.picks.items() if l == lot)
        r["pick_names"] = sorted(self.handles[v] for v, l in self.picks.items() if l == lot and v in self.handles)
        return r

    def unheart(self, viewer, lot):
        with self.lock:
            if self.person_ids.get(viewer) == SAMPLE_PERSON:
                ls = self.sample_hearts.get(viewer, [])
                if lot in ls:
                    ls.remove(lot)
            else:
                self.sched.unheart(lot, viewer)
                j = self.sched.jobs.get(f"{self.id}-{lot}-{viewer}")
                if lot in self.held_lots and j and j.state not in ("dropped", "in", "shown"):
                    j.mark("dropped", self.clock(), "seller held this lot")   # a held lot frees her heart too
                self.preview_cache.pop(f"{self.id}-{lot}-{viewer}", None)
        return 200, {"ok": True}

    def preview_bytes(self, viewer, lot):
        """The viewer's own preview, served from our origin (so the page can draw it with the AI label
        burned in). Only URLs the API returned are fetched; https only; size and type capped."""
        with self.lock:
            if self.ended:                       # photos are wiped at End show; previews made from them go too
                return None
            if lot in self.held_lots:
                return None
            sample = self.person_ids.get(viewer) == SAMPLE_PERSON
            if sample and lot not in self.sample_hearts.get(viewer, []):
                return None
            j = self.sched.jobs.get(f"{self.id}-{lot}-{SAMPLE_VIEWER if sample else viewer}")
            if not j or j.state not in ("check_passed", "shown") or not j.result_url:
                return None
            url = j.result_url
            key = f"{self.id}-{lot}-{SAMPLE_VIEWER if sample else viewer}"
            hit = self.preview_cache.get(key)
        if hit:
            return hit
        if self.demo:
            path = ROOT / self.lots[lot]["photo"]
            return path.read_bytes(), sniff(path.read_bytes()) or "image/jpeg"
        return self._fetch_preview(key, url)

    def _fetch_preview(self, key, url):
        """Download one finished preview (https only, size and type capped) and keep it in memory."""
        disk = getattr(self.client, "cached_preview", lambda u: None)(url)   # LA_TRYON_CACHE: no download, no credit
        if disk:
            got = (disk, sniff(disk) or "image/png")
            with self.lock:
                j = self.sched.jobs.get(key)
                if not self.ended and j is not None and j.result_url == url:
                    self.preview_cache[key] = got
            return got
        if urllib.parse.urlsplit(url).scheme != "https":
            return None
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0]
                blob = r.read(MAX_PREVIEW + 1)
        except (OSError, ValueError):
            return None
        if len(blob) > MAX_PREVIEW or not (sniff(blob) or ctype == "image/webp"):
            return None
        got = (blob, sniff(blob) or ctype)
        if key.endswith(f"-{SAMPLE_VIEWER}"):
            # only the shared sample model's render goes to the disk cache: a viewer's own render shows her body, stays in
            # memory, and End show / Forget me wipe it (19.12 final judges 05: viewer renders were written to /tmp and survived)
            getattr(self.client, "remember_preview", lambda u, b: None)(url, blob)
        with self.lock:
            j = self.sched.jobs.get(key)
            if not self.ended and j is not None and j.result_url == url:
                self.preview_cache[key] = got
        return got

    def warm_previews(self):
        """Fetch finished previews in the background as soon as they are ready, so the page never waits on
        the API's CDN (10.12 live: a 3 s page refresh cancelled the first slow download again and again)."""
        if self.demo:
            return
        with self.lock:
            if self.ended:
                return
            todo = [(k, j.result_url) for k, j in self.sched.jobs.items()
                    if j.state in ("check_passed", "shown") and j.result_url
                    and k not in self.preview_cache and k not in self._warming]
            self._warming.update(k for k, _ in todo)
        for k, url in todo:
            def go(k=k, url=url):
                try:
                    self._fetch_preview(k, url)
                finally:
                    with self.lock:
                        self._warming.discard(k)
            threading.Thread(target=go, daemon=True).start()

    def showcase_lot(self):
        """r13 (03 ADV-03-1): the first lot in running order whose shared-model preview passed the seller's check.
        Viewers see it on the cold screen, so the promise 'see it on you' comes with a picture of the result."""
        with self.lock:
            if self.ended:
                return None
            still = self._still_ok()
            # r25 (03 r24 ADV-03-3): on the fake API the "check render" is the garment photo itself, so the shipped
            # live render leads; a fake image is never the cold-screen showcase while the real one can be shown
            if self.demo and still:
                return still
            if still:                             # live: the chosen lot leads once tonight's check of it has passed
                j = self.sched.jobs.get(f"{self.id}-{still}-{SAMPLE_VIEWER}")
                if j and j.state in ("check_passed", "shown") and j.result_url:
                    return still
            for lid in self.sched.order:
                if lid in self.held_lots or lid in self.sched.skipped:
                    continue
                j = self.sched.jobs.get(f"{self.id}-{lid}-{SAMPLE_VIEWER}")
                if j and j.state in ("check_passed", "shown") and j.result_url:
                    return lid
            return still

    def _still_ok(self):
        """The saved render's lot, if it may be shown now (caller holds the lock)."""
        if not self.showcase_still:
            return None
        lid = self.showcase_still[0]
        j = self.sched.jobs.get(f"{self.id}-{lid}-{SAMPLE_VIEWER}")
        if lid in self.lots and lid not in self.held_lots and lid not in self.sched.skipped \
                and not (j and j.state in ("failed", "rejected", "timed_out", "dropped")):
            return lid
        return None

    def seller_preview(self, lot):
        """The shared model's preview of a lot, for the seller's check before Start."""
        with self.lock:
            if self.ended:
                return None
            key = f"{self.id}-{lot}-{SAMPLE_VIEWER}"
            j = self.sched.jobs.get(key)
            if not j or j.state not in ("check_passed", "shown") or not j.result_url:
                return None
            url, hit = j.result_url, self.preview_cache.get(key)
        if hit:
            return hit
        if self.demo:
            # r25 (03 r24 ADV-03-3): the fake "render" is the garment photo; the lot with a shipped real render shows it
            if lot in self.saved_renders:
                return self.saved_renders[lot].read_bytes(), "image/jpeg"
            path = ROOT / self.lots[lot]["photo"]
            return path.read_bytes(), sniff(path.read_bytes()) or "image/jpeg"
        return self._fetch_preview(key, url)

    def react(self, viewer, lot, want: bool):
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
        page = self.view(viewer)
        mine = next((l["mine"] for l in page["lots"] if l["id"] == lot), None)
        if not mine or not mine.get("preview"):
            return 409, {"message": "See it on you first: this piece has no preview yet."}
        with self.lock:
            self.reactions.setdefault(lot, {})[viewer] = "want" if want else "not"
        if not want:
            with self.lock:
                if self.picks.get(viewer) == lot:
                    self.picks.pop(viewer)
            self.unheart(viewer, lot)
            with self.lock:                      # a ready preview isn't dropped by unheart(); "Not on me" frees it
                j = self.sched.jobs.get(f"{self.id}-{lot}-{viewer}")
                if j and j.state in ("check_passed", "held"):
                    j.mark("dropped", self.clock(), "not on me")
                self.preview_cache.pop(f"{self.id}-{lot}-{viewer}", None)
            return 200, {"ok": True, "message": "Heart freed. Pick another piece if you like."}
        return 200, {"ok": True}

    def pick(self, viewer, lot):
        """The one piece she will bid on (lot=None clears it). Only a piece she sees on herself can be picked."""
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
            if lot is None:
                old = self.picks.pop(viewer, None)
                if old and self.reactions.get(old, {}).get(viewer) == "want":
                    del self.reactions[old][viewer]          # un-starring takes back the want it gave (heart stays)
                return 200, {"ok": True}
        page = self.view(viewer)
        mine = next((l for l in page["lots"] if l["id"] == lot), None)
        if not mine or not (mine.get("mine") or {}).get("preview"):
            return 409, {"message": "See it on you first: this piece has no preview yet."}
        if mine.get("opened") and page["show"].get("current") != lot:
            return 409, {"message": "This one has already gone up."}
        with self.lock:
            # r15 (02/03/13 r15: too many commitment words): the star IS the want. One star, so moving it takes
            # the want off the piece it was on; the heart and the preview stay.
            old = self.picks.get(viewer)
            if old and old != lot and self.reactions.get(old, {}).get(viewer) == "want":
                del self.reactions[old][viewer]
            self.picks[viewer] = lot
            self.reactions.setdefault(lot, {})[viewer] = "want"
        return 200, {"ok": True}

    def callme(self, viewer, lot, on: bool):
        """r19 (02/03/13 r18: one word for 'I want this one'): 'Call me when it's up' on or off, for any number of
        her pieces. On = the want the seller reads out one lot ahead; off takes the want back and keeps the heart."""
        if not on:
            with self.lock:
                if self.ended:
                    return 409, {"message": "This show has ended."}
                if self.reactions.get(lot, {}).get(viewer) == "want":
                    del self.reactions[lot][viewer]
                if self.picks.get(viewer) == lot:
                    self.picks.pop(viewer)
            return 200, {"ok": True}
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
        page = self.view(viewer)
        mine = next((l for l in page["lots"] if l["id"] == lot), None)
        if not mine or not (mine.get("mine") or {}).get("preview"):
            return 409, {"message": "See it on you first: this piece has no preview yet."}
        if mine.get("opened") and page["show"].get("current") != lot:
            return 409, {"message": "This one has already gone up."}
        with self.lock:
            self.reactions.setdefault(lot, {})[viewer] = "want"
        return 200, {"ok": True}

    MAX_LOOKS = 2          # per viewer per show: each look is one more credit

    def combine(self, viewer, base, top):
        """Put `top` on over her try-on of `base`. Both must be her own ready previews (not the sample model)."""
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
            if base == top or base not in self.lots or top not in self.lots:
                return 400, {"message": "Bad request."}
            if self.person_ids.get(viewer) == SAMPLE_PERSON:
                return 409, {"message": "Looks need your own photo."}
            have = self.looks.get((viewer, base, top))
            if have and have["state"] != "failed":
                return 200, {"ok": True, "state": have["state"]}
            if sum(1 for k, x in self.looks.items() if k[0] == viewer and x["state"] != "failed") >= self.MAX_LOOKS:
                return 409, {"message": f"{self.MAX_LOOKS} looks per show. Each one is a new try-on."}
        page = self.view(viewer)
        ready = {l["id"] for l in page["lots"] if (l.get("mine") or {}).get("preview")}
        if base not in ready or top not in ready:
            return 409, {"message": "See both on you first."}
        got = self.preview_bytes(viewer, base)
        if not got:
            return 409, {"message": "Your try-on of that piece isn't here any more."}
        up = self.client.upload(f"look-{base}-{viewer[-6:]}.png", got[0], got[1] or "image/png")
        if up.http != 201 or not isinstance(up.body, dict) or not up.body.get("id"):
            return 502, {"message": "Couldn't send your try-on to the try-on service. Try again in a moment."}
        title = f"{self.lots[top].get('title', top)} over {self.lots[base].get('title', base)}"
        r = self.client.start(up.body["id"], self.garment_ids[top], title, f"{self.id}-{top}-{viewer}-on-{base}-{self.look_starts + 1}")   # bench_r15: a repeat must be a new render, not a replay
        if r.http != 202 or not isinstance(r.body, dict) or not r.body.get("id"):
            msg = "No try-on credits left tonight." if r.http == 402 else "The try-on service is busy. Try again in a moment."
            return 409 if r.http == 402 else 502, {"message": msg}
        with self.lock:
            self.look_starts += 1
            self.looks[(viewer, base, top)] = {"state": "rendering", "tid": r.body["id"], "url": None, "blob": None,
                                               "msg": "", "polled": 0.0, "t0": self.clock()}
        return 200, {"ok": True, "state": "rendering"}

    def poll_looks(self):
        """Called from the tick loop, outside the lock for the network calls; one poll per look every 3 s."""
        with self.lock:
            todo = [(k, x["tid"]) for k, x in self.looks.items()
                    if x["state"] == "rendering" and self.clock() - x["polled"] >= 3]
            for k, _ in todo:
                self.looks[k]["polled"] = self.clock()
        for k, tid in todo:
            r = self.client.get(tid)
            st = r.body.get("status") if isinstance(r.body, dict) else None
            if st == "failed":
                with self.lock:
                    if k in self.looks:
                        self.looks[k].update(state="failed", msg="This look didn't come out. Your other try-ons are still here.")
            elif st == "success" and r.body.get("resultUrl"):
                url = r.body["resultUrl"]
                if self.demo:
                    blob = (ROOT / self.lots[k[2]]["photo"]).read_bytes(); got = (blob, sniff(blob) or "image/jpeg")
                else:
                    got = self._fetch_look(url)
                with self.lock:
                    if k in self.looks and not self.ended:
                        self.looks[k].update(state="ready" if got else "rendering", url=url, blob=got)

    def _fetch_look(self, url):
        disk = getattr(self.client, "cached_preview", lambda u: None)(url)
        if disk:
            return disk, sniff(disk) or "image/png"
        if urllib.parse.urlsplit(url).scheme != "https":
            return None
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0]
                blob = r.read(MAX_PREVIEW + 1)
        except (OSError, ValueError):
            return None
        if len(blob) > MAX_PREVIEW or not (sniff(blob) or ctype == "image/webp"):
            return None
        return blob, sniff(blob) or ctype   # a viewer's look is hers: memory only, never the disk cache

    def look_bytes(self, viewer, base, top):
        with self.lock:
            x = self.looks.get((viewer, base, top))
            return x["blob"] if x and x["state"] == "ready" and not self.ended else None

    def texture_lot(self, lot, on: bool, kind: str = "fabric"):
        with self.lock:
            if lot not in self.lots or kind not in ("fabric", "colour"):
                return 400, {"message": "Bad request."}
            box = self.texture_lots if kind == "fabric" else self.colour_lots
            (box.add if on else box.discard)(lot)
        return 200, {"ok": True}

    def hold_lot(self, lot, hold: bool):
        with self.lock:
            if lot not in self.lots:
                return 400, {"message": "Bad request."}
            if hold:
                self.held_lots.add(lot)
                for v in [v for v, ls in self.sample_hearts.items() if lot in ls]:
                    self.sample_hearts[v].remove(lot)
                # r19 (bench B7): her bell rested on a preview the seller has now taken down, so nobody is called
                # for this piece; the viewer's card already says why ("The seller held try-on previews…")
                self.reactions.pop(lot, None)
                for v in [v for v, l in self.picks.items() if l == lot]:
                    self.picks.pop(v)
                for j in list(self.sched.jobs.values()):       # queued renders for this lot never start
                    if j.lot == lot and j.viewer != SAMPLE_VIEWER and j.state == "queued":
                        self.sched.unheart(lot, j.viewer)
            else:
                self.held_lots.discard(lot)
        return 200, {"ok": True}

    def forget(self, viewer):
        with self.lock:
            self.person_ids.pop(viewer, None)
            self.handles.pop(viewer, None)
            self.stream_reports.pop(viewer, None)
            for k in [k for k in self.preview_cache if k.endswith("-" + viewer)]:
                del self.preview_cache[k]
            self.sample_hearts.pop(viewer, None)
            for rx in self.reactions.values():
                rx.pop(viewer, None)
            self.picks.pop(viewer, None)
            self.push_subs.pop(viewer, None)
            for k in [k for k in self.looks if k[0] == viewer]:
                del self.looks[k]
            self.sched.forget(viewer)
        return 200, {"ok": True, "message": "Your photo is deleted here. The try-on service's copy stops working after 24 h and is deleted within 35 days."}

    def tap_in(self, viewer, lot):
        with self.lock:
            if self.person_ids.get(viewer) == SAMPLE_PERSON:
                if lot not in self.sample_hearts.get(viewer, []):
                    return 409, {"ok": False}
                self.sample_in.setdefault(lot, set()).add(viewer)
                return 200, {"ok": True}
            ok = self.sched.tap_in(lot, viewer)
        return (200 if ok else 409), {"ok": ok}

    def tap_out(self, viewer, lot):
        """Undo of "I'm in", and "Not now" on a piece she rang the bell for. Film check 12.12: after "Not now" the
        seller's card still said "@maya.thrifts asked for this one" (the bell's want stayed), so the seller would call
        her by name for a piece she had just declined. "Not now" on the lot that is up turns the want into "passed":
        the seller's lists drop her name and her own screen moves on to her next piece."""
        with self.lock:
            if self.ended:
                return 409, {"ok": False}
            passed = False
            if lot == self.sched.current_lot and self.reactions.get(lot, {}).get(viewer) == "want":
                self.reactions[lot][viewer] = "passed"
                if self.picks.get(viewer) == lot:
                    self.picks.pop(viewer)
                passed = True
            if self.person_ids.get(viewer) == SAMPLE_PERSON:
                self.sample_in.get(lot, set()).discard(viewer)
                return 200, {"ok": True}
            ok = self.sched.tap_out(lot, viewer) or passed
        return (200 if ok else 409), {"ok": ok}

    def report(self):
        with self.lock:
            rep = self.sched.report(exclude=(SAMPLE_VIEWER,))
            rep["look_starts"] = self.look_starts
            rep["starts"] += rep["look_starts"]          # each look is one more credit
            return rep

    STREAM_REPORT_S = 20

    def report_stream_lot(self, viewer, lot):
        """r29 (02 ADV-02-1 + 13 ADV-13-2 r28, P0): she presses Next here and in Whatnot, so the two drift. A viewer who
        sees Whatnot already on a later lot says so in one tap; two such viewers within 20 s alert the seller at once,
        instead of the 90 s guess."""
        with self.lock:
            s = self.sched
            if self.ended or not s.current_lot:
                return 409, {"message": "The show isn't live."}
            if lot not in s.order or lot in s.skipped or s.order.index(lot) <= s.current_idx:
                return 400, {"message": "That lot isn't later in tonight's line-up."}
            self.stream_reports[viewer] = (lot, self.clock())
        return 200, {"ok": True}

    def _stream_ahead(self):
        """Under the lock: the later lot that 2+ viewers said Whatnot is on in the last 20 s, or None."""
        s, now, n = self.sched, self.clock(), {}
        for lot, t in self.stream_reports.values():
            if now - t <= self.STREAM_REPORT_S and lot in s.order and s.order.index(lot) > s.current_idx:
                n[lot] = n.get(lot, 0) + 1
        if not n:
            return None
        lot, k = max(n.items(), key=lambda x: x[1])
        if k < 2:
            return None
        return {"lot": lot, "n": k, "position": s.order.index(lot) + 1, "title": (self.lots.get(lot) or {}).get("title", "")}

    def next_lot(self):
        with self.lock:
            s = self.sched
            self.stream_reports.clear()
            i = s.current_idx + 1
            while i < len(s.order) and s.order[i] in s.skipped:
                i += 1
            if i >= len(s.order):
                return 409, {"message": "That was the last lot."}
            s.open_lot(s.order[i])
            # r9 (13 P0, 02): "Hold it for me" before the show IS the commitment. When her held lot goes up she is
            # in at once, so she never has to leave Whatnot during its ~15 s bid timer.
            for viewer, x in self.reactions.get(s.order[i], {}).items():
                if x == "want":
                    self.tap_in(viewer, s.order[i])
            pings = self._pings_for_next(i)
        if pings:
            threading.Thread(target=self._send_pings, args=(pings,), daemon=True).start()
        return 200, {"current": s.order[i]}

    def push_subscribe(self, viewer, sub, on=True):
        with self.lock:
            if self.ended:
                return 409, {"message": "This show has ended."}
            if not on:
                self.push_subs.pop(viewer, None)
                return 200, {"ok": True}
            if not webpush.valid_subscription(sub):
                return 400, {"message": "This browser's push address isn't one we can use."}
            self.push_subs[viewer] = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}}
        return 200, {"ok": True}

    def _pings_for_next(self, i):
        """Under the lock: lot i just went up, so the next lot that will go up is one ahead. Every viewer who rang
        the bell on that piece and turned pings on gets one, once."""
        s = self.sched
        j = i + 1
        while j < len(s.order) and s.order[j] in s.skipped:
            j += 1
        if j >= len(s.order):
            return []
        lot = s.order[j]
        meta = self.lots.get(lot) or {}
        pos = j + 1
        out = []
        for viewer, x in self.reactions.get(lot, {}).items():
            if x != "want" or viewer not in self.push_subs or (viewer, lot) in self.pushed:
                continue
            self.pushed.add((viewer, lot))
            # r27: say "ready" only when her own try-on is (a belled piece can be failed, held or still rendering)
            pv = SAMPLE_VIEWER if self.person_ids.get(viewer) == SAMPLE_PERSON else viewer
            j = s.jobs.get(f"{self.id}-{lot}-{pv}")
            ready = lot not in self.held_lots and bool(j and j.state in ("check_passed", "shown") and j.result_url)
            body = ("your try-on is ready. Tap to see it on you, then back to the show." if ready
                    else "it goes up after this lot. Tap to see it, then back to the show.")
            out.append((viewer, dict(self.push_subs[viewer]), {
                "title": f"Lot {pos} is next" + (f" · {self.seller}" if self.seller else ""),
                "body": f"{meta.get('title', 'Your piece')}: {body}",
                "url": f"/?lot={lot}", "tag": f"lot-{lot}"}))
        return out

    def _send_pings(self, pings):
        for viewer, sub, payload in pings:
            code = self.push_send(self.vapid, sub, payload)
            if code in (404, 410):                 # the browser dropped the subscription
                with self.lock:
                    if self.push_subs.get(viewer, {}).get("endpoint") == sub["endpoint"]:
                        self.push_subs.pop(viewer, None)

    def end(self):
        """Wipe viewer photos from memory. Logs keep viewer tokens only, no images."""
        with self.lock:
            self.ended = True
            # r19 (02/03 r19): End show wiped who used the model before the recap counted them, so the recap said
            # "0 used the model" and fewer hearts than the live console. Keep per-lot counts only, no viewer ids.
            self.sample_hearted_at_end = {l: sum(1 for v, ls in self.sample_hearts.items() if l in ls and self.person_ids.get(v) == SAMPLE_PERSON)
                                          for l in self.lots}
            self.person_ids.clear()
            self.preview_cache.clear()
            self.looks.clear()
            self.sample_hearts.clear()
            self.push_subs.clear()
            self.stream_reports.clear()
            # nicknames stay: they are what the seller already sees in the stream chat, and the recap needs them
            for j in self.sched.jobs.values():
                j.person_img = "wiped"
        return 200, {"ok": True, "note": "Viewer photos wiped here. Clothsy ids stop working after 24 h; files are deleted within 35 days."}

    def tick(self):
        with self.lock:
            if not self.ended:
                self.sched.tick()
        self.warm_previews()
        self.poll_looks()


class _Unlocked:
    """Wraps the API client for the scheduler: start/get release the show's RLock (if this thread holds it once)
    for the duration of the HTTP call, then take it back. The scheduler re-checks a job's state after each call."""
    def __init__(self, client, lock):
        self._c, self._lock = client, lock

    def __getattr__(self, name):
        f = getattr(self._c, name)
        if name not in ("start", "get"):
            return f

        def call(*a, **k):
            try:
                self._lock.release()
            except RuntimeError:                 # not held by this thread: call as is
                return f(*a, **k)
            try:
                return f(*a, **k)
            finally:
                self._lock.acquire()
        return call


def make_handler(show: Show, seller_token: str):
    class H(BaseHTTPRequestHandler):
        server_version = "LotAhead"

        def log_message(self, fmt, *a):          # no request logs with cookies or paths of photos
            pass

        def _send(self, code, obj=None, body=None, ctype="application/json", headers=None):
            data = body if body is not None else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            if "Cache-Control" not in (headers or {}):
                self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _viewer(self, create=False):
            c = SimpleCookie(self.headers.get("Cookie", ""))
            v = c["la_v"].value if "la_v" in c else None
            if v and ID_RE.match(v) and v.startswith("v"):
                return v, None
            if not create:
                return None, None
            v = "v" + secrets.token_hex(8)
            return v, {"Set-Cookie": f"la_v={v}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400"}

        def _body(self, limit):
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                return None
            return self.rfile.read(n) if n else b""

        def _json(self):
            raw = self._body(MAX_JSON)
            try:
                return json.loads(raw or b"{}")
            except ValueError:
                return None

        def _seller_ok(self):
            return bool(seller_token) and secrets.compare_digest(self.headers.get("X-Seller-Token", ""), seller_token)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":                  # uptime checks: no API call, no cookie, no show state
                return self._send(200, {"ok": True})
            if path == "/api/show":
                v, _ = self._viewer()
                return self._send(200, show.view(v))
            if path == "/api/preview":
                v, _ = self._viewer()
                lot = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("lot", [""])[0]
                if not v or not ID_RE.match(lot) or lot not in show.lots:
                    return self._send(404, {"message": "Not found."})
                got = show.preview_bytes(v, lot)
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path == "/api/look":
                v, _ = self._viewer()
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                base, top = q.get("base", [""])[0], q.get("top", [""])[0]
                if not v or not ID_RE.match(base) or not ID_RE.match(top):
                    return self._send(404, {"message": "Not found."})
                got = show.look_bytes(v, base, top)
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path in ("/api/stage", "/api/stage_image"):
                # r14 (13 ADV-13-3): a stream overlay (OBS browser source) shows the lot on stage on a body, hands-free.
                # Public on purpose: it is what every stream viewer sees anyway. Held lots are never shown.
                with show.lock:
                    cur = show.sched.current_lot if not show.ended else None
                    meta = show.lots.get(cur) if cur else None
                got = show.seller_preview(cur) if cur and cur not in show.held_lots else None
                if path == "/api/stage":
                    return self._send(200, {"lot": cur if got else None, "title": (meta or {}).get("title"),
                                            "photo": "/" + meta["photo"] if meta else None,
                                            "measurements": (meta or {}).get("measurements"), "size": (meta or {}).get("size"),
                                            "price": (meta or {}).get("price")})
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path == "/api/showcase":
                lid = show.showcase_lot()
                got = show.seller_preview(lid) if lid else None
                if not got and lid and lid in show.saved_renders:      # before tonight's check of it is in
                    got = (show.saved_renders[lid].read_bytes(), "image/jpeg")
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path == "/api/onmodel":
                # r25 (13 r24 P0): anyone on the show page may see the shared model's checked render of a lot
                v, _ = self._viewer()
                lot = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("lot", [""])[0]
                # r26 (03 r25 ADV-03-2): the shared model's render is public like the cold-screen showcase, so a late
                # joiner with no cookie yet sees it on her first screen
                page = show.view(v) if ID_RE.match(lot) and lot in show.lots else None
                ok = page and any(l["id"] == lot and l["model_ok"] for l in page["lots"])
                got = show.seller_preview(lot) if ok else None
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path == "/api/model_preview":
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                lot = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("lot", [""])[0]
                got = show.seller_preview(lot) if ID_RE.match(lot) and lot in show.lots else None
                if not got:
                    return self._send(404, {"message": "Not found."})
                return self._send(200, body=got[0], ctype=got[1])
            if path in ("/api/console", "/api/report"):
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                return self._send(200, show.console() if path == "/api/console" else show.report())
            return self._static(path)

        def do_POST(self):
            path = self.path.split("?")[0]
            if path == "/api/photo":
                v, hdr = self._viewer(create=True)
                blob = self._body(MAX_PHOTO)
                if blob is None:
                    return self._send(413, {"code": "IMAGE_TOO_LARGE", "message": ERROR_TEXT["IMAGE_TOO_LARGE"]}, headers=hdr)
                code, obj = show.set_photo(v, blob)
                return self._send(code, obj, headers=hdr)
            if path == "/api/handle":
                v, hdr = self._viewer(create=True)
                d = self._json()
                h = str((d or {}).get("handle", "")).strip().lstrip("@")
                if not HANDLE_RE.match(h):
                    return self._send(400, {"message": "Use letters, digits, dot, dash or underscore, up to 30."}, headers=hdr)
                with show.lock:
                    show.handles[v] = "@" + h
                return self._send(200, {"ok": True}, headers=hdr)
            if path == "/api/forget":
                v, _ = self._viewer()
                if not v:
                    return self._send(200, {"ok": True})
                return self._send(*show.forget(v))
            if path == "/api/push":
                v, _ = self._viewer()
                if not v:
                    return self._send(403, {"message": "Ring the bell on a piece first."})
                d = self._json() or {}
                return self._send(*show.push_subscribe(v, d.get("subscription"), on=bool(d.get("on", True))))
            if path == "/api/sample":
                v, hdr = self._viewer(create=True)
                code, obj = show.use_sample(v)
                return self._send(code, obj, headers=hdr)
            if path == "/api/react":
                v, _ = self._viewer()
                d = self._json()
                if not v or not isinstance(d, dict) or not ID_RE.match(str(d.get("lot", ""))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.react(v, d["lot"], bool(d.get("want"))))
            if path == "/api/look":
                v, _ = self._viewer()
                d = self._json()
                if not v or not isinstance(d, dict) or not ID_RE.match(str(d.get("base", ""))) or not ID_RE.match(str(d.get("top", ""))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.combine(v, d["base"], d["top"]))
            if path == "/api/stream_lot":
                v, _ = self._viewer()
                d = self._json()
                if not v or not isinstance(d, dict) or not ID_RE.match(str(d.get("lot", ""))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.report_stream_lot(v, d["lot"]))
            if path == "/api/callme":
                v, _ = self._viewer()
                d = self._json()
                if not v or not isinstance(d, dict) or not ID_RE.match(str(d.get("lot", ""))) or not isinstance(d.get("on"), bool):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.callme(v, d["lot"], d["on"]))
            if path == "/api/pick":
                v, _ = self._viewer()
                d = self._json()
                lot = d.get("lot") if isinstance(d, dict) else ""
                if not v or (lot is not None and not ID_RE.match(str(lot))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.pick(v, lot))
            if path in ("/api/heart", "/api/unheart", "/api/in", "/api/out"):
                v, _ = self._viewer()
                d = self._json()
                if not v or not isinstance(d, dict) or not ID_RE.match(str(d.get("lot", ""))):
                    return self._send(400, {"message": "Bad request."})
                if path == "/api/heart":
                    return self._send(*show.heart(v, d["lot"]))
                if path == "/api/unheart":
                    return self._send(*show.unheart(v, d["lot"]))
                if path == "/api/out":
                    return self._send(*show.tap_out(v, d["lot"]))
                return self._send(*show.tap_in(v, d["lot"]))
            if path in ("/api/lot_add", "/api/lot_remove"):
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
                if path == "/api/lot_remove":
                    return self._send(*show.remove_lot(q.get("lot", ""))) if ID_RE.match(q.get("lot", "")) else self._send(400, {"message": "Bad request."})
                blob = self._body(MAX_PHOTO)
                if blob is None:
                    return self._send(413, {"message": "That photo is too large (4 MB at most)."})
                return self._send(*show.add_lot(q, blob))
            if path == "/api/texture":
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                d = self._json() or {}
                if not ID_RE.match(str(d.get("lot", ""))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.texture_lot(d["lot"], bool(d.get("on", True)), str(d.get("kind") or "fabric")))
            if path == "/api/hold":
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                d = self._json() or {}
                if not ID_RE.match(str(d.get("lot", ""))):
                    return self._send(400, {"message": "Bad request."})
                return self._send(*show.hold_lot(d["lot"], bool(d.get("hold", True))))
            if path in ("/api/next", "/api/skip", "/api/unskip", "/api/reorder", "/api/end"):
                if not self._seller_ok():
                    return self._send(403, {"message": "Seller only."})
                d = self._json() or {}
                if path == "/api/next":
                    return self._send(*show.next_lot())
                if path == "/api/end":
                    return self._send(*show.end())
                with show.lock:
                    if path == "/api/unskip" and d.get("lot") in show.lots:
                        show.sched.unskip(d["lot"])
                        return self._send(200, {"ok": True})
                    if path == "/api/skip" and d.get("lot") in show.lots:
                        show.sched.skip_lot(d["lot"])
                        return self._send(200, {"ok": True})
                    order = d.get("order")
                    if path == "/api/reorder" and isinstance(order, list) and sorted(order) == sorted(show.lots):
                        show.sched.reorder(order)
                        return self._send(200, {"ok": True})
                return self._send(400, {"message": "Bad request."})
            return self._send(404, {"message": "Not found."})

        def _static(self, path):
            if path in ("/", ""):
                path = "/index.html"
            elif path == "/seller":
                path = "/seller.html"
            elif path == "/overlay":
                path = "/overlay.html"
            elif path == "/stand-in-stream":       # film only: the neutral page "bid in the stream" opens (no third-party marks)
                path = "/stand-in-stream.html"
            base = (ROOT / "shows") if path.startswith("/shows/") else WEB
            rel = path[len("/shows/"):] if base != WEB else path.lstrip("/")
            target = (base / rel).resolve()
            if not str(target).startswith(str(base.resolve()) + os.sep) or not target.is_file():
                return self._send(404, {"message": "Not found."})
            types = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                     ".jpg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml",
                     ".webmanifest": "application/manifest+json"}
            if target.suffix not in types:
                return self._send(404, {"message": "Not found."})
            # 19.12 final judges (load time): every reload fetched ~2 MB of lot photos again under no-store. Photos and
            # icons never change under the same name, so the browser may keep them a day; pages, scripts and styles stay no-store.
            keep = {"Cache-Control": "public, max-age=86400"} if target.suffix in (".jpg", ".png", ".svg") else None
            return self._send(200, body=target.read_bytes(), ctype=types[target.suffix], headers=keep)
    return H


class ShowPool:
    """Public test access (rules: free to test for judges until judging ends). One in-memory show served every
    visitor, so one judge pressing End show ended it for all. In pool mode each visitor gets a fresh show of the same
    spec (cookie la_s), with its own seller token shown once on /try. Shows expire after TTL_S; at most MAX live."""
    TTL_S = 3 * 3600
    MAX = 40

    def __init__(self, spec, client, demo, clock=time.time):
        self.spec, self.client, self.demo, self.clock = spec, client, demo, clock
        self.shows = {}                 # id -> (Show, seller_token, handler class, created)
        self.lock = threading.Lock()

    def new(self):
        with self.lock:
            now = self.clock()
            for k in [k for k, x in self.shows.items() if now - x[3] > self.TTL_S]:
                del self.shows[k]
            if len(self.shows) >= self.MAX:
                oldest = min(self.shows, key=lambda k: self.shows[k][3])
                del self.shows[oldest]
            sid = "s" + secrets.token_hex(8)
            spec = dict(self.spec, id=f"{self.spec.get('id', 'show')}_{sid}")
            show = Show(spec, self.client, demo=self.demo)
            show.prepare()
            token = secrets.token_urlsafe(12)
            self.shows[sid] = (show, token, make_handler(show, token), now)
            return sid, token

    def get(self, sid):
        with self.lock:
            x = self.shows.get(sid) if sid else None
            return x if x and self.clock() - x[3] <= self.TTL_S else None

    def tick(self):
        with self.lock:
            shows = [x[0] for x in self.shows.values()]
        for s in shows:
            s.tick()


# 19.12 final judges (02 ADV-02-1 P0, 03 ADV-03-8): /try was a page of instructions and two equal buttons; a judge's
# cold test there scored 2/5. Now it opens on the product: the lot-1 try-on with the real piece beside it, one main
# button to the shopper's view, the seller console as a link, the token tucked away.
TRY_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lot Ahead · your test show</title>
<link href="https://fonts.googleapis.com/css2?family=Young+Serif&family=Instrument+Sans:wght@400;600;700&display=swap" rel="stylesheet">
<style>body{font-family:"Instrument Sans",system-ui,sans-serif;background:#2B1D2C;color:#F5F5F7;max-width:560px;margin:0 auto;padding:28px 16px 40px;line-height:1.5}
h1{font-family:"Young Serif",Georgia,serif;font-weight:400;font-size:30px;line-height:1.15;margin:0 0 8px}
.lead{color:#D9D3DC;margin:0 0 18px}.pics{display:grid;grid-template-columns:2fr 1fr;gap:8px;margin:0 0 6px}
.pics figure{margin:0;position:relative;border-radius:12px;overflow:hidden;background:#1d151f;aspect-ratio:3/4}
.pics img{width:100%;height:100%;object-fit:cover;display:block}.pics span{position:absolute;left:8px;top:8px;font-size:12px;font-weight:700;
background:rgba(20,14,22,.82);color:#E9C98F;padding:3px 8px;border-radius:6px}.cap{font-size:13px;color:#A3A3AE;margin:0 0 18px}
a.b{display:block;text-align:center;margin:0 0 12px;padding:15px 16px;border-radius:14px;background:#C9A26B;color:#23161F;font-weight:700;text-decoration:none;font-size:17px}
a.l{color:#E9C98F;font-weight:600}details{margin-top:22px;color:#A3A3AE;font-size:13px}code{color:#F5F5F7}</style></head><body>
<h1>See vintage pieces on you before the seller holds them up.</h1>
<p class="lead">Your own 5-piece test show, ready for 3 hours. Nothing to sign up for.</p>
<div class="pics"><figure><img src="/shows/demo/lot1_on_model.jpg" alt="Lot 1, the tweed blazer, on the sample model"><span>AI preview · sample model</span></figure>
<figure><img src="/shows/demo/lot1.jpg" alt="Lot 1, the seller's real photo"><span>Real</span></figure></div>
<p class="cap">A Clothsy try-on made before the lot goes up, next to the seller's real photo.</p>
<a class="b" href="/">Open the shopper's view →</a>
<p>Best at phone size. Then the <a class="l" href="/seller#t=%TOKEN%" target="_blank" rel="noopener">seller console</a> opens in a new tab of this same browser.</p>
<details><summary>Seller token and a clean start</summary><p>Seller token for this show: <code>%TOKEN%</code>. Want a clean start? Open <a class="l" href="/try">/try</a> again.</p></details>
</body></html>"""


def make_pool_handler(pool: ShowPool):
    class P(BaseHTTPRequestHandler):
        server_version = "LotAhead"

        def log_message(self, fmt, *a):
            pass

        def _sid(self):
            c = SimpleCookie(self.headers.get("Cookie", ""))
            v = c["la_s"].value if "la_s" in c else None
            return v if v and ID_RE.match(v) else None

        def _try(self):
            sid, token = pool.new()
            data = TRY_PAGE.replace("%TOKEN%", token).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Set-Cookie", f"la_s={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age={ShowPool.TTL_S}")
            self.end_headers()
            self.wfile.write(data)

        def _dispatch(self, method):
            path = urllib.parse.urlsplit(self.path).path
            if method == "GET" and path == "/health":   # uptime checks: no new show, no API call
                data = b'{"ok": true}'
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)
                return
            if method == "GET" and path == "/try":
                return self._try()
            x = pool.get(self._sid())
            if not x:
                if method == "GET" and not path.startswith("/api/"):
                    self.send_response(302); self.send_header("Location", "/try"); self.send_header("Content-Length", "0"); self.end_headers()
                    return
                data = b'{"message": "Your test show has expired. Open /try for a new one."}'
                self.send_response(410); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)
                return
            self.__class__ = x[2]                 # the show's own handler class: same request, that show's state
            return getattr(self, "do_" + method)()

        def do_GET(self):
            return self._dispatch("GET")

        def do_POST(self):
            return self._dispatch("POST")
    return P


def main():
    spec = json.loads(Path(sys.argv[1]).read_text())
    port = int(sys.argv[2]) if len(sys.argv) > 2 else int(os.environ.get("PORT", "8080"))   # PORT: hosts like Render set it
    key = os.environ.get("CLOTHSY_API_KEY")
    seller_token = os.environ.get("SELLER_TOKEN") or secrets.token_urlsafe(12)
    if key:
        client, demo = ClothsyClient(key), False
        if os.environ.get("LA_CREDIT_CAP"):      # public test access: real starts across all shows of this server
            from .clothsy import CreditCap
            client = CreditCap(client, int(os.environ["LA_CREDIT_CAP"]),
                               per_show=int(os.environ["LA_SHOW_STARTS"]) if os.environ.get("LA_SHOW_STARTS") else None,
                               floor=int(os.environ["LA_CREDIT_FLOOR"]) if os.environ.get("LA_CREDIT_FLOOR") else None)
        if os.environ.get("LA_TRYON_CACHE"):      # 11.12: same photo + same garment -> reuse the finished try-on
            client = CachedClient(client, os.environ["LA_TRYON_CACHE"])
            client.seed(ROOT / "shows" / "demo" / "tryon_seed")   # the demo show's five sample-model renders, free after a restart
    else:
        client, demo = FakeClothsy(clock=time.time, credits=spec.get("budget") or 100, **({"render_s": float(os.environ["LA_DEMO_RENDER_S"])} if os.environ.get("LA_DEMO_RENDER_S") else {})), True
        # demo only: make these lots' renders fail, to show the failure state (LA_DEMO_FAIL_LOTS=lot3,lot5)
        client.fail_lots = {x for x in os.environ.get("LA_DEMO_FAIL_LOTS", "").split(",") if x}
    if os.environ.get("LA_POOL"):            # public test access: a fresh show per visitor (see ShowPool)
        pool = ShowPool(spec, client, demo)

        def ploop():
            while True:
                pool.tick()
                time.sleep(1)
        threading.Thread(target=ploop, daemon=True).start()
        print(f"Lot Ahead pool on :{port} ({'DEMO, fake API' if demo else 'live Clothsy API'}); open /try")
        ThreadingHTTPServer(("0.0.0.0", port), make_pool_handler(pool)).serve_forever()
        return
    show = Show(spec, client, demo=demo)
    problems = show.prepare()
    for lid, code in problems:
        print(f"lot {lid}: no preview possible ({code})")

    def loop():
        while True:
            show.tick()
            time.sleep(1)
    threading.Thread(target=loop, daemon=True).start()
    print(f"Lot Ahead on :{port} ({'DEMO, fake API' if demo else 'live Clothsy API'}); seller token: {seller_token}")
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(show, seller_token)).serve_forever()


if __name__ == "__main__":
    main()
