"""Автономные проверки VI. Не импортируют клиенты продукта или провайдеров."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from experiments.continuum3_v6.adviser.audit import verify_event
from experiments.continuum3_v6.adviser.controls import controls
from experiments.continuum3_v6.adviser.meter import enumerate_probes, run_local
from experiments.continuum3_v6.adviser.policy import Lease, choose, encode, prepare
from experiments.continuum3_v6.adviser.protocol import (
    Advice, assignment, inspect, queue_row, record, replay, seal,
)
from experiments.continuum3_v6.adviser.series import execute, mask, schedule
from experiments.continuum3_v6.worlds import generate


class AdviserTests(unittest.TestCase):
    def setUp(self):
        self.family = generate("VI", "dev", 0)
        self.case = self.family[0]
        self.view = self.case["visible"]
        self.lease = Lease.issue(self.view)
        self.plan = seal(self.view, self.lease, "combined", "sandbox")
        self.packet = self.plan.packet

    def test_blind_mirrors_are_indistinguishable(self):
        for case in self.family:
            mirror = next(x for x in self.family if x != case and x["pair"] == case["pair"])
            views = [mask(task)["visible"] for task in (case, mirror)]
            packets = [prepare(v, Lease.issue(v)) for v in views]
            self.assertEqual(*packets)
            self.assertNotEqual(case["visible"]["signal"], mirror["visible"]["signal"])
            good = [set(enumerate_probes(c)["useful"]) for c in (case, mirror)]
            self.assertFalse(good[0] & good[1])
            self.assertEqual(good[0] | good[1], set(packets[0].ids.values()))
            for rule in ("stock", "exact", "combined", "independent"):
                selected = packets[0].ids[choose(packets[0].body, rule)]
                self.assertEqual(1, sum(selected in group for group in good))

    def test_shared_whitelist_and_opaque_ids(self):
        rows = [queue_row("project", "case", self.packet, role, "combined")
                for role in ("decisions", "astra")]
        for row in rows:
            self.assertEqual(self.packet.body, encode(row["visible"]))
            self.assertEqual(set(row["visible"]), {"env", "kind", "version", "signal",
                                                   "actions", "condition", "goal"})
            self.assertEqual(row["variants"], row["visible"]["actions"])
            for original in self.packet.ids.values():
                self.assertNotIn(original, json.dumps(row))
        self.assertNotEqual(rows[0]["schema"], rows[1]["schema"])
        duplicate = dict(self.view, actions=self.view["actions"] * 2)
        with self.assertRaises(ValueError):
            prepare(duplicate, Lease.issue(duplicate))

    def test_off_shadow_and_safe_refusal(self):
        controls_result = controls("combined")
        self.assertFalse(controls_result["sandbox"]["result"])
        self.assertTrue(controls_result["sandbox"]["completed"])
        self.assertEqual(controls_result["baseline"]["facts"], controls_result["sandbox"]["facts"])
        self.assertEqual("schema", controls_result["rejections"]["duplicate"])
        self.assertFalse(controls_result["races"]["ban"]["log"])
        self.assertTrue(controls_result["races"]["substitution"]["result"])

    def test_ineligible_attempt_skips_instrument_and_receipt(self):
        lease = replace(self.lease, dependencies_ok=False)
        blocked = seal(self.view, lease, "combined", "sandbox")
        with patch("experiments.continuum3_v6.adviser.meter.measure") as instrument:
            self.assertEqual("skip", replay(blocked, "p", "c", "astra", b"invalid", set()).reason)
            self.assertFalse(run_local(self.case, self.plan, Advice("accepted"), lease)["log"])
            instrument.assert_not_called()
        with self.assertRaises(ValueError):
            queue_row("project", "case", blocked.packet, "astra", "combined")

    def test_separate_contracts_validity_and_replay(self):
        selected, other = list(self.packet.ids)
        dist = [{"id": selected, "p": 0.6}, {"id": other, "p": 0.4000001}]
        answers = {"decisions": dict(choice=selected, confidence=0.6, probabilities=dist),
                   "astra": dict(selected=selected, confidence=0.6)}
        consumed = set()
        for role, body in answers.items():
            header = assignment("p", "c", self.packet, role, self.plan.rule)
            raw = record(header, body)
            self.assertEqual("accepted", replay(self.plan, "p", "c", role, raw, consumed).reason)
            self.assertEqual("duplicate", replay(self.plan, "p", "c", role, raw, consumed).reason)
            self.assertEqual("foreign", replay(self.plan, "p", "d", role, raw, set()).reason)
            wrong = answers["astra" if role == "decisions" else "decisions"]
            self.assertEqual("schema", inspect(record(header, wrong), header, self.packet.ids).reason)
            self.assertEqual("schema", inspect(record(header, dict(body, command="send")),
                                               header, self.packet.ids).reason)
            invalid = raw.replace(b'"confidence":0.6', b'"confidence":NaN')
            self.assertEqual("malformed", inspect(invalid, header, self.packet.ids).reason)
        self.assertEqual(2, len(consumed))

    def test_evidence_requires_a_real_matching_measurement(self):
        reference = enumerate_probes(self.case)
        row = next(r for r in schedule("admit", [self.case], "combined") if r["arm"] == "mock-astra")
        event, _ = execute(row, self.case, reference, set())
        verify_event(self.case, row, event, set())
        altered = deepcopy(event)
        altered["log"][0]["measurement"]["value"] = "suggestion"
        for bad in (altered, dict(event, log=[]), dict(event, facts=[event["advice"]]),
                    dict(event, result=not event["result"]), dict(event, total_cost=0)):
            with self.assertRaises(ValueError):
                verify_event(self.case, row, bad, set())


if __name__ == "__main__":
    unittest.main()
