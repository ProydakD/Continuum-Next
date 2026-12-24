"""Нулевой сетевой расход. Тарифы, уникальность и недопустимые состояния."""
from pathlib import Path
import tempfile
import unittest

from experiments.cn_costs import charge, index, usage


class ObservedCosts(unittest.TestCase):
    def test_nonoverlapping_cache_and_output(self):
        rates = dict(input=1, output=5, cached=0.1, write=1.5)
        row = dict(tokens_in=100, tokens_out=7, cached=20, cache_write=10, usd=0.000122)
        self.assertAlmostEqual(charge(row, rates), 0.000122)
        for override in (dict(cached=91), dict(usd=0.0), dict(tokens_out=True), dict(tokens_in=-1)):
            with self.subTest(override), self.assertRaises(ValueError):
                charge(dict(row, **override), rates)

    def test_local_encoder_does_not_increment_api_requests(self):
        row = dict(api_status="ok", trial_status="error", tokens_in=12, tokens_out=3, cached=0,
                   cache_write=0, usd=0.0001, wait_ms=5, encoder_tokens=8, encoder_calls=2)
        cost = usage([row])
        self.assertEqual((cost["api_calls"], cost["slots"], cost["tokens_all"]), (1, 3, 23))
        self.assertEqual(cost["transport_status"], {"ok": 1})
        self.assertEqual(cost["measurement_status"], {"error": 1})

    def test_double_counted_assignments_and_duplicate_fields_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            rows = Path(work) / "costs.jsonl"
            for bad in (b'{"id":1}' + b'\n' + b'{"id":1}', b'{"id":1,"id":2}'):
                rows.write_bytes(bad)
                with self.assertRaises(ValueError):
                    index(rows, "id")
