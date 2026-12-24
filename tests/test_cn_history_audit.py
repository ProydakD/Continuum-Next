"""Подложные и переставленные строки запрещены, сбои не исчезают при сверке."""
from random import Random
import unittest

from experiments.cn_experience.history import history
from experiments.cn_history_audit import advances, fingerprint, policy_comparison, verify_prefixes


class HistoryAuditTests(unittest.TestCase):
    def setUp(self):
        project = "audit"
        self.plan = dict(candidate="B7", generator="cn.history/1", mode="own", steps=20, repeats=1,
                         projects=[project], seed=27, arms={"B0": "-", "B7": "-"})
        order = Random("27:audit:order")
        self.rows = []
        prior = []
        for step, item in enumerate(history(project, 1), 1):
            arms = ["B0", "B7"]
            order.shuffle(arms)
            for position, arm in enumerate(arms):
                visible = prior if arm == "B7" else []
                self.rows.append(dict(project=project, step=step, position=position, arm=arm,
                                      probes=[], outcomes=[], attempt_cost=0,
                                      preparation_cost=sum(e["cost"] for e in item.releases
                                                           if e["status"] != "withdrawn"), status="ok",
                                      published=len(item.releases) if arm == "B7" else 0,
                                      retrieved=len(visible), prefix_sha256=fingerprint(visible)))
            prior.extend(item.releases)

    def test_receipt_must_be_visible_and_only_to_its_reader(self):
        self.assertEqual(verify_prefixes(self.plan, self.rows), dict(validated=40, incomplete=0))
        left, right = sorted(self.rows[2:4], key=lambda r: r["arm"])
        self.assertEqual((left["retrieved"], right["retrieved"]), (0, 1))
        left.update(retrieved=1, prefix_sha256=right["prefix_sha256"])
        with self.assertRaisesRegex(ValueError, "unexpected history"):
            verify_prefixes(self.plan, self.rows)

    def test_swapping_orders_or_undercounting_work_is_not_allowed(self):
        self.rows[0], self.rows[1] = self.rows[1], self.rows[0]
        with self.assertRaisesRegex(ValueError, "order"):
            verify_prefixes(self.plan, self.rows)
        item = next(history("audit", 1))
        row = dict(self.rows[0], probes=[item.fault], outcomes=["miss"])
        with self.assertRaisesRegex(ValueError, "impossible"):
            advances(item, 1, row, "own")
        with self.assertRaisesRegex(ValueError, "cost of probes"):
            advances(item, 1, dict(row, outcomes=["hit"]), "own")
        with self.assertRaisesRegex(ValueError, "preparation cost"):
            advances(item, 1, self.rows[0], "common")

    def test_failure_means_unproven_prefix_for_that_reader_only(self):
        self.rows[2]["status"] = "timeout"
        self.assertEqual(verify_prefixes(self.plan, self.rows), dict(validated=21, incomplete=19))
        with self.assertRaisesRegex(ValueError, "order"):
            verify_prefixes(self.plan, self.rows[1:])

    def test_same_choice_is_not_an_independent_win_or_the_same_repeat_metric(self):
        trial = dict(project="audit", step=1, status="ok", first="probe:disk", filtered="probe:disk",
                     final="verified:disk", probes=["disk"], outcomes=["hit"], attempt_cost=2,
                     cross_task_sources=[], proposal_receipt=None, repeats_unjustified=0)
        judge = [dict(project="audit", step=1, refusal=False, case="repeat", correct=["verified:disk"])]
        archive = [dict(trial, arm=a) for a in ("note", "planner", "experience")]
        replay = [dict(trial, arm=a) for a in ("B0", "B1", "B2", "B2-fragment", "B3", "B5",
                                               "B6", "START", "B7", "B7-off")]
        replay[-2]["repeats_unjustified"] = 1
        replay[-1]["first"] = "abstain"
        result = policy_comparison(archive, replay, judge)
        self.assertEqual(result["pairs"]["B7"]["same"], 1)
        self.assertEqual(result["pairs"]["B7"]["repeats_disk"], 1)
        self.assertEqual(result["pairs"]["B7-off"]["changed"], 1)
        with self.assertRaisesRegex(ValueError, "missing replay choice"):
            policy_comparison(archive, replay[:-1], judge)
