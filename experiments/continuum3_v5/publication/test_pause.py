from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from .pause import check_queue


class PauseTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "queue.sqlite"
        self.expected = {"primary": (1, 0), "replication": (1, 1)}
        self.execute("""
            CREATE TABLE series(meta);
            INSERT INTO series VALUES ('{"plan_sha256":"plan"}');
            CREATE TABLE gates(role, details);
            INSERT INTO gates VALUES ('primary','{"category":"owner_hold"}'),
                                     ('replication','{"category":"owner_hold"}');
            CREATE TABLE dispatch(role, sent, finished);
            INSERT INTO dispatch VALUES ('primary',NULL,NULL), ('replication','sent','finished');
        """)

    def execute(self, statements):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(statements)

    def test_only_reads_existing_databases(self):
        before = self.path.read_bytes()
        self.assertEqual(check_queue(self.path, "plan", self.expected), "sent")
        self.assertEqual(before, self.path.read_bytes())
        missing = self.path.with_name("absent.sqlite")
        with self.assertRaises(sqlite3.OperationalError):
            check_queue(missing, "plan", self.expected)
        self.assertFalse(missing.exists())

    def test_same_count_does_not_permit_a_changed_receipt_or_prepared_request(self):
        self.execute("""
            CREATE TABLE assignments(id, parent);
            INSERT INTO assignments VALUES ('x', 'old'), ('y', NULL);
            ALTER TABLE dispatch ADD id;
            ALTER TABLE dispatch ADD aid;
            ALTER TABLE dispatch ADD body_hash;
            ALTER TABLE dispatch ADD wire_hash;
            ALTER TABLE dispatch ADD receipt_hash;
            ALTER TABLE dispatch ADD prepared;
            UPDATE dispatch SET id='first', aid='x', body_hash='pending' WHERE role='primary';
            UPDATE dispatch SET id='other', aid='y', receipt_hash='proof' WHERE role='replication';
        """)
        rows = {"first": dict(assignment_id="x", role="primary", parent="old", body_sha256="pending"),
                "other": dict(assignment_id="y", role="replication", sent="sent", finished="finished", receipt="proof")}
        self.assertEqual(check_queue(self.path, "plan", self.expected, rows), "sent")
        for key, field in (("other", "receipt"), ("first", "parent"), ("first", "body_sha256")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "different dispatch"):
                check_queue(self.path, "plan", self.expected, dict(rows, **{key: dict(rows[key], **{field: "new"})}))
        with self.assertRaisesRegex(ValueError, "missing dispatch"):
            check_queue(self.path, "plan", self.expected, dict(rows, extra={}))

    def test_no_assumption_of_finished_when_dispatch_is_uncertain(self):
        self.execute("UPDATE dispatch SET sent='in flight' WHERE role='primary'")
        with self.assertRaisesRegex(ValueError, "unresolved delivery"):
            check_queue(self.path, "plan", self.expected)

    def test_foreign_plan_changed_counts_or_lost_gate_prevent_confirmation(self):
        with self.assertRaisesRegex(ValueError, "different plan"):
            check_queue(self.path, "other", self.expected)
        with self.assertRaisesRegex(ValueError, "queue changed"):
            check_queue(self.path, "plan", {})
        self.execute("UPDATE gates SET details='{}' WHERE role='replication'")
        with self.assertRaisesRegex(ValueError, "hold"):
            check_queue(self.path, "plan", self.expected)
