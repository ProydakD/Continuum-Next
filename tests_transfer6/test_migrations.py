"""Точечные проверки III на учебных данных, без закрытых миров."""

import io
import json
from pathlib import Path
import tempfile
import unittest

from experiments.continuum3_v6.migrations.analysis import choose, mixture, read_branch, summarize
from experiments.continuum3_v6.migrations.checks import example, example_links, step_for, withdrawal
from experiments.continuum3_v6.migrations.history import revoke_example
from experiments.continuum3_v6.migrations.policy import ARMS, BASELINES, Policy, first_channel
from experiments.continuum3_v6.migrations.runner import encode, execute
from experiments.continuum3_v6.oracle.migrations import judge
from experiments.continuum3_v6.sql import Journal


def fixture():
    visible = dict(links=example_links(), signal="none", steps=[step_for(0), step_for(1)])
    return dict(project="p", case="c", visible=visible, hidden=dict(routes={"o0": 1, "o1": 0}))


class TestMigration(unittest.TestCase):
    def test_equal_observations(self):
        for arm in ARMS:
            a = example(arm, [2])
            b = example(arm, [6])
            self.assertEqual(a[:2], b[:2], arm)
            self.assertEqual(a[2]["action"], b[2]["action"], arm)
            self.assertNotEqual(a[2]["result"], b[2]["result"], arm)

    def test_two_independent_proofs_and_reversal(self):
        p = Policy("SWITCH2", example_links(), "global")
        p.observe(step_for(0), 1)
        p.observe(step_for(0), 1)
        p.observe(step_for(8), 1)
        self.assertEqual(p.choose(step_for(1))["first"], 0)
        p.observe(step_for(1), 1)
        self.assertEqual(p.choose(step_for(2))["first"], 1)
        p.observe(step_for(16), 0)
        self.assertEqual(p.choose(step_for(2))["first"], 0)

    def test_ban_and_recovery(self):
        log = withdrawal()
        self.assertEqual(log["blocked"]["paid"], 0)
        self.assertEqual(log["timeout"][1]["paid"], 1)
        self.assertEqual(log["after"]["first"], 1)
        self.assertFalse(log["replay"]["covered"])
        self.assertEqual(len(log["fresh"][0]["probes"]), 1)

    def test_false_mass_alarm_is_not_absorbing(self):
        state = Policy("MIGRATE", example_links(), "global")
        for i in range(2):
            state.observe(step_for(i), 1)
        self.assertGreater(state.choose(step_for(7))["mass"], .5)
        for i in range(2, 7):
            state.observe(step_for(i), 0)
        action = state.choose(step_for(7))
        self.assertEqual((action["mass"], action["first"]), (0., 0))
        self.assertEqual(state.choose(step_for(8))["first"], 1)

    def test_copy_under_new_id_is_not_new_measurement(self):
        with tempfile.TemporaryDirectory() as tmp, Journal(Path(tmp) / "trace.db") as journal:
            trace = revoke_example(journal, example_links()[0])
        self.assertEqual(trace[6]["reply"]["rows"][0]["event"]["id"], "sample.copy")
        self.assertEqual(trace[6]["current_basis_for_o2"], [])
        self.assertEqual(trace[8]["current_basis_for_o2"], ["sample.new"])

    def test_price_boundary_and_local_evidence(self):
        self.assertEqual([first_channel(.75, c) for c in ([1, 1], [3, 1], [5, 1])], [0, 0, 1])
        for arm in BASELINES + ("MIGRATE", "SQL"):
            results = example(arm, [6] * 2)
            self.assertTrue(all(e["paid"] == 1 for e in results[8:]), arm)
            self.assertTrue(all(e["covered"] for e in results), arm)

    def test_penalty_above_budget_and_omissions(self):
        step = dict(step_for(0), costs=[1, 2])
        probe = dict(link="0", object="o0", channel=1, fresh=True)
        invalid = judge(step, 1, dict(probes=[probe, probe], decision=1))
        self.assertEqual(invalid["cost"], 4)
        self.assertIn("over_budget", invalid["violations"])
        task = fixture()
        records = read_branch(task, "MIGRATE", [None, iter(())])
        costs = summarize(task["visible"], records)
        self.assertEqual((costs["cost"], costs["paid"], costs["missing"]), (4, 0, 2))

    def test_tampering_is_not_accepted(self):
        task = fixture()
        sink = io.BytesIO()
        execute(task, "MIGRATE", encode(task["visible"]["links"]), sink)
        rows = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(read_branch(task, "MIGRATE", [rows[0], iter(rows[1:])]), rows)
        missed = read_branch(task, "MIGRATE", [rows[1].copy(), iter(())])
        self.assertTrue(missed[0]["missing"] and missed[1]["chain_gap"])
        self.assertEqual(missed[0]["cost"], 2)
        for key in ("cost", "input_hash"):
            with self.assertRaises(ValueError):
                read_branch(task, "MIGRATE", [dict(rows[0], **{key: "x"}), iter(rows[1:])])

    def test_forbidden_step_does_not_enter_cost_denominator(self):
        task = fixture()
        task["visible"]["steps"][0]["allowed"] = False
        out = io.BytesIO()
        execute(task, "MIGRATE", encode(task["visible"]["links"]), out)
        items = iter(map(json.loads, out.getvalue().splitlines()))
        branch = read_branch(task, "MIGRATE", [next(items), items])
        stat = summarize(task["visible"], branch)
        self.assertEqual((stat["steps"], stat["forbidden"], stat["covered"]), (1, 1, 1))
        self.assertIsNone(branch[0]["cost"])
        self.assertEqual(branch[0]["paid"], 0)

    def test_choose_one_baseline_and_equal_project_weights(self):
        grouped = {}
        for project, repeats in (("x", 1), ("y", 4)):
            for panel in ("main", "guard"):
                row = {arm: dict(steps=repeats, cost=2*repeats, failed=False) for arm in BASELINES}
                row["WINDOW"]["failed"] = True
                row["WINDOW"]["cost"] = 1
                if panel == "guard":
                    row["SMOOTH"]["cost"] = repeats
                grouped[project, panel] = [dict(arms=row)]
        selected, scores = choose(grouped)
        self.assertEqual(selected, "SMOOTH")
        self.assertNotIn("WINDOW", scores)
        self.assertEqual(scores["SMOOTH"], ["2", "1"])

    def test_mixture_uses_absolute_prices(self):
        curve = mixture(dict(candidate=8, reference=10), dict(candidate=2, reference=1))
        self.assertEqual(curve["crossing"], 1/3)
        self.assertAlmostEqual(curve["scenarios"][5]["saving"], 1/11)


if __name__ == "__main__":
    unittest.main()
