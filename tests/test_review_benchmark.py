import unittest

from tools.benchmark_reviews import benchmark


class ReviewHistory(unittest.TestCase):
    def test_return_without_and_with_a_new_observation(self):
        report = benchmark([1, 2, 4], 1)
        for group, expected in (("receipts_only", (10, 1, "stale")), ("new_observations", (14, 5, "supported"))):
            rows = report[group]
            self.assertEqual([row["reviews"] for row in rows], [1, 2, 4])
            self.assertTrue(all(row["replay_equal"] for row in rows))
            self.assertEqual(tuple(rows[-1][field] for field in ("events", "observations", "state")), expected)
            self.assertEqual("publish" in rows[-1]["median_ms"], group == "new_observations")
        for sizes, repeats in (([0], 1), ([1, 1], 1), ([1], 0)):
            with self.assertRaises(ValueError):
                benchmark(sizes, repeats)
