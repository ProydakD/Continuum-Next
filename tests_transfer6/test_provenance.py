"""Публичные инварианты серии I без обращения к неизвестным ответам."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.continuum3_v6.provenance.controls import example, lifetime, parity, stress
from experiments.continuum3_v6.provenance.policy import decide, hypotheses, lineage
from experiments.continuum3_v6.provenance.runner import solve
from experiments.continuum3_v6.provenance.transfer import digest, handoff, raw


class TraceTest(unittest.TestCase):
    def test_graph_is_not_evidence_of_independence(self):
        v = example()
        self.assertEqual(len(list(hypotheses(v))), 3)
        self.assertEqual(decide("TRACE", v, [])["alternatives"], [0, 1])
        self.assertIsNone(decide("TRACE", v, [])["decision"])
        self.assertEqual(decide("LEGACY_ID", v, [])["decision"], 1)
        self.assertEqual(decide("TRACE", example(["s"]), [])["decision"], 1)
        v["publications"].append(dict(id="mix", parents=["z", "x", "y"], text="1"))
        self.assertEqual(lineage(v)["mix"], ["x", "y"])
        v["publications"][0]["parents"] = ["mix"]
        with self.assertRaises(ValueError):
            decide("TRACE", v, [])

    def test_physical_fault_spans_fields(self):
        v = example(["r"])
        v["facts"].append("B")
        v["runs"].append(dict(id="b", fact="B", value=0, groups=["r"]))
        v["goal"] = ["xor", "A", "B"]
        result = decide("TRACE", v, [])
        self.assertEqual(result["decision"], 1)
        self.assertEqual(result["fault"], [])

    def test_unknown_link_never_proves(self):
        v = example()
        v.update(actions=[dict(kind="link", run="y", id="check", cost=1)], budget=1)
        for reply, decision in ((None, None), ("r", None), ("s", 1)):
            with self.subTest(reply=reply):
                result = decide("TRACE", v, [dict(id="check", reply=reply)])
                self.assertEqual(result["decision"], decision)
                self.assertIsNone(result["action"])

    def test_probe_chosen_before_response(self):
        v = parity()
        log = BytesIO()
        def pay(key):
            self.assertEqual(json.loads(log.getvalue())["plan"]["action"]["id"], key)
            self.assertEqual(key, "B")
            return 0
        assignment = dict(arm="TRACE", visible_sha=digest(v))
        answer, actions, _ = solve(assignment, raw(v), pay, log, BytesIO())
        self.assertEqual(answer["decision"], 1)
        self.assertEqual(sum(a["cost"] for a in actions), 2)
        self.assertEqual(decide("TRACE", v, [dict(id="A", reply=1)])["alternatives"], [0, 1])

    def test_alias_or_repeat_not_permitted(self):
        v = parity()
        with self.assertRaises(KeyError):
            decide("TRACE", v, [dict(id="A", reply=1)]*2)
        v["actions"].append(dict(kind="group", facts=["A"], cost=3, id="alias"))
        with self.assertRaises(ValueError):
            decide("TRACE", v, [])

    def test_permutation_and_budget(self):
        v = parity()
        permuted = deepcopy(v)
        for key in ("facts", "runs", "actions", "publications"):
            permuted[key].reverse()
        self.assertEqual(decide("TRACE", v, []), decide("TRACE", permuted, []))
        v["budget"] = 1
        self.assertIsNone(decide("TRACE", v, [])["action"])
        with self.assertRaises(ValueError):
            decide("TRACE", v, [dict(id="B", reply=1)])

    def test_stress_boundaries(self):
        result = stress()
        self.assertEqual(result["two_faults"]["wrong_admission"], 1)
        self.assertEqual(result["dishonest_registry"]["wrong_admission"], 1)
        self.assertIsNone(result["duplication"]["decision"])

    def test_revocation_context_and_stale_identity(self):
        with TemporaryDirectory() as d:
            result = lifetime(Path(d)/"db", "SQL", None)
        self.assertEqual(result["eligible"], [["old"], [], [], [], [], [], [], [], ["fresh"]])
        self.assertEqual(result["altered_id"], "ValueError")

    def test_non_decisive_group_does_not_authorize(self):
        v = parity()
        v["budget"] = 3
        v["facts"].append("C")
        v["actions"] = [dict(kind="group", id="g", facts=["C", "B"], cost=3)]
        result = decide("TRACE", v, [dict(id="g", reply=1)])
        self.assertIsNone(result["decision"])

    def test_independent_sql_reopen(self):
        images = [raw(parity()), raw(example())]
        with TemporaryDirectory() as d:
            restored, checks = handoff("SQL", Path(d)/"db", None, images)
        self.assertEqual(images, restored)
        self.assertGreaterEqual(checks["rev"], 2)


if __name__ == "__main__":
    unittest.main()
