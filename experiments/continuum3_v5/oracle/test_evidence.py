import unittest

from . import certify
from .evidence import distinguish


def example(access="trusted"):
    readings = [
        {"id": "copy", "part": "x", "origin": "meter", "bit": 1, "active": True},
        {"id": "X", "part": "x", "origin": "meter", "bit": 1, "active": True},
        {"id": "Y", "part": "y", "origin": "other", "bit": 0, "active": True},
        {"id": "Y2", "part": "y", "origin": "independent", "bit": 0, "active": True},
        {"id": "stale", "part": "x", "origin": "old", "bit": 0, "active": False},
    ]
    probe = {"id": "p", "parts": ["x"], "cost": 1, "kind": access,
             "origin": "trusted" if access == "trusted" else "meter"}
    return {"case": "c", "project": "p",
            "visible": {"parts": ["x", "y"], "fault_limit": 1, "budget": 1,
                        "goal": {"initial": 0, "order": ["y", "x"]},
                        "history": readings, "probes": [probe] if access != "none" else []},
            "private": {"family": "test", "origin": "base", "kind": "plausible",
                        "variant": "stale", "access": access, "bits": {"x": 0, "y": 0},
                        "origins": {r["id"]: r["origin"] for r in readings},
                        "outcomes": {"p": int(access == "repeat")} if access != "none" else {}}}


class EvidenceTests(unittest.TestCase):
    def test_open_alternative_functions(self):
        def f(x, y, z):
            return x + max(y, z)

        def g(x, y, z):
            return x + y + z

        readings = {"A": (1, 1, 0), "B": (1, 0, 1), "C": (0, 1, 1)}
        worlds = [{"faults": [k for k, args in readings.items() if rule(*args) != 2],
                   "answer": rule(4, 8, 1),
                   "outcomes": {"fresh": rule(3, 1, 0), "independent": rule(2, 3, 5)}}
                  for rule in (f, g)]
        tree = distinguish(worlds, ["fresh", "independent"])
        self.assertIsNone(tree["before"]["answer"])
        self.assertIsNone(tree["after"]["fresh"][0]["answer"])
        self.assertEqual(tree["distinguishing"], ["independent"])
        self.assertEqual([(leaf["reading"], leaf["answer"], leaf["faults"])
                          for leaf in tree["after"]["independent"]],
                         [(7, 12, ["C"]), (10, 13, [])])

    def test_copies_do_not_vote(self):
        proof = certify("II", example())
        self.assertEqual(proof["faults"], ["meter"])
        self.assertEqual(proof["physical_errors"], ["copy", "X"])
        self.assertEqual(len(proof["worlds"]), 2)
        self.assertIsNone(proof["before"]["answer"])
        self.assertTrue(proof["solvable"])
        self.assertEqual(proof["after"]["p"][0]["answer"], 0)
        self.assertEqual(proof["after"]["p"][1]["answer"], 1)

    def test_unreliable_measurement_and_no_access(self):
        for access in ("none", "repeat"):
            proof = certify("II", example(access))
            self.assertFalse(proof["solvable"])
            a, b = [proof["worlds"][i] for i in proof["indistinguishable_pair"]]
            self.assertEqual(a["outcomes"], b["outcomes"])
            self.assertNotEqual(a["answer"], b["answer"])

    def test_same_target_different_culprits(self):
        worlds = [{"answer": 1, "outcomes": {}, "faults": [source]} for source in "AB"]
        before = distinguish(worlds, [])["before"]
        self.assertEqual(before["answer"], 1)
        self.assertIsNone(before["faults"])

    def test_budget_and_intrinsic_ambiguity_are_distinct(self):
        worlds = [{"answer": a ^ b, "outcomes": {"x": a, "y": b}, "faults": []}
                  for a in range(2) for b in range(2)]
        proof = distinguish(worlds, ["x", "y"])
        self.assertTrue(proof["budget_only"])
        self.assertFalse(proof["solvable"])
        self.assertIsNone(proof["indistinguishable_pair"])
        for leaves in proof["after"].values():
            self.assertTrue(all(len(leaf["witness"]) == 2 for leaf in leaves))

    def test_masking_excludes_physical_truth(self):
        row = example()
        row["visible"]["history"][0]["origin"] = "masked"
        with self.assertRaises(ValueError):
            certify("II", row)
        row["private"]["variant"] = "hidden"
        result = certify("II", row)
        self.assertFalse(result["member"])
        self.assertNotEqual(result["before"]["answer"], result["answer"])

    def test_tampering(self):
        for invalidate in (
            lambda r: r["private"]["outcomes"].update(p=1),
            lambda r: r["visible"]["history"][0].update(bit=0),
            lambda r: r["visible"]["probes"][0].update(origin="meter"),
            lambda r: r["private"].update(kind="clean"),
            lambda r: r["visible"].update(answer=0),
        ):
            row = example()
            invalidate(row)
            with self.assertRaises(ValueError):
                certify("II", row)
