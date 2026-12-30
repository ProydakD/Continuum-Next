import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import IntegrityError, Store, search_index
from continuum_next.ledger import canonical


class SnapshotIndex(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "projection.sqlite"
        self.store = Store(self.db, actor="reader")
        self.one = self.store.create_task("Проверка экспорта", "Общая цель", "Выполнить", version="v1")["id"]
        self.store.claim_task(self.one, expected_revision=1)
        self.store.checkpoint_task(self.one, "Продолжить", "Экспорт выполнен", expected_revision=2,
                                   release=False, entries=[
            {"kind": "claim", "id": "export", "text": "Результат сохранён"},
            {"kind": "evidence", "id": "sample", "claim": "export", "text": "Есть",
             "source": "QA:V1", "stance": "supports", "version": "old", "conditions": "dev"},
            {"kind": "claim", "id": "used", "text": "Прочитан", "requires": ["export"]},
            {"kind": "evidence", "id": "read", "claim": "used", "text": "Есть",
             "source": "other", "stance": "supports", "sha256": "a" * 64, "conditions": "dev"},
        ])
        self.store.verify_source(self.one, "sample", expected_revision=3, conditions="dev", version="new",
                                 reason="Потерян")
        self.two = self.store.create_task("Сосед", "Цель", "X", related=[self.one])["id"]
        self.foreign = self.store.create_task("Экспорт", "Общая цель", "Y", "elsewhere")["id"]

    def test_keyset_pages_use_last_emitted_card_and_one_search_snapshot(self):
        created = [self.store.create_task("Quartz", "Long " * 25, "Next")["id"] for _ in range(24)]
        args = dict(query="Quartz", task_id=self.two, since=1, semantic=True)
        expected = [self.two, self.one, *reversed(created)]
        seen = []
        token = "first"
        while token:
            options = dict(args, limit=7, max_bytes=2048 if not seen else 5000, page=token)
            page = self.store.context(**options)
            self.assertEqual(self.store.context(**options, full_scan=True), page)
            self.assertLessEqual(len(canonical(page).encode()), options["max_bytes"])
            if not seen:
                self.assertLess(len(page["matches"]), options["limit"])
            seen.extend(c["task_id"] for c in page["matches"])
            self.assertEqual(seen, expected[:len(seen)])
            self.assertEqual(page["omitted_tasks"], len(expected) - len(seen))
            token = page["next_page"]
        self.assertEqual(seen, expected)
        self.assertNotIn("next_page", self.store.context(**args))
        token = self.store.context(**args, limit=1, page="first")["next_page"]
        for change in (dict(query="changed"), dict(since=None), dict(for_use=True), dict(semantic=False),
                       dict(version="v2"), dict(conditions="local")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "restart"):
                self.store.context(**(args | change), page=token)
        for invalid in ("", True, "bad", "0" * 32 + "." + "a" * 64):
            with self.assertRaises(ValueError):
                self.store.context(**args, page=invalid)
        self.store.create_task("Foreign update", "Work", "Step", "elsewhere")
        self.assertEqual(self.store.context(**args, page=token)["matches"][0]["task_id"], self.one)
        self.store.create_task("Later", "New", "Step")
        with self.assertRaisesRegex(ValueError, "restart"):
            self.store.context(**args, page=token)

    def test_page_token_cannot_cross_databases_with_equal_cursors_and_same_rule_anchor(self):
        def seed(suffix):
            store = Store(self.db.with_name(suffix + ".db"))
            store.create_task("Quartz " + suffix, "Work", "Next")
            store.publish_rule("cart", "Quartz " + suffix, kind="architecture", source="ADR:1",
                               scope="client", reason="why", conditions="dev", version="a", expected_revision=0)
            return store

        left, right = seed("left"), seed("right")
        a = left.context("Quartz", limit=1, page="first")
        b = right.context("Quartz", limit=1, page="first")
        self.assertEqual(a["cursor"], b["cursor"])
        self.assertEqual(a["matches"][0]["task_id"], b["matches"][0]["task_id"])
        self.assertIsNotNone(a["next_page"])
        for full_scan in (True, False):
            with self.assertRaisesRegex(ValueError, "restart"):
                right.context("Quartz", page=a["next_page"], full_scan=full_scan)
        self.assertNotEqual(a["next_page"], b["next_page"])
        with patch("continuum_next.store._workspace_heads", side_effect=AssertionError):
            self.assertEqual(len(left.context("Quartz")["matches"]), 2)

    def test_scoped_exact_source_and_identity(self):
        with self.store._tx() as conn:
            for args in [("QA:V1",), ("QA:V1", "version", "old"), ("other", "sha256", "a" * 64)]:
                self.assertEqual(search_index.source_candidates(conn, "lab", *args), [self.one])
            for args in [("qa:v1",), ("V1",), ("QA:V1", "version", "new"), ("other", "version", "old")]:
                self.assertEqual(search_index.source_candidates(conn, "lab", *args), [])
            self.assertEqual(search_index.source_candidates(conn, "elsewhere", "QA:V1"), [])
            with self.assertRaises(ValueError):
                search_index.source_candidates(conn, "lab", "other", "digest", "a")

    def test_previous_index_falls_back_to_replay_until_explicit_rebuild(self):
        with patch.object(search_index, "_COMPLETE", ":complete:v3"):
            self.store.create_task("client.refresh_token", "Service", "Next")
            self.store.rebuild_index()
            self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        before = self.store.audit()
        with patch.object(search_index, "_ranked", side_effect=AssertionError):
            self.assertFalse(self.store.audit(diagnostics=True)["index_ready"])
            reference = self.store.context("refreshToken", semantic=True)
            self.assertEqual(len(reference["matches"]), 1)
        self.store.rebuild_index()
        self.assertTrue(self.store.audit(diagnostics=True)["index_ready"])
        self.assertEqual(reference, self.store.context("refreshToken", semantic=True))
        self.assertEqual(before, self.store.audit())

    def test_legacy_writer_cannot_leave_the_new_projection_ready(self):
        # 2.13.0 переписывает снимок и снимает только метку с обычным ID.
        with self.store._tx(write=True) as conn:
            conn.execute("INSERT OR REPLACE INTO search_snapshots SELECT * FROM search_snapshots "
                         "WHERE workspace='lab' AND task_id=?", (self.one,))
            conn.execute("DELETE FROM search_terms WHERE workspace='lab' AND task_id=? AND token='word:экспорта'",
                         (self.one,))
            conn.execute("DELETE FROM search_dirty WHERE workspace='lab' AND task_id=?", (self.one,))
        self.store.create_task("Other", "Test", "Next")
        self.assertFalse(self.store.status()["index_ready"])
        self.assertTrue(self.store.status("elsewhere")["index_ready"])
        self.assertEqual(self.store.context("экспорта"), self.store.context("экспорта", full_scan=True))
        before = self.store.audit()
        self.store.rebuild_index(staged=True)
        self.assertTrue(self.store.status()["index_ready"])
        self.assertEqual(self.store.audit(), before)

    def test_new_writer_invalidates_the_marker_recognized_by_old_clients(self):
        with patch.object(search_index, "_COMPLETE", ":complete:v7"):
            self.store.rebuild_index(staged=True)
        self.store.create_task("Order.submit$", "Check", "Next")
        with self.store._tx() as conn:
            self.assertFalse(search_index._ready(conn, "lab"))
            with patch.object(search_index, "_COMPLETE", ":complete:v7"):
                self.assertFalse(search_index._ready(conn, "lab"))

    def test_change_in_title_weight_updates_order_even_if_the_word_remains(self):
        opts = dict(kind="constraint", scope="client", source="memo", version="a", conditions="dev")
        self.store.publish_rule("guard", "nebula", reason="legacy", expected_revision=0, **opts)
        other = self.store.create_task("nebula", "Проверка", "Код")["id"]
        rule = self.store.publish_rule("guard", "new", reason="nebula", expected_revision=1, **opts)
        # Более свежее слово осталось только в причине; заголовок второй задачи сильнее.
        top = self.store.context("nebula", limit=1)
        self.assertEqual(top["matches"][0]["task_id"], other)
        self.assertEqual(top, self.store.context("nebula", limit=1, full_scan=True))
        self.assertEqual(self.store.context("legacy")["matches"], [])
        self.store.publish_rule("guard", "nebula", reason="end", expected_revision=2, **opts)
        self.assertEqual(self.store.context("nebula", limit=1)["matches"][0]["task_id"], rule["id"])

    def test_lease_change_refreshes_the_snapshot_without_rewriting_postings(self):
        with self.store._tx(write=True) as conn:
            for op in ("INSERT", "DELETE", "UPDATE"):
                conn.execute(f"CREATE TRIGGER forbid_{op} BEFORE {op} ON search_terms "
                             "BEGIN SELECT RAISE(ABORT, 'unexpected rewrite'); END")
        self.store.renew_lease(self.one, expected_revision=4)
        card = self.store.context(task_id=self.one)["matches"][0]
        self.assertEqual(card["revision"], 5)
        self.assertEqual(card["head"], self.store.handoff(self.one)["task"]["head"])

    def test_no_scan_for_indexed_hits_omissions_or_focus(self):
        for i in range(10):
            self.store.create_task("Цель", str(i), "Другой текст", version="v2" if i % 2 else "v1")
        cases = [
            dict(query="цели", limit=3, version="v2", max_bytes=2048, since=2),
            dict(query="export", semantic=True, task_id=self.two, conditions="dev", since=0),
            dict(query="не существует", task_id=self.one, conditions="dev", since=4),
            dict(query="не существует"),
        ]
        reference = [self.store.context(**args, full_scan=True) for args in cases]
        with patch.object(self.store, "_read", side_effect=AssertionError("unexpected replay")):
            self.assertEqual([self.store.context(**args) for args in cases], reference)
        self.assertEqual(reference[0]["omitted_tasks"], 9)
        self.assertEqual([x["task_id"] for x in reference[1]["matches"]], [self.two, self.one])
        self.assertEqual([x["task_id"] for x in reference[2]["matches"]], [self.one, self.two])
        self.assertEqual([c["state"] for c in reference[1]["matches"][1]["claims"]],
                         ["stale", "needs_revalidation"])
        self.assertNotIn(self.foreign, canonical(reference))

    def test_missing_tables_and_legacy_database_remain_readable_without_ddl(self):
        previous = self.store.audit()
        reference = self.store.context("экспорт", full_scan=True)
        with self.store._tx(write=True) as conn:
            for trigger in search_index._TRIGGERS:
                conn.execute(f"DROP TRIGGER {trigger}")
            for table in ("search_snapshots", "search_terms", "search_dirty"):
                conn.execute(f"DROP TABLE {table}")
        reopened = Store(self.db)
        self.assertEqual(reopened.context("экспорт"), reference)
        with reopened._tx() as conn:
            self.assertFalse(search_index.installed(conn))
            self.assertEqual(set(search_index.source_candidates(conn, "lab", "other")), {self.one, self.two})
        report = reopened.rebuild_index()
        self.assertEqual(report["tasks"], 2)
        self.assertGreater(report["terms"], 2)
        self.assertEqual(reopened.audit(), previous)
        self.assertEqual(reopened.context("экспорт"), reference)
        self.assertEqual(reopened.context("экспорт", "elsewhere")["matches"][0]["task_id"], self.foreign)
        with self.assertRaises(PermissionError):
            Store(self.db, scope="elsewhere").rebuild_index("lab")

    def test_damaged_projection_falls_back_to_replay_and_rebuild(self):
        reference = self.store.context("экспорт", full_scan=True)
        with self.store._tx(write=True) as conn:
            for name in ("search_terms", "search_snapshots", "search_dirty"):
                conn.execute(f"DELETE FROM {name}")
        self.assertEqual(self.store.context("экспорт"), reference)
        self.store.rebuild_index()
        for sql in ("DELETE FROM search_terms WHERE workspace='lab'",
                    "UPDATE search_snapshots SET packet='{}' WHERE workspace='lab'",
                    "DROP TABLE search_snapshots", "DROP TABLE search_dirty"):
            with self.subTest(sql=sql):
                with self.store._tx(write=True) as conn:
                    conn.execute(sql)
                self.assertEqual(self.store.context("экспорт"), reference)
                self.store.rebuild_index()
                with patch.object(self.store, "_read", side_effect=AssertionError("unexpected replay")):
                    self.assertEqual(self.store.context("экспорт"), reference)

    def test_new_tail_cannot_hide_complete_or_partial_projection_loss(self):
        key = self.store.create_task("orders", "Контракт", "Сверить")["id"]
        self.store.claim_task(key, expected_revision=1)
        self.store.finish_task(key, "OK", expected_revision=2, entries=[
            dict(kind="claim", id="schema", text="Тип"),
            dict(kind="evidence", id="spec", claim="schema", text="Целое", source="orders",
                 version="v1", stance="supports"),
        ])

        def verify():
            result = self.store.context("orders")
            self.assertEqual(result, self.store.context("orders", full_scan=True))
            self.assertEqual([row["task_id"] for row in result["matches"]], [key])
            report = self.store.impact("orders", version="v2", conditions="dev", reason="Смена типа")
            self.assertEqual([row["task_id"] for row in report["tasks"]], [key])
            with self.store._tx() as conn:
                self.assertIn(key, search_index.source_candidates(conn, "lab", "orders", "version", "v1"))

        for condition, params in [("", ()), (" AND task_id=?", (key,))]:
            with self.store._tx(write=True) as conn:
                for table in ("search_terms", "search_snapshots"):
                    conn.execute(f"DELETE FROM {table} WHERE workspace='lab'" + condition, params)
                conn.execute("DELETE FROM search_dirty WHERE workspace='lab'")
            verify()
            self.store.create_task("unrelated", "new", "tail")
            verify()
            self.store.rebuild_index()
            verify()

    def test_tampering_with_journal_is_not_hidden_by_cache(self):
        with self.store._tx(write=True) as conn:
            conn.execute("DROP TRIGGER events_no_update")
            conn.execute("UPDATE events SET payload='{}' WHERE task_id=? AND revision=1", (self.one,))
        with self.assertRaises(IntegrityError):
            self.store.context("экспорт")
        with self.assertRaises(IntegrityError):
            self.store.rebuild_index()
        # Неуспешная переиндексация не уничтожила ранее записанные снимки.
        with self.store._tx() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM search_snapshots").fetchone()[0], 3)

    def test_reindex_and_event_failure_are_atomic(self):
        before = self.store.audit()
        old_context = self.store.context("экспорт")
        with patch.object(search_index, "update", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.Error):
                self.store.finish_task(self.one, "Перенос", expected_revision=4)
            with self.assertRaises(sqlite3.Error):
                self.store.rebuild_index()
        self.assertEqual(self.store.audit(), before)
        with patch.object(self.store, "_read", side_effect=AssertionError("unexpected replay")):
            self.assertEqual(self.store.context("экспорт"), old_context)

    def test_delta_query_keeps_one_wal_snapshot_during_writer_commit(self):
        options = dict(query="экспорт", task_id=None, version=None, conditions=None,
                       since=1, limit=5, max_bytes=4096)
        before = self.store.context(**options)
        with self.store._tx() as conn:
            def read(key):
                return self.store._packet(conn, "lab", key)

            self.assertEqual(search_index.context(conn, "lab", read, **options), before)
            self.store.finish_task(self.one, "Готово", expected_revision=4)
            self.assertEqual(search_index.context(conn, "lab", read, **options), before)
            self.assertEqual(search_index.context(conn, "lab", read, **options, full_scan=True), before)
        now = self.store.context(**options)
        self.assertGreater(now["cursor"], before["cursor"])
        self.assertEqual(now["matches"][0]["status"], "done")
        self.assertEqual(now, self.store.context(**options, full_scan=True))
