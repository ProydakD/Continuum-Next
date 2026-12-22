"""Проверка двух этапов на настоящих WAL-соединениях."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store, search_index


class StagedIndex(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "index.sqlite", actor="reader")
        self.other = Store(self.store.path, actor="writer")
        self.key = self.store.create_task("Экспорт", "Проверка", "Дальше")["id"]
        self.store.claim_task(self.key, expected_revision=1)
        self.store.create_task("Связь", "Заказ", "Сверить", related=[self.key])

    def rebuild_during(self, change):
        original = self.store._packet
        first = True

        def pause(*args):
            nonlocal first
            if first:
                first = False
                change()
            return original(*args)

        with patch.object(self.store, "_packet", side_effect=pause):
            return self.store.rebuild_index(staged=True)

    def contents(self):
        with self.store._tx() as conn:
            return [sorted(map(tuple, conn.execute(f"SELECT * FROM {table} WHERE workspace='lab'")))
                    for table in ("search_snapshots", "search_terms", "search_dirty")]

    def test_other_workspace_can_commit_and_projection_matches(self):
        before = self.store.audit()
        report = self.store.rebuild_index()
        expected = self.contents()
        result = self.rebuild_during(lambda: self.other.create_task("Лист", "Вопрос", "Ответ", "other"))
        self.assertEqual(result, report)
        self.assertEqual(self.contents(), expected)
        self.assertEqual(self.other.audit("other")["events"], 1)
        self.assertTrue(self.other.status("other")["index_ready"])
        self.assertEqual(self.store.audit(), before)
        self.assertEqual(self.store.context("заказ"), self.store.context("заказ", full_scan=True))

    def test_changed_task_rejects_stale_publication(self):
        peer = Store(self.store.path, actor=self.store.actor)
        with self.assertRaisesRegex(ConflictError, "during preparation"):
            self.rebuild_during(lambda: peer.checkpoint_task(self.key, "Далее", "Робот", expected_revision=2))
        self.assertEqual(self.store.get_task(self.key)["revision"], 3)
        self.assertTrue(self.store.status()["index_ready"])
        self.assertEqual(self.store.context("робот")["matches"][0]["task_id"], self.key)

    def test_early_change_with_unchanged_head_is_detected(self):
        def mutate():
            with self.other._tx(write=True) as conn:
                conn.execute("DROP TRIGGER events_no_update")
                conn.execute("UPDATE events SET payload='{}' WHERE task_id=? AND revision=1", (self.key,))

        with self.assertRaisesRegex(ConflictError, "during preparation"):
            self.rebuild_during(mutate)
        with self.store._tx() as conn:
            self.assertFalse(search_index._ready(conn, "lab"))

    def test_publication_failure_is_atomic(self):
        before = self.contents()
        with self.other._tx(write=True) as conn:
            conn.execute("CREATE TRIGGER stop BEFORE INSERT ON search_terms BEGIN "
                         "SELECT RAISE(ABORT, 'stopped'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "stopped"):
            self.store.rebuild_index(staged=True)
        self.assertEqual(self.contents(), before)

    def test_cli_explicit_and_default_have_same_receipt(self):
        def call(*flags):
            command = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--json",
                       "--db", str(self.store.path), "reindex", *flags]
            result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            return json.loads(result.stdout)

        self.assertEqual(call("--staged"), call())

    def test_empty_new_and_lazy_store_are_not_lost(self):
        store = Store(self.store.path.with_name("first.db"), lazy=True)
        self.assertEqual(store.rebuild_index(staged=True)["tasks"], 0)
        self.assertTrue(Store(store.path, create=False).status()["index_ready"])
        with self.assertRaises(ValueError):
            store.rebuild_index(staged=1)
