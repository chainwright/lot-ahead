import unittest

from lotahead.clothsy import FakeClothsy
from lotahead.scheduler import Scheduler, STARTS_PER_WINDOW


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def run(s, clock, seconds, step=1.0):
    end = clock.t + seconds
    while clock.t < end:
        s.tick()
        clock.t += step


def make(n_lots=10, **fake):
    c = Clock()
    f = FakeClothsy(clock=c, **fake)
    lots = [f"L{i}" for i in range(1, n_lots + 1)]
    return c, f, Scheduler(f, c, "S1", lots), lots


class TestScheduler(unittest.TestCase):
    def test_rate_window_never_exceeded(self):
        c, f, s, lots = make(credits=1000)
        for v in range(50):
            for l in lots[:3]:
                s.heart(l, f"v{v}", "p.jpg", f"{l}.jpg")
        run(s, c, 20 * 60)
        ts = [t for t, _ in f.starts]
        for i in range(len(ts)):
            in_window = [x for x in ts if ts[i] <= x < ts[i] + 60]
            self.assertLessEqual(len(in_window), STARTS_PER_WINDOW)
        self.assertEqual(len(ts), 150)

    def test_150_renders_finish_within_15_minutes(self):
        c, f, s, lots = make(credits=1000)
        for v in range(50):
            for l in lots[:3]:
                s.heart(l, f"v{v}", "p.jpg", f"{l}.jpg")
        run(s, c, 15 * 60)
        ready = sum(1 for j in s.jobs.values() if j.state == "check_passed")
        self.assertEqual(ready, 150)

    def test_next_lot_first_during_show(self):
        c, f, s, lots = make()
        for v in range(30):
            s.heart("L9", f"a{v}", "p.jpg", "L9.jpg")
        s.open_lot("L3")
        s.heart("L4", "late", "p.jpg", "L4.jpg")
        s.tick()
        first = f.starts[0][1]
        self.assertEqual(first, "S1-L4-late")

    def test_skip_drops_unstarted(self):
        c, f, s, lots = make()
        for v in range(20):
            s.heart("L5", f"v{v}", "p.jpg", "L5.jpg")
        s.tick()                       # 12 start
        s.skip_lot("L5")
        states = [j.state for j in s.jobs.values()]
        self.assertEqual(states.count("started"), 12)
        self.assertEqual(states.count("dropped"), 8)

    def test_retry_429_and_502_same_key_one_charge(self):
        c, f, s, lots = make(script={"S1-L1-v1": [429, 502, 202]})
        s.heart("L1", "v1", "p.jpg", "L1.jpg")
        run(s, c, 120)
        j = s.jobs["S1-L1-v1"]
        self.assertEqual(j.state, "check_passed")
        self.assertEqual(f.credits, 99)
        self.assertEqual(len(f.starts), 1)

    def test_duplicate_heart_is_one_job(self):
        c, f, s, lots = make()
        a = s.heart("L1", "v1", "p.jpg", "L1.jpg")
        b = s.heart("L1", "v1", "p.jpg", "L1.jpg")
        self.assertIs(a, b)
        self.assertEqual(len(s.jobs), 1)

    def test_three_hearts_max(self):
        c, f, s, lots = make()
        for l in lots[:3]:
            s.heart(l, "v1", "p.jpg", f"{l}.jpg")
        with self.assertRaises(ValueError):
            s.heart("L4", "v1", "p.jpg", "L4.jpg")

    def test_garment_rejected_is_rejected_not_retried(self):
        c, f, s, lots = make(script={"S1-L2-v1": [422]})
        s.heart("L2", "v1", "p.jpg", "L2.jpg")
        run(s, c, 60)
        j = s.jobs["S1-L2-v1"]
        self.assertEqual(j.state, "rejected")
        self.assertEqual(j.attempts, 1)

    def test_check_holds_preview(self):
        c, f, s, lots = make()
        s.check = lambda job: (job.lot != "L1", "face changed")
        s.heart("L1", "v1", "p.jpg", "L1.jpg")
        run(s, c, 60)
        v = s.viewer_view("v1")[0]
        self.assertEqual(v["state"], "held")
        self.assertIsNone(v["preview"])
        self.assertIn("didn't pass", v["message"])

    def test_credit_stop(self):
        c, f, s, lots = make(credits=2)
        for v in range(4):
            s.heart("L1", f"v{v}", "p.jpg", "L1.jpg")
        run(s, c, 30)          # 4 accepted at once (credits charged at success)
        run(s, c, 60)
        s.heart("L2", "v9", "p.jpg", "L2.jpg")
        run(s, c, 30)
        self.assertTrue(s.credits_stopped)

    def test_ready_before_open_share(self):
        c, f, s, lots = make()
        for v in range(4):
            for l in lots[:3]:
                s.heart(l, f"v{v}", "p.jpg", f"{l}.jpg")
        run(s, c, 10 * 60)
        for l in lots[:3]:
            s.open_lot(l)
            run(s, c, 30)
        rep = s.report()
        self.assertEqual(rep["ready_before_open_share"], 1.0)
        self.assertLessEqual(rep["heart_to_ready_max_s"], 60 + 25)

    def test_render_failed_shows_message(self):
        c, f, s, lots = make(fail_render={"S1-L1-v1"})
        s.heart("L1", "v1", "p.jpg", "L1.jpg")
        run(s, c, 60)
        v = s.viewer_view("v1")[0]
        self.assertEqual(v["state"], "failed")
        self.assertIn("Real photo", v["message"])

    def test_budget_ledger_never_overspends(self):
        c, f, s, lots = make(credits=1000)
        s.budget = 100
        for v in range(50):
            for l in lots[:3]:
                s.heart(l, f"v{v}", "p.jpg", f"{l}.jpg")
        run(s, c, 20 * 60)
        self.assertEqual(len(f.starts), 100)
        self.assertTrue(s.credits_stopped)

    def test_preview_stays_after_im_in(self):
        c, f, s, lots = make()
        s.heart("L1", "v1", "p.jpg", "L1.jpg")
        run(s, c, 60)
        s.open_lot("L1")
        self.assertTrue(s.tap_in("L1", "v1"))
        self.assertTrue(s.viewer_view("v1")[0]["preview"])

    def test_held_preview_never_shown_after_im_in(self):
        c, f, s, lots = make()
        s.check = lambda job: (False, "face changed")
        s.heart("L1", "v1", "p.jpg", "L1.jpg")
        run(s, c, 60)
        s.tap_in("L1", "v1")
        self.assertIsNone(s.viewer_view("v1")[0]["preview"])

    def test_unskip_requeues_only_skip_dropped(self):
        c, f, s, lots = make()
        s.heart("L5", "v1", "p.jpg", "L5.jpg")
        s.heart("L5", "v2", "p.jpg", "L5.jpg")
        s.unheart("L5", "v2")
        s.skip_lot("L5")
        s.unskip("L5")
        self.assertEqual(s.jobs["S1-L5-v1"].state, "queued")
        self.assertEqual(s.jobs["S1-L5-v2"].state, "dropped")      # her own unheart stays
        run(s, c, 60)
        self.assertEqual(s.jobs["S1-L5-v1"].state, "check_passed")


if __name__ == "__main__":
    unittest.main()


class TestReadyIn(unittest.TestCase):
    def test_estimate_matches_when_the_job_actually_starts(self):
        c, f, s, lots = make(credits=1000)
        jobs = [s.heart(lots[v % 3], f"v{v}", "p.jpg", "g.jpg") for v in range(30)]
        est = {j.idem: s.ready_in(j.idem) for j in jobs}
        self.assertEqual(sorted(est.values())[0], 50)          # first ones: just one render
        self.assertGreaterEqual(max(est.values()), 2 * 60 + 50)  # the 25th+ waits two windows
        run(s, c, 4 * 60)
        for j in jobs:
            started = j.t("started")
            self.assertIsNotNone(started)
            self.assertLessEqual(abs((started + 50) - est[j.idem]), 3, j.idem)

    def test_none_once_started(self):
        c, f, s, lots = make(credits=1000)
        j = s.heart("L1", "v", "p.jpg", "g.jpg")
        s.tick()
        self.assertIsNone(s.ready_in(j.idem))


class TestHeartAgain(unittest.TestCase):
    def test_heart_unheart_heart_queues_again(self):
        c, f, s, lots = make(credits=1000)
        s.heart("L2", "v", "p.jpg", "g.jpg")
        s.unheart("L2", "v")
        j = s.heart("L2", "v", "p.jpg", "g.jpg")
        self.assertEqual(j.state, "queued")
        run(s, c, 40)
        self.assertEqual(j.state, "check_passed")

    def test_failed_heart_can_be_freed_and_not_rerun(self):
        c, f, s, lots = make(credits=1000)
        f.fail_lots = {"L2"}
        for l in ("L1", "L2", "L3"):
            s.heart(l, "v", "p.jpg", "g.jpg")
        run(s, c, 40)
        j2 = s.jobs["S1-L2-v"]
        self.assertEqual(j2.state, "failed")
        s.unheart("L2", "v")                       # frees one of her 3
        s.heart("L4", "v", "p.jpg", "g.jpg")
        with self.assertRaises(ValueError):
            s.heart("L2", "v", "p.jpg", "g.jpg")    # would only replay the failed key
        self.assertEqual(j2.state, "dropped")


class TestKeyCoversImages(unittest.TestCase):
    """10.12 live run: the shared model's jobs replayed last run's renders (old model photo, old garment),
    because the Idempotency-Key was show-lot-viewer only. Same show id, new photos -> a new job."""

    def test_reused_show_id_with_new_photos_starts_a_new_render(self):
        c = Clock()
        f = FakeClothsy(clock=c)                       # one Clothsy account across both runs
        s1 = Scheduler(f, c, "S1", ["L1"])
        s1.heart("L1", "sample", "model_cliff.jpg", "bomber.jpg")
        run(s1, c, 60)
        s2 = Scheduler(f, c, "S1", ["L1"])             # next run / next show, same id, new pieces
        s2.heart("L1", "sample", "model_moor.jpg", "tweed.jpg")
        run(s2, c, 60)
        j = s2.jobs["S1-L1-sample"]
        got = f.get(j.tryon_id).body
        self.assertEqual((got["personId"], got["garmentId"]), ("model_moor.jpg", "tweed.jpg"))
        self.assertEqual(len(f.starts), 2)

    def test_retry_of_one_job_keeps_one_key(self):
        c = Clock()
        f = FakeClothsy(clock=c, script={"S1-L1-v1": [502, "ghost502", 202]})
        s = Scheduler(f, c, "S1", ["L1"])
        s.heart("L1", "v1", "p.jpg", "g.jpg")
        run(s, c, 120)
        self.assertEqual(len(set(f.wire_keys)), 1)
        self.assertEqual(f.credits, 99)
