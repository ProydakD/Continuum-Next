from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import check_registry, digest_rows, sha256, tree_hash
from .audit import check_selection, similarities


class CorpusChecks(unittest.TestCase):
    def setUp(self):
        self.row = {
            "case": "vi-001", "family": "vf-01", "split": "dev",
            "task_sha256": "a" * 64, "judge_sha256": "b" * 64,
        }

    def test_split_is_per_family(self):
        second = dict(self.row, case="vi-002")
        check_registry([self.row, second])
        with self.assertRaises(ValueError):
            check_registry([self.row, dict(second, split="final")])

    def test_public_registry_cannot_carry_additional_fields(self):
        with self.assertRaises(ValueError):
            check_registry([dict(self.row, reference="private")])

    def test_path_escape_and_duplicate_case(self):
        with self.assertRaises(ValueError):
            check_registry([dict(self.row, case="../private")])
        with self.assertRaises(ValueError):
            check_registry([self.row, dict(self.row, family="vf-02")])

    def test_hash_shape(self):
        with self.assertRaises(ValueError):
            check_registry([dict(self.row, task_sha256="a" * 63)])

    def test_manifest_tracks_bytes_and_nested_names(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            (root / "nested").mkdir()
            (root / "nested" / "test.js").write_bytes(b"a\r\n")
            (root / "entry.js").write_bytes(b"b")
            expected = digest_rows([("nested/test.js", sha256(b"a\r\n")), ("entry.js", sha256(b"b"))])
            self.assertEqual(tree_hash(root), expected)
            (root / "nested" / "test.js").write_bytes(b"a\n")
            self.assertNotEqual(tree_hash(root), expected)

    def test_renamed_symbols_screen(self):
        one = "const sum = (a, b) => a + b; // comment"
        two = "const add = (x, y) => x + y;"
        rows = {k: {"files": {"a.js": code}, "editable": ["a.js"]} for k, code in enumerate([one, two])}
        [pair] = list(similarities(rows))
        self.assertEqual(pair["masked"], 1)
        self.assertLess(pair["literal"], 1)

    def test_unavailable_source_is_not_an_independent_group(self):
        doc = {
            "summary": {
                "urls": 2, "unavailable": 1, "verified_repositories": 1,
                "screened_groups": 1, "retained": 1, "excluded_groups": 0,
                "excluded_repositories": 0, "counts_by_repository": {"retained": 1, "unavailable": 1},
            },
            "records": [
                {"source": "s-1", "family": "vf-01", "case": "vi-001", "reason": "retained"},
                {"source": "s-2", "family": None, "case": None, "reason": "unavailable"},
            ],
        }
        check_selection(doc, [self.row])
        doc["summary"]["screened_groups"] = 2
        with self.assertRaises(ValueError):
            check_selection(doc, [self.row])
