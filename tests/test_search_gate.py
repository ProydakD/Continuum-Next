import tempfile
import unittest
from pathlib import Path

from continuum_next import Store
from tools.benchmark_search import _record
from tools.search_gate import summary


class PhraseSearchTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "phrases.sqlite", actor="search")

    def test_explicit_name_finds_stale_contract_before_generic_live_note(self):
        key, _ = _record(self.store, "py", "Схема", "Поле packet_count", changed=True)
        other, _ = _record(self.store, "js", "Изменился формат пакетов", "packetCounter")
        _record(self.store, "alien", "Изменился формат пакетов packetCount", "packet_count", "foreign")
        for token in ("packetCount", "packet_count", "packet-count"):
            args = dict(query=f"Изменился ли формат пакетов ({token})?", semantic=True,
                        limit=1, for_use=True, page="first", max_bytes=2048)
            result = self.store.context(**args)
            self.assertEqual(result, self.store.context(full_scan=True, **args))
            card, = result["matches"]
            self.assertEqual(card["task_id"], key)
            self.assertEqual(card["claims"][0]["action"], "recheck")
            self.assertNotIn("text", card["claims"][0])
            self.assertTrue(result["next_page"])
            self.assertEqual(self.store.context(**{**args, "page": result["next_page"]})
                             ["matches"][0]["task_id"], other)
            self.assertEqual(self.store.context(**args, task_id=other)["matches"][0]["task_id"], other)

    def test_compound_name_outranks_loose_words_with_or_without_question(self):
        target = self.store.create_task("errorCode", "API", "Next")["id"]
        for i in range(6):
            self.store.create_task(f"Report {i}", "error code", "Next")
        for text in ("error_code", "где error_code", "error-code", "errorCode"):
            options = dict(query=text, semantic=True, limit=1)
            indexed = self.store.context(**options)
            self.assertEqual(self.store.context(**options, full_scan=True), indexed)
            self.assertEqual(indexed["matches"][0]["task_id"], target)
        self.assertNotEqual(self.store.context("error_code")["matches"][0]["task_id"], target)
        exact = self.store.create_task("error_code", "API", "Next")["id"]
        self.assertEqual(self.store.context("error_code", semantic=True)["matches"][0]["task_id"], exact)

    def test_only_whole_unambiguous_names_expand(self):
        key, _ = _record(self.store, "ui", "JavaScript", "HTTPRetryDelay")
        query = "Актуален ли http_retry_delay?"
        self.assertEqual(self.store.context(query, semantic=True)["matches"][0]["task_id"], key)
        self.assertFalse(self.store.context(query)["matches"])
        _record(self.store, "label", "Компонент", "carpet apiX idGenerator")
        for phrase in ("Нужен car pet?", "Где API_X?", "есть ID?", "HTTPRetryDelayMs?"):
            self.assertFalse(self.store.context(phrase, semantic=True)["matches"], phrase)

    def test_warning_loss_and_negative_queries_are_not_hits(self):
        sample = dict(expected=True, rank=7, warning=True, action5=None, complete5=False,
                      empty=False, pages=2, first_ms=1, scan_ms=2, all_ms=3, first_bytes=100, all_bytes=200)
        result = summary({"miss": sample, "unrelated": dict(sample, expected=False, warning=False, rank=None)})
        self.assertEqual(result["queries"], 1)
        self.assertEqual(result["hits_at_5"], 0)
        self.assertEqual(result["hits_all"], 1)
        self.assertEqual(result["missing_warnings5"], ["miss"])
        self.assertEqual(result["false_positive"], 1)
