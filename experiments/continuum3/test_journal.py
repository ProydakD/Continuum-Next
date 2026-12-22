"""Воспроизведение записей, двух независимых изменений и повторной калибровки."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import Store
from experiments.continuum3.journal import Journal


def fixture(channel, version="v1"):
    binding = dict(source=channel, version=version, environment="bench")
    rows = [dict(**binding, ref=f"m{i}", x=i, z=i, flag=i > 1, y=i) for i in range(4)]
    rule = dict(**binding, basis=[r["ref"] for r in rows], a0=1, b0=0, a1=1, b1=0)
    attempt = dict(plan=dict(prediction=4, alternative=7), publication=dict(forecast=4, rule="private words"),
                   new_version="v2", outcome="accepted")
    return rows, rule, attempt


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.journal = Journal(self.root)

    def test_isolation_recovery_and_audit(self):
        j = self.journal
        self.assertEqual(j.read(), [])
        a = j.publish(0, *fixture("one"))
        self.assertEqual(j.read(), [a])
        b = j.publish(1, *fixture("two"))
        self.assertEqual(j.read(), [a, b])
        self.assertNotIn("private words", str(j.read()))
        frozen = j.freeze()
        self.assertEqual(len(frozen["events"]), frozen["audit"]["events"])
        self.assertIn("private words", json.dumps(frozen))
        forks = j.forks()
        self.assertTrue(forks["historical"])
        self.assertEqual(forks["base"], frozen["audit"])
        self.assertEqual(forks["neighbor"], [a, b])
        self.assertEqual(forks["changed"], [b])
        self.assertEqual(forks["control"]["affected_tasks"], 1)
        self.assertEqual(forks["impact"]["affected_tasks"], 2)
        self.assertEqual(forks["next_source"], "one")
        with self.assertRaises(ValueError):
            j.recover(*fixture("one"))
        new = fixture("one", "v2")
        self.assertEqual(j.recover(*new), [new[1], b])
        self.assertEqual(j.freeze(), frozen)
        self.assertEqual(j.read(), [a, b])
        self.assertEqual(j.recovery["audit"]["events"],
                         len(frozen["events"] + forks["changed_events"] + j.recovery["events"]))
        with self.assertRaises(ValueError):
            Journal(self.root)

    def test_rejection_and_failed_probe(self):
        j = self.journal
        rows, _, attempt = fixture("one")
        rows[-1]["y"] = None
        attempt.update(outcome="failed")
        self.assertIsNone(j.publish(0, rows, None, attempt))
        b = j.publish(1, *fixture("two"))
        snapshot = j.freeze()
        self.assertTrue(any(e["kind"] == "attempt" and e["status"] == "failed"
                            for event in snapshot["events"] for e in event["payload"].get("entries", [])))
        forks = j.forks()
        self.assertFalse(forks["historical"])
        self.assertEqual(forks["next_source"], "one")
        self.assertEqual(forks["changed"], [b])
        self.assertEqual(j.recover(fixture("one", "v2")[0], None, dict(outcome="refuted")), [b])
        self.assertIn("refuted", str(j.recovery))

    def test_failed_or_wrong_basis_cannot_support_a_rule(self):
        for changed in (dict(y=None), dict(source="other"), dict(environment="other"), dict(version="v0")):
            rows, rule, attempt = fixture("one")
            rows[0].update(changed)
            with self.assertRaises(ValueError):
                self.journal.publish(0, rows, rule, attempt)
        self.assertEqual(self.journal.read(), [])

    def test_disappearing_readback_stops_publication(self):
        with patch.object(Store, "project_rules", return_value={"rules": []}):
            with self.assertRaisesRegex(ValueError, "readback"):
                self.journal.publish(0, *fixture("one"))
