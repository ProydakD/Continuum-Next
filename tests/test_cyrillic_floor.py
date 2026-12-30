"""Порог векторного поиска на смешанных запросах без весов ONNX."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next import Store, embeddings
from test_search_embeddings import FixtureEncoder


class CyrillicFloor(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = root / "retrieval.json"
        self.store = Store(root / "test.db", actor="tester", encoder_dir=root)
        self.first = self.store.create_task("clinic", "urgent", "plan")["id"]
        self.second = self.store.create_task("whale", "mammal", "plan")["id"]
        self.model = FixtureEncoder("controlled")
        self.enterContext(patch.object(self.model, "similarity", return_value=0.50))

    def write_profile(self, **settings):
        spec = {"fingerprint": self.model.fingerprint, **settings}
        self.profile.write_text(json.dumps(spec), encoding="utf-8")

    def search(self, query, **options):
        options.update(semantic=True, require_match=True)
        indexed = self.store.context(query, **options)
        self.assertEqual(indexed, self.store.context(query, full_scan=True, **options))
        return indexed

    def test_default_explicit_and_single_floor_with_index_and_scan(self):
        mixed = ["OpenGL " + suffix for suffix in ("и", "ё", "і", "Ї", "є", "ґ", "Ў", "ә", "Љ", "ꙗ", "їжа")]
        # Знак тысячи и надстрочное титло относятся к кириллице, но не являются буквами.
        controls = ["OpenGL textures", "OpenGL i", "OpenGL 42🙂", "OpenGL ҂", "OpenGL \u0483"]
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            defaults = {q: self.search(q) for q in mixed + controls}
            self.write_profile(min_cosine=0.42, min_cosine_cyrillic=0.67)
            for query, default in defaults.items():
                with self.subTest(query=query, profile="two floors"):
                    explicit = self.search(query)
                    self.assertEqual(explicit["encoder"]["fingerprint"], self.model.fingerprint)
                    self.assertEqual(explicit["encoder"]["min_cosine"], 0.67 if query in mixed else 0.42)
                    expected = [] if query in mixed else [self.first, self.second]
                    self.assertCountEqual([row["task_id"] for row in explicit["matches"]], expected)
                    self.assertEqual(default, explicit)

            self.write_profile(min_cosine=0.47)
            for query in mixed + controls:
                with self.subTest(query=query, profile="one floor"):
                    single = self.search(query)
                    self.assertEqual(single["encoder"]["min_cosine"], 0.47)
                    self.assertCountEqual([row["task_id"] for row in single["matches"]], [self.first, self.second])

    def test_removing_single_floor_invalidates_page_when_default_threshold_changes(self):
        query = "OpenGL і"
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            self.write_profile(min_cosine=0.42)
            first = self.search(query, limit=1, page="first")
            page = first["next_page"]
            self.assertTrue(page)
            self.assertIsNone(self.search(query, page=page)["next_page"])
            # Даже при тех же совпадениях изменившийся минимум требует нового обхода.
            self.write_profile(min_cosine=0.47)
            with self.assertRaisesRegex(ValueError, "restart"):
                self.search(query, page=page)
            self.profile.unlink()
            with self.assertRaisesRegex(ValueError, "restart"):
                self.search(query, page=page)
            self.assertEqual(self.search(query, page="first")["matches"], [])

    def test_outdated_or_malformed_profile_is_rejected(self):
        with patch.object(embeddings, "load", return_value=self.model):
            self.store.rebuild_index()
            for spec in ({"fingerprint": "previous", "min_cosine": 0.42},
                         {"min_cosine_cyrillic": 0.67},
                         {"min_cosine": 0.42, "unknown": 0.67},
                         {"min_cosine": "0.42", "min_cosine_cyrillic": 0.67},
                         {"min_cosine": 0.42, "min_cosine_cyrillic": 1.0}):
                with self.subTest(spec=spec), self.assertRaisesRegex(embeddings.EncoderError, "retrieval.json"):
                    self.write_profile(**spec)
                    self.search("OpenGL Ї")

    def test_without_model_lexical_search_still_works(self):
        self.write_profile(min_cosine=0.42, min_cosine_cyrillic=0.67)
        with self.assertRaisesRegex(embeddings.EncoderError, "model.onnx"):
            self.search("clinic і")
        plain = self.store.context("clinic і", require_match=True)
        self.assertNotIn("encoder", plain)
        self.assertEqual([row["task_id"] for row in plain["matches"]], [self.first])
