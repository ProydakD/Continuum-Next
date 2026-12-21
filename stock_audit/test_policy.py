"""Проверки правил складской сверки второй редакции."""
import unittest
from datetime import timedelta
from itertools import permutations

from policy import balances, differences, quantities
from records import Count, Difference, Event
from stock_audit import instant


CUTOFF = instant("2026-12-01T10:00:00Z")


class BalancesTests(unittest.TestCase):
    def test_offset_at_inclusive_boundary(self):
        on_time = Event("East", "a", "BOOK", instant("2026-12-01T14:00:00+04:00"), 6)
        same = on_time._replace(occurred_at=instant("2026-12-01T03:00:00-07:00"))
        late = Event("East", "b", "BOOK", instant("2026-12-01T03:00:00.000001-07:00"), 5)
        self.assertEqual(balances(iter([late, on_time, same]), CUTOFF), {("East", "BOOK"): 6})

    def test_ignore_late_conflicts_before_deduplication(self):
        current = Event("East", "a", "BOOK", CUTOFF, 3)
        late = current._replace(occurred_at=CUTOFF + timedelta(seconds=1), delta=2)
        for events in ((late, current), (current, late)):
            with self.subTest(events=events):
                self.assertEqual(balances(iter(events), CUTOFF), {("East", "BOOK"): 3})

    def test_warehouse_scoped_ids_signed_totals_and_exact_case(self):
        events = [
            Event("East", "a", "PEN", CUTOFF, 3),
            Event("east", "a", "PEN", CUTOFF, 4),
            Event("East", "b", "PEN", CUTOFF, -3),
            Event("East", "c", "pen", CUTOFF, -1),
        ]
        self.assertEqual(balances(iter(events), CUTOFF), {
            ("East", "PEN"): 0, ("east", "PEN"): 4, ("East", "pen"): -1,
        })

    def test_conflicting_event_details(self):
        event = Event("West", "a", "BOOK", CUTOFF, 3)
        for other in (
            event._replace(sku="MAP"),
            event._replace(delta=2),
            event._replace(occurred_at=CUTOFF - timedelta(microseconds=1)),
        ):
            with self.subTest(other=other), self.assertRaises(ValueError):
                balances(iter([event, other]), CUTOFF)


class QuantitiesTests(unittest.TestCase):
    def test_latest_zero_and_identical_repeats_per_position(self):
        counts = [
            Count("East", "PEN", 3, 0),
            Count("East", "PEN", 1, 8),
            Count("East", "PEN", 2, 1),
            Count("East", "pen", 3, 2),
            Count("east", "PEN", 3, 5),
            Count("east", "PEN", 3, 5),
        ]
        expected = {("East", "PEN"): 0, ("East", "pen"): 2, ("east", "PEN"): 5}
        self.assertEqual(quantities(iter(counts)), expected)
        self.assertEqual(quantities(reversed(counts)), expected)

    def test_tie_in_obsolete_revision_is_always_invalid(self):
        counts = [Count("East", "A", 1, 0), Count("East", "A", 1, 3), Count("East", "A", 2, 4)]
        for order in permutations(counts):
            with self.subTest(order=order), self.assertRaises(ValueError):
                quantities(iter(order))

    def test_tie_in_latest_revision(self):
        with self.assertRaises(ValueError):
            quantities(iter([Count("East", "B", 2, 4), Count("East", "B", 2, 5)]))


class DifferencesTests(unittest.TestCase):
    def test_missing_is_not_zero(self):
        expected = {("West", "A"): 0, ("East", "B"): 0}
        counted = {("East", "B"): 0, ("East", "A"): 0}
        self.assertEqual(differences(expected, counted), [
            Difference("East", "A", None, 0, None, "unexpected"),
            Difference("East", "B", 0, 0, 0, "ok"),
            Difference("West", "A", 0, None, None, "uncounted"),
        ])

    def test_variance_is_counted_minus_expected(self):
        expected = {("West", "B"): 3, ("West", "A"): 9}
        counted = {("West", "B"): 5, ("West", "A"): 6}
        self.assertEqual(differences(expected, counted), [
            Difference("West", "A", 9, 6, -3, "shortage"),
            Difference("West", "B", 3, 5, 2, "surplus"),
        ])

    def test_empty_inventories(self):
        self.assertEqual(balances(iter([]), CUTOFF), {})
        self.assertEqual(quantities(iter([])), {})
        self.assertEqual(differences({}, {}), [])


if __name__ == "__main__":
    unittest.main()
