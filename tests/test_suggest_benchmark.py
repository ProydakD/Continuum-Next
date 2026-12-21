import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from tools.benchmark_suggestions import run, score


class SuggestionMeasures(unittest.TestCase):
    def test_scoring_separates_omissions_errors_and_extra_rows(self):
        case = {"manual": [[0, "test", ["a"]], [1, "dependency", ["b"]]], "duplicates": [2]}
        labels = [[0, "attempt", ["b"]], [2, "test", ["a"]], [3, "test", ["c"]]]
        self.assertEqual(score(case, labels), {"missed_bases": 1, "wrong_types": 1, "false_links": 1,
                                                "missing_links": 1, "duplicates": 1, "extra": 1})

    def test_correction_reruns_on_rebound_signals_without_publication(self):
        offline = run()
        self.assertIsNone(offline["correction_seconds"])
        self.assertEqual(offline["published"], 0)
        bindings = '{"0":"rows"}'
        answers = [""] * (offline["cases"] - 1) + ["e", bindings]
        with patch("builtins.input", side_effect=answers), redirect_stderr(StringIO()):
            edited = run(reviewer="agent")
        self.assertEqual(edited["errors"], offline["errors"])
        self.assertEqual(edited["corrected_exact"], edited["cases"])
        self.assertEqual(edited["published"], 0)
        self.assertEqual(edited["trials"][-1]["bindings"], {"0": "rows"})
        self.assertIn("переименовали", edited["trials"][-1]["warnings"][0][1])
        self.assertEqual(edited["trials"][-1]["final_labels"][1], [1, "dependency", ["rows"]])
