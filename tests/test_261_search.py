"""Адресный поиск: имя не собирается из слов, цель — из разных свидетельств."""
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store, embeddings, search_index
from continuum_next.ledger import canonical
from test_search_embeddings import FixtureEncoder


SOURCE = "src/inventory/Price.ts"
NAME = "StockService.fetchPrice"
TARGET = dict(version="v2", conditions="prod")


def observation(source=SOURCE, env="prod", key="main", **fields):
    return dict(kind="evidence", id=key, source=source, conditions=env, claim="result", text="Measured",
                stance="supports", sha256=sha256(b"current").hexdigest()) | fields


def withdrawal(target):
    return dict(kind="withdraw", target=target, reason="Replaced")


class AddressSearch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "records.sqlite", actor="writer")

    def record(self, *entries, title=NAME, version="v2", complete=False):
        task = self.store.create_task(title, "Review", "Inspect", version=version)["id"]
        self.store.claim_task(task, expected_revision=1)
        claim = dict(kind="claim", id="result", text="Decision", complete_basis=complete)
        self.store.checkpoint_task(task, "Check", "Saved", expected_revision=2, entries=[claim, *entries],
                                   release=False)
        return task

    def ask(self, query, **options):
        args = dict(query=query, **TARGET) | options
        result = self.store.next_step(**args)
        self.assertEqual(result, self.store.next_step(full_scan=True, **args))
        self.assertLessEqual(len(canonical(result).encode()), args.get("max_bytes", 4096))
        return result

    def context(self, query, **options):
        args = dict(query=query, semantic=True, for_use=True, **TARGET) | options
        result = self.store.context(**args)
        self.assertEqual(result, self.store.context(full_scan=True, **args))
        return result

    def test_exact_owner_and_order_before_limit_and_count(self):
        old = self.record(observation(), version="v1")
        self.record(observation("lib/Else.ts"), title="StockService.resetPrice and CostApi.fetchPrice")
        self.record(observation("lib/Other.ts", text="fetchPrice"), title="StockService")
        self.record(observation("lib/Tail.ts"), title="StockService.fetchPriceLater")
        for query in (NAME, NAME.upper(), "StockService.fetch_price", SOURCE):
            with self.subTest(query=query):
                result = self.ask(query)
                self.assertEqual((result["task"]["task_id"], result["other_matches"]), (old, 0))
                self.assertEqual(result["decisions"], [])
                self.assertEqual(result["warnings"][0]["action"], "recheck")
                self.assertIn("version_different", result["warnings"][0]["reasons"])
        for query in ("CostApi.resetPrice", "fetchPrice.StockService", "Inventory.fetchPrice"):
            with self.subTest(query=query):
                result = self.ask(query)
                self.assertEqual((result["match_status"], result["task"], result["decisions"]),
                                 ("insufficient", None, []))
        for strict in (False, True):
            for semantic in (False, True):
                with self.subTest(strict=strict, semantic=semantic):
                    options = dict(require_match=strict, semantic=semantic, page="first", limit=1)
                    result = self.context(NAME, **options)
                    self.assertEqual([row["task_id"] for row in result["matches"]], [old])
                    self.assertEqual((result["omitted_tasks"], result["next_page"]), (0, None))
                    self.assertFalse(self.context("CostApi.resetPrice", **options)["matches"])

    def test_variant_stays_inside_one_mention_and_does_not_replace_free_text(self):
        title = "Сбой авторизации: AuditEngine.read_summary"
        target = self.record(observation(), title=title)
        self.record(observation(), title="AuditEngine.writeSummary and Backup.readSummary")
        self.record(observation(), title="AuditEngine.readsummary and Backup.readSummary")
        for query in ("AuditEngine.read_summary", "AuditEngine.read-summary", "ошибка входа"):
            with self.subTest(query=query):
                self.assertEqual(self.ask(query)["task"]["task_id"], target)
        self.assertEqual(self.ask("AuditEngine.read_summary")["other_matches"], 0)
        self.assertEqual(self.ask("AuditEngine.readSummary")["other_matches"], 1)
        self.assertEqual(self.ask("readSummary")["match_status"], "matched")
        self.assertEqual(self.ask("Price.ts")["match_status"], "matched")

    def test_call_and_question_keep_the_owner_before_pagination(self):
        first = self.record(observation(), title="AuditEngine.read_summary")
        second = self.record(observation(), title="AuditEngine.read_summary")
        self.record(observation(), title="AuditEngine.writeSummary and Backup.readSummary")
        options = dict(require_match=True, limit=1)
        for query in ("AuditEngine.readSummary()", "AuditEngine.readSummary?"):
            with self.subTest(query=query):
                result = self.ask(query)
                self.assertEqual((result["task"]["task_id"], result["other_matches"]), (second, 1))
                page = self.context(query, page="first", **options)
                self.assertEqual((page["matches"][0]["task_id"], page["omitted_tasks"]), (second, 1))
                end = self.context(query, page=page["next_page"], **options)
                self.assertEqual((end["matches"][0]["task_id"], end["next_page"]), (first, None))
                # У старого клиента те же токены, но первая страница содержит чужой метод.
                with patch("continuum_next.search._qualified_name", return_value=None):
                    old = self.context(query, page="first", **options)
                with self.assertRaisesRegex(ValueError, "restart"):
                    self.context(query, page=old["next_page"], **options)

    def test_call_preserves_literal_source_and_isolates_bare_method_evidence(self):
        literal = NAME + "()"
        exact = self.record(observation(literal, env="test"), observation(NAME, key="other"))
        self.record(observation(NAME), title="Pricing")
        result = self.ask(literal)
        self.assertEqual(result["task"]["task_id"], exact)
        self.assertFalse(result["decisions"])
        self.assertEqual(result["warnings"][0]["basis"]["source"], literal)
        self.assertEqual(self.context(literal, limit=1)["matches"][0]["task_id"], exact)
        self.record(observation(NAME, env="test"), observation("adjacent", text=NAME, key="other"))
        result = self.ask(NAME + "?")
        self.assertEqual(result["decisions"][0]["basis"][0]["source"], NAME)

    def test_vector_alone_never_matches_explicit_code(self):
        self.record(observation(), title="clinic")
        self.store = Store(self.store.path, encoder_dir=self.root, create=False)
        with patch.object(embeddings, "load", return_value=FixtureEncoder("test")):
            self.store.rebuild_index()
            self.assertTrue(self.context("doctor")["matches"])
            for name in ("doctor.findVisit", "doctor.findVisit()", "doctor.findVisit?", "doctorFind", "doctor_find"):
                for strict in (False, True):
                    with self.subTest(name=name, strict=strict):
                        self.assertFalse(self.context(name, require_match=strict)["matches"])
                self.assertIsNone(self.ask(name)["task"])

    def test_single_method_keeps_priority_over_individual_words(self):
        wanted = self.record(observation(), title="AuditEngine.readSummary")
        self.record(observation(), title="read summary")
        self.assertEqual(self.ask("read_summary")["task"]["task_id"], wanted)

    def test_both_environments_in_both_orders_without_index_fallback(self):
        for i, order in enumerate((("prod", "test"), ("test", "prod"))):
            source, name = f"lib/Price{i}.ts", f"Stock{i}.fetchPrice"
            keys = {env: self.record(observation(source, env), title=name) for env in order}
            before = self.store.audit()
            for query in (source, name):
                for env, expected in keys.items():
                    with self.subTest(query=query, env=env):
                        with patch.object(search_index, "_task_ids", side_effect=AssertionError("full scan")):
                            result = self.store.next_step(query=query, version="v2", conditions=env)
                        self.assertEqual(result, self.ask(query, conditions=env))
                        self.assertEqual((result["task"]["task_id"], result["other_matches"]), (expected, 1))
                        self.assertEqual([row["action"] for row in result["decisions"]], ["use"])
            self.assertEqual(before, self.store.audit())

    def test_target_belongs_to_one_observation_of_the_requested_source(self):
        winner = self.record(observation(project_version="v2", version="source-42"), version="v1")
        self.record(observation(env="test"), observation("lib/Else.ts", key="adjacent"))
        self.record(observation(project_version="v1"), observation(env="test", key="other", project_version="v2"))
        self.record(observation(env="test"), observation(key="old"), withdrawal("old"))
        self.record(observation(project_version="v1", version="v2"))
        for rebuilt in (False, True):
            if rebuilt:
                self.store.rebuild_index()
            result = self.ask(SOURCE)
            self.assertEqual((result["task"]["task_id"], result["other_matches"]), (winner, 4))
            self.assertEqual(result["decisions"][0]["basis"][0]["id"], "main")

    def test_exact_name_in_evidence_does_not_borrow_adjacent_environment(self):
        winner = self.record(observation(text=NAME), title="Pricing")
        self.record(observation(env="test", text=NAME), observation("lib/Else.ts", key="other"), title="Import")
        result = self.ask(NAME)
        self.assertEqual((result["task"]["task_id"], result["other_matches"]), (winner, 1))

    def test_only_match_cannot_authorize_another_source_or_a_dependent_claim(self):
        task = self.record(
            observation(env="test", text=NAME), observation("lib/Else.ts", key="other"),
            dict(kind="claim", id="price", text="Sensitive", requires=["result"]),
            observation("app/view.ts", key="view", claim="price"), title="Pricing")
        for query in (SOURCE, SOURCE.replace("/", "\\"), NAME, NAME + "()", NAME + "?", "StockService.fetch_price"):
            with self.subTest(query=query):
                result = self.ask(query)
                self.assertEqual((result["task"]["task_id"], result["other_matches"]), (task, 0))
                self.assertEqual(result["decisions"], [])
                self.assertNotIn("Sensitive", canonical(result))
                blocked, dependent = result["warnings"]
                self.assertIn("conditions_different", blocked["reasons"])
                self.assertEqual(blocked["basis"]["id"], "main")
                self.assertEqual(dependent["path"], ["price", "result"])
                self.assertEqual(dependent["basis"], blocked["basis"])
        # При обращении к другому адресу его собственные замеры и необходимые
        # предпосылки остаются доступны. Сам журнал не меняется.
        for query in ("lib/Else.ts", "app/view.ts"):
            self.assertEqual([row["claim"] for row in self.ask(query)["decisions"]], ["result", "price"])

    def test_normalized_alias_does_not_authorize_an_incompatible_literal_path(self):
        self.record(observation(project_version="v1"), observation(SOURCE.lower(), key="other"))
        result = self.ask(SOURCE, case_sensitive=False)
        self.assertFalse(result["decisions"])
        self.assertIn("version_different", result["warnings"][0]["reasons"])
        self.assertEqual(result["warnings"][0]["basis"]["source"], SOURCE)
        self.assertTrue(self.ask(SOURCE.lower(), case_sensitive=False)["decisions"])

    def test_page_boundary_after_filter_and_invalidation(self):
        first = self.record(observation())
        second = self.record(observation())
        self.record(observation(), title="StockService.resetPrice and CostApi.fetchPrice")
        options = dict(require_match=True, max_bytes=2048, limit=1)
        page = self.context(NAME, page="first", **options)
        self.assertEqual((page["matches"][0]["task_id"], page["omitted_tasks"]), (second, 1))
        end = self.context(NAME, page=page["next_page"], **options)
        self.assertEqual((end["matches"][0]["task_id"], end["next_page"]), (first, None))
        self.record(observation())
        with self.assertRaisesRegex(ValueError, "restart"):
            self.context(NAME, page=page["next_page"], **options)

    def test_exact_path_precedes_normalized_then_pair_then_recency(self):
        self.record(observation(env="test"))
        exact = self.record(observation(env="test"))
        self.record(observation(SOURCE.lower()))
        self.record(observation(SOURCE.replace("/", "\\")))
        result = self.ask(SOURCE, case_sensitive=False)
        self.assertEqual((result["task"]["task_id"], result["other_matches"]), (exact, 3))
        self.assertFalse(result["decisions"])
        self.assertIn("conditions_different", result["warnings"][0]["reasons"])

    def test_complete_basis_requires_measurement_not_source_version(self):
        path = self.root / "fixture"
        path.write_bytes(b"current")
        watch = self.root / "watch.json"
        spec = dict(kind="file", path="fixture", source=SOURCE, conditions="prod")
        watch.write_text(json.dumps(dict(workspace="lab", sources=[spec])), encoding="utf-8")
        winner = self.record(observation(), version="v1", complete=True)
        self.record(observation(env="test"))
        self.store = Store(self.store.path, watch=watch, create=False)
        for query in (SOURCE, NAME):
            with self.subTest(query=query):
                result = self.ask(query)
                self.assertEqual(result["task"]["task_id"], winner)
                self.assertEqual(result["decisions"][0]["action"], "use")

    def test_withdrawn_path_cannot_return_use_from_an_adjacent_source(self):
        other = "src/retired/Cost.ts"
        self.record(observation(), observation(other, key="retired"), withdrawal("retired"))
        self.assertTrue(self.ask(SOURCE)["decisions"])
        self.assertFalse(self.ask(other)["decisions"])

    def test_recent_warning_for_the_same_pair_is_not_hidden_by_older_use(self):
        self.record(observation())
        withdrawn = self.record(observation(), withdrawal("main"))
        for query in (SOURCE, NAME):
            result = self.ask(query)
            self.assertEqual((result["task"]["task_id"], result["other_matches"]), (withdrawn, 1))
            self.assertFalse(result["decisions"])
            self.assertTrue(result["warnings"])
        stale = self.record(observation())
        self.store.verify_source(stale, "main", expected_revision=3, conditions="prod",
                                 sha256=sha256(b"changed").hexdigest(), reason="Changed")
        for query in (SOURCE, NAME):
            result = self.ask(query)
            self.assertEqual((result["task"]["task_id"], result["other_matches"]), (stale, 2))
            self.assertFalse(result["decisions"])
            self.assertIn("stale", result["warnings"][0]["reasons"])
