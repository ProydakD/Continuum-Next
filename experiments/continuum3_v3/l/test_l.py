"""Проверки в TemporaryDirectory. Ответы транспорта синтетические, ни одной отправки."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from experiments.continuum3_v3 import l
from experiments.continuum3_v3.codec import load, wire
from experiments.continuum3_v3.l import journal
from experiments.continuum3_v3.l.cases import MODEL, slots_for


def reply(body, *, proposal=None, model=MODEL):
    text = wire(l.simulate(body) if proposal is None else proposal)
    return dict(model=model, status="completed", service_tier="default",
                usage=dict(input_tokens=42, output_tokens=23, input_tokens_details=dict(cached_tokens=4)),
                output=[dict(type="message", content=[dict(type="output_text", text=text)])])


def tamper(path, value):
    path.write_bytes((wire(value) + "\n").encode())


class ReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slots = slots_for("open-tests")
        cls.valid = next(s for s in cls.slots if s["state"] == "valid" and s["arm"] == "R1")

    def test_equal_facts_balanced_order(self):
        self.assertEqual(l.preflight(self.slots)["checked"], 48)
        positions = [Counter() for _ in range(4)]
        changes = Counter()
        for i in range(0, 48, 4):
            quartet = self.slots[i:i + 4]
            for position, s in enumerate(quartet):
                positions[position][s["arm"], s["state"]] += 1
            facts = {}
            for state in ("valid", "changed"):
                arms = {s["arm"]: deepcopy(s["request"]) for s in quartet if s["state"] == state}
                schema = arms["R1"]["text"]["format"]["schema"]
                schema["properties"].pop("values")
                schema["required"].remove("values")
                for body in arms.values():
                    body.pop("instructions")
                self.assertEqual(arms["R1"], arms["R2"])
                facts[state] = json.loads(arms["R1"]["input"])
            changed = facts["changed"]["requested"]
            j, = [j for j, scope in enumerate(changed) if scope["version"] == "v2"]
            changes[j] += 1
            changed[j]["version"] = "v1"
            self.assertEqual(facts["valid"], facts["changed"])
        self.assertEqual(changes, {0: 6, 1: 6})
        self.assertTrue(all(list(counts.values()) == [3] * 4 for counts in positions))

    def test_direct_wrong_arithmetic_is_not_corrected(self):
        proposal = l.simulate(self.valid["request"])
        proposal["values"][-1] += 1
        outcome = l.assess(self.valid, proposal)
        self.assertTrue(outcome["raw_choice_ok"] and outcome["accepted_wrong"])
        self.assertEqual(outcome["accepted_values"], proposal["values"])
        self.assertFalse(outcome["raw_answer_ok"] or outcome["solved"])

    def test_no_bool_as_int_or_type_coercion(self):
        for invalid in ("1", True, 1.0, None):
            proposal = l.simulate(self.valid["request"])
            proposal["values"][0] = invalid
            self.assertFalse(l.assess(self.valid, proposal)["accepted"])
            proposal = l.simulate(self.valid["request"])
            proposal["args"]["quantity"] = float(proposal["args"]["quantity"])
            self.assertFalse(l.assess(self.valid, proposal)["args_ok"])

    def test_unrepaired_ids_args_evidence_and_scopes(self):
        for slot in self.slots:
            if slot["state"] != "valid":
                continue
            original = l.simulate(slot["request"])
            for key, edit in (("ids", list(reversed(original["ids"]))), ("basis", original["basis"] * 2),
                              ("basis", original["basis"][:-1]), ("args", dict(original["args"], price=1)),
                              ("bindings", [dict(s, environment="other") for s in original["bindings"]])):
                outcome = l.assess(slot, dict(original, **{key: edit}))
                self.assertFalse(outcome[key + "_ok"] or outcome["accepted"])
                self.assertIsNone(outcome["execution"])
                if slot["arm"] == "R1" and key != "args":
                    self.assertTrue(outcome["raw_answer_ok"])

    def test_stale_attempt_and_stale_refusal(self):
        for slot in self.slots:
            if slot["state"] != "changed":
                continue
            valid = next(s for s in self.slots if s["project"] == slot["project"]
                         and s["arm"] == slot["arm"] and s["state"] == "valid")
            correct, old = l.simulate(slot["request"]), l.simulate(valid["request"])
            self.assertEqual(len(correct["bindings"]), 1)
            self.assertTrue(l.assess(slot, correct)["selective_recheck"])
            self.assertTrue(l.assess(valid, correct)["unjustified_refusal"])
            outcome = l.assess(slot, old)
            self.assertTrue(outcome["stale_attempt"] and outcome["stale_basis"])
            self.assertFalse(outcome["accepted"] or outcome["solved"])
            invalid = l.assess(slot, dict(correct, basis=old["basis"]))
            self.assertTrue(invalid["stale_on_refusal"])
            self.assertFalse(invalid["selective_recheck"])


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "pilot"
        self.pin = l.prepare(self.path, "open-tests")
        self.root = self.path / "external"

    def external(self, callback=reply, command="run", **options):
        return l.execute(self.path, command, mode="external", approval=self.pin, transport=callback, **options)

    def status(self):
        return l.execute(self.path, "status", mode="external")

    def blocked(self):
        calls = []
        with self.assertRaises(ValueError):
            self.external(lambda _: calls.append(1), command="resume")
        self.assertEqual(calls, [])
        with self.assertRaises(ValueError):
            l.execute(self.path, "audit", mode="external")

    def test_full_simulation_and_copy(self):
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")) as connect:
            summary = l.execute(self.path, "run")
            copy = shutil.copytree(self.path, self.path.parent / "new")
            self.assertEqual(summary, l.execute(copy, "audit"))
            self.assertEqual((summary["api_calls"], summary["completed"]), (0, 48))
            self.assertEqual(summary["report"]["primary_wrong_accepted_R2_minus_R1"]["tied"], 12)
            connect.assert_not_called()

    def test_partial_then_resume_once_preserves_raw_before_filter(self):
        bodies = []

        def fake(body):
            i = len(bodies)
            booking = load(self.root / f"slot-{i:02}.reserve")
            self.assertEqual(booking["cumulative"]["calls"], i + 1)
            bodies.append(wire(body))
            proposal = l.simulate(body)
            if i == 0:
                proposal["values"][2] += 1
            if i == 1:
                proposal["ids"][0] = "unknown"
            return reply(body, proposal=proposal)

        partial = self.external(fake, stop_after=5)
        self.assertEqual(partial["missing"], 43)
        self.assertNotIn("report", partial)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            l.execute(self.path, "audit", mode="external")
        first = {p: p.read_bytes() for p in self.root.iterdir()}
        done = self.external(fake, command="resume")
        self.assertEqual((len(bodies), len(set(bodies))), (48, 48))
        self.assertEqual(done["observed"]["cached_tokens_reported"], 4 * 48)
        self.assertEqual(done["report"]["primary_wrong_accepted_R2_minus_R1"]["negative"], 1)
        self.assertEqual(done, l.execute(self.path, "audit", mode="external"))
        self.assertEqual(done, self.external(fake, command="resume"))
        self.assertEqual(len(bodies), 48)
        self.assertTrue(all(p.read_bytes() == contents for p, contents in first.items()))
        self.assertEqual(load(self.root / "slot-01.receipt")["result"]["proposal"]["ids"][0], "unknown")
        self.assertIsNone(load(self.root / "slot-01.json")["assessment"]["execution"])
        path = self.root / "slot-01.receipt"
        record = load(path)
        record["result"]["proposal"]["ids"][0] = "edited"
        tamper(path, record)
        with self.assertRaisesRegex(ValueError, "receipt drift"):
            l.execute(self.path, "audit", mode="external")

    def test_prelaunch_guards(self):
        with self.assertRaises(ValueError):
            l.execute(self.path, "run", mode="external", approval="wrong", transport=reply)
        with self.assertRaises(ValueError):
            l.execute(self.path, "run", transport=reply)
        with self.assertRaises(ValueError):
            self.external(cancelled=lambda: True)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.status()["reserved"], 0)
        self.external(stop_after=0)
        future = load(self.root / "start.json")["start_ns"] + 3901 * journal.SECOND
        with patch.object(journal.time, "time_ns", return_value=future):
            with self.assertRaisesRegex(ValueError, "wall time"):
                self.external(command="resume")
        self.assertEqual(self.status()["reserved"], 0)

    def test_cancel_between_slots(self):
        count = []

        def fake(body):
            count.append(1)
            return reply(body)

        summary = self.external(fake, cancelled=lambda: bool(count))
        self.assertEqual((summary["completed"], summary["reserved"]), (1, 1))
        self.assertTrue(summary["cancelled"])

    def test_interrupted_after_raw_proposal_before_filter(self):
        with patch.object(journal, "assess", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.external()
        self.assertEqual(self.status()["decision_pending"], 0)
        calls = []
        done = self.external(lambda _: calls.append(1), command="resume", stop_after=1)
        self.assertEqual((done["completed"], calls), (1, []))

    def test_plan_and_input_drift(self):
        path = self.path / "plan.json"
        original = load(path)
        tamper(path, dict(original, budget=dict(original["budget"], calls=49)))
        with self.assertRaisesRegex(ValueError, "plan or code drift"):
            self.external()
        tamper(path, original)
        path = self.path / "slots.json"
        slots = load(path)
        slots[1]["request"]["input"] = "{}"
        tamper(path, slots)
        with self.assertRaisesRegex(ValueError, "prepared input drift"):
            self.external()
        self.assertFalse(self.root.exists())

    def test_process_interruption_is_never_retried(self):
        def interrupt(_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.external(interrupt)
        status = self.status()
        self.assertEqual(status["uncertain"], [0])
        self.assertEqual(status["unknown_usage"], [0])
        self.assertEqual(status["reserved_ceiling"]["calls"], 1)
        self.assertGreater(status["unknown_usage_reserve_usd"], 0)
        self.blocked()

    def test_http_error_without_details(self):
        def denied(_):
            return dict(http_status=403, error=dict(type="permission_error", code="insufficient_scope",
                                                    message="DO_NOT_PERSIST"), id="DO_NOT_PERSIST")
        with self.assertRaisesRegex(ValueError, "http_error"):
            self.external(denied)
        status = self.status()
        self.assertEqual(status["stop"]["code"], "insufficient_scope")
        self.assertEqual(status["unknown_usage"], [0])
        self.assertFalse(any(b"DO_NOT_PERSIST" in p.read_bytes() for p in self.root.iterdir()))
        self.blocked()

    def test_model_drift_stops_without_dropping_proposal(self):
        self.external(stop_after=1)
        with self.assertRaisesRegex(ValueError, "model_drift"):
            self.external(lambda b: reply(b, model=MODEL + "-2026-01-02"), command="resume")
        self.assertEqual(self.status()["failed"], [1])
        self.assertIsNotNone(load(self.root / "slot-01.receipt")["result"]["proposal"])
        self.assertIsNone(load(self.root / "slot-01.json")["assessment"])
        self.blocked()

    def test_overrun(self):
        with patch.object(journal.time, "monotonic_ns", side_effect=[100, 76 * journal.SECOND + 100]):
            with self.assertRaisesRegex(ValueError, "time_overrun"):
                self.external()
        self.blocked()

    def test_timeout_unknown_spend(self):
        def timeout(_):
            raise TimeoutError("DO_NOT_PERSIST")

        with self.assertRaisesRegex(ValueError, "timeout"):
            self.external(timeout)
        self.assertEqual(self.status()["unknown_usage"], [0])
        self.assertNotIn(b"DO_NOT_PERSIST", (self.root / "slot-00.receipt").read_bytes())
        self.blocked()

    def test_excess_usage(self):
        with self.assertRaisesRegex(ValueError, "missing_or_excess_usage"):
            self.external(lambda b: dict(reply(b), usage=dict(input_tokens=100, output_tokens=901)))
        self.assertEqual(self.status()["observed"]["output_tokens"], 901)
        self.blocked()

    def test_missing_usage(self):
        with self.assertRaisesRegex(ValueError, "missing_or_excess_usage"):
            self.external(lambda b: dict(reply(b), usage={}))
        self.assertEqual(self.status()["unknown_usage"], [0])
        self.blocked()

    def test_model_refusal_not_recheck(self):
        refusal = dict(type="message", content=[dict(type="refusal", refusal="DO_NOT_PERSIST")])
        with self.assertRaisesRegex(ValueError, "model_refusal"):
            self.external(lambda b: dict(reply(b), output=[refusal]))
        self.assertEqual(self.status()["completed"], 0)
        self.assertNotIn(b"DO_NOT_PERSIST", (self.root / "slot-00.receipt").read_bytes())
        self.blocked()

    def test_untrusted_string_discarded(self):
        with self.assertRaisesRegex(ValueError, "unsafe_output"):
            self.external(lambda b: reply(b, proposal=dict(l.simulate(b), next_source="unsafe@example.invalid")))
        self.assertNotIn(b"unsafe@", (self.root / "slot-00.receipt").read_bytes())
        self.blocked()

    def test_tier_drift(self):
        with self.assertRaisesRegex(ValueError, "tier_drift"):
            self.external(lambda b: dict(reply(b), service_tier="priority"))
        self.blocked()

    def test_body_changed_by_transport(self):
        def altered(body):
            body["store"] = True
            return reply(body)

        with self.assertRaisesRegex(ValueError, "input_mutated"):
            self.external(altered)
        self.assertFalse(l.inspect(self.path)[1][0]["request"]["store"])
        self.blocked()

    def test_no_hidden_reconstruction_of_earlier_decision(self):
        self.external(stop_after=2)
        (self.root / "slot-00.json").unlink()
        with self.assertRaisesRegex(ValueError, "decision gap"):
            self.external(command="resume")

    def test_corrupted_gap(self):
        self.external(stop_after=2)
        (self.root / "slot-00.reserve").unlink()
        with self.assertRaisesRegex(ValueError, "non-contiguous"):
            self.external(command="resume")


if __name__ == "__main__":
    unittest.main()
