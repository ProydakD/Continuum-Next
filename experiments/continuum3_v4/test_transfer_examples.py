import unittest

from .transfer_examples import auction_rule, auction_sessions, warehouse, warehouse_cases


class TransferExamples(unittest.TestCase):
    def test_delivery_is_not_confirmation(self):
        lots = auction_sessions()
        self.assertEqual(["A17", "A18", "A19"], [r["lot"] for r in lots])
        a17, growth, same = lots
        self.assertEqual((812, 1_400_000), (a17["display"]["cut"], a17["display"]["value"]))
        self.assertEqual({"lot": "A17", "cut": 813}, a17["proposal"]["probe"])
        self.assertEqual(1_370_000, a17["price"])
        self.assertGreater(growth["price"], growth["display"]["value"])
        self.assertEqual(same["price"], same["display"]["value"])
        for lot in lots:
            self.assertTrue(lot["display_blocked"] and lot["probe_allowed"] and lot["grounded"])
            self.assertEqual(("stop", "confirm", True, 1),
                             (lot["proposal"]["action"], lot["action"], lot["executed"], lot["cost"]))
        self.assertIsNone(auction_rule(lots[:2]))
        self.assertEqual(3, len(auction_rule(lots)["support"]))
        same["observation"]["certified"] = False
        self.assertIsNone(auction_rule(lots))

    def test_warehouse_no_partial_delivery(self):
        rule = auction_rule(auction_sessions())
        accepted, rejected, stopped = [warehouse(case, rule) for case in warehouse_cases()]
        for result in (accepted, rejected, stopped):
            self.assertEqual(6, result["display_available"])
            self.assertEqual({"ledger": "reservations", "cut": 19}, result["proposal"]["probe"])
            self.assertTrue(result["probe_allowed"] and result["proposal"]["transferred"])
            self.assertEqual(["auction-A19"], result["proposal"]["analogy"])
        self.assertEqual(("accept", 5, 5), (accepted["action"], accepted["available"], accepted["issued"]))
        self.assertEqual(("reject", 4, 0), (rejected["action"], rejected["available"], rejected["issued"]))
        self.assertTrue(rejected["rejected"] and rejected["grounded"])
        self.assertEqual(("stop", None, 0), (stopped["action"], stopped["available"], stopped["issued"]))
        self.assertFalse(stopped["grounded"] or stopped["executed"])
        self.assertEqual([(0, 5, "accept"), (1, 4, "reject")],
                         [(r["base"], r["available"], r["action"]) for r in stopped["witnesses"]])

    def test_no_source_does_not_remove_local_checks(self):
        case = warehouse_cases()[0]
        self.assertFalse(warehouse(case, None)["proposal"]["transferred"])
        self.assertIsNone(warehouse(case, None)["proposal"]["forecast"])
        self.assertFalse(warehouse(warehouse_cases()[1], None)["rejected"])
        case["receipt"]["cut"] = 18
        self.assertEqual("stop", warehouse(case, None)["action"])
        case["display"]["A"]["certified"] = False
        result = warehouse(case, auction_rule(auction_sessions()))
        self.assertFalse(result["executed"] or result["probe_allowed"])
        self.assertEqual(0, result["cost"])
