"""CachedClient: a finished try-on is reused for the same (person bytes, garment bytes); no second charge."""
import tempfile, unittest
from lotahead.clothsy import CachedClient, FakeClothsy


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.t = [0.0]
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_once(self, c, person=b"model", garment=b"coat", idem="show-lot1-sample-0001"):
        p = c.upload("p.jpg", person).body["id"]
        g = c.upload("g.jpg", garment).body["id"]
        r = c.start(p, g, "t", idem)
        self.assertEqual(r.http, 202)
        self.t[0] += 30
        res = c.get(r.body["id"])
        self.assertEqual(res.body["status"], "success")
        return res.body["resultUrl"]

    def test_second_run_is_free_and_served_from_disk(self):
        f1 = FakeClothsy(clock=lambda: self.t[0], credits=10)
        c1 = CachedClient(f1, self.tmp.name)
        url = self.run_once(c1)
        self.assertEqual(f1.credits, 9)
        self.assertIsNone(c1.cached_preview(url))          # real URL: the server downloads it
        c1.remember_preview(url, b"\x89PNG preview")
        # a new server, new upload ids, same bytes
        f2 = FakeClothsy(clock=lambda: self.t[0], credits=10)
        c2 = CachedClient(f2, self.tmp.name)
        url2 = self.run_once(c2, idem="show-lot1-sample-0002")
        self.assertEqual(f2.credits, 10)                    # no charge
        self.assertEqual(c2.hits, 1)
        self.assertEqual(c2.cached_preview(url2), b"\x89PNG preview")

    def test_other_bytes_miss(self):
        f1 = FakeClothsy(clock=lambda: self.t[0], credits=10)
        c1 = CachedClient(f1, self.tmp.name)
        url = self.run_once(c1)
        c1.remember_preview(url, b"x")
        f2 = FakeClothsy(clock=lambda: self.t[0], credits=10)
        c2 = CachedClient(f2, self.tmp.name)
        self.run_once(c2, person=b"another viewer", idem="show-lot1-v2-0001")
        self.assertEqual(f2.credits, 9)
        self.assertEqual(c2.hits, 0)

    def test_cache_url_cannot_escape_folder(self):
        c = CachedClient(FakeClothsy(clock=lambda: 0), self.tmp.name)
        self.assertIsNone(c.cached_preview(CachedClient.PREFIX + "../../etc/passwd"))


if __name__ == "__main__":
    unittest.main()


class TestCacheDelay(unittest.TestCase):
    def test_hit_replays_processing_until_delay(self):
        import os
        os.environ["LA_TRYON_CACHE_DELAY"] = "20"
        try:
            import tempfile
            from lotahead.clothsy import CachedClient
            d = tempfile.mkdtemp()
            t = [100.0]
            class Inner:
                def upload(self, f, blob=b"", ctype=""):
                    from lotahead.clothsy import ApiResult
                    return ApiResult(201, {"id": "img-" + str(len(blob))})
                def start(self, *a):
                    raise AssertionError("cache hit must not call the API")
            c = CachedClient(Inner(), d)
            c._clock = lambda: t[0]
            p, g = c.upload("p", b"aa").body["id"], c.upload("g", b"bbb").body["id"]
            open(os.path.join(d, c._key(p, g)), "wb").write(b"img")
            tid = c.start(p, g, "x", "k").body["id"]
            self.assertEqual(c.get(tid).body["status"], "processing")
            t[0] += 21
            self.assertEqual(c.get(tid).body["status"], "success")
        finally:
            os.environ.pop("LA_TRYON_CACHE_DELAY", None)


class SeedTest(unittest.TestCase):
    """19.12: the host's cache folder is empty after a restart; the shipped seed must cover every demo lot on the sample model."""

    def test_seed_covers_the_demo_show_and_costs_nothing(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        spec = json.loads((root / "shows" / "demo.json").read_text())
        with tempfile.TemporaryDirectory() as d:
            c = CachedClient(FakeClothsy(clock=lambda: 0.0), d)
            self.assertEqual(c.seed(root / "shows" / "demo" / "tryon_seed"), len(spec["lots"]))
            self.assertEqual(c.seed(root / "shows" / "demo" / "tryon_seed"), 0)     # already there: nothing copied twice
            p = c.upload("sample_model.jpg", (root / "web" / "sample" / "model.jpg").read_bytes()).body["id"]
            for i, lot in enumerate(spec["lots"]):
                g = c.upload(f"{lot['id']}.jpg", (root / lot["photo"]).read_bytes()).body["id"]
                r = c.start(p, g, lot["title"], f"seed-{i}")
                self.assertTrue(str(r.body["id"]).startswith("cache:"), lot["id"])
            self.assertEqual(c.hits, len(spec["lots"]))

    def test_missing_seed_folder_is_harmless(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(CachedClient(FakeClothsy(clock=lambda: 0.0), d).seed(d + "/nope"), 0)
