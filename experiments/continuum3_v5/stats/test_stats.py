"""Изолированные данные проверяют формулы и защиту от ложных выводов."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from . import analyze, plan, read_panel
from .bounds import TAIL, bootstrap, bounded_ci, decision, effect
from .coverage import finite_coverage
from .panel import GOALS, PRIMARY_MODEL, REPLICATION_MODEL
from .power import Scenario, _joint, vi_frame


def pair(metric, project, a, b, n=10):
    names = {
        "III": ("ADAPTIVE", "TXT"), "III_guard": ("ADAPTIVE", "ONE"),
        "V": ("FULL", "SQL"), "VI": ("FULL", "SQL"),
    }
    candidate, baseline = names.get(metric, ("CANDIDATE", "RIVAL"))
    row = dict(metric=metric, project=str(project), candidate=candidate, baseline=baseline,
               a=a, b=b, n=n, a_sum=round(n * a), b_sum=round(n * b))
    if metric in ("III", "III_guard", "VI"):
        row["model"] = PRIMARY_MODEL
    return row


class InputCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "panel.jsonl"

    def panel(self, rows, **kwargs):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return read_panel(self.path, **kwargs)

    def test_paired_roster_and_identity(self):
        x = pair("II", "p1", 0.6, 0.3)
        g = pair("II_guard", "p1", 0.8, 0.8)
        for rows in ([x], [x, x, g], [x, {**g, "project": "p2"}], [x, {**g, "baseline": "other"}]):
            with self.assertRaises(ValueError):
                self.panel(rows)
        with self.assertRaisesRegex(ValueError, "cluster count"):
            self.panel([x, g], expected=2)
        with self.assertRaisesRegex(ValueError, "roster"):
            self.panel([x, g], roster=["wrong"])
        for bad in ({"a": float("nan")}, {"n": 0}, {"a_sum": 11},
                    {"a_done": 8}, {"a_done": 8, "a_missing": {"network": 2}}):
            with self.assertRaises(ValueError):
                self.panel([{**x, **bad}, g])

    def test_model_contract_and_independent_replication(self):
        rows = [pair("III", 1, 0.8, 0.7), pair("III_guard", 1, 1, 1)]
        with self.assertRaises(ValueError):
            self.panel([rows[0], {**rows[1], "model": REPLICATION_MODEL}])
        with self.assertRaises(ValueError):
            self.panel([{**rows[0], "baseline": "RAW"}, rows[1]])
        panel = self.panel([{**r, "model": REPLICATION_MODEL} for r in rows])
        result = analyze(panel)
        self.assertIsNone(result["statistical_targets_met"])
        self.assertEqual(result["metrics"]["III"]["tail"], 0.025)

    def test_vi_equal_family_weight_order_invariant(self):
        # Пример VI: итог не равен разнице объединённых долей 2/14.
        rows = [pair("VI", "x", 0.8, 0.6), pair("VI", "y", 0.5, 0.5, 4)]
        panel = self.panel(rows)
        result = analyze(panel)["metrics"]
        self.assertAlmostEqual(result["VI"]["effect"], 0.10)
        self.assertEqual(result["VI"]["a"]["raw_sum"], 10)
        self.assertEqual(result, analyze(self.panel(reversed(rows)))["metrics"])
        self.assertEqual(result["VI"]["decision"], "inconclusive")

    def test_missing_and_incomplete_mirror(self):
        row = dict(pair("III", 1, 0.45, 0.30), a_done=8, a_missing={"network": 2},
                   a_lo=0.45, a_hi=0.55, a_completion=0.75)
        # Пара с уже неверным зеркалом не получает оптимистический успех.
        outcome = analyze(self.panel([row, pair("III_guard", 1, 1, 1)]))["metrics"]["III"]
        self.assertAlmostEqual(outcome["effect"], 0.15)
        np.testing.assert_allclose(outcome["missing_extremes"], [0.15, 0.25])
        self.assertEqual(outcome["a"]["raw_accuracy_if_completed"], 4 / 8)
        self.assertEqual(outcome["a"]["missing"], {"network": 2})
        self.assertEqual(outcome["a"]["cluster_mean_completion"], 0.75)

    def test_unavailable_is_not_failure(self):
        row = dict(pair("VI", "repo", 0, 0), sent=False)
        for key in ("a", "b"):
            row.update({key + "_done": 0, key + "_missing": {"access": 10},
                        key + "_lo": 0, key + "_hi": 1})
        panel = self.panel([row])
        metric = analyze(panel)["metrics"]["VI"]
        self.assertEqual(metric["decision"], "not_dispatched")
        self.assertIsNone(metric["effect"])
        self.assertIsNone(metric["a"]["raw_per_assigned"])
        self.assertIsNone(plan(panel)["planned_n"])

    def test_time_not_imputed_or_dropped(self):
        row = dict(pair("V", 1, 8, 10), a_done=8, a_missing={"crash": 2})
        with self.assertRaisesRegex(ValueError, "imputation"):
            self.panel([row])
        row.update(a=None, a_sum=None)
        panel = self.panel([row, pair("V", 2, 18, 20)])
        outcome = analyze(panel)["metrics"]["V"]
        self.assertEqual(outcome["decision"], "incomplete_flow")
        self.assertIsNone(outcome["effect"])
        self.assertEqual(plan(panel)["status"], "incomplete_check_flow")

    def test_cost_ratio_and_sensitivity(self):
        rows = [pair("I", "x", 1, 2), pair("I", "y", 2, 1)]
        rows[1].update(a_done=5, a_missing={"timeout": 5}, a_lo=1.5, a_hi=2)
        rows.extend([pair("I_guard", p, 1, 1) for p in ("x", "y")])
        outcome = analyze(self.panel(rows))["metrics"]["I"]
        self.assertEqual(outcome["effect"], 0)
        np.testing.assert_allclose(outcome["missing_extremes"], [0, 1 / 6])

    def test_power_at_ceiling_is_not_claimed(self):
        rows = [pair(metric, i, 1, 1) for i in range(32) for metric in ("II", "II_guard")]
        result = plan(self.panel(rows))
        self.assertEqual(result["planned_n"], 297)
        self.assertIsNone(result["mde_at_80_on_grid"])
        self.assertFalse(result["joint_power_lower_at_least_80"])
        self.assertEqual(result["planning_criterion"], "exclusion_and_guard")
        self.assertEqual(result["at_alternative"]["joint"]["estimate"], 0)
        self.assertIsNone(result["at_primary_boundary"])

    def test_small_available_real_corpus(self):
        result = plan(self.panel([pair("VI", "x", 0.6, 0.6)]), available=2)
        self.assertEqual(result["planned_n"], 2)
        self.assertEqual(result["at_primary_boundary"]["joint"]["count"], 0)
        self.assertIsNone(result["mde_at_80_on_grid"])

    def test_empirical_shift_preserves_baseline_and_guard(self):
        rows = [pair("IV", 1, 0.9, 0.8), pair("IV", 2, 0.6, 0.8),
                pair("IV_guard", 1, 1, 0.9), pair("IV_guard", 2, 0.9, 1)]
        main, guard = map(Scenario.from_check, self.panel(rows).metrics)
        support, weights = _joint(main, 0.10, guard, -0.02)
        a, b, c, d = weights @ support
        self.assertAlmostEqual(a - b, 0.10)
        self.assertAlmostEqual(c - d, -0.02)
        self.assertAlmostEqual(b, 0.8)
        self.assertAlmostEqual(d, 0.95)

    def test_time_panel_and_power(self):
        rows = [pair("V", i, (8, 13, 17, 9)[i % 4], 20) for i in range(64)]
        panel = self.panel(rows)
        result = analyze(panel)["metrics"]["V"]
        self.assertEqual(result["decision"], "meets")
        self.assertEqual(result["bootstrap"]["status"], "stable")
        self.assertEqual(plan(panel, available=32)["status"], "insufficient_independent_clusters")
        trial = plan(panel, available=64)
        self.assertEqual(trial["planned_n"], 64)
        self.assertIn("at_primary_boundary", trial)


class BoundsCase(unittest.TestCase):
    def test_exact_corpus_probability(self):
        frame = vi_frame(2)
        self.assertEqual(frame["count_patterns"], 6)
        self.assertEqual(frame["primary"]["passing_count_patterns"], 0)
        self.assertEqual(frame["replication_descriptive"]["passing_count_patterns"], 0)
        self.assertEqual(vi_frame(15)["primary"]["power_grid"][-1]["power"], 1.0)

    def test_ten_tail_and_time_geometry(self):
        self.assertEqual(len(GOALS), 10)
        self.assertEqual(TAIL, 0.0025)
        self.assertAlmostEqual(effect("V", np.array([[8, 10], [18, 20]])), 1 - math.sqrt(0.72))

    def test_guard_with_zero_differences(self):
        self.assertLess(bounded_ci("II_guard", np.ones((296, 2)))[0], -0.02)
        pairs = np.ones((297, 2))
        left, right = bounded_ci("II_guard", pairs)
        self.assertLess(left, 0)
        self.assertGreaterEqual(left, -0.02)
        self.assertAlmostEqual(left, -right)
        self.assertIsNone(bootstrap("II_guard", pairs, TAIL)["envelope"])
        self.assertIsNone(bootstrap("V", pairs, TAIL)["envelope"])

    def test_bounded_interval_contains_estimate_at_endpoints(self):
        for metric, row in (("I", [1, 3]), ("I", [3, 1]), ("VI", [1, 0]), ("VI", [0, 1])):
            pairs = np.array([row] * 64)
            low, high = bounded_ci(metric, pairs)
            estimate = effect(metric, pairs)
            self.assertLessEqual(low, estimate + 1e-14)
            self.assertGreaterEqual(high, estimate - 1e-14)
            self.assertGreater(high - low, 0.01)

    def test_interval_decision_is_asymmetric(self):
        self.assertEqual(decision([0.05, 0.1], 0.05), "meets")
        self.assertEqual(decision([-0.2, 0.05], 0.05), "inconclusive")
        self.assertEqual(decision([0, 0.04], 0.05), "excluded")

    def test_rare_guard_coverage_simulated(self):
        result = finite_coverage("I_guard", [[0, 1], [1, 1]], [0.02, 0.98], 297,
                                 seed=5272524, trials=10_000)
        self.assertGreaterEqual(result["covered"]["estimate"], 0.994)
        self.assertGreater(result["false_lower"]["count"], 0)


if __name__ == "__main__":
    unittest.main()
