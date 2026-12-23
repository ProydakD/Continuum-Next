import unittest

from continuum_next.recheck import _bundle


class BundleCases(unittest.TestCase):
    def test_interchangeable_checks_keep_the_smallest_id(self):
        groups = [frozenset(f"{key}-{i}" for i in range(8)) for key in "abcdef"]
        cases = [[group] for group in groups] * 3 + [groups[:2], groups[1:4], [frozenset()]]
        result = _bundle(cases, 4)
        self.assertEqual(result["check_ids"], ["a-0", "b-0", "c-0", "d-0"])
        self.assertEqual((result["would_clear"], result["manual"]), (14, 1))
