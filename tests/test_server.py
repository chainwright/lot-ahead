import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from lotahead.clothsy import FakeClothsy
from lotahead.server import Show, make_handler, SAMPLE_VIEWER

SPEC = json.loads((Path(__file__).resolve().parent.parent / "shows" / "demo.json").read_text())
SPEC.pop("held", None)   # the public demo ships with lot3 hidden; behaviour tests start from a show with every lot open
BARE = {k: v for k, v in SPEC.items() if k not in ("showcase_still", "saved_renders", "showcase")}
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t




def make_show(spec=None, **fake):
    c = Clock()
    f = FakeClothsy(clock=c, credits=1000, **fake)
    s = Show(spec or SPEC, f, clock=c, demo=True)
    s.prepare()
    return c, f, s


def run(s, c, seconds):
    for _ in range(int(seconds)):
        s.tick()
        c.t += 1


class TestShow(unittest.TestCase):
    def test_heart_needs_photo_then_preview_appears(self):
        c, f, s = make_show()
        self.assertEqual(s.heart("vaaa", "lot1")[0], 409)
        self.assertEqual(s.set_photo("vaaa", JPEG)[0], 200)
        self.assertEqual(s.heart("vaaa", "lot1")[0], 200)
        run(s, c, 40)
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]
        self.assertEqual(mine["mine"]["state"], "check_passed")
        self.assertTrue(mine["mine"]["preview"])
        self.assertIsNotNone(mine["ready_in_s"])

    def test_photo_type_and_size_checked_before_upload(self):
        c, f, s = make_show()
        self.assertEqual(s.set_photo("vaaa", b"GIF89a....")[1]["code"], "UNSUPPORTED_IMAGE")
        self.assertEqual(s.set_photo("vaaa", JPEG + b"0" * (4 * 1024 * 1024))[1]["code"], "IMAGE_TOO_LARGE")

    def test_rejected_person_photo_has_plain_message(self):
        c, f, s = make_show(rejected_people={"vbbb.jpg"})
        code, obj = s.set_photo("vbbb", JPEG)
        self.assertEqual(code, 422)
        self.assertIn("head to mid-thigh", obj["message"])

    def test_fourth_heart_refused_with_sentence(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG)
        for l in ("lot1", "lot2", "lot3"):
            s.heart("vaaa", l)
        code, obj = s.heart("vaaa", "lot4")
        self.assertEqual(code, 409)
        self.assertIn("3", obj["message"])

    def test_next_skips_skipped_lots_and_stops_at_end(self):
        c, f, s = make_show()
        s.sched.skip_lot("lot2")
        self.assertEqual(s.next_lot()[1]["current"], "lot1")
        self.assertEqual(s.next_lot()[1]["current"], "lot3")
        for _ in range(3):
            s.next_lot()
        self.assertEqual(s.next_lot()[0], 409)

    def test_end_wipes_photos_and_stops_starts(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG)
        s.heart("vaaa", "lot1")
        s.end()
        self.assertEqual(s.person_ids, {})
        self.assertTrue(all(j.person_img == "wiped" for j in s.sched.jobs.values()))
        run(s, c, 30)
        self.assertEqual(len(f.starts), 0)
        self.assertEqual(s.heart("vaaa", "lot2")[0], 409)

    def test_bad_key_stops_starts_and_console_says_why(self):
        c, f, s = make_show(script={"demo_show_1-lot1-vaaa": [401]})
        s.set_photo("vaaa", JPEG)
        s.heart("vaaa", "lot1")
        run(s, c, 5)
        self.assertEqual(s.console()["show"]["stopped"], "ERROR")
        self.assertTrue(s.sched.credits_stopped)

    def test_server_errors_are_retried_with_same_key(self):
        c, f, s = make_show(script={"demo_show_1-lot1-vaaa": [500, 503, 202]})
        s.set_photo("vaaa", JPEG)
        s.heart("vaaa", "lot1")
        run(s, c, 80)
        self.assertEqual(s.sched.jobs["demo_show_1-lot1-vaaa"].state, "check_passed")
        self.assertEqual([k for _, k in f.starts].count("demo_show_1-lot1-vaaa"), 1)

    def test_sample_mode_renders_each_lot_once_for_everyone(self):
        c, f, s = make_show()
        self.assertTrue(s.sample_id)
        for v in ("vs1", "vs2", "vs3", "vs4"):
            s.use_sample(v)
            for l in ("lot1", "lot2", "lot3"):
                self.assertEqual(s.heart(v, l)[0], 200)
            self.assertEqual(s.heart(v, "lot4")[0], 409)
        run(s, c, 60)
        self.assertEqual(len(f.starts), len(SPEC["lots"]))        # one shared render per lot, not per viewer
        mine = [l for l in s.view("vs2")["lots"] if l["mine"]]
        self.assertEqual(sorted(l["id"] for l in mine), ["lot1", "lot2", "lot3"])
        self.assertTrue(all(l["mine"]["preview"] for l in mine))

    def test_sample_viewers_not_counted_as_real_previews(self):
        c, f, s = make_show()
        s.use_sample("vs1"); s.heart("vs1", "lot1")
        s.set_photo("vreal", JPEG); s.heart("vreal", "lot1")
        run(s, c, 60)
        row = s.console()["rows"][0]
        self.assertEqual((row["hearted"], row["sample_hearted"]), (1, 1))
        self.assertEqual(s.tap_in("vs1", "lot1")[0], 200)
        self.assertIn("viewer vs1", s.console()["rows"][0]["in"])
        s.sched.open_lot("lot1")
        self.assertEqual(s.report()["ready_before_open_share"], 1.0)

    def test_forget_drops_unstarted_and_blocks_new_hearts(self):
        c, f, s = make_show()
        for v in range(15):
            s.set_photo(f"vq{v}", JPEG); s.heart(f"vq{v}", "lot5")
        s.set_photo("vme", JPEG); s.heart("vme", "lot5")
        mine = [l for l in s.view("vme")["lots"] if l["id"] == "lot5"][0]
        self.assertGreater(mine["ahead"], 0)                     # honest queue position before any start
        s.forget("vme")
        run(s, c, 120)
        self.assertNotIn("demo_show_1-lot5-vme", [k for _, k in f.starts])
        self.assertEqual(s.heart("vme", "lot5")[0], 409)

    def test_in_allowed_while_preview_still_making(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1")
        s.next_lot()
        self.assertEqual(s.tap_in("vaaa", "lot1")[0], 200)
        run(s, c, 60)                                             # the render still finishes after I'm in
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]["mine"]
        self.assertTrue(mine["in"] and mine["preview"])

    def test_in_rate_counts_who_saw_it_on_themselves(self):
        # r12: the seller's numbers split "in" by whether the viewer had seen her own preview
        c, f, s = make_show()
        for v in ("vaaa", "vbbb"):
            s.set_photo(v, JPEG); s.heart(v, "lot1")
        run(s, c, 60)                                             # both previews ready
        s.set_photo("vccc", JPEG); s.heart("vccc", "lot1")        # hearted late: no preview yet
        s.next_lot()
        s.tap_in("vaaa", "lot1"); s.tap_in("vccc", "lot1")
        row = s.console()["rows"][0]
        self.assertEqual((row["saw_preview"], row["in_with_preview"]), (2, 1))
        self.assertEqual(row["no_preview"], 1)

    def test_lead_time_and_ready_in_time(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1")
        run(s, c, 60)                                            # ready ~20 s in, then 40 s of waiting
        s.next_lot()
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]
        self.assertTrue(mine["lead_final"])
        self.assertGreater(mine["lead_s"], 30)
        self.assertEqual(s.console()["show"]["ready_in_time"], 1.0)

    def test_render_time_on_screen(self):
        # final round 01 ADV-01-3: Clothsy's own time (started -> ready) per preview; a cache hit says reused
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1")
        run(s, c, 60)
        lot = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]
        self.assertFalse(lot["reused"])
        self.assertTrue(19 <= lot["render_s"] <= 22, lot["render_s"])     # fake renders in 19 s, polled every 3 s
        s.sched.jobs[f"{s.id}-lot1-vaaa"].tryon_id = "cache:abc_def"
        lot = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]
        self.assertEqual((lot["reused"], lot["render_s"]), (True, None))
        s.heart("vaaa", "lot2")
        lot2 = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot2"][0]
        self.assertEqual((lot2["reused"], lot2["render_s"]), (None, None))    # not ready yet: nothing to say

    def test_eta_from_seller_pace(self):
        c, f, s = make_show()
        s.next_lot(); c.t += 120; s.next_lot(); c.t += 30          # 2 min per lot, 30 s into lot 2
        lots = {l["id"]: l for l in s.view(None)["lots"]}
        self.assertIsNone(lots["lot1"]["eta_s"])
        self.assertEqual(lots["lot3"]["eta_s"], 90)
        self.assertEqual(lots["lot5"]["eta_s"], 330)


class TestHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.f, cls.show = make_show()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.show, "tok_seller"))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        data = r.read()
        return r.status, r.getheader("Set-Cookie"), data

    def test_viewer_flow_over_http(self):
        st, cookie, _ = self.req("POST", "/api/photo", JPEG, {"Content-Type": "image/jpeg"})
        self.assertEqual(st, 200)
        ck = cookie.split(";")[0]
        st, _, _ = self.req("POST", "/api/heart", json.dumps({"lot": "lot3"}), {"Cookie": ck})
        self.assertEqual(st, 200)
        st, _, data = self.req("GET", "/api/show", headers={"Cookie": ck})
        body = json.loads(data)
        self.assertEqual(body["viewer"]["hearts"], 1)
        self.assertTrue(body["show"]["demo"])

    def test_cold_showcase_bytes_are_the_saved_render_in_demo(self):
        # r25 (03 r24 ADV-03-3): after the fake check passed, /api/showcase served the garment photo as "AI preview"
        run(self.show, self.c, 60)
        st, _, data = self.req("GET", "/api/showcase?lot=lot1")
        self.assertEqual(st, 200)
        self.assertEqual(data, (Path(__file__).resolve().parent.parent / "shows" / "demo" / f"{SPEC['showcase']}_on_model.jpg").read_bytes())

    def test_model_stand_in_while_her_own_is_made(self):
        # r25 (13 r24 P0): a viewer with her own photo may see the shared model's checked render of a lot;
        # never a held lot, never without a viewer cookie
        c, f, show = make_show()
        run(show, c, 60)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(show, "tok_seller"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def req(path, headers=None, method="GET", body=None):
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                conn.request(method, path, body=body, headers=headers or {})
                r = conn.getresponse()
                return r.status, r.getheader("Set-Cookie"), r.read()
            _, cookie, _ = req("/api/photo", {"Content-Type": "image/jpeg"}, "POST", JPEG)
            ck = cookie.split(";")[0]
            lots = json.loads(req("/api/show", {"Cookie": ck})[2])["lots"]
            self.assertTrue(all(l["model_ok"] for l in lots))
            st, _, data = req("/api/onmodel?lot=lot2", {"Cookie": ck})
            self.assertEqual(st, 200)
            self.assertEqual(data, show.seller_preview("lot2")[0])
            self.assertNotEqual(show.seller_preview("lot1")[0], show.seller_preview("lot2")[0])
            self.assertEqual(show.seller_preview("lot1")[0], (Path(__file__).resolve().parent.parent / "shows" / "demo" / "lot1_on_model.jpg").read_bytes())   # seller stage too
            st, _, data = req("/api/onmodel?lot=lot1", {"Cookie": ck})                  # demo: the saved real render
            self.assertEqual(data, (Path(__file__).resolve().parent.parent / "shows" / "demo" / "lot1_on_model.jpg").read_bytes())
            self.assertEqual([l["model_demo"] for l in lots if l["id"] in ("lot1", "lot2")], [False, True])
            self.assertEqual(req("/api/onmodel?lot=lot2")[0], 200)                 # public, like the showcase (late joiner)
            show.hold_lot("lot2", True)
            self.assertEqual(req("/api/onmodel?lot=lot2", {"Cookie": ck})[0], 404)  # held by the seller
            lots = json.loads(req("/api/show", {"Cookie": ck})[2])["lots"]
            self.assertFalse([l for l in lots if l["id"] == "lot2"][0]["model_ok"])
        finally:
            srv.shutdown()

    def test_fabric_note_reaches_every_viewer_card(self):
        # r26 (02 r25 ADV-02-4, 13 ADV-13-7): the seller marks a flattened fabric once; viewers' lots carry it
        self.assertEqual(self.req("POST", "/api/texture", json.dumps({"lot": "lot1"}))[0], 403)
        self.assertEqual(self.req("POST", "/api/texture", json.dumps({"lot": "lot1", "on": True}), {"X-Seller-Token": "tok_seller"})[0], 200)
        lots = json.loads(self.req("GET", "/api/show")[2])["lots"]
        self.assertEqual([l["id"] for l in lots if l["texture_note"]], ["lot1"])
        self.assertTrue([r for r in json.loads(self.req("GET", "/api/console", headers={"X-Seller-Token": "tok_seller"})[2])["rows"] if r["lot"] == "lot1"][0]["texture_note"])
        self.req("POST", "/api/texture", json.dumps({"lot": "lot1", "on": False}), {"X-Seller-Token": "tok_seller"})
        self.assertFalse(any(l["texture_note"] for l in json.loads(self.req("GET", "/api/show")[2])["lots"]))

    def test_seller_routes_need_token(self):
        self.assertEqual(self.req("GET", "/api/console")[0], 403)
        self.assertEqual(self.req("POST", "/api/end", "{}", {"X-Seller-Token": "nope"})[0], 403)
        self.assertEqual(self.req("GET", "/api/console", headers={"X-Seller-Token": "tok_seller"})[0], 200)

    def test_static_cannot_escape(self):
        for p in ("/../lotahead/server.py", "/shows/../lotahead/server.py", "/%2e%2e/LICENSE", "/shows/demo.json", "/../shows/demo/lot1.jpg"):
            self.assertEqual(self.req("GET", p)[0], 404, p)
        self.assertEqual(self.req("GET", "/shows/demo/lot1.jpg")[0], 200)
        # 19.12: photos may be cached a day; pages and API answers never
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/shows/demo/lot1.jpg"); r = conn.getresponse(); r.read()
        self.assertEqual(r.getheader("Cache-Control"), "public, max-age=86400")
        conn.request("GET", "/"); r = conn.getresponse(); r.read()
        self.assertEqual(r.getheader("Cache-Control"), "no-store")

    def test_handle_shows_in_seller_console(self):
        st, cookie, _ = self.req("POST", "/api/photo", JPEG, {"Content-Type": "image/jpeg"})
        ck = cookie.split(";")[0]
        self.assertEqual(self.req("POST", "/api/handle", json.dumps({"handle": "<script>"}), {"Cookie": ck})[0], 400)
        self.assertEqual(self.req("POST", "/api/handle", json.dumps({"handle": "@jo.vintage"}), {"Cookie": ck})[0], 200)
        self.req("POST", "/api/heart", json.dumps({"lot": "lot5"}), {"Cookie": ck})
        with self.show.lock:
            self.show.sched.jobs[[k for k in self.show.sched.jobs if k.endswith(ck.split("=")[1]) and "lot5" in k][0]].mark("check_passed", 0)
            self.show.sched.open_lot("lot5")
        self.assertEqual(self.req("POST", "/api/in", json.dumps({"lot": "lot5"}), {"Cookie": ck})[0], 200)
        _, _, data = self.req("GET", "/api/console", headers={"X-Seller-Token": "tok_seller"})
        row = [r for r in json.loads(data)["rows"] if r["lot"] == "lot5"][0]
        self.assertIn("@jo.vintage", row["in"])

    def test_preview_only_for_its_owner(self):
        st, cookie, _ = self.req("POST", "/api/photo", JPEG, {"Content-Type": "image/jpeg"})
        ck = cookie.split(";")[0]
        self.req("POST", "/api/heart", json.dumps({"lot": "lot2"}), {"Cookie": ck})
        self.assertEqual(self.req("GET", "/api/preview?lot=lot2", headers={"Cookie": ck})[0], 404)   # not ready yet
        with self.show.lock:
            j = [x for k, x in self.show.sched.jobs.items() if k.endswith(ck.split("=")[1]) and "lot2" in k][0]
            j.result_url = "https://fake.local/x.png"; j.mark("check_passed", 0)
        self.assertEqual(self.req("GET", "/api/preview?lot=lot2", headers={"Cookie": ck})[0], 200)
        self.assertEqual(self.req("GET", "/api/preview?lot=lot2", headers={"Cookie": "la_v=vsomeoneelse1"})[0], 404)
        self.assertEqual(self.req("GET", "/api/preview?lot=../x", headers={"Cookie": ck})[0], 404)

    def test_bad_lot_id_rejected(self):
        st, cookie, _ = self.req("POST", "/api/sample")
        self.assertIn(st, (200, 503))
        self.assertEqual(self.req("POST", "/api/heart", json.dumps({"lot": "../x"}),
                                  {"Cookie": (cookie or "la_v=vabc").split(";")[0]})[0], 400)


class TestUndoIn(unittest.TestCase):
    def test_undo_in_removes_name_from_seller_list(self):
        c, f, s = make_show()
        s.set_photo("vviewer0003", JPEG)
        s.heart("vviewer0003", "lot1")
        run(s, c, 5)
        self.assertEqual(s.tap_in("vviewer0003", "lot1")[0], 200)
        self.assertEqual(len(s.console()["rows"][0]["in"]), 1)
        self.assertEqual(s.tap_out("vviewer0003", "lot1")[0], 200)
        self.assertEqual(s.console()["rows"][0]["in"], [])
        self.assertEqual(s.tap_out("vviewer0003", "lot1")[0], 409)   # nothing to undo


class TestPreviewCache(unittest.TestCase):
    """10.12 live run: every page refresh re-downloaded the preview from the API, so 'Ready' showed an empty frame.
    Now a finished preview is fetched once in the background and served from memory; End show wipes it."""
    def test_live_preview_warmed_once_and_wiped_at_end(self):
        import time as _t
        import lotahead.server as srv
        calls = []
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 50

        class R:
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return png

        real = srv.urllib.request.urlopen
        srv.urllib.request.urlopen = lambda url, timeout=0: calls.append(url) or R()
        try:
            c = Clock()
            s = Show(SPEC, FakeClothsy(clock=c, credits=1000), clock=c, demo=False)
            s.prepare()
            s.set_photo("vviewer0001", JPEG)
            s.heart("vviewer0001", "lot1")
            run(s, c, 120)
            key = f"{s.id}-lot1-vviewer0001"
            mine = s.sched.jobs[key].result_url
            for _ in range(100):                     # background warm-up thread
                if key in s.preview_cache: break
                _t.sleep(0.02)
            self.assertIn(key, s.preview_cache)
            for _ in range(3):
                self.assertEqual(s.preview_bytes("vviewer0001", "lot1")[0], png)
            self.assertEqual(calls.count(mine), 1)   # one download, however often the page refreshes
            s.end()
            self.assertIsNone(s.preview_bytes("vviewer0001", "lot1"))
            self.assertEqual(s.preview_cache, {})
        finally:
            srv.urllib.request.urlopen = real


class TestSlowApiDoesNotBlockPages(unittest.TestCase):
    """10.12 live run: with the API answering in seconds, every page request waited 2-4.5 s behind the show lock."""
    def test_page_answers_while_a_poll_is_waiting(self):
        import time as _t
        c = Clock()
        f = FakeClothsy(clock=c, credits=1000)
        s = Show(SPEC, f, clock=c, demo=False)
        s.prepare()
        s.set_photo("vviewer0002", JPEG)
        s.heart("vviewer0002", "lot1")
        run(s, c, 1)                               # started
        real_get = f.get
        f.get = lambda *a, **k: (_t.sleep(1.0), real_get(*a, **k))[1]
        c.t += 10
        th = threading.Thread(target=s.tick); th.start()
        _t.sleep(0.2)                              # tick is now inside the slow poll
        t0 = _t.time(); s.console(); took = _t.time() - t0
        th.join()
        self.assertLess(took, 0.3)


if __name__ == "__main__":
    unittest.main()


class TestCallOut(unittest.TestCase):
    def test_ready_names_only_named_viewers_with_ready_preview(self):
        c, f, s = make_show()
        for v in ("vaaa", "vbbb"):
            s.set_photo(v, JPEG); s.heart(v, "lot2")
        s.handles["vaaa"] = "@maya"                 # vbbb chose no name: never called out
        row = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual(row["ready_names"], [])   # not ready yet
        run(s, c, 40)
        row = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual(row["ready_names"], ["@maya"])

    def test_in_with_preview_counted(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1")
        run(s, c, 40)
        s.next_lot()
        s.tap_in("vaaa", "lot1")
        row = [r for r in s.console()["rows"] if r["lot"] == "lot1"][0]
        self.assertEqual(len(row["in"]), 1)
        self.assertEqual(row["in_with_preview"], 1)


class TestSellerHold(unittest.TestCase):
    """r6: the seller checks each lot's model preview before Start and can hold a lot whose render misses."""

    def test_model_preview_flag_then_hold_blocks_new_hearts(self):
        c, f, s = make_show()
        run(s, c, 60)                                   # shared model renders finish
        row = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertTrue(row["model_preview"])
        self.assertIsNotNone(s.seller_preview("lot2"))
        s.hold_lot("lot2", True)
        s.set_photo("vaaa", JPEG)
        code, obj = s.heart("vaaa", "lot2")
        self.assertEqual(code, 409)
        self.assertIn("held", obj["message"])
        self.assertTrue([r for r in s.console()["rows"] if r["lot"] == "lot2"][0]["held_by_seller"])

    def test_hold_hides_a_ready_preview_and_frees_the_heart(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot2")
        run(s, c, 40)
        s.hold_lot("lot2", True)
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot2"][0]["mine"]
        self.assertIsNone(mine["preview"])
        self.assertEqual(mine["state"], "held")
        self.assertIsNone(s.preview_bytes("vaaa", "lot2"))
        s.unheart("vaaa", "lot2")
        self.assertEqual(s.view("vaaa")["viewer"]["hearts"], 0)

    def test_release_lets_hearts_through_again(self):
        c, f, s = make_show()
        s.hold_lot("lot3", True); s.hold_lot("lot3", False)
        s.set_photo("vaaa", JPEG)
        self.assertEqual(s.heart("vaaa", "lot3")[0], 200)


class TestSampleModelIsARealPhoto(unittest.TestCase):
    """10.12: web/sample/model.png was a 60x80 placeholder; the fake API took it, the live API rejected every
    shared render, so 'See it on a model' and the seller's check never worked live."""

    def test_sample_model_file_is_a_full_size_photo(self):
        import struct
        root = Path(__file__).resolve().parent.parent / "web" / "sample"
        files = [p for p in (root / "model.jpg", root / "model.png") if p.exists()]
        self.assertTrue(files)
        blob = files[0].read_bytes()
        self.assertGreater(len(blob), 20_000)
        if blob[:4] == b"\x89PNG":
            w, h = struct.unpack(">II", blob[16:24])
        else:                                     # JPEG: walk to the SOF marker
            i = 2
            while i < len(blob):
                marker, size = blob[i + 1], struct.unpack(">H", blob[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", blob[i + 5:i + 9]); break
                i += 2 + size
        self.assertGreaterEqual(h, 512)


class TestReaction(unittest.TestCase):
    """r7 (seat 02): the try-on drives a decision the seller sees."""

    def test_still_want_it_counts_for_the_seller(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot2"); s.handles["vaaa"] = "@maya"
        self.assertEqual(s.react("vaaa", "lot2", True)[0], 409)       # no preview yet: nothing to react to
        run(s, c, 40)
        self.assertEqual(s.react("vaaa", "lot2", True)[0], 200)
        row = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual((row["want"], row["not_on_me"], row["want_names"]), (1, 0, ["@maya"]))
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot2"][0]["mine"]
        self.assertTrue(mine["want"])

    def test_not_on_me_frees_the_heart(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG)
        for l in ("lot1", "lot2", "lot4"):
            s.heart("vaaa", l)
        run(s, c, 40)
        self.assertEqual(s.react("vaaa", "lot2", False)[0], 200)
        self.assertEqual(s.view("vaaa")["viewer"]["hearts"], 2)
        self.assertEqual(s.heart("vaaa", "lot5")[0], 200)            # the freed heart is usable
        row = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual(row["not_on_me"], 1)

    def test_held_counts_as_in_when_the_lot_goes_up(self):
        """r9 (13 P0, 02): no tap needed during the ~15 s Whatnot timer for a lot she held."""
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1"); s.heart("vaaa", "lot2"); s.handles["vaaa"] = "@maya"
        s.set_photo("vbbb", JPEG); s.heart("vbbb", "lot1")
        run(s, c, 40)
        s.react("vaaa", "lot1", True)                    # held
        s.react("vbbb", "lot1", False)                   # not on me: must not be put in
        s.next_lot()                                     # lot1 on stage
        row = [r for r in s.console()["rows"] if r["lot"] == "lot1"][0]
        self.assertEqual(row["in"], ["@maya"])
        mine = [l for l in s.view("vaaa")["lots"] if l["id"] == "lot1"][0]["mine"]
        self.assertTrue(mine["in"] and mine["want"])
        row2 = [r for r in s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual(row2["in"], [])                 # only the lot on stage

    def test_delete_photo_drops_her_reactions(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1"); run(s, c, 40)
        s.react("vaaa", "lot1", True)
        s.forget("vaaa")
        row = [r for r in s.console()["rows"] if r["lot"] == "lot1"][0]
        self.assertEqual(row["want"], 0)


class TestR13(unittest.TestCase):
    """r13: cold-screen showcase, a way back to the stream, and honest recap counts."""

    def test_showcase_is_first_checked_lot_and_skips_held(self):
        c, f, s = make_show(BARE)
        self.assertIsNone(s.view(None)["show"]["showcase"])          # nothing rendered yet
        run(s, c, 60)
        self.assertEqual(s.view(None)["show"]["showcase"], "lot1")
        s.hold_lot("lot1", True)
        self.assertEqual(s.view(None)["show"]["showcase"], "lot2")
        s.end()
        self.assertIsNone(s.showcase_lot())

    def test_saved_render_fills_the_cold_screen_until_the_check_is_in(self):
        # r24 (03 r23 ADV-03-1): a fresh server showed a first screen with no try-on for the first minute
        # r26 (03 r25 ADV-03-3): the show's chosen lot (the sweater, lot 4) leads, not simply lot 1
        c, f, s = make_show(dict(SPEC, showcase="lot4"))   # r30: demo now leads with lot 1; the rule is tested on lot 4
        self.assertEqual(s.showcase_lot(), "lot4")                     # saved render, nothing live yet
        self.assertIsNone(s.seller_preview("lot4"))                    # the seller still waits for her own check
        run(s, c, 60)
        self.assertEqual(s.showcase_lot(), "lot4")                     # tonight's check is in
        s.hold_lot("lot4", True)
        self.assertEqual(s.showcase_lot(), "lot1")                     # a hidden piece is never the showcase
        s.end()
        self.assertIsNone(s.showcase_lot())

    def test_demo_keeps_the_saved_render_after_the_fake_check(self):
        # r25 (03 r24 ADV-03-3): on the fake API the check "render" is the garment photo; the cold screen showed it as "AI preview"
        c, f, s = make_show(dict(SPEC, showcase="lot4"))   # r30: demo now leads with lot 1; the rule is tested on lot 4
        run(s, c, 60)
        self.assertEqual(s.showcase_lot(), "lot4")
        self.assertFalse(s.view(None)["show"]["showcase_demo"])
        c2, f2, s2 = make_show(BARE); run(s2, c2, 60)
        self.assertTrue(s2.view(None)["show"]["showcase_demo"])

    def test_live_the_chosen_lot_leads_once_its_check_passed(self):
        # r26: off the fake API, the chosen lot leads as soon as tonight's own check of it is in, not lot 1
        c = Clock(); f = FakeClothsy(clock=c, credits=1000)
        s = Show(dict(SPEC, showcase="lot4"), f, clock=c, demo=False); s.prepare()
        self.assertEqual(s.showcase_lot(), "lot4")                     # saved render until then
        run(s, c, 60)
        self.assertEqual(s.showcase_lot(), "lot4")
        self.assertEqual(Show(BARE, FakeClothsy(clock=c, credits=1000), clock=c, demo=False).showcase_lot(), None)

    def test_recap_keeps_model_hearts_after_end(self):
        # r19 (02/03 r19): live console 1/2/-/2 vs recap 1/1/-/1, "0 used the model": End wiped them first
        c, f, s = make_show()
        s.use_sample("vm")
        for lot in ("lot2", "lot4"):
            s.heart("vm", lot)
        before = {r["lot"]: r["sample_hearted"] for r in s.console()["rows"]}
        self.assertEqual(before["lot2"], 1)
        s.end()
        after = {r["lot"]: r["sample_hearted"] for r in s.console()["rows"]}
        self.assertEqual(after, before)
        self.assertEqual(s.sample_hearts, {})        # the viewer ids themselves are gone

    def test_hold_takes_the_bells_off_that_piece(self):
        # r19 bench B7: the seller must not be told to call someone for a piece whose previews she just hid
        c, f, s = make_show()
        s.set_photo("v1", JPEG); s.heart("v1", "lot2"); s.handles["v1"] = "@maya"
        run(s, c, 120)
        self.assertEqual(s.callme("v1", "lot2", True)[0], 200)
        row = lambda: next(r for r in s.console()["rows"] if r["lot"] == "lot2")
        self.assertEqual(row()["want_names"], ["@maya"])
        s.hold_lot("lot2", True)
        self.assertEqual(row()["want_names"], [])
        self.assertEqual(row()["want"], 0)

    def test_view_marks_held_lots_for_the_late_joiner_screen(self):
        # r19: the late-joiner screen must not offer a piece the seller held previews for
        c, f, s = make_show()
        s.hold_lot("lot2", True)
        held = {l["id"]: l["held"] for l in s.view(None)["lots"]}
        self.assertTrue(held["lot2"]); self.assertFalse(held["lot1"])

    def test_stream_url_only_https(self):
        c = Clock()
        bad = dict(SPEC, stream_url="javascript:alert(1)")
        self.assertIsNone(Show(bad, FakeClothsy(clock=c, credits=10), clock=c, demo=True).stream_url)
        self.assertEqual(make_show()[2].view(None)["show"]["stream_url"], SPEC["stream_url"])

    def test_in_wanted_counts_held_not_tapped(self):
        c, f, s = make_show()
        s.set_photo("vaaa", JPEG); s.heart("vaaa", "lot1")
        s.set_photo("vbbb", JPEG); s.heart("vbbb", "lot1")
        run(s, c, 40)
        s.react("vaaa", "lot1", True)                    # held before the show
        s.next_lot()
        s.tap_in("vbbb", "lot1")                          # tapped I'm in on stage
        row = [r for r in s.console()["rows"] if r["lot"] == "lot1"][0]
        self.assertEqual((len(row["in"]), row["in_wanted"]), (2, 1))


class TestR15Pick(unittest.TestCase):
    """r15 (02 r14 ADV-02-2): 'Which one?' - she picks the one piece she will bid on."""

    def setUp(self):
        self.c, self.f, self.s = make_show()
        self.s.set_photo("vaaa", JPEG)
        for lot in ("lot1", "lot2"):
            self.s.heart("vaaa", lot)

    def mine(self, lot):
        return [l for l in self.s.view("vaaa")["lots"] if l["id"] == lot][0]["mine"]

    def test_no_pick_before_preview(self):
        self.assertEqual(self.s.pick("vaaa", "lot1")[0], 409)

    def test_pick_is_one_and_a_want(self):
        run(self.s, self.c, 60)
        self.s.handles["vaaa"] = "@dana"
        self.assertEqual(self.s.pick("vaaa", "lot1")[0], 200)
        self.assertEqual(self.s.pick("vaaa", "lot2")[0], 200)          # a second pick moves it
        self.assertFalse(self.mine("lot1")["pick"])
        self.assertFalse(self.mine("lot1")["want"])                     # moving the star takes its want along
        self.assertTrue(self.mine("lot2")["pick"] and self.mine("lot2")["want"])
        row = [r for r in self.s.console()["rows"] if r["lot"] == "lot2"][0]
        self.assertEqual((row["picked"], row["pick_names"]), (1, ["@dana"]))

    def test_not_on_me_and_forget_clear_it(self):
        run(self.s, self.c, 60)
        self.s.pick("vaaa", "lot1")
        self.s.react("vaaa", "lot1", False)
        self.assertNotIn("vaaa", self.s.picks)
        self.s.pick("vaaa", "lot2")
        self.s.forget("vaaa")
        self.assertNotIn("vaaa", self.s.picks)

    def test_clear_and_gone(self):
        run(self.s, self.c, 60)
        self.s.pick("vaaa", "lot1")
        self.assertEqual(self.s.pick("vaaa", None)[0], 200)
        self.assertNotIn("vaaa", self.s.picks)
        self.assertFalse(self.mine("lot1")["want"])
        self.assertIsNotNone(self.mine("lot1")["preview"])               # the heart and preview stay
        self.s.next_lot(); self.s.next_lot()                         # lot1 went up and is gone
        self.assertEqual(self.s.pick("vaaa", "lot1")[0], 409)


class TestR19CallMe(unittest.TestCase):
    """r19: one word for 'I want this one' - 'Call me when it's up', several pieces, off keeps the heart."""

    def setUp(self):
        self.c, self.f, self.s = make_show()
        self.s.set_photo("vaaa", JPEG)
        for lot in ("lot1", "lot2"):
            self.s.heart("vaaa", lot)

    def mine(self, lot):
        return [l for l in self.s.view("vaaa")["lots"] if l["id"] == lot][0]["mine"]

    def test_needs_preview(self):
        self.assertEqual(self.s.callme("vaaa", "lot1", True)[0], 409)

    def test_several_on_and_off_keeps_heart(self):
        run(self.s, self.c, 60)
        self.assertEqual(self.s.callme("vaaa", "lot1", True)[0], 200)
        self.assertEqual(self.s.callme("vaaa", "lot2", True)[0], 200)
        self.assertTrue(self.mine("lot1")["want"] and self.mine("lot2")["want"])
        self.assertEqual(self.s.callme("vaaa", "lot1", False)[0], 200)
        self.assertFalse(self.mine("lot1")["want"])
        self.assertIsNotNone(self.mine("lot1")["preview"])              # heart and preview stay
        self.assertTrue(self.mine("lot2")["want"])

    def test_counts_in_when_it_goes_up_and_not_after(self):
        run(self.s, self.c, 60)
        self.s.callme("vaaa", "lot1", True)
        self.s.next_lot()
        row = [r for r in self.s.console()["rows"] if r["lot"] == "lot1"][0]
        self.assertEqual(len(row["in"]), 1)
        self.s.next_lot()
        self.assertEqual(self.s.callme("vaaa", "lot1", True)[0], 409)    # gone up

    def test_not_now_drops_her_name_and_says_passed(self):
        """Film check 12.12: after "Not now" the seller's card still read "@maya asked for this one"."""
        run(self.s, self.c, 60)
        self.s.handles["vaaa"] = "@maya"
        self.s.callme("vaaa", "lot1", True); self.s.callme("vaaa", "lot2", True)
        self.s.next_lot()
        row = lambda lot: [r for r in self.s.console()["rows"] if r["lot"] == lot][0]
        self.assertEqual(row("lot1")["want_names"], ["@maya"])
        self.assertEqual(self.s.tap_out("vaaa", "lot1")[0], 200)
        self.assertEqual(row("lot1")["want_names"], [])
        self.assertEqual(row("lot1")["in"], [])
        self.assertTrue(self.mine("lot1")["passed"] and not self.mine("lot1")["want"])
        self.assertTrue(self.mine("lot2")["want"])                       # her next piece is untouched
        self.assertEqual(self.s.callme("vaaa", "lot1", True)[0], 200)    # Undo while it is still up
        self.assertFalse(self.mine("lot1")["passed"])
        self.s.next_lot()
        self.assertEqual(len(row("lot2")["in"]), 1)                      # the bell on lot 2 still counts her in


class TestR15Look(unittest.TestCase):
    """r15 (02 ADV-02-3): 'Wear it with' - one piece rendered over her try-on of another."""

    def setUp(self):
        self.c, self.f, self.s = make_show()
        self.s.set_photo("vaaa", JPEG)
        for lot in ("lot1", "lot2", "lot3"):
            self.s.heart("vaaa", lot)

    def test_needs_both_previews(self):
        self.assertEqual(self.s.combine("vaaa", "lot1", "lot2")[0], 409)

    def test_look_renders_on_her_try_on_and_costs_one(self):
        run(self.s, self.c, 60)
        before = len(self.f.starts)
        self.assertEqual(self.s.combine("vaaa", "lot1", "lot2"), (200, {"ok": True, "state": "rendering"}))
        self.assertEqual(len(self.f.starts), before + 1)
        job = self.f._jobs[f"t_{len(self.f._jobs)}"]
        self.assertTrue(job["person"].startswith("img_look-lot1"))      # her lot-1 try-on is the person image
        self.assertEqual(job["garment"], self.s.garment_ids["lot2"])
        self.assertEqual(self.s.combine("vaaa", "lot1", "lot2")[0], 200)   # same look again: no new start
        self.assertEqual(len(self.f.starts), before + 1)
        run(self.s, self.c, 30)
        self.assertEqual(self.s.view("vaaa")["viewer"]["looks"][0]["state"], "ready")
        self.assertIsNotNone(self.s.look_bytes("vaaa", "lot1", "lot2"))
        self.assertEqual(self.s.report()["look_starts"], 1)

    def test_cap_sample_and_wipe(self):
        run(self.s, self.c, 60)
        self.s.combine("vaaa", "lot1", "lot2"); self.s.combine("vaaa", "lot2", "lot3")
        self.assertEqual(self.s.combine("vaaa", "lot3", "lot1")[0], 409)        # two per show
        self.s.use_sample("vbbb")
        self.assertEqual(self.s.combine("vbbb", "lot1", "lot2")[0], 409)        # the model can't have looks
        self.s.forget("vaaa")
        self.assertEqual(self.s.looks, {})
        self.s.set_photo("vccc", JPEG); self.s.heart("vccc", "lot1"); self.s.heart("vccc", "lot2")
        run(self.s, self.c, 60); self.s.combine("vccc", "lot1", "lot2"); run(self.s, self.c, 30)
        self.s.end()
        self.assertIsNone(self.s.look_bytes("vccc", "lot1", "lot2"))
        self.assertEqual(self.s.report()["look_starts"], 3)              # counted after End show wiped them


class TestR15AddLot(unittest.TestCase):
    """r15 (02/03 r15 P0): the seller adds a piece from her phone before Start."""

    def setUp(self):
        self.c, self.f, self.s = make_show()
        self.made = []

    def tearDown(self):
        for p in self.made:
            if p.is_file():
                p.unlink()

    def add(self, **kw):
        fields = {"title": "Wool coat", "price": "40", "size": "L", "pit": "22", "length": "36", "sleeve": "25"}
        fields.update(kw)
        code, body = self.s.add_lot(fields, kw.pop("blob", JPEG) if "blob" in kw else JPEG)
        if code == 200:
            from lotahead.server import ROOT
            self.made.append(ROOT / self.s.lots[body["lot"]]["photo"])
        return code, body

    def test_added_piece_joins_and_gets_a_model_check(self):
        n = len(self.s.lots)
        code, body = self.add()
        self.assertEqual(code, 200)
        lot = self.s.lots[body["lot"]]
        self.assertEqual((lot["price"], lot["size"], lot["measurements"]["pit to pit"]), ("$40", "fits like L", "22 in"))
        self.assertEqual(len(self.s.lots), n + 1)
        self.assertIn(body["lot"], self.s.sched.order)
        self.assertIn(f"{self.s.id}-{body['lot']}-{SAMPLE_VIEWER}", self.s.sched.jobs)   # model check started
        self.assertIn(body["lot"], [l["id"] for l in self.s.view(None)["lots"]])

    def test_rejects_bad_input(self):
        self.assertEqual(self.add(title="")[0], 400)
        self.assertEqual(self.add(pit="twenty")[0], 400)
        self.assertEqual(self.s.add_lot({"title": "x"}, b"not an image")[0], 400)

    def test_added_mid_show_goes_last_and_can_be_hearted(self):
        # r26 (02 r24 P0): a piece found mid-show joins the end of the line-up
        self.s.next_lot()
        cur = self.s.sched.current_lot
        code, body = self.add()
        self.assertEqual(code, 200)
        self.assertEqual(self.s.sched.order[-1], body["lot"])
        self.assertEqual(self.s.sched.current_lot, cur)
        self.assertIn(f"lot {len(self.s.sched.order)}, last", body["message"])
        row = [r for r in self.s.console()["rows"] if r["lot"] == body["lot"]][0]
        self.assertTrue(row["added_live"])
        self.assertEqual(self.s.set_photo("v1", JPEG)[0], 200)
        self.assertEqual(self.s.heart("v1", body["lot"])[0], 200)

    def test_remove_mid_show_only_before_it_was_on_stage(self):
        self.s.next_lot()
        _, a = self.add(); _, b = self.add(title="Second coat")
        self.assertEqual(self.s.remove_lot(a["lot"])[0], 200)             # not on stage yet
        while self.s.sched.current_lot != b["lot"]:
            self.s.next_lot()
        self.assertEqual(self.s.remove_lot(b["lot"])[0], 409)             # on stage now

    def test_removing_a_skipped_piece_keeps_the_one_on_stage(self):
        _, a = self.add()
        self.s.sched.order.remove(a["lot"]); self.s.sched.order.insert(0, a["lot"])   # added piece first
        self.s.sched.skip_lot(a["lot"])
        self.s.next_lot()
        cur = self.s.sched.current_lot
        self.assertEqual(self.s.remove_lot(a["lot"])[0], 200)
        self.assertEqual(self.s.sched.current_lot, cur)

    def test_no_adding_after_the_end(self):
        self.s.next_lot(); self.s.end()
        self.assertEqual(self.add()[0], 409)

    def test_remove_only_added_and_before_start(self):
        _, body = self.add()
        self.assertEqual(self.s.remove_lot("lot1")[0], 400)
        from lotahead.server import ROOT
        photo = ROOT / self.s.lots[body["lot"]]["photo"]
        self.assertTrue(photo.is_file())
        self.assertEqual(self.s.remove_lot(body["lot"])[0], 200)
        self.assertFalse(photo.is_file())
        self.assertNotIn(body["lot"], self.s.lots)
        self.assertNotIn(body["lot"], self.s.sched.order)


class TestR15Drift(unittest.TestCase):
    def test_up_for_counts_from_lot_open(self):
        c, f, s = make_show()
        self.assertIsNone(s.console()["show"]["up_for_s"])
        s.next_lot(); c.t += 95
        self.assertEqual(s.console()["show"]["up_for_s"], 95)


class TestPush(unittest.TestCase):
    """r27 (02 ADV-02-1, 13 ADV-13-1 r26, P0): one lock-screen ping, one lot before the piece she rang the bell on."""
    SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc",
           "keys": {"p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                    "auth": "BTBZMqHH6r4Tts7J_aSIgg"}}

    def test_encryption_matches_rfc8291_vector(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        from lotahead import webpush as w
        k = ec.derive_private_key(int.from_bytes(w.unb64u("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        out = w.encrypt(b"When I grow up, I want to be a watermelon", self.SUB["keys"]["p256dh"], self.SUB["keys"]["auth"],
                        salt=w.unb64u("DGv6ra1nlYgDCS1FRnbzlw"), as_key=k)
        self.assertEqual(w.b64u(out), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_vapid_header_signature_verifies(self):
        import json as _j
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from lotahead import webpush as w
        v = w.Vapid()
        h = v.header("https://fcm.googleapis.com/fcm/send/abc", now=1000)
        jwt = h.split("t=")[1].split(",")[0]
        si, sig = jwt.rsplit(".", 1)
        raw = w.unb64u(sig)
        v.key.public_key().verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                                  si.encode(), ec.ECDSA(hashes.SHA256()))
        self.assertEqual(_j.loads(w.unb64u(si.split(".")[1]))["aud"], "https://fcm.googleapis.com")

    def test_only_known_push_services_are_contacted(self):
        from lotahead import webpush as w
        for bad in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://evil.example/x",
                    "https://fcm.googleapis.com.evil.example/x", "https://fcm.googleapis.com:8443/x", "file:///etc/passwd"):
            self.assertFalse(w.endpoint_ok(bad), bad)
        self.assertTrue(w.endpoint_ok("https://web.push.apple.com/QH4"))
        c, f, s = make_show()
        self.assertEqual(s.push_subscribe("v1", dict(self.SUB, endpoint="https://169.254.169.254/latest"))[0], 400)

    def _show_with_bell(self, lot="lot3"):
        c, f, s = make_show()
        s.set_photo("v1", JPEG); s.heart("v1", lot); s.handles["v1"] = "@maya"
        run(s, c, 120)
        self.assertEqual(s.callme("v1", lot, True)[0], 200)
        sent = []
        s.push_send = lambda vap, sub, payload: (sent.append(payload), 201)[1]
        s._send_pings = lambda pings: [s.push_send(s.vapid, sub, p) for _, sub, p in pings]
        return c, s, sent

    def test_ping_goes_out_once_when_the_lot_before_hers_goes_up(self):
        c, s, sent = self._show_with_bell("lot3")
        self.assertEqual(s.push_subscribe("v1", self.SUB)[0], 200)
        self.assertTrue(s.view("v1")["viewer"]["push"])
        s.next_lot()                      # lot1 up: lot3 is two away
        self.assertEqual(sent, [])
        s.next_lot()                      # lot2 up: lot3 is next
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["title"].split(" · ")[0], "Lot 3 is next")
        self.assertIn("/?lot=lot3", sent[0]["url"])
        s.next_lot()                      # lot3 up: no second ping for the same piece
        self.assertEqual(len(sent), 1)

    def test_ping_says_ready_only_when_her_try_on_is(self):
        c, s, sent = self._show_with_bell("lot3")
        s.push_subscribe("v1", self.SUB)
        s.next_lot(); s.next_lot()
        self.assertIn("your try-on is ready", sent[0]["body"])
        c, s, sent = self._show_with_bell("lot3")
        s.push_subscribe("v1", self.SUB)
        s.sched.jobs[f"{s.id}-lot3-v1"].state = "failed"   # her try-on failed; the bell stays on a failed card
        s.next_lot(); s.next_lot()
        self.assertEqual(len(sent), 1)
        self.assertNotIn("ready", sent[0]["body"])
        self.assertIn("goes up after this lot", sent[0]["body"])

    def test_no_ping_without_bell_or_subscription(self):
        c, s, sent = self._show_with_bell("lot2")
        s.next_lot()                      # lot2 next, but she never turned pings on
        self.assertEqual(sent, [])

    def test_subscription_is_wiped_with_her_photo_and_at_end(self):
        c, s, sent = self._show_with_bell("lot3")
        s.push_subscribe("v1", self.SUB); s.forget("v1")
        self.assertNotIn("v1", s.push_subs)
        s.push_subscribe("v1", self.SUB); s.end()
        self.assertEqual(s.push_subs, {})
        self.assertEqual(s.push_subscribe("v1", self.SUB)[0], 409)

    def test_no_second_ping_when_the_seller_moves_her_piece_later(self):
        c, s, sent = self._show_with_bell("lot3")
        s.push_subscribe("v1", self.SUB)
        s.next_lot(); s.next_lot()                         # lot2 up: ping for lot3
        self.assertEqual(len(sent), 1)
        order = [x for x in s.sched.order if x != "lot3"] + ["lot3"]
        s.sched.reorder(order)                            # seller moves lot3 to the end
        while s.sched.current_lot != order[-2]:
            s.next_lot()                                  # ...until the lot before it is up again
        self.assertEqual(len(sent), 1)


class TestPlatformName(unittest.TestCase):
    """r28 (02 ADV-02-8 r27): contest video may show no third-party trademark; the stream app's name is a show setting."""
    def test_default_and_custom_platform(self):
        c, f, s = make_show({k: v for k, v in SPEC.items() if k != "platform"})
        self.assertEqual(s.view(None)["show"]["platform"], "Whatnot")
        c, f, s = make_show(dict(SPEC, platform="the show app"))
        self.assertEqual(s.view(None)["show"]["platform"], "the show app")


class TestStreamAhead(unittest.TestCase):
    """r29 (02 ADV-02-1, 13 ADV-13-2 r28, P0): two viewers saying Whatnot is on a later lot alert the seller at once."""
    def test_two_reports_alert_one_does_not(self):
        c, f, s = make_show()
        self.assertEqual(s.report_stream_lot("v1", "lot2")[0], 409)          # not live yet
        s.next_lot()                                                        # lot1 up
        self.assertEqual(s.report_stream_lot("v1", "lot1")[0], 400)          # not a later lot
        self.assertEqual(s.report_stream_lot("v1", "lot2")[0], 200)
        self.assertIsNone(s.console()["show"]["stream_ahead"])               # one viewer is not enough
        s.report_stream_lot("v1", "lot2")                                   # the same viewer twice is still one
        self.assertIsNone(s.console()["show"]["stream_ahead"])
        s.report_stream_lot("v2", "lot2")
        a = s.console()["show"]["stream_ahead"]
        self.assertEqual((a["lot"], a["n"], a["position"]), ("lot2", 2, 2))

    def test_reports_expire_and_clear_on_next(self):
        c, f, s = make_show()
        s.next_lot()
        s.report_stream_lot("v1", "lot2"); c.t += 25; s.report_stream_lot("v2", "lot2")
        self.assertIsNone(s.console()["show"]["stream_ahead"])               # 25 s apart: stale
        s.report_stream_lot("v1", "lot3"); s.report_stream_lot("v2", "lot3")
        self.assertEqual(s.console()["show"]["stream_ahead"]["lot"], "lot3")
        s.next_lot()                                                        # lot2 up; lot3 is still later
        self.assertIsNone(s.console()["show"]["stream_ahead"])               # she pressed Next: reports cleared


class TestConsolePlatform(unittest.TestCase):
    def test_console_carries_platform(self):
        c, f, s = make_show(dict(SPEC, platform="the show app"))
        self.assertEqual(s.console()["show"]["platform"], "the show app")


class TestNothingKeptAfterEnd(unittest.TestCase):
    """r29 bench F: after End no photo is uploaded or kept (the sheet promises 'Deleted here when the show ends')."""
    def test_photo_and_sample_refused_after_end(self):
        c, f, s = make_show()
        s.end()
        n = len(getattr(f, "_images", {}) or {})
        self.assertEqual(s.set_photo("v9", JPEG)[0], 409)
        self.assertEqual(s.use_sample("v9")[0], 409)
        self.assertNotIn("v9", s.person_ids)
        self.assertEqual(len(getattr(f, "_images", {}) or {}), n)


class TestCondition(unittest.TestCase):
    """r30 (02 r30 ADV-02-2): a lot carries the seller's condition line to the viewer."""
    def test_demo_and_added_condition_reach_the_viewer(self):
        c, f, s = make_show()
        lots = {l["id"]: l for l in s.view(None)["lots"]}
        self.assertIn("tiny pull", lots["lot4"]["condition"])
        PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        code, body = s.add_lot({"title": "Wool coat", "price": "40", "size": "M", "pit": "22", "length": "40", "sleeve": "25",
                                "condition": "  Good ·  moth hole   on hem  "}, PNG)
        self.assertEqual(code, 200, body)
        lots = {l["title"]: l for l in s.view(None)["lots"]}
        self.assertEqual(lots["Wool coat"]["condition"], "Good · moth hole on hem")


class TestColourWarn(unittest.TestCase):
    """r30 (02 r30 ADV-02-3): the seller can warn about colour as well as fabric; both reach the viewer."""
    def test_colour_and_fabric_notes(self):
        c, f, s = make_show()
        self.assertEqual(s.texture_lot("lot1", True, "colour")[0], 200)
        self.assertEqual(s.texture_lot("lot1", True, "smell")[0], 400)
        lots = {l["id"]: l for l in s.view(None)["lots"]}
        self.assertTrue(lots["lot1"]["colour_note"]); self.assertFalse(lots["lot1"]["texture_note"])
        s.texture_lot("lot1", True); s.texture_lot("lot1", False, "colour")
        lots = {l["id"]: l for l in s.view(None)["lots"]}
        self.assertTrue(lots["lot1"]["texture_note"]); self.assertFalse(lots["lot1"]["colour_note"])


class TestShowPool(unittest.TestCase):
    """Public test access: one in-memory show served everyone, so one judge's End show ended it for all."""

    def test_each_visitor_gets_own_show_and_token(self):
        from lotahead.server import ShowPool
        c = Clock()
        pool = ShowPool(SPEC, FakeClothsy(clock=c, credits=1000), True, clock=c)
        a, ta = pool.new(); b, tb = pool.new()
        self.assertNotEqual(a, b); self.assertNotEqual(ta, tb)
        sa, sb = pool.get(a)[0], pool.get(b)[0]
        self.assertIsNot(sa, sb)
        sa.next_lot(); sa.end()
        self.assertTrue(sa.ended); self.assertFalse(sb.ended)

    def test_expires_and_caps(self):
        from lotahead.server import ShowPool
        c = Clock()
        pool = ShowPool(SPEC, FakeClothsy(clock=c, credits=10000), True, clock=c)
        a, _ = pool.new()
        c.t += ShowPool.TTL_S + 1
        self.assertIsNone(pool.get(a))
        ids = [pool.new()[0] for _ in range(ShowPool.MAX + 5)]
        self.assertLessEqual(len(pool.shows), ShowPool.MAX)
        self.assertIsNotNone(pool.get(ids[-1]))


class TestHealth(unittest.TestCase):
    """GET /health for uptime checks and keep-warm pings: 200 {"ok": true}, no try-on API call, no new show."""

    def _get(self, handler):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            conn.request("GET", "/health")
            r = conn.getresponse()
            return r.status, r.getheader("Set-Cookie"), json.loads(r.read())
        finally:
            srv.shutdown(); srv.server_close()

    def test_health_on_pool_makes_no_show_and_no_api_call(self):
        from lotahead.server import ShowPool, make_pool_handler
        c = Clock()
        f = FakeClothsy(clock=c, credits=1000)
        pool = ShowPool(SPEC, f, True, clock=c)
        calls = []
        for name in ("upload", "start", "start_sync", "get", "account"):
            orig = getattr(f, name)
            setattr(f, name, lambda *a, _o=orig, _n=name, **k: (calls.append(_n), _o(*a, **k))[1])
        self.assertEqual(self._get(make_pool_handler(pool)), (200, None, {"ok": True}))
        self.assertEqual(pool.shows, {})
        self.assertEqual(calls, [])

    def test_health_on_single_show(self):
        c, f, s = make_show()
        self.assertEqual(self._get(make_handler(s, "tok_seller")), (200, None, {"ok": True}))


class TestCreditCap(unittest.TestCase):
    def test_cap_returns_402_and_failed_starts_do_not_count(self):
        from lotahead.clothsy import CreditCap, ApiResult
        class Inner:
            def __init__(self): self.n = 0; self.fail = False
            def start(self, *a):
                self.n += 1
                return ApiResult(500, {}) if self.fail else ApiResult(202, {"id": f"t{self.n}"})
        i = Inner(); c = CreditCap(i, 2)
        i.fail = True
        self.assertEqual(c.start("p", "g", "t", "k").http, 500)
        i.fail = False
        self.assertEqual(c.start("p", "g", "t", "k1").http, 202)
        self.assertEqual(c.start("p", "g", "t", "k2").http, 202)
        r = c.start("p", "g", "t", "k3")
        self.assertEqual((r.http, r.code), (402, "INSUFFICIENT_CREDITS"))
        self.assertEqual(i.n, 3)                     # the capped start never reached the API

    def test_per_show_limit_and_balance_floor(self):
        """19.12 final judges (05): the in-memory cap resets on restart; one test show must not spend the account,
        and starts stop at a floor on the real balance (GET /account)."""
        from lotahead.clothsy import CreditCap, ApiResult
        class Inner:
            def __init__(self): self.n = 0; self.credits = 5; self.acc = 0
            def start(self, *a):
                self.n += 1; self.credits -= 1
                return ApiResult(202, {"id": f"t{self.n}"})
            def account(self):
                self.acc += 1
                return ApiResult(200, {"credits": self.credits, "scope": "key"})
        t = [0.0]
        i = Inner(); c = CreditCap(i, 100, per_show=2, floor=2, clock=lambda: t[0])
        k = lambda show, lot: f"{show}-{lot}-vviewer0001-abc123"
        self.assertEqual(c.start("p", "g", "t", k("demo_show_1_x", "lot1")).http, 202)
        self.assertEqual(c.start("p", "g", "t", k("demo_show_1_x", "lot2")).http, 202)
        r = c.start("p", "g", "t", k("demo_show_1_x", "lot3"))            # this show's two are spent
        self.assertEqual(r.http, 402); self.assertIn("2 try-ons", r.body["message"])
        self.assertEqual(c.start("p", "g", "t", k("demo_show_1_y", "lot1")).http, 202)   # another show still can (5→2 left)
        self.assertEqual(i.credits, 2)
        r = c.start("p", "g", "t", k("demo_show_1_y", "lot2"))            # balance at the floor: stop
        self.assertEqual(r.http, 402)
        self.assertEqual(i.n, 3)
        self.assertEqual(i.acc, 1)                   # the balance is read once a minute, then counted down locally


class TestViewerRendersStayOffDisk(unittest.TestCase):
    """19.12 final judges (05, P0 privacy): with LA_TRYON_CACHE on, a viewer's own render was written to the disk cache
    and End show did not delete it. Only the shared sample model's render may be cached on disk."""
    def test_only_sample_render_is_cached_on_disk(self):
        import tempfile, time as _t
        import lotahead.server as srv
        from lotahead.clothsy import CachedClient
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 50

        class R:
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return png

        real = srv.urllib.request.urlopen
        srv.urllib.request.urlopen = lambda url, timeout=0: R()
        try:
            with tempfile.TemporaryDirectory() as d:
                c = Clock()
                cc = CachedClient(FakeClothsy(clock=c, credits=1000), d)
                s = Show(SPEC, cc, clock=c, demo=False)
                s.prepare()
                s.set_photo("vviewer0001", JPEG)
                s.heart("vviewer0001", "lot1")
                run(s, c, 120)
                mine = f"{s.id}-lot1-vviewer0001"
                for _ in range(100):
                    if mine in s.preview_cache: break
                    _t.sleep(0.02)
                self.assertIn(mine, s.preview_cache)
                self.assertEqual(s.preview_bytes("vviewer0001", "lot1")[0], png)
                url = s.sched.jobs[mine].result_url
                key = cc.url_key.get(url)
                self.assertTrue(key is None or not (Path(d) / key).exists(), "a viewer's render reached the disk cache")
                # the sample model's render is still cached (free after a restart)
                sample = [k for k in s.sched.jobs if k.endswith("-sample")]
                if sample:
                    s._fetch_preview(sample[0], s.sched.jobs[sample[0]].result_url or "")
                s.end()
                self.assertEqual(s.preview_cache, {})
        finally:
            srv.urllib.request.urlopen = real


class TestShowFileHeldLots(unittest.TestCase):
    """19.12 final judges: the demo ships with its wrong denim render hidden ("held": ["lot3"] in the show file)."""
    def test_held_in_spec_starts_hidden_and_can_be_unhidden(self):
        c = Clock()
        spec = dict(SPEC, held=[SPEC["lots"][0]["id"], "no-such-lot"])
        s = Show(spec, FakeClothsy(clock=c, credits=1000), clock=c, demo=True)
        lot = SPEC["lots"][0]["id"]
        self.assertEqual(s.held_lots, {lot})
        row = [r for r in s.console()["rows"] if r["lot"] == lot][0]
        self.assertTrue(row["held_by_seller"])
        self.assertEqual(s.hold_lot(lot, False)[0], 200)
        self.assertEqual(s.held_lots, set())

    def test_demo_show_file_holds_the_denim(self):
        spec = json.loads((Path(__file__).resolve().parent.parent / "shows" / "demo.json").read_text())
        self.assertEqual(spec.get("held"), ["lot3"])
