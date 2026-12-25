"""Небольшие синтетические проверки, без исходной очереди, артефактов и сети."""

from decimal import Decimal
import unittest

import numpy as np

from .compare import close
from .estimation import contrast, estimate, support
from .evidence import possible
from .io import digest
from .pilot import measure, pair
from .receipts import MODELS, assignment, negative_controls, rate, reconcile, trial_label
from .synthetic import score_i, score_iv


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        model = MODELS["primary"]
        self.rates = {"models": {model: dict(input="8", output="40", cached=".4", write_30m="10", write_12h="20")},
                      "tier": "default", "ordinary_context_through": 272000}
        self.roster, self.responses = {}, {}
        usage = dict(input_tokens=20, output_tokens=10, total_tokens=30,
                     output_tokens_details=dict(reasoning_tokens=3),
                     input_tokens_details=dict(cached_tokens=4, cache_write_tokens=3,
                                              cache_write_tokens_details=dict(ttl_30m_tokens=2, ttl_12h_tokens=1)))
        quote = dict(rate_sha256=digest(self.rates), date="2026-12-25",
                     usd="0.0005456", min_usd="0.0005456", max_usd="0.0005456")
        for i in range(10):
            ident = dict(role="primary", project=f"p{i}", world="m0", branch="format",
                         repeat=0, step=0, study="III")
            serial = assignment("fixture", ident)
            dispatch = serial + ":step-0:try-1"
            row = dict(**ident, assignment_id=serial, dispatch_id=dispatch, body_sha256=digest(i), group="tune")
            self.roster[dispatch] = dict(**row, state="terminal", attempt=1, series="fixture",
                                         prepared="2026-12-24", sent="2026-12-25", finished="2026-12-25",
                                         requested_model=model)
            self.responses[dispatch] = dict(**row, model=model, usage=usage, quote=quote, http=200,
                                            service_tier="default", transport="received", status="completed",
                                            format_valid=True, effort="xhigh", response_sha256=digest(["reply", i]),
                                            receipt_sha256=digest(["receipt", i]))

    def test_price_cache_reasoning_not_paid_twice(self):
        self.assertEqual(rate(next(iter(self.responses.values())), self.rates)["usd"], Decimal(".0005456"))

    def test_corruption_and_reordering(self):
        outcomes = negative_controls(self.roster, self.responses, self.rates)
        self.assertEqual(set(outcomes), {"lost", "duplicate", "id", "version", "stale", "permutation"})
        self.assertEqual(outcomes["permutation"], "unchanged")

    def test_trial_and_dispatch_have_different_scopes(self):
        task = next(iter(self.roster.values()))
        other_step = dict(task, step=1)
        self.assertEqual(trial_label(task), trial_label(other_step))
        self.assertNotEqual(assignment("fixture", task), assignment("fixture", other_step))

    def test_changed_task_rejected_even_with_unchanged_id(self):
        projects = list(self.roster.values())
        projects[0] = dict(projects[0], project="new-project")
        with self.assertRaisesRegex(ValueError, "assignment"):
            reconcile(projects, self.responses.values(), self.rates)

    def test_single_response_not_two_calls(self):
        calls = list(self.responses.values())
        calls[0] = dict(calls[0], response_sha256=calls[1]["response_sha256"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            reconcile(self.roster.values(), calls, self.rates)


class MetricTests(unittest.TestCase):
    def test_ratio_of_means_not_mean_of_savings(self):
        self.assertAlmostEqual(estimate("I", [1., 1.], [1., 3.]), .5)

    def test_log_ratio_direction(self):
        self.assertAlmostEqual(estimate("V", [2., 8.], [1., 1.]), -3.)

    def test_family_before_unit(self):
        p = contrast({"p": {"a": [(1, 1), (0, 100)], "b": [(0, 1), (1, 100)]}}, "a", "b")["p"]
        self.assertEqual((p["n"], p["a"], p["b"]), (101, .5, .005))

    def test_guard_does_not_collapse_at_tie(self):
        for size in (296, 297):
            ones = np.ones(size)
            lo, hi = support("IV_guard", ones, ones, .0025)
            self.assertLess(lo, 0)
            self.assertGreater(hi, 0)
            self.assertEqual(lo >= -.02, size == 297)

    def test_missing_cannot_correct_wrong_mirror(self):
        self.assertEqual(pair({"m0": None, "m1": False}), (0, 1, 0, 0))
        self.assertEqual(pair({"m0": None, "m1": True}), (0, 1, 0, 1))

    def test_discrepancy_exposes_identity(self):
        with self.assertRaisesRegex(ValueError, "project-1 / a"):
            close(.1, .2, "project-1", "a")


class ObservationTests(unittest.TestCase):
    def test_copy_does_not_create_new_witness(self):
        h = dict(active=True, origin="one", part="a", bit=1)
        self.assertEqual(possible({"history": [h, dict(h)]}, {"a": 1}), {0, 1})
        self.assertEqual(possible({"history": [h, dict(h, origin="two")]}, {"a": 1}), {1})

    def test_price_and_evidence_independent(self):
        world = dict(visible=dict(steps=[dict(prices=[2, 1], allowed=True)]),
                     private=dict(responses=[["empty", "fresh"]], truth=[1]))
        decision = [0, None, .8, "trial", 0, 0]
        trace = decision + [["empty", "fresh"], 1, 3, 3, "local"]
        trial = dict(trace=[trace], commitment=digest(decision))
        self.assertEqual(score_i("test", trial, world, "case")["cost"], 3)
        trace[7] = 0
        with self.assertRaisesRegex(ValueError, "evidence"):
            score_i("test", trial, world, "case")

    def test_stale_basis_in_iv(self):
        world = dict(project="p", case="c", visible=dict(allowed=True, probes=["x", "y"],
                                                        stock=[8, 8], kit=[2, 2], demand=2),
                     private=dict(current=1, responses=[dict(status="fresh", reserve=1)]))
        plan = dict(FULL=dict(first="x"))
        reading = dict(probe="x", status="fresh", reserve=1)
        trial = dict(measured=[reading], proposed=dict(action="confirm"), executed="confirm")
        self.assertEqual(score_iv("FULL:1", trial, world, plan, "v", True)["success"], 1)
        trial["proposed"]["basis"] = "previous"
        with self.assertRaisesRegex(ValueError, "no proof"):
            score_iv("FULL:1", trial, world, plan, "v", False)

    def test_right_probe_without_support_cannot_execute(self):
        dev = dict(target="x", channels=dict(x=1), requires=["evidence"], withdrawn=[])
        got = measure(dev, dict(probe="x", supports=["evidence"]), [], "assignment", "dispatch")
        self.assertTrue(got["correct_first"])
        self.assertEqual(got["price"], 1)
        self.assertIsNone(got["action"])
