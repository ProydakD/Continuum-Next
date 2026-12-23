import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.cli import execute, parser, render
from continuum_next.demo import export_scenario


class TaskDiff(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "demo.sqlite3"
        self.key = export_scenario(self.db)["task"]["id"]
        self.store = Store(self.db, actor="reader")

    def diff(self, start=5, end=7):
        return self.store.task_diff(self.key, from_revision=start, to_revision=end)

    def test_export_matches_fixed_handoffs_without_copying_notes(self):
        anchor = self.store.audit()
        args = parser().parse_args(["--db", str(self.db), "task-diff", self.key, "--from", "5", "--to", "7"])
        report = execute(args)
        self.assertEqual(report, self.diff())
        self.assertEqual(report["view"], "historical")
        self.assertEqual(report["unchanged_claims"], 1)
        self.assertEqual([row["id"] for row in report["claims"]], ["count", "match"])
        for side, revision in (("before", 5), ("after", 7)):
            packet = self.store.handoff(self.key, revision=revision)
            self.assertEqual(report[side]["head"], packet["task"]["head"])
            states = {c["id"]: c["state"] for c in packet["claims"]}
            for row in report["claims"]:
                self.assertEqual(row[side]["state"], states[row["id"]])
        self.assertIn("match: supported → needs_revalidation · зависит от: count", render(report))
        for text in ("В экспорте", "export.csv", "Пересчитать", "Bob"):
            self.assertNotIn(text, json.dumps(report, ensure_ascii=False))
        self.assertEqual(self.store.audit(), anchor)

    def test_creation_empty_interval_and_invalid_bounds(self):
        self.assertEqual(self.diff(5, 5)["claims"], [])
        self.assertEqual(self.diff(5, 5)["changed_fields"], [])
        new = self.diff(1, 3)["claims"]
        self.assertEqual(len(new), 3)
        self.assertTrue(all(c["before"] is None for c in new))
        for start, end in [(True, 5), (1, False), (0, 5), (5, 2), (1, 2**63), (1, None)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                self.diff(start, end)
        with self.assertRaises(ConflictError):
            self.diff(1, 8)
        with self.assertRaises(KeyError):
            self.store.task_diff(self.key, "other", from_revision=1, to_revision=3)
        with self.assertRaises(PermissionError):
            Store(self.db, scope="other").task_diff(self.key, from_revision=1, to_revision=3)
