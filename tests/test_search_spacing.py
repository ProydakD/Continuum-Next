import tempfile
import unittest
from pathlib import Path

from continuum_next import Store


class IdentifierSpacing(unittest.TestCase):
    def test_horizontal_spaces_only_expand_the_whole_semantic_name(self):
        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "search.sqlite")
            target = store.create_task("marketPrice", "widget", "next")["id"]
            store.create_task("marketPriceExtra", "widget", "next")
            for sep in (" ", "  ", "\t", "\u00a0", " \t ", "\n", "\r\n", " " * 128):
                with self.subTest(separator=sep):
                    query = "market" + sep + "price"
                    found = store.context(query, semantic=True)
                    expected = [] if "\n" in sep or len(query) > 128 else [target]
                    self.assertEqual([m["task_id"] for m in found["matches"]], expected)
                    self.assertEqual(found, store.context(query, semantic=True, full_scan=True))
                    self.assertFalse(store.context(query)["matches"])
