"""Transfer6: сверка формул и отказоустойчивости на синтетических проектах."""
import json
import math
import unittest

import numpy as np

from experiments.continuum3_v6.stats.intervals import (
    GOALS, RANKS, SEEDS, TAIL, bootstrap, log_e, lower, rate_interval, stability,
)
from experiments.continuum3_v6.stats.panels import analyze, parse, screen_families, validate
from experiments.continuum3_v6.stats.power import (
    binary_histogram, price_effects, price_population, quantiles, rejects,
)


def fixture():
    arms = {"I": ("TRACE", "BASE_I"), "II": ("OPT", "FULL"), "III": ("MIGRATE", "BASE_III"),
            "IV": ("FULL", "SQL"), "V": ("FULL", "SQL"), "VI": ("DECISIONS_RULES", "RULES")}
    roster = {study: ["a", "b"] for study in arms}
    pairs = {"II": [(8, 10), (18, 20)], "III": [(1, 2), (4, 4)]}
    rows = []
    for study, (candidate, reference) in arms.items():
        for suffix in ("", "_guard"):
            metric = study + suffix
            ref = "ASTRA_RULES" if metric == "VI_guard" else reference
            for project, (a, b) in zip(roster[study], pairs.get(study, [(.875, .75), (.5, .5)])):
                rows.append(dict(metric=metric, candidate=candidate, reference=ref, project=project,
                                 a=a, b=b, violations=0))
    return roster, rows


class AnalysisTests(unittest.TestCase):
    def test_related_families_across_splits(self):
        project = dict(series="I", project="a", group="a", split="check",
                       content_sha256="x", structure_sha256="y")
        clone = dict(project, split="dev", project="b", content_sha256="z")
        report = screen_families({"I": ["a"], "II": ["p"]}, [project, clone])
        self.assertEqual(report["I"]["status"], "review_required")
        self.assertEqual(set(report["I"]["collisions"]), {"group", "structure_sha256"})
        self.assertEqual(report["II"]["status"], "not_indexed")

    def test_all_twelve_and_permutation(self):
        roster, rows = fixture()
        result = analyze(roster, *validate(roster, rows))
        self.assertEqual(len(result["metrics"]), 12)
        expected = {"II": 1 - math.sqrt(.72), "III": 1 / 6}
        for metric, item in result["metrics"].items():
            self.assertAlmostEqual(item["effect"], expected.get(metric.split("_")[0], .0625))
        self.assertFalse(result["grants_acceptance"])
        self.assertEqual(result, analyze(roster, *validate(roster, rows[::-1])))
        json.dumps(result, allow_nan=False)

    def test_incomplete_preserves_roster_and_best_worst(self):
        roster, rows = fixture()
        del rows[4]
        del rows[1]
        result = analyze(roster, *validate(roster, rows))
        self.assertEqual(result["studies"]["I"]["status"], "blocked")
        self.assertEqual(result["studies"]["II"]["status"], "blocked")
        self.assertIsNone(result["metrics"]["II"]["completion_bounds"])
        bounds = result["metrics"]["I"]["completion_bounds"]
        self.assertEqual(bounds["best"]["effect"], .5625)
        self.assertEqual(bounds["worst"]["effect"], -.4375)
        self.assertIsNone(result["metrics"]["I_guard"]["effect"])

    def test_veto_and_not_run(self):
        _, rows = fixture()
        roster = {"I": ["a", "b"]}
        rows[3]["violations"] = 1
        out = analyze(roster, *validate(roster, rows[:4]))
        self.assertEqual(out["studies"]["I"]["status"], "veto")
        self.assertEqual(out["studies"]["IV"]["status"], "owner_hold")
        self.assertNotIn("VI", out["metrics"])
        self.assertEqual(out["violations"], [["I_guard", "b", 1]])

    def test_bad_rows(self):
        roster, rows = fixture()
        for update in (dict(a=True), dict(a=1.1), dict(b=None), dict(b=math.inf), dict(a=math.nan),
                       dict(reference="SQL"), dict(project="other"), dict(violations=-1),
                       dict(violations=True), dict(extra=1)):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate(roster, [dict(rows[0], **update)] + rows[1:])
        with self.assertRaises(ValueError):
            validate(roster, rows + rows[:1])
        with self.assertRaises(ValueError):
            validate(dict(roster, I=["a", "a"]), [])
        with self.assertRaises(ValueError):
            parse('{"I":["a"],"I":["b"]}')
        with self.assertRaises(ValueError):
            validate(roster, [dict(rows[4], a=0)])

    def test_degenerate_ratios_block_both(self):
        _, rows = fixture()
        roster = {"II": ["a", "b"]}
        rows = [dict(row, a=row["b"] / 2) for row in rows if row["metric"].startswith("II")][:4]
        out = analyze(roster, *validate(roster, rows))
        self.assertFalse(out["studies"]["II"]["both_lower_pass"])
        metric = out["metrics"]["II"]
        self.assertIsNone(metric["interval"])
        self.assertEqual(metric["comparison"], "inconclusive")
        self.assertIn("degenerate", metric["diagnostics"]["reasons"])


class IntervalTests(unittest.TestCase):
    def test_rate_extremes(self):
        self.assertEqual(TAIL, 1 / 480)
        self.assertEqual(RANKS, (417, 199584))
        self.assertEqual(lower([-1.] * 30), -1)
        self.assertAlmostEqual(lower([1] * 6), -.3628923106122315)
        self.assertLess(lower([1] * 10), .05)
        self.assertGreaterEqual(lower([1] * 11), .05)
        self.assertLess(lower([0] * 305, True), -.02)
        self.assertGreaterEqual(lower([0] * 306, True), -.02)
        delta = [-1., .125, 0., 1.] * 300
        lo, hi = rate_interval(delta, True)
        self.assertEqual([-hi, -lo], rate_interval([-d for d in delta], True))
        self.assertLess(lo, hi)

    def test_vectorized_rejection_agrees_with_scalar_inversion(self):
        values = np.array([-.25, 0., .25])
        frequencies = np.array([[12, 49, 39], [0, 0, 100], [100, 0, 0], [0, 100, 0]])
        for i, goal in enumerate(GOALS["I"]):
            vectorized = rejects(frequencies, values, goal, i)
            for result, weights in zip(vectorized, frequencies):
                d = np.repeat(values, weights).tolist()
                self.assertEqual(result, lower(d, i) >= goal)
                self.assertEqual(result, log_e(d, goal, i) >= math.log(480))

    def test_histogram_equals_full_200k_replication(self):
        n = 11
        for seed in SEEDS:
            hist = binary_histogram(n, seed)
            for study in ("II", "III"):
                states = price_population(study, (.2, .01), reverse=True)
                effects = price_effects(study, states, np.arange(n + 1) / n)
                fast = quantiles(hist, effects)
                panels = states[[0] * 4 + [1] * 7].transpose(1, 0, 2)
                direct = bootstrap(study, panels, seed)
                np.testing.assert_allclose(fast[4], direct, rtol=0, atol=1e-12)
                np.testing.assert_allclose(fast[[0, n], :, 0], effects[[0, n]], rtol=0, atol=1e-12)

    def test_sensitivity(self):
        result = stability("II", .15, [[.16, .25], [.14, .26]], [.14, .25])
        self.assertIn("seed_flip", result["reasons"])
        self.assertIn("leave_one_out_crosses_goal", result["reasons"])
        self.assertIn("timer_sensitive", result["reasons"])
