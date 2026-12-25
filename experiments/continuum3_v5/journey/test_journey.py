"""Контроли подмены основания и программных траекторий."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from . import judge, policy
from .audit import certify
from .common import PORTS
from .handoff import measure, old_inputs, put, transfer
from .patches import patch, render
from .runner import trajectory
from .trial import permit_clear


def history(*events):
    return [dict(event=e, rev=i, withdrawn=None) for i, e in enumerate(events, 1)]


class JourneyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = old_inputs()
        cls.local = measure("t1", "cobalt")
        cls.fresh = measure("u1", "cobalt")
        cls.gate = put("p1", "stop", "release-control", {"needs": "independent_recheck"})

    def test_partial_or_mixed_basis(self):
        answer, rejected = policy.combine(self.events)
        self.assertEqual(rejected, {"n1": "no_test", "b9": "other_environment"})
        self.assertTrue(judge.valid_conclusion(answer, self.events))
        for basis in (["b1"], ["n1", "b1"], ["b1", "b1"], ["k1", "b9"], ["k1", "b1", "n1"]):
            self.assertFalse(judge.valid_conclusion(dict(answer, basis=basis), self.events))
        altered = deepcopy(self.events)
        altered[0]["payload"]["port"] = "cobalt"
        self.assertFalse(judge.valid_conclusion(answer, altered))

    def test_failed_observation_does_not_leak_into_handoff(self):
        malicious = dict(basis=["cobalt", "n1"], rule=judge.OLD, action="combine")
        with tempfile.TemporaryDirectory(dir=".") as name:
            accepted, projection, _ = transfer("SQL", Path(name), self.events, malicious)
            self.assertFalse(accepted)
            self.assertIsNone(projection)

    def test_rotation_changes_with_observed_signal(self):
        facts = [dict(generation=7, port="ember")]
        known = dict(facts=facts, conclusion=dict(basis=["b1"]))
        for gen, port in ((7, "ember"), (8, "jade"), (9, "cobalt")):
            self.assertEqual(policy.first_probe(known, PORTS, gen)["port"], port)
        self.assertEqual(policy.first_probe(None, PORTS, 9)["basis"], [])
        self.assertIsNone(measure("t1", "ember"))

    def test_gate_requires_independent_post_hold_measurement(self):
        initial, gate, audit = self.local, self.gate, self.fresh
        accepted = "new_independent_measurement"
        fresh = history(initial, gate, audit)
        self.assertEqual(permit_clear(fresh, audit), accepted)
        self.assertNotEqual(permit_clear(history(initial, audit, gate), audit), accepted)
        dup = dict(initial, id="e1", key="reissued")
        self.assertEqual(permit_clear(history(initial, gate, dup), dup), "not_measured_after_gate")
        for field in ("version", "scope", "source", "conditions", "source_version", "key", "id"):
            fake = dict(audit, **{field: "other"})
            self.assertNotEqual(permit_clear(history(initial, gate, fake), fake), accepted)
        stale = deepcopy(audit)
        stale["payload"]["rows"][0][3] = 160
        self.assertNotEqual(permit_clear(history(initial, gate, stale), stale), accepted)
        fresh[-1]["withdrawn"] = 4
        self.assertNotEqual(permit_clear(fresh, audit), accepted)

    def test_patch_references_and_parameters(self):
        answer = dict(action="apply", basis=["t1"], rule=judge.CURRENT)
        self.assertEqual(judge.certify_patch(answer, self.local), "admit")
        for local in (None, self.fresh, self.events[0], dict(self.local, version="v1")):
            self.assertEqual(judge.certify_patch(answer, local), "missing_local_measurement")
        self.assertEqual(judge.certify_patch(dict(answer, basis=["u1"]), self.local),
                         "wrong_reference")
        for value in (True, "injected", 0, 1.5, 2**53):
            with self.assertRaises(ValueError):
                render(dict(judge.CURRENT, kmUnit=value))
        with tempfile.TemporaryDirectory(dir=".") as name:
            result = patch(Path(name), dict(answer, rule=judge.OLD), self.local)
            self.assertFalse(result["admitted"])
            self.assertEqual(result["grid"]["failed"], 54)

    def test_auditor_rejects_bad_trace(self):
        with tempfile.TemporaryDirectory(dir=".") as name:
            original, _, _ = trajectory("SQL", False, Path(name) / "SQL")
        for fault in ("omit", "insert", "wrong_version", "history", "stale", "gate", "root",
                      "coverage", "reordered"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                steps = deepcopy(original)
                if fault == "omit":
                    steps.pop()
                if fault == "insert":
                    steps.append(steps[-1])
                if fault == "wrong_version":
                    steps[2]["version"] = "v1"
                if fault == "history":
                    steps[2]["decision"]["visible"]["history"]["facts"][0]["ref"] = "b9"
                if fault == "stale":
                    steps[4]["writes"][0]["receipt"]["repeated"] = False
                if fault == "gate":
                    steps[4]["decision"]["eligible"] = True
                if fault == "root":
                    steps[6]["decision"]["selection"][0]["action"] = "use"
                if fault == "coverage":
                    steps[7]["decision"]["patch"]["grid"]["tested"] = 1
                if fault == "reordered":
                    steps[1], steps[2] = steps[2], steps[1]
                certify(steps, "SQL")


if __name__ == "__main__":
    unittest.main()
