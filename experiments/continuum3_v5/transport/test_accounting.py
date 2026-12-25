"""Проверка смет и учёта на вымышленных usage; без ключей и API."""

from decimal import Decimal
import unittest

from .accounting import DEFAULT_RATES, estimate, price
from .pacing import HEADERS, delay, eligibility
from .protocol import MODELS, calibration
from .wire import project


DATE = DEFAULT_RATES["verified_utc"]


def fixture(role="primary", n=1000, out=60, **details):
    return dict(model=MODELS[role], transport="received", service_tier="default",
                usage=dict(input_tokens=n, output_tokens=out, input_tokens_details=details,
                           output_tokens_details={"reasoning_tokens": min(out, 40)}))


def quote(result, date=DATE):
    return price(result, result["model"], date)


class Accounting(unittest.TestCase):
    def test_write_and_read_have_no_double_charge(self):
        for role, expected in (("primary", "0.01004"), ("replication", "0.00251")):
            item = fixture(role, cached_tokens=100, cache_write_tokens=50,
                           cache_write_tokens_details={"ttl_30m_tokens": 20, "ttl_12h_tokens": 30})
            self.assertEqual(Decimal(quote(item)["usd"]), Decimal(expected))

    def test_boundary_and_long_context(self):
        for n, expected in ((272000, "2.1768"), (272001, "4.353216")):
            q = quote(fixture(n=n, out=20, cached_tokens=0, cache_write_tokens=0))
            self.assertEqual(Decimal(q["usd"]), Decimal(expected))

    def test_missing_cache_is_interval_not_manufactured_price(self):
        q = quote(fixture(n=100, out=0, cached_tokens=0))
        self.assertIsNone(q["usd"])
        self.assertEqual(q["reason"], "cache_write_tokens")
        self.assertEqual(Decimal(q["min_usd"]), Decimal("0.0008"))
        self.assertEqual(Decimal(q["max_usd"]), Decimal("0.002"))
        q = quote(fixture(n=100, out=0, cached_tokens=0, cache_write_tokens=80))
        self.assertEqual(q["reason"], "write_retention")
        self.assertEqual(Decimal(q["min_usd"]), Decimal("0.00096"))
        self.assertEqual(Decimal(q["max_usd"]), Decimal("0.00176"))

    def test_bad_usage_tier_or_date(self):
        self.assertEqual(quote(fixture(), "unverified")["reason"], "unverified_date")
        self.assertEqual(quote(dict(fixture(), service_tier=None))["reason"], "unknown_tier")
        self.assertEqual(quote(fixture(n=1, cached_tokens=3))["reason"], "inconsistent_usage")
        self.assertEqual(quote(dict(fixture(), usage=None))["reason"], "usage_missing")
        self.assertEqual(quote(fixture(cache_write_tokens=50, cache_write_tokens_details={
            "ttl_12h_tokens": 4, "ttl_30m_tokens": 6}))["reason"], "inconsistent_cache_write")
        self.assertEqual(quote(dict(fixture(), transport="unknown"))["reason"], "unconfirmed_charge")
        self.assertEqual(price(fixture(), MODELS["replication"], DATE)["reason"], "unknown_model")

    def test_estimate_has_no_budget_effect(self):
        item = fixture(n=100, out=20, cached_tokens=0, cache_write_tokens=0)
        scenario = dict(label="fixture", model=item["model"], usage=item["usage"], dispatches=12345)
        [sample] = estimate([scenario])
        self.assertEqual(Decimal(sample["estimate"]["usd"]), Decimal("19.752"))

    def test_provider_reset_and_headers(self):
        self.assertEqual(delay("1m2s100ms"), 62.1)
        self.assertIsNone(delay("unsupported"))
        gate = dict(observed=10, headers={"x-ratelimit-remaining-tokens": "10",
                                         "x-ratelimit-reset-tokens": "45s"}, last_tokens=8)
        self.assertEqual(eligibility(gate, 0, 10), (True, None))
        self.assertEqual(eligibility(gate, 1, 10), (False, 55))
        self.assertEqual(eligibility(gate, 1, 55), (True, None))
        row = calibration("III")["assignments"][0]
        headers = dict.fromkeys(HEADERS, "2")
        response = project(row, 503, b"{}", "req_fixture", {**headers, "private": "omit"})
        self.assertEqual(headers, response["rate_limits"])
        self.assertEqual(response["transport"], "unknown")
