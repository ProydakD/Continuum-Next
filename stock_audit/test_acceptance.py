"""Приёмочный набор, зафиксированный до передачи задания исполнителям."""
from datetime import datetime, timedelta, timezone
import unittest

from policy import balances, differences, quantities
from records import Count, Difference, Event


AT = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
BEFORE = AT - timedelta(seconds=1)
AFTER = AT + timedelta(microseconds=1)
EAST = ("East", "A")
WEST = ("West", "A")


def event(site="East", key="1", sku="A", when=BEFORE, qty=4):
    return Event(site, key, sku, when, qty)


class Movements(unittest.TestCase):
    def test_scoped_id(self):
        self.assertEqual(balances(iter([event(), event("West")]), AT), {EAST: 4, WEST: 4})

    def test_absolute_boundary(self):
        offset = AT.astimezone(timezone(timedelta(hours=4)))
        self.assertEqual(balances([event(when=offset), event(when=AT), event(key="3", when=AFTER)], AT),
                         {EAST: 4})

    def test_filter_precedes_duplicate_detection(self):
        self.assertEqual(balances([event(when=AFTER, qty=11), event()], AT), {EAST: 4})

    def test_repeated_delivery(self):
        self.assertEqual(balances([event(), event(), event(key="2")], AT), {EAST: 8})

    def test_conflicting_product(self):
        with self.assertRaises(ValueError):
            balances([event(), event(sku="B")], AT)

    def test_conflicting_quantity(self):
        with self.assertRaises(ValueError):
            balances([event(), event(qty=-1)], AT)

    def test_conflicting_instant(self):
        with self.assertRaises(ValueError):
            balances([event(), event(when=AT)], AT)

    def test_signed_balance_and_zero(self):
        self.assertEqual(balances([event(), event(key="2", qty=-4), event("West", key="3", qty=-2)], AT),
                         {EAST: 0, WEST: -2})


class Recounts(unittest.TestCase):
    def test_replace_not_sum(self):
        self.assertEqual(quantities(iter([Count(*EAST, 1, 2), Count(*EAST, 3, 5)])), {EAST: 5})

    def test_numeric_highest_independent_of_order(self):
        self.assertEqual(quantities([Count(*EAST, 10, 4), Count(*EAST, 9, 6)]), {EAST: 4})

    def test_zero_is_a_measurement(self):
        self.assertEqual(quantities([Count(*EAST, 1, 10), Count(*EAST, 2, 0)]), {EAST: 0})

    def test_identical_retransmission(self):
        self.assertEqual(quantities([Count(*EAST, 2, 4)] * 3), {EAST: 4})

    def test_latest_conflict(self):
        with self.assertRaises(ValueError):
            quantities([Count(*EAST, 1, 4), Count(*EAST, 1, 8)])

    def test_obsolete_conflict(self):
        with self.assertRaises(ValueError):
            quantities([Count(*EAST, 1, 2), Count(*EAST, 2, 0), Count(*EAST, 1, 3)])

    def test_separate_scopes(self):
        counts = [Count(*WEST, 1, 3), Count(*EAST, 1, 6), Count("East", "a", 1, 7)]
        self.assertEqual(quantities(counts), {WEST: 3, EAST: 6, ("East", "a"): 7})

    def test_empty(self):
        self.assertEqual(quantities(iter([])), {})


class Comparison(unittest.TestCase):
    def test_both_one_sided(self):
        self.assertEqual(differences({WEST: 7}, {EAST: 2}),
                         [Difference(*EAST, None, 2, None, "unexpected"),
                          Difference(*WEST, 7, None, None, "uncounted")])

    def test_zero_missing(self):
        self.assertEqual(differences({EAST: 0}, {WEST: 0}),
                         [Difference(*EAST, 0, None, None, "uncounted"),
                          Difference(*WEST, None, 0, None, "unexpected")])

    def test_equal_zero(self):
        self.assertEqual(differences({EAST: 0}, {EAST: 0}), [Difference(*EAST, 0, 0, 0, "ok")])

    def test_shortage(self):
        self.assertEqual(differences({EAST: 8}, {EAST: 7}), [Difference(*EAST, 8, 7, -1, "shortage")])

    def test_surplus(self):
        self.assertEqual(differences({EAST: 4}, {EAST: 5}), [Difference(*EAST, 4, 5, 1, "surplus")])

    def test_negative_book_balance(self):
        self.assertEqual(differences({EAST: -4}, {EAST: 0}), [Difference(*EAST, -4, 0, 4, "surplus")])

    def test_stable_order_and_type(self):
        keys = [("a", "Z"), ("Z", "z"), ("Z", "Z"), ("Z", "A")]
        rows = differences(dict.fromkeys(keys, 1), dict.fromkeys(reversed(keys), 1))
        self.assertIsInstance(rows, list)
        self.assertTrue(all(isinstance(row, Difference) for row in rows))
        self.assertEqual([(r.warehouse, r.sku) for r in rows], sorted(keys))

    def test_empty(self):
        self.assertEqual(differences({}, {}), [])
