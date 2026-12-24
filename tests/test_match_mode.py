import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store, embeddings, search_index
from test_search_embeddings import FixtureEncoder


class MatchMode(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = Store(self.root / "match.sqlite", actor="search")

    def both(self, query=None, **options):
        result = self.store.context(query, require_match=True, **options)
        self.assertEqual(result, self.store.context(query, require_match=True, full_scan=True, **options))
        if result["matches"]:
            self.assertEqual(result["match_status"], "matched")
        else:
            self.assertEqual(result["match_status"], "insufficient")
            self.assertTrue(result["match_reason"].strip())
            self.assertEqual(result["omitted_tasks"], 0)
            self.assertIsNone(result.get("next_page"))
        return result

    def test_only_meaningful_concepts_count_and_aliases_do_not_vote_twice(self):
        task = self.store.create_task("Авторизация в системе", "База", "Отчёт")["id"]
        for query in ("в", "и для", "of the", "при входе на склад", "login вход dashboard", "login login dashboard",
                      "login database report server timeout", "ошибка 🚀 в коде"):
            with self.subTest(query=query):
                self.assertEqual(self.both(query, semantic=True)["matches"], [])
        for query in ("авторизацией", "login", "вход база", "db", "login database отчёт server timeout"):
            with self.subTest(query=query):
                self.assertEqual(self.both(query, semantic=True)["matches"][0]["task_id"], task)
        for query in ("accessGate", "access_gate", "ag", "site.entry"):
            with self.subTest(query=query):
                self.assertEqual(self.both(query, semantic=[[query, "авторизация"]])["matches"][0]["task_id"], task)
        self.assertFalse(self.both("site.entry", semantic=True)["matches"])
        # auth уже расширяется в эту же группу: неоднозначный синоним не голосует.
        self.assertFalse(self.both("site.auth", semantic=[["site.auth", "авторизация"]])["matches"])

    def test_whole_name_can_be_the_only_hit_but_a_qualifier_is_not_enough(self):
        target = self.store.create_task("AuditEngine.readSummary", "Сверка", "Печать")["id"]
        self.store.create_task("AuditEngine", "summary", "queue")
        for query in ("где read_summary", "read summary", "readSummary", "readsummary",
                      "unexpected error readSummary yesterday",
                      "AuditEngine.read_summary", target):
            with self.subTest(query=query):
                cards = self.both(query, semantic=True)["matches"]
                self.assertEqual([card["task_id"] for card in cards], [target])
        self.assertFalse(self.both("AuditEngine.writeSummary", semantic=True)["matches"])

    def test_directory_and_extension_do_not_replace_the_filename(self):
        self.store.create_task("docs/shared/Параметры.json", "archive/shared/flags.json", "Выпуск")
        for query in ("docs/shared/empty.json", "docs/shared/the.json", ".json", "docs\\shared\\new.json",
                      "docs/shared/the", "docs/shared/.json"):
            with self.subTest(query=query):
                self.assertTrue(self.store.context(query)["matches"])
                self.assertFalse(self.both(query, semantic=True, page="first")["matches"])
        self.assertTrue(self.both("docs/shared/Параметры.json")["matches"])
        dotfile = self.store.create_task("vendor/.gitignore", "rules", "archive")["id"]
        self.store.create_task("vendor/sample.gitignore", "rules", "archive")
        cards = self.both("vendor/.gitignore")["matches"]
        self.assertEqual([card["task_id"] for card in cards], [dotfile])

    def test_filter_precedes_limit_pages_and_snapshot_loads(self):
        strong = [self.store.create_task("winter frost", "temperature", str(i), version="v1")["id"]
                  for i in range(2)]
        for i in range(8):
            self.store.create_task("winter", "rain", str(i), version="v2")
        args = dict(query="winter frost", version="v2", limit=1, page="first")
        self.assertNotIn(self.store.context(**args)["matches"][0]["task_id"], strong)
        with patch.object(search_index, "_snapshot", wraps=search_index._snapshot) as snapshots:
            page = self.both(**args)
            self.assertEqual(snapshots.call_count, 1)
        self.assertEqual(page["matches"][0]["task_id"], strong[1])
        self.assertEqual(page["omitted_tasks"], 1)
        self.assertTrue(page["next_page"])
        end = self.both(**(args | dict(limit=5, page=page["next_page"])))
        self.assertEqual([card["task_id"] for card in end["matches"]], [strong[0]])
        self.assertEqual(end["omitted_tasks"], 0)
        self.assertIsNone(end["next_page"])

    def test_spaces_do_not_truncate_a_path_and_a_suffix_alone_is_not_content(self):
        target = self.store.create_task("app/My Documents/record 17.json", "backup", "plan")["id"]
        self.store.create_task("app/My Documents/record 18.json", "archive", "plan")
        for path in ("app/My Alternative/name.exe", "app/My Documents/ghost.cs",
                     "app\\My Documents\\record 16.json", "json"):
            with self.subTest(path=path):
                self.assertTrue(self.store.context(path)["matches"])
                self.assertFalse(self.both(path, semantic=True)["matches"])
        cards = self.both("app/My Documents/record 17.json")["matches"]
        self.assertEqual([card["task_id"] for card in cards], [target])
        mention = self.store.create_task("JSON format", "schema.json", "plan")["id"]
        cards = self.both("json", semantic=True, limit=1)
        self.assertEqual([card["task_id"] for card in cards["matches"]], [mention])
        self.assertEqual(cards["omitted_tasks"], 0)

    def test_focus_and_links_without_text_bypass_filter_only_for_addressed_tasks(self):
        first = self.store.create_task("Сосед", "Камень", "Готово")["id"]
        task = self.store.create_task("Мост", "Переправа", "План", related=[first])["id"]
        last = self.store.create_task("Сад", "Река", "План", related=[task])["id"]
        self.store.create_task("Мост", "Набережная", "План")
        cards = self.both(task_id=task)["matches"]
        self.assertEqual([card["task_id"] for card in cards], [task, last, first])
        self.assertEqual([card["relation"] for card in cards], ["focus", "linked", "linked"])
        with self.assertRaisesRegex(ValueError, "task_id"):
            self.store.context(require_match=True)

    def test_encoder_keeps_vector_hits_and_filters_weak_lexical_hits(self):
        self.store = Store(self.store.path, encoder_dir=self.root)
        target = self.store.create_task("clinic", "urgent", "plan")["id"]
        self.store.create_task("whale", "winter", "plan")
        lexical = self.store.create_task("WHALE", "blue", "plan")["id"]
        with patch.object(embeddings, "load", return_value=FixtureEncoder("match")):
            self.store.rebuild_index()
            page = self.both("doctor winter", semantic=True)
            card, = page["matches"]
            self.assertEqual((card["task_id"], card["similarity"]), (target, 1.0))
            self.assertGreaterEqual(card["similarity"], page["encoder"]["min_cosine"])
            cards = self.both("whale", semantic=True)["matches"]
            self.assertIn(lexical, [card["task_id"] for card in cards if "similarity" not in card])

    def test_invalid_limit_rejected_before_it_affects_snapshot_cache(self):
        self.store.create_task("index", "ready", "plan")
        for limit in ("1", [], 1.5, True):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "limit"):
                self.store.context("index", limit=limit)
