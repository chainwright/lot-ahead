"""Clothsy try-on API client (real) and a deterministic fake for tests and the bench.

Facts used here come from the sponsor docs read 2026-12-09 (see API_FACTS in the project notes):
  POST /images (multipart field `file`) -> 201 {id, expiresAt}; 30 uploads/min; free
  POST /tryons (JSON, Idempotency-Key header) -> 202 {id, status: "pending", pollUrl}
  POST /tryons/sync -> waits ~45-55 s, else 202
  GET  /tryons/{id} -> {status: pending|success|failed, resultUrl}
  GET  /account -> {credits, scope}
  Errors: 422 PERSON_PHOTO_REJECTED / IMAGE_REJECTED / GARMENT_REJECTED,
          429 RATE_LIMITED (Retry-After), 502 START_FAILED (no credit charged)
  12 try-on starts per minute per account (async and sync share it).
The key lives only on the server (env CLOTHSY_API_KEY).
"""
from __future__ import annotations

import http.client
import json
import os
import re
import uuid
import urllib.error
import urllib.request
from dataclasses import dataclass, field

BASE = "https://api.clothsyai.fabricvton.com/api/v1"
IDEM_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")     # the API's rule for Idempotency-Key


@dataclass
class ApiResult:
    http: int
    body: dict
    retry_after: float | None = None

    @property
    def code(self) -> str:
        return str(self.body.get("code", "")) if isinstance(self.body, dict) else ""


class ClothsyClient:
    """Thin HTTP client. No retries here: the scheduler owns retry policy."""

    def __init__(self, key: str | None = None, base: str = BASE, timeout: float = 75):
        self.key = key or os.environ.get("CLOTHSY_API_KEY", "")
        self.base = base
        self.timeout = timeout

    def _req(self, method, path, body=None, headers=None, files=None) -> ApiResult:
        h = {"Authorization": f"Bearer {self.key}"}
        h.update(headers or {})
        data = None
        if files:
            boundary = uuid.uuid4().hex
            name, blob, ctype = files
            data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                    f"Content-Type: {ctype}\r\n\r\n").encode() + blob + f"\r\n--{boundary}--\r\n".encode()
            h["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                return ApiResult(resp.status, json.loads(resp.read() or b"{}"))
        except urllib.error.HTTPError as e:
            ra = e.headers.get("Retry-After") if e.headers else None
            try:
                js = json.loads(e.read() or b"{}")
            except ValueError:
                js = {}
            return ApiResult(e.code, js, float(ra) if ra else None)
        except (OSError, ValueError, http.client.HTTPException):
            # 25.12, Clothsy outage: a refused connection, a timeout or a cut-off body used to raise through the tick
            # loop and stop every show on this server. To the scheduler it is the API's own 503.
            return ApiResult(503, {"code": "UNAVAILABLE"})

    def upload(self, filename: str, blob: bytes, ctype: str = "image/jpeg") -> ApiResult:
        return self._req("POST", "/images", files=(filename, blob, ctype))

    def start(self, person_id: str, garment_id: str, title: str, idem: str) -> ApiResult:
        if not IDEM_RE.match(idem):
            raise ValueError(f"Idempotency-Key must be 8-128 of [A-Za-z0-9_-]: {idem!r}")
        return self._req("POST", "/tryons", {"personImageId": person_id, "garmentImageId": garment_id,
                                             "title": title[:120], "consent": True},
                         {"Idempotency-Key": idem})

    def start_sync(self, person_id: str, garment_id: str, title: str, idem: str) -> ApiResult:
        if not IDEM_RE.match(idem):
            raise ValueError(f"Idempotency-Key must be 8-128 of [A-Za-z0-9_-]: {idem!r}")
        return self._req("POST", "/tryons/sync", {"personImageId": person_id, "garmentImageId": garment_id,
                                                  "title": title[:120], "consent": True},
                         {"Idempotency-Key": idem})

    def get(self, tryon_id: str) -> ApiResult:
        return self._req("GET", f"/tryons/{tryon_id}")

    def account(self) -> ApiResult:
        return self._req("GET", "/account")


@dataclass
class FakeClothsy:
    """Deterministic stand-in. `clock` is a callable returning seconds.

    script: optional dict idem -> list of http codes to return on successive start() calls
            (e.g. [429, 202] = rate-limited once, then accepted).
    render_s: seconds from start to success.
    """
    clock: callable
    render_s: float = 19.0
    credits: int = 100
    script: dict = field(default_factory=dict)
    rejected_garments: set = field(default_factory=set)
    rejected_people: set = field(default_factory=set)
    fail_render: set = field(default_factory=set)       # idem keys whose render ends "failed"
    fail_lots: set = field(default_factory=set)         # lot ids whose renders end "failed" for every viewer
    starts: list = field(default_factory=list)           # (t, show-lot-viewer) of accepted starts
    wire_keys: list = field(default_factory=list)        # the full Idempotency-Key of each accepted start
    _jobs: dict = field(default_factory=dict)
    _by_idem: dict = field(default_factory=dict)
    _calls: dict = field(default_factory=dict)

    def upload(self, filename, blob=b"", ctype="image/jpeg"):
        if filename in self.rejected_people:
            return ApiResult(422, {"code": "PERSON_PHOTO_REJECTED"})
        if filename in self.rejected_garments:
            return ApiResult(422, {"code": "GARMENT_REJECTED"})
        return ApiResult(201, {"id": f"img_{filename}"})

    def _start(self, person_id, garment_id, title, idem):
        # like the real API: a known key returns the old job, whatever images come with it this time
        if idem in self._by_idem:                      # idempotent replay: same job, no new charge
            jid = self._by_idem[idem]
            return ApiResult(202, {"id": jid, "status": "pending"})
        heart = "-".join(idem.split("-")[:3])          # script is per heart, whatever key the caller sends
        seq = self.script.get(idem) or self.script.get(heart)
        n = self._calls.get(heart, 0)
        self._calls[heart] = n + 1
        if seq and n < len(seq) and seq[n] != 202 and idem not in self._by_idem:
            code = seq[n]
            if code == 429:
                return ApiResult(429, {"code": "RATE_LIMITED"}, retry_after=5.0)
            if code == 502:
                return ApiResult(502, {"code": "START_FAILED"})
            if code == "ghost502":                      # started on their side, but we saw a 502
                jid = f"t_{len(self._jobs) + 1}"
                self._jobs[jid] = {"t0": self.clock(), "idem": heart, "garment": garment_id,
                                   "person": person_id, "charged": False}
                self._by_idem[idem] = jid
                self.starts.append((self.clock(), heart)); self.wire_keys.append(idem)
                return ApiResult(502, {"code": "START_FAILED"})
            return ApiResult(code, {"code": "ERROR"})
        if self.credits <= 0:
            return ApiResult(402, {"code": "INSUFFICIENT_CREDITS"})
        jid = f"t_{len(self._jobs) + 1}"
        self._jobs[jid] = {"t0": self.clock(), "idem": heart, "garment": garment_id, "person": person_id,
                           "charged": False}
        self._by_idem[idem] = jid
        self.starts.append((self.clock(), heart)); self.wire_keys.append(idem)
        return ApiResult(202, {"id": jid, "status": "pending"})

    def start(self, person_id, garment_id, title, idem):
        return self._start(person_id, garment_id, title, idem)

    def start_sync(self, person_id, garment_id, title, idem):
        return self._start(person_id, garment_id, title, idem)

    def get(self, tryon_id):
        j = self._jobs.get(tryon_id)
        if not j:
            return ApiResult(404, {"code": "NOT_FOUND"})
        if self.clock() - j["t0"] < self.render_s:
            return ApiResult(200, {"id": tryon_id, "status": "pending"})
        if j["idem"] in self.fail_render or any(f"-{l}-" in j["idem"] for l in self.fail_lots):
            return ApiResult(200, {"id": tryon_id, "status": "failed", "message": "render failed"})
        if not j["charged"]:
            j["charged"] = True
            self.credits -= 1                           # 1 credit per finished try-on
            if os.environ.get("LA_COUNT_TRYONS"):       # 11.12: how many credits a capture run really costs
                with open(os.environ["LA_COUNT_TRYONS"], "a") as f:
                    f.write(f"{j['person']} {j['garment']} {j['idem']}\n")
        return ApiResult(200, {"id": tryon_id, "status": "success",
                               "resultUrl": f"https://fake.local/{tryon_id}.png",
                               "garmentId": j["garment"], "personId": j["person"]})

    def account(self):
        return ApiResult(200, {"credits": self.credits, "scope": "fake"})


class CachedClient:
    """Wraps a client and keeps finished try-ons on disk, keyed by the image bytes (person, garment).

    11.12: a capture run costs 8 credits (5 sample-model previews + 3 hearts) and the first trial key had 2 left (the contest key with 100 credits came 10.12; demo shows are pre-cached so judges' runs cost little).
    The same model photo on the same garment gives the same preview, so the second run should cost nothing.
    Opt-in (LA_TRYON_CACHE=<dir>); only the server's preview download writes into the cache."""

    PREFIX = "https://tryon-cache.local/"
    LOCAL = "local:"                            # an image Clothsy never received (its upload was down)

    def __init__(self, inner, folder):
        from pathlib import Path
        self.inner, self.dir = inner, Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.img_hash: dict[str, str] = {}      # uploaded image id -> sha256 of its bytes
        self.job_key: dict[str, str] = {}       # live try-on id -> cache key
        self.url_key: dict[str, str] = {}       # live result URL -> cache key
        self.hits = 0
        # r12: a cache hit is instant, so screens of the waiting states never happen in a cached capture.
        # LA_TRYON_CACHE_DELAY=<s> replays a hit as "processing" for that long (a replay, not a measurement).
        import os, time
        self.delay = float(os.environ.get("LA_TRYON_CACHE_DELAY") or 0)
        self._clock = time.monotonic
        self.hit_at: dict[str, float] = {}

    def __getattr__(self, name):                # account(), anything else: straight through
        return getattr(self.inner, name)

    def seed(self, folder) -> int:
        """19.12: the cache lives in /tmp on the host and is gone after every restart or deploy, so the first visitor
        after one paid 5 credits again for the demo show's sample-model previews (30 credits left before judging).
        Copies finished try-ons shipped with the repo (same key format) into the cache when missing; returns how many."""
        from pathlib import Path
        src, n = Path(folder), 0
        if not src.is_dir():
            return 0
        for f in src.iterdir():
            if re.fullmatch(r"[0-9a-f]{24}_[0-9a-f]{24}", f.name) and not (self.dir / f.name).is_file():
                (self.dir / f.name).write_bytes(f.read_bytes()); n += 1
        return n

    def upload(self, filename, blob=b"", ctype="image/jpeg"):
        import hashlib
        r = self.inner.upload(filename, blob, ctype)
        if r.http == 201 and isinstance(r.body, dict) and r.body.get("id"):
            self.img_hash[r.body["id"]] = hashlib.sha256(blob).hexdigest()[:24]
        elif r.http >= 500 and blob:
            # 25.12: uploads down too. A local id keeps finished previews (the sample model on the demo lots) working
            # from disk; anything not on disk gets the API's own 503 from _start and never leaves this server.
            h = hashlib.sha256(blob).hexdigest()[:24]
            lid = self.LOCAL + uuid.uuid4().hex
            self.img_hash[lid] = h
            return ApiResult(201, {"id": lid})
        return r

    def _key(self, person_id, garment_id):
        p, g = self.img_hash.get(person_id), self.img_hash.get(garment_id)
        return f"{p}_{g}" if p and g else None

    def _start(self, fn, person_id, garment_id, title, idem):
        key = self._key(person_id, garment_id)
        if key and (self.dir / key).is_file():
            self.hits += 1
            self.hit_at["cache:" + key] = self._clock()
            return ApiResult(202, {"id": "cache:" + key, "status": "pending"})
        if str(person_id).startswith(self.LOCAL) or str(garment_id).startswith(self.LOCAL):
            return ApiResult(503, {"code": "UNAVAILABLE"})
        r = fn(person_id, garment_id, title, idem)
        if key and r.http == 202 and isinstance(r.body, dict) and r.body.get("id"):
            self.job_key[r.body["id"]] = key
        return r

    def start(self, person_id, garment_id, title, idem):
        return self._start(self.inner.start, person_id, garment_id, title, idem)

    def start_sync(self, person_id, garment_id, title, idem):
        return self._start(self.inner.start_sync, person_id, garment_id, title, idem)

    def get(self, tryon_id):
        if str(tryon_id).startswith("cache:"):
            key = tryon_id[6:]
            if self.delay and self._clock() - self.hit_at.get(tryon_id, 0) < self.delay:
                return ApiResult(200, {"id": tryon_id, "status": "processing"})
            return ApiResult(200, {"id": tryon_id, "status": "success", "resultUrl": self.PREFIX + key})
        r = self.inner.get(tryon_id)
        if r.http == 200 and isinstance(r.body, dict) and r.body.get("status") == "success":
            key = self.job_key.get(tryon_id)
            if key and r.body.get("resultUrl"):
                self.url_key[r.body["resultUrl"]] = key
        return r

    def cached_preview(self, url):
        if not str(url).startswith(self.PREFIX):
            return None
        key = url[len(self.PREFIX):]
        if not re.fullmatch(r"[0-9a-f]{24}_[0-9a-f]{24}", key):
            return None
        f = self.dir / key
        return f.read_bytes() if f.is_file() else None

    def remember_preview(self, url, blob):
        key = self.url_key.get(url)
        if key and blob:
            (self.dir / key).write_bytes(blob)


class CreditCap:
    """Public test access: every visitor gets a fresh show with its own budget, so the per-show ledger alone could
    spend the whole account. This caps real try-on starts across all shows of one server; past the cap a start gets
    the API's own 402 INSUFFICIENT_CREDITS, which the scheduler already turns into "starts stopped" with a sentence.
    Put it INSIDE CachedClient, so cache hits (the demo's known photo + garment pairs) never count."""

    def __init__(self, inner, cap: int, per_show: int | None = None, floor: int | None = None, clock=None):
        import threading, time
        self.inner, self.cap, self.used = inner, int(cap), 0
        # 19.12 final judges (05): the cap above lives in memory and resets on every restart, while the account had 30
        # credits left for the judging week. So two more guards, both optional: real starts per test show (one visitor
        # cannot spend the account), and a floor on the account's real balance (GET /account, read at most once a minute).
        self.per_show = per_show
        self.floor = floor
        self.by_show: dict[str, int] = {}
        self.clock = clock or time.monotonic
        self._bal: tuple[float, int | None] = (-1e9, None)
        self.lock = threading.Lock()

    def __getattr__(self, name):
        return getattr(self.inner, name)

    @staticmethod
    def _show_of(idem: str) -> str:
        # Idempotency-Key = show-lot-viewer-hash (scheduler.Job.wire_idem); lot, viewer and hash carry no dashes
        return idem.rsplit("-", 3)[0] if idem.count("-") >= 3 else idem

    def _balance(self):
        now = self.clock()
        if now - self._bal[0] < 60:
            return self._bal[1]
        r = self.inner.account()
        credits = r.body.get("credits") if r.http == 200 and isinstance(r.body, dict) else None
        self._bal = (now, credits)
        return credits

    def _start(self, fn, *a):
        show = self._show_of(str(a[3] if len(a) > 3 else ""))
        out = ApiResult(402, {"code": "INSUFFICIENT_CREDITS", "message": "This public demo has used its try-on credits for now."})
        if self.floor is not None:
            bal = self._balance()
            if bal is not None and bal <= self.floor:
                return out
        with self.lock:
            if self.used >= self.cap:
                return out
            if self.per_show is not None and self.by_show.get(show, 0) >= self.per_show:
                return ApiResult(402, {"code": "INSUFFICIENT_CREDITS", "message": f"This test show has used its {self.per_show} try-ons of your own photo."})
            self.used += 1
            self.by_show[show] = self.by_show.get(show, 0) + 1
        r = fn(*a)
        with self.lock:
            if r.http not in (200, 201, 202):
                self.used -= 1               # nothing was charged
                self.by_show[show] -= 1
            elif self.floor is not None and self._bal[1] is not None:
                self._bal = (self._bal[0], self._bal[1] - 1)   # this start costs one credit
        return r

    def start(self, person_id, garment_id, title, idem):
        return self._start(self.inner.start, person_id, garment_id, title, idem)

    def start_sync(self, person_id, garment_id, title, idem):
        return self._start(self.inner.start_sync, person_id, garment_id, title, idem)
