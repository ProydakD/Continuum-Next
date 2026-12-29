"""Synthetic checks of the scoring rules; never substitute for historical trials."""
from copy import deepcopy
import unittest
from bench import entries, verify_lock
from common import PRIVATE, read
from judge import assess, check


class JudgeTests(unittest.TestCase):
    def setUp(self):
        verify_lock()
        self.entry = next(r for r in entries() if r["rank"] == 9)
        self.hidden = read(PRIVATE/"cases"/self.entry["key"]/"hidden.json")
        self.raw = dict(ms=0, results=[])
        for name in ("parent", "reference", "wrong"):
            obs = {}
            for k,probe in self.hidden["probes"].items():
                obs[k] = dict(diagnostics=[], types={}, syntax=probe["syntax"], spans=[], identifiers={})
            if name == "parent":
                obs["pair"]["diagnostics"] = [[1005,1,1,1]]
            if name != "reference":
                obs["variant"]["diagnostics"] = [[1005,1,1,1]]
            trial = dict(version=self.hidden["version"]+".test", observations=obs)
            self.raw["results"].append(dict(name=name, prepared=name, trials=[deepcopy(trial) for _ in range(3)]))

    def test_stronger_than_historical_pair(self):
        outcome = assess(self.entry,self.raw)
        self.assertEqual(outcome["status"], "stable_triplet")
        self.assertTrue(outcome["wrong_passes_pair"])

    def test_unstable(self):
        self.raw["results"][0]["trials"][2]["observations"]["pair"]["diagnostics"] = []
        self.assertEqual(assess(self.entry,self.raw)["status"], "unstable")

    def test_parent_unchanged(self):
        self.raw["results"][0]["trials"] = self.raw["results"][1]["trials"]
        self.assertIn("pair_misses_parent", assess(self.entry,self.raw)["reasons"])

    def test_overpermissive(self):
        self.raw["results"][2]["trials"] = self.raw["results"][1]["trials"]
        self.assertIn("variant_misses_wrong", assess(self.entry,self.raw)["reasons"])

    def test_broken_control(self):
        for trial in self.raw["results"][2]["trials"]:
            trial["observations"]["control"]["syntax"] = {}
        self.assertIn("control_failed", assess(self.entry,self.raw)["reasons"])

    def test_infrastructure(self):
        self.raw["results"][2]["trials"][1] = dict(infra=dict(reason="step_timeout"))
        self.assertEqual(assess(self.entry,self.raw)["status"], "infra")

    def test_type_span_and_predicate(self):
        x = dict(diagnostics=[], types={"v":"string"}, syntax={}, spans=[[1,"Name"]], identifiers={"X":True})
        y = dict(diagnostics=[], types={"v":"number"}, syntax={}, spans=[False], identifiers={"X":[False,True]})
        self.assertEqual(check(x,y), ["types","range","predicate"])


if __name__ == "__main__":
    unittest.main()
