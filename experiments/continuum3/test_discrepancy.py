import unittest
from copy import deepcopy

from .discrepancy import audit, decide, run, simulate


class DiscrepancyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run()
        cls.results = cls.report["inputs_and_trials"]

    def test_same_input_opposite_outcomes_and_revision_links(self):
        pair = self.results["disagree"]
        alpha, beta = pair["trials"].values()
        self.assertEqual(alpha["plan"], beta["plan"])
        refs = [row["ref"] for row in pair["snapshot"]["records"]]
        self.assertNotEqual(refs[0]["task"], refs[1]["task"])
        self.assertEqual([h["ref"] for h in alpha["plan"]["hypotheses"]], refs)
        self.assertEqual(alpha["observed"], [3, 0])
        self.assertEqual(beta["observed"], [0, 3])
        for policy in ("oldest", "newest"):
            a, b = [t["actions"][policy] for t in (alpha, beta)]
            self.assertEqual(a["plain"], b["plain"])
            self.assertEqual(a["alert"], b["alert"])
            self.assertEqual(a["measure"]["wire"], '{"limit":null}')
            self.assertEqual(b["measure"]["wire"], '{"limit":0}')
            self.assertEqual(a["measure"]["ref"], refs[0])
            self.assertEqual(b["measure"]["ref"], refs[1])

    def test_no_spurious_check_in_controls(self):
        for name in ("field", "environment", "version", "version_environment", "agree"):
            row = self.results[name]["trials"]["alpha"]
            self.assertIsNone(row["plan"])
            self.assertIsNone(row["observed"])
            for actions in row["actions"].values():
                self.assertEqual(actions["plain"], actions["measure"])
                self.assertEqual(actions["measure"]["wire"], '{"limit":null}')

    def test_uninformative_observation_cannot_resolve_conflict(self):
        pair = self.results["disagree"]
        plan = deepcopy(pair["trials"]["alpha"]["plan"])
        snapshot = pair["snapshot"]
        for counts in (None, [0, 0], [3, 3]):
            self.assertEqual(decide(snapshot["records"], snapshot["target"], "newest", plan, counts),
                             {"action": "hold"})
        plan["operation"] = "other"
        with self.assertRaises(ValueError):
            simulate(plan, "missing-cap")

    def test_replay_and_effect(self):
        report = audit(self.results)
        self.assertEqual(report, self.report["summary"])
        self.assertEqual(report["conflict_exact"], dict(plain=2, alert=0, measure=4))
        self.assertEqual(report["versus_plain"]["measure"], dict(wins=2, losses=0, ties=2))
        self.assertEqual(report["versus_plain"]["alert"], dict(wins=0, losses=2, ties=2))
        damaged = deepcopy(self.results)
        damaged["disagree"]["trials"]["alpha"]["observed"] = [0, 3]
        with self.assertRaises(ValueError):
            audit(damaged)
        del damaged["version"]
        with self.assertRaises(ValueError):
            audit(damaged)
