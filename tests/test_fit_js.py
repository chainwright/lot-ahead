"""The fit tag in web/fit.js, run under node (skipped where node is missing).

Final round seat 13 (ADV-13-6, 19.12.2026): the tag used to show the largest raw difference, so the denim
jacket read "Shorter on you" while it is 2 in tighter across the chest. Her jacket: 21, 25, 24 (the demo walk).
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MINE = {"pit to pit": "21", "length": "25", "sleeve": "24"}
DEMO = {l["id"]: l["measurements"] for l in json.loads((ROOT / "shows" / "demo.json").read_text())["lots"]}


def tags(cases):
    js = (ROOT / "web" / "fit.js").read_text()
    src = js + "\nconst out = %s.map(([m, me]) => fitTag(m, me));\nprocess.stdout.write(JSON.stringify(out));" % json.dumps(cases)
    r = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class FitTagTest(unittest.TestCase):
    def test_tight_chest_beats_a_bigger_length_difference(self):
        # denim: pit 19 (-2), length 21 (-4), sleeve 23 (-1)
        (t,) = tags([[DEMO["lot3"], MINE]])
        self.assertEqual(t["v"], "Snug")
        self.assertEqual(t["s"], "chest −2 in")
        self.assertIn("about 4 in round you", t["text"])

    def test_demo_show_tags(self):
        got = tags([[DEMO[k], MINE] for k in ("lot1", "lot2", "lot4", "lot5")])
        self.assertEqual([g["v"] for g in got], ["Longer on you", "Fits like yours", "A bit snug", "Roomier"])
        self.assertEqual(got[0]["s"], "hem +5 in")

    def test_length_within_an_inch_still_fits(self):
        (t,) = tags([[{"pit to pit": "21 in", "length": "26 in", "sleeve": "24.5 in"}, MINE]])
        self.assertTrue(t["ok"])
        self.assertEqual(t["v"], "Fits like yours")

    def test_roomy_chest_does_not_outrank_a_long_sleeve_problem_of_equal_weight(self):
        # roomier pit +1 (0.5 over x2 = 1.0) vs sleeve -3 (2.25 over x1): the short sleeves win
        (t,) = tags([[{"pit to pit": "22", "length": "25", "sleeve": "21"}, MINE]])
        self.assertEqual(t["v"], "Short sleeves")

    def test_nothing_comparable_gives_no_tag(self):
        self.assertEqual(tags([[{"waist": "30"}, MINE]]), [None])

    def test_unknown_dimension_falls_back_to_check_it(self):
        (t,) = tags([[{"waist": "32 in"}, {"waist": "30"}]])
        self.assertEqual((t["v"], t["k"]), ("Check it", "waist"))


if __name__ == "__main__":
    unittest.main()
