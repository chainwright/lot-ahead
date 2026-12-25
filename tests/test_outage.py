"""25 Dec 2026: Clothsy answered 503 "Try-on is temporarily unavailable" for real. What a viewer sees then."""
import tempfile
import unittest

from lotahead.clothsy import ApiResult, CachedClient, ClothsyClient
from lotahead.scheduler import OUTAGE_TEXT, Scheduler


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class Down:
    """Uploads work or not; a start is always the API's 503."""

    def __init__(self, uploads=True):
        self.uploads, self.n = uploads, 0

    def upload(self, filename, blob=b"", ctype="image/jpeg"):
        self.n += 1
        return ApiResult(201, {"id": f"i{self.n}"}) if self.uploads else ApiResult(503, {"code": "UNAVAILABLE"})

    def start(self, *a):
        return ApiResult(503, {"code": "UNAVAILABLE"})

    def get(self, tid):
        return ApiResult(503, {"code": "UNAVAILABLE"})


def run(s, c, seconds):
    for _ in range(seconds):
        s.tick()
        c.t += 1


class OutageTest(unittest.TestCase):
    def test_unreachable_api_is_a_503_not_an_exception(self):
        api = ClothsyClient(key="k", base="http://127.0.0.1:9", timeout=2)      # nothing listens there
        for r in (api.upload("p.jpg", b"x"), api.start("p", "g", "t", "show-lot1-viewer-0001"), api.get("t"), api.account()):
            self.assertEqual((r.http, r.code), (503, "UNAVAILABLE"))
        c = Clock()
        s = Scheduler(api, c, "S1", ["L1"])
        s.heart("L1", "v1", "p", "g")
        run(s, c, 60)                                                            # the loop survives it
        self.assertEqual(s.viewer_view("v1")[0]["message"], OUTAGE_TEXT)

    def test_the_card_does_not_blame_the_photo(self):
        c = Clock()
        s = Scheduler(Down(), c, "S1", ["L1"])
        s.heart("L1", "v1", "p", "g")
        run(s, c, 60)
        v = s.viewer_view("v1")[0]
        self.assertEqual((v["state"], v["outage"], v["message"]), ("failed", True, OUTAGE_TEXT))

    def test_a_rejected_photo_is_still_about_the_photo(self):
        class Rejects(Down):
            def start(self, *a):
                return ApiResult(422, {"code": "PERSON_PHOTO_REJECTED"})
        c = Clock()
        s = Scheduler(Rejects(), c, "S1", ["L1"])
        s.heart("L1", "v1", "p", "g")
        run(s, c, 5)
        v = s.viewer_view("v1")[0]
        self.assertFalse(v["outage"])
        self.assertIn("This photo didn't work", v["message"])

    def test_sample_model_works_with_everything_down(self):
        with tempfile.TemporaryDirectory() as d:
            cl = CachedClient(Down(uploads=False), d)
            p, g = (cl.upload("x.jpg", b).body["id"] for b in (b"model", b"coat"))
            own = cl.upload("me.jpg", b"me").body["id"]
            (cl.dir / cl._key(p, g)).write_bytes(b"\x89PNG finished earlier")
            r = cl.start(p, g, "t", "show-lot1-sample-0001")
            self.assertEqual(r.http, 202)
            self.assertEqual(cl.get(r.body["id"]).body["status"], "success")
            self.assertEqual(cl.start(own, g, "t", "show-lot1-viewer-0001").http, 503)
            self.assertEqual(cl.upload("empty.jpg", b"").http, 503)              # nothing to key a preview by


if __name__ == "__main__":
    unittest.main()
