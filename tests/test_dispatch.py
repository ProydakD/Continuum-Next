from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments.dispatch import worlds, score, ARMS
from experiments.pilot import request_body, run, SECOND_READER


class DispatchTests(unittest.TestCase):
    def test_schedule_and_oracle(self):
        cases = worlds() + worlds(90453)
        self.assertEqual(len(cases), 24)
        for arm in ARMS:
            self.assertEqual(Counter(t["order"].index(arm) for t in cases), {0: 8, 1: 8, 2: 8})
        for case in cases:
            entries = case["early"] + case["delta"]
            withdrawn = {e["target"] for e in entries if e["kind"] == "withdraw"}
            supported = set()
            disqualified = set()
            rates, fees = {}, {}
            for e in entries:
                if e["kind"] == "evidence" and e["id"] not in withdrawn:
                    (supported if e["stance"] == "supports" else disqualified).add(e["claim"])
                    if e["text"].startswith("rate="):
                        rate, fee = e["text"].split("; ")
                        rates[e["claim"]] = int(rate[5:])
                        fees[e["claim"]] = int(fee[4:])
            available = supported - disqualified
            for e in entries:
                if e["kind"] == "claim" and not set(e["requires"]) <= available:
                    available.discard(e["id"])
            hours = case["query"]["hours"]
            total = sum(v for k, v in rates.items() if k in available) * hours
            offers = sorted((fees[k], k) for k, v in rates.items()
                            if k in available and v * hours >= case["query"]["demand"])
            answer = {"total": total, "feasible": [key for fee, key in offers],
                      "selected": offers[0][1] if offers else "NONE"}
            self.assertTrue(score(answer, case["oracle"])["exact"])
            body = request_body({"initial": case["early"]}, True)
            self.assertFalse(body["store"])
            self.assertNotIn("oracle", body["input"])
            self.assertNotIn("hours", body["input"])

    def test_mutated_answers_fail(self):
        gold = {"total": 42, "feasible": ["A"], "selected": "A"}
        for change in ({"total": 41}, {"feasible": ["A", "A"]}, {"selected": "NONE"}):
            self.assertFalse(score(gold | change, gold)["exact"])
        with self.assertRaises(ValueError):
            score(gold | {"total": True}, gold)

    def test_second_reader_changes_only_model_and_effort(self):
        first = request_body({"test": 1}, False)
        second = request_body({"test": 1}, False, SECOND_READER)
        self.assertEqual(second, first | {"model": "gpt-6.2-sol", "reasoning": {"effort": "low"}})

    def test_offline_never_calls_api_and_preserves_existing_run(self):
        with patch("experiments.pilot.ask") as api, tempfile.TemporaryDirectory() as d:
            output = Path(d) / "offline"
            with patch("builtins.print"):
                self.assertEqual(run(output, False), 0)
            api.assert_not_called()
            self.assertEqual(json.loads((output / "summary.json").read_bytes())["transport_cases"], 12)
            with self.assertRaises(FileExistsError):
                run(output, False)
