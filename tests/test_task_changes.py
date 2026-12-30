from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import IntegrityError, Store


class TaskChanges(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Store(Path(work.name) / "journal.db", actor="writer")
        self.key = self.db.create_task("Export", "Check format", "Read schema")["id"]
        self.db.create_task("Other", "Test", "Read")
        self.db.claim_task(self.key, expected_revision=1)
        self.db.checkpoint_task(self.key, "Verify", "Read", expected_revision=2, entries=[
            dict(kind="claim", id="format", text="Integer"),
            dict(kind="evidence", id="sample", claim="format", text="Schema", stance="supports",
                 source=" api ", conditions="local", version="v1")])

    def test_pinned_pages_preserve_raw_payload_and_foreign_review(self):
        binding = dict(origin={"checkout_id": "other"}, target={"kind": "checkout", "checkout_id": "other"})
        with patch("continuum_next.review_scope.resolve", return_value=binding):
            change = dict(source="api", conditions="local", version="v2", reason="New schema")
            self.db.impact(**change, confirm=self.db.impact(**change)["digest"])
        expected = [e for e in self.db.changes()["events"] if e["task_id"] == self.key]
        self.assertEqual(expected[-1]["action"], "source_reviewed")
        self.assertEqual(expected[2]["payload"]["entries"][1]["source"], " api ")
        self.assertEqual(self.db.handoff(self.key)["evidence"][0]["source"], "api")
        first = self.db.changes(task_id=self.key, limit=2, include_cursor=True)
        self.assertEqual(first["events"], expected[:2])
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_seq"], expected[1]["seq"])
        later = self.db.claim_task(self.key, expected_revision=4)
        tail = self.db.changes(first["next_seq"], task_id=self.key, at_seq=first["cursor"], limit=2)
        self.assertEqual(tail["events"], expected[2:])
        self.assertFalse(tail["has_more"])
        self.assertEqual(tail["next_seq"], expected[-1]["seq"])
        self.assertEqual(tail["latest_seq"], later["updated_seq"])

    def test_corruption_after_page_and_lookahead_still_blocks_read(self):
        with self.db._tx(write=True) as conn:
            conn.execute("DROP TRIGGER events_no_update")
            conn.execute("UPDATE events SET payload='{}' WHERE task_id=? AND revision=3", (self.key,))
        with self.assertRaises(IntegrityError):
            self.db.changes(task_id=self.key, limit=1)

    def test_sqlite_work_is_bounded_when_other_tasks_accumulate(self):
        def measure():
            steps = 0

            def progress():
                nonlocal steps
                steps += 1
                return 0

            conn.set_progress_handler(progress, 1)
            try:
                page = self.db.changes(task_id=self.key, after_seq=1)
            finally:
                conn.set_progress_handler(None, 0)
            self.assertEqual([e["revision"] for e in page["events"]], [2, 3])
            return steps

        with self.db._tx(write=True) as conn, patch.object(self.db, "_tx", return_value=nullcontext(conn)):
            before = measure()
            for n in range(256):
                self.db.create_task(f"Other {n}", "Test", "Read")
            self.assertLess(measure(), 2 * before)
