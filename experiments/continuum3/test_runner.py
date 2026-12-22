"""Остановка, протокол изоляции и пересчёт без доступа к модели."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import runner, worlds
from .protocol import INPUT, digest
from .trial import episode


class Runner(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "run"

    def test_interruption_resume_audit_and_missing(self):
        runner.prepare(self.root, "offline")
        with patch.object(runner, "live", side_effect=AssertionError):
            with self.assertRaisesRegex(runner.Stop, "intentional_pause"):
                runner.execute(self.root, "run", stop_after=7)
            first = (self.root/"step-000.json").read_bytes()
            with self.assertRaisesRegex(runner.Stop, "incomplete"):
                runner.execute(self.root, "audit")
            result = runner.execute(self.root, "resume")
            self.assertEqual((self.root/"step-000.json").read_bytes(), first)
            self.assertEqual(result["growth"], {"A": 0, "one": 0, "C": 4})
            self.assertEqual(result["program"]["recovered"], 4)
            self.assertEqual(runner.execute(self.root, "audit"), result)
            (self.root/"step-002.json").unlink()
            with self.assertRaisesRegex(runner.Stop, "incomplete"):
                runner.execute(self.root, "audit")

    def test_world_isolation_and_omissions(self):
        runner.prepare(self.root, "offline")
        with self.assertRaisesRegex(runner.Stop, "intentional_pause"):
            runner.execute(self.root, "run", stop_after=16)
        rows = [runner.load(p) for p in sorted(self.root.glob("step-*.json"))]
        arms = {r["group"]: json.loads(r["request"]["input"]) for r in rows if r["role"] == "read"}
        self.assertEqual(set(arms), set("ABCDE") | {"changed", "alternative", "one"})
        self.assertEqual(len({digest(arms[k]["task"]) for k in "ABCDE"}), 1)
        self.assertEqual(len({digest(arms[k]["history"]) for k in "BCDE"}), 1)
        self.assertEqual([len(arms[k]["rules"]) for k in "ABCDE"], [0, 0, 2, 0, 1])
        self.assertEqual(arms["C"]["rules"][1:], arms["E"]["rules"])
        self.assertFalse(arms["E"]["memo"] or arms["A"]["history"])
        self.assertEqual(set(arms["E"]), {"rules", "memo", "history", "task"})
        for r in rows:
            self.assertLess(r["request_bytes"], INPUT)
            if r["role"] != "read":
                self.assertNotIn("choices", r["request"]["input"])
                self.assertNotIn("holdout", r["request"]["input"])
        # Заголовки/планы и свободный текст эпизода 1 не передаются даже через memo в E.
        self.assertNotIn("rationale", str(arms["E"]))
        self.assertNotIn("forecast", str(arms["E"]))

    def test_unknown_payment_cannot_resume(self):
        # Подменяем только транспорт; никакого ключа, никакого запроса.
        plan = runner.prepare(self.root, "live")
        with self.assertRaisesRegex(runner.Stop, "commitment"):
            runner.execute(self.root, "run")
        with patch.object(runner, "live", side_effect=runner.Stop("unknown_request_outcome")) as send:
            with self.assertRaisesRegex(runner.Stop, "unknown_request_outcome"):
                runner.execute(self.root, "run", approval=plan["commitment"])
            self.assertTrue((self.root/"step-000.reserve").is_file())
            with self.assertRaisesRegex(runner.Stop, "terminal_stop"):
                runner.execute(self.root, "resume", approval=plan["commitment"])
            self.assertEqual(send.call_count, 1)

    def test_bad_executor_is_detected(self):
        runner.prepare(self.root, "wrong")
        result = runner.execute(self.root, "run")
        self.assertEqual(result["writer_outcomes"]["solo"], {"refuted": 4, "binding_error": 4})
        self.assertEqual(result["arms"]["C"]["correct"], 0)
        self.assertEqual(result["arms"]["changed"]["stale_use"], 4)
        self.assertEqual(result["protocol_failures"], 4)
        self.assertEqual(result, runner.execute(self.root, "audit"))

    def test_outage_and_nondiagnostic_probe(self):
        world = worlds.generate("open", 0)

        def ask(role, packet, skip=None):
            return {} if skip else worlds.offline(role, packet)

        with patch.object(worlds, "calibrate", side_effect=AssertionError):
            observations, rule, attempt = episode(world, 0, "solo", [], [], [], ask, fault="outage")
            self.assertEqual(attempt["outcome"], "stand_failure")
            self.assertIsNone(rule)
            self.assertIsNone(observations[-1]["y"])

            def repeat(role, packet, skip=None):
                return {} if skip else {**ask(role, packet), "probe": "R"}

            _, rule, attempt = episode(world, 1, "solo", [], [], [], repeat)
            self.assertEqual(attempt["outcome"], "redundant_probe")
            self.assertIsNone(rule)
