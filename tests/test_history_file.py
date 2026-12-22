from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import IntegrityError, Store
from continuum_next.ledger import canonical


class TaskHistoryFile(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "trial.db", actor="writer")
        self.key = self.store.create_task("Экспорт", "Проверка", "Первая\nстрока")["id"]
        self.store.create_task("Other", "Сосед", "Шаг")
        self.store.claim_task(self.key, expected_revision=1)
        self.store.checkpoint_task(self.key, "Ещё", "Итог", expected_revision=2)
        self.out = self.root / "task.jsonl"

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "continuum_next",
                               "--db", str(self.store.path), *map(str, args)],
                              capture_output=True, encoding="utf-8", timeout=20)

    def test_cli_writes_bounded_receipt_and_does_not_replace(self):
        args = ["export-history", self.key, self.out, "--at", "2"]
        result = self.cli("--json", *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["revision"], 2)
        self.assertEqual(receipt["sha256"], sha256(self.out.read_bytes()).hexdigest())
        self.assertNotIn("Первая", result.stdout)
        self.assertEqual(self.cli(*args).returncode, 2)
        self.assertEqual(self.cli("export-history", self.key, self.root / "wrong.txt").returncode, 2)
        self.assertEqual(self.cli("export-history", self.key, self.root / "future.jsonl", "--at", "4").returncode, 3)
        self.assertFalse((self.root / "future.jsonl").exists())
        text = self.cli("export-history", self.key, self.root / "copy.jsonl")
        self.assertIn("ревизия 3", text.stdout)
        self.assertNotIn("Первая", text.stdout)

    def test_exact_history_in_one_pass_with_interleaved_tasks(self):
        before = self.store.audit()
        expected = self.store.changes(task_id=self.key)["events"]
        with patch.object(self.store, "_decode", wraps=self.store._decode) as decode:
            receipt = self.store.export_history(self.key, self.out)
            self.assertEqual(decode.call_count, len(expected))
        raw = self.out.read_bytes()
        self.assertEqual(raw, b"".join((canonical(row) + "\n").encode() for row in expected))
        self.assertEqual(receipt["sha256"], sha256(raw).hexdigest())
        self.assertEqual((receipt["revision"], receipt["bytes"]), (3, len(raw)))
        self.assertEqual(receipt["head"], expected[-1]["digest"])
        self.assertEqual(self.store.audit(), before)
        earlier = self.root / "first.jsonl"
        pinned = self.store.export_history(self.key, earlier, revision=2)
        self.assertEqual(pinned["revision"], 2)
        self.assertEqual([json.loads(line) for line in earlier.read_bytes().splitlines()], expected[:2])

    def test_check_pinned_file_after_advance_and_reject_any_extra_bytes(self):
        receipt = self.store.export_history(self.key, self.out)
        self.store.claim_task(self.key, expected_revision=3)
        before = self.store.audit()
        with self.assertRaises(IntegrityError):
            self.store.check_history(self.key, self.out)
        verified = self.store.check_history(self.key, self.out, revision=3)
        for key in ("bytes", "revision", "head", "sha256", "workspace", "task_id"):
            self.assertEqual(verified[key], receipt[key])
        original = self.out.read_bytes()
        for bad in (original[:-1], original + b"\n", b"!" + original[1:], b"", original.replace(b"\n", b"\r\n")):
            self.out.write_bytes(bad)
            with self.assertRaises(IntegrityError):
                self.store.check_history(self.key, self.out, revision=3)
            self.assertEqual(self.out.read_bytes(), bad)
        self.assertEqual(self.store.audit(), before)

    def test_cli_check_reports_only_a_matching_receipt(self):
        self.store.export_history(self.key, self.out, revision=2)
        args = ["check-history", self.key, self.out]
        self.assertEqual(self.cli(*args).returncode, 2)
        verified = self.cli("--json", *args, "--at", "2")
        self.assertEqual((verified.returncode, verified.stderr), (0, ""))
        self.assertEqual(json.loads(verified.stdout)["schema"], "continuum.history-check/1")
        self.assertNotIn("Первая", verified.stdout)
        self.assertIn("Совпадает", self.cli(*args, "--at", "2").stdout)

    def test_concurrent_commit_does_not_extend_snapshot(self):
        reader = Store(self.store.path, actor="reader", create=False)
        events = reader.changes(task_id=self.key)["events"]
        original = reader._decode

        def interleave(row):
            event = original(row)
            if event["revision"] == 1:
                self.assertFalse(self.out.exists())
                self.store.claim_task(self.key, expected_revision=3)
            return event

        with patch.object(reader, "_decode", side_effect=interleave):
            receipt = reader.export_history(self.key, self.out)
        self.assertEqual(receipt["head"], events[-1]["digest"])
        self.assertEqual([json.loads(line) for line in self.out.read_bytes().splitlines()], events)
        self.assertEqual(reader.get_task(self.key)["revision"], 4)

    def test_concurrent_destination_wins_without_leaving_temp_files(self):
        link = os.link

        def interleave(source, target):
            self.out.write_bytes(b"other writer")
            link(source, target)

        before = set(self.root.iterdir())
        with (patch("continuum_next.store.os.link", side_effect=interleave),
              self.assertRaises(FileExistsError)):
            self.store.export_history(self.key, self.out)
        self.assertEqual(self.out.read_bytes(), b"other writer")
        self.assertEqual(set(self.root.iterdir()) - before, {self.out})

    def test_failed_checks_leave_no_partial_file_and_existing_output_is_preserved(self):
        self.out.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.store.export_history(self.key, self.out)
        self.assertEqual(self.out.read_bytes(), b"keep")
        with self.assertRaises(KeyError):
            self.store.export_history(self.key, self.root / "missing.jsonl", workspace="other")
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("DROP TRIGGER events_no_delete")
            conn.execute("DELETE FROM events WHERE task_id=? AND revision=2", (self.key,))
        with self.assertRaises(IntegrityError):
            self.store.export_history(self.key, self.root / "broken.jsonl")
        self.assertEqual([p.name for p in self.root.iterdir() if not p.name.startswith("trial.db")], ["task.jsonl"])
