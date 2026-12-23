import unittest

from continuum_next.context import _closure


class GroupBudget(unittest.TestCase):
    def test_budget_counts_shared_prerequisites_and_alternatives_once(self):
        rows = {"one": {"requires": ["base"]}, "two": {"requires": ["base"]}, "base": {"requires": []}}
        alternatives = {"one": {"two"}, "two": {"one"}, "base": set()}
        sizes = {"one": 5, "two": 3, "base": 7}
        seen = {"base"}
        self.assertIsNone(_closure("one", rows, alternatives, seen, sizes, 7))
        self.assertEqual(seen, {"base"})
        self.assertEqual(_closure("one", rows, alternatives, seen, sizes, 8), ({"one", "two"}, 0))
        self.assertEqual(_closure("one", rows, alternatives, set(), sizes, 16), (set(rows), 1))

    def test_over_budget_stops_before_reading_descendants(self):
        rows = {"one": {"requires": ["two"]}}
        # Вторая строка не помещается: список её зависимостей не должен понадобиться.
        self.assertIsNone(_closure("one", rows, {"one": set()}, set(), {"one": 3, "two": 5}, 7))
