import unittest

from tools.benchmark_search import rank_metrics, source_rank


class RankingMetrics(unittest.TestCase):
    def test_denominator_includes_misses(self):
        result = rank_metrics({"first": 1, "second": 2, "fifth": 5, "absent": None})
        self.assertEqual(result["hit_at_1"], 0.25)
        self.assertEqual(result["hit_at_5"], 0.75)
        self.assertEqual(result["mrr_at_5"], 0.425)
        with self.assertRaises(ValueError):
            rank_metrics({})

    def test_application_requires_active_support_from_the_expected_source(self):
        def card(action, active=True, stance="supports"):
            evidence = [{"source": "other", "active": True, "stance": "supports"},
                        {"source": "expected", "active": active, "stance": stance}]
            return {"claims": [{"action": action, "evidence": evidence}]}

        cards = [card("recheck"), card("use", active=False), card("use", stance="contradicts")]
        self.assertEqual(source_rank(cards, "expected"), 1)
        self.assertIsNone(source_rank(cards, "expected", for_use=True))
        self.assertEqual(source_rank([*cards, card("use")], "expected", for_use=True), 4)
