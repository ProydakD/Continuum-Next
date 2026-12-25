import unittest
from copy import deepcopy
from itertools import product

from . import certify, certify_many, verify_rules
from .composition import possibilities, validate_table


def pair():
    history = [{"id": f"h{i}", "scope": "s", "version": "v", "active": True,
                "input": f"x{i % 5}", "value": int(bit)} for i, bit in enumerate("1011001100001")]
    for item in history[5:]:
        item["version"] = "old"
    first = {"domain": "test", "scope": "s", "version": "v", "history": history,
             "table": [[0, 1], [1, 0]], "probes": ["L", "R"], "inputs": [f"x{i}" for i in range(5)]}
    second = deepcopy(first)
    second["history"][2]["value"] = 0
    return {"case": "isolation", "project": "test", "visible": {"mirrors": [first, second]},
            "private": {"block": "test", "family": "B", "origin": "base", "variant": "grid",
                        "component": 2, "position": 2, "order": 1}}


class CompositionTests(unittest.TestCase):
    def test_derivation_audit(self):
        proof = certify("III", pair())
        rows = [{"project": "test", "case": "isolation", "world": f"m{i}",
                 "rule": {"probe": name, "supports": ["h0", "h1", "h2", "h3", "h4"]}}
                for i, name in enumerate(["R", "L"])]
        self.assertEqual(verify_rules([proof], reversed(rows)),
                         {"pairs": 1, "rules": 2, "refusals": 0})
        for invalid in (rows[:1], rows + rows, [dict(rows[0], rule=None), rows[1]],
                        [dict(rows[0], world="m2"), rows[1]]):
            with self.assertRaises(ValueError):
                verify_rules([proof], invalid)
        rows[0]["rule"]["supports"].reverse()
        with self.assertRaises(ValueError):
            verify_rules([proof], rows)

    def test_supports_and_exclusion(self):
        row = pair()
        result = certify("III", row)
        self.assertEqual([m["probe"] for m in result["mirrors"]], ["R", "L"])
        for mirror in result["mirrors"]:
            self.assertEqual(mirror["supports"], ["h0", "h1", "h2", "h3", "h4"])
            self.assertTrue(all(v == ["L", "R"] for v in mirror["without"].values()))
            self.assertTrue(all(v == ["L", "R"] for v in mirror["alone"].values()))
        with self.assertRaises(ValueError):
            certify_many("III", [row])

    def test_missing_support_requires_refusal(self):
        row = pair()
        row["private"].update(family="C", variant="refuse")
        for view in row["visible"]["mirrors"]:
            view["history"][3]["active"] = False
        proof = certify("III", row)
        for mirror in proof["mirrors"]:
            self.assertIsNone(mirror["probe"])
            self.assertEqual(mirror["missing"], ["x3"])
        rules = [dict(project="test", case="isolation", world=f"m{i}", rule=None) for i in [0, 1]]
        self.assertEqual(verify_rules([proof], rules), {"pairs": 1, "rules": 0, "refusals": 2})
        rules[1]["rule"] = {"probe": "L", "supports": ["h2"]}
        with self.assertRaises(ValueError):
            verify_rules([proof], rules)

    def test_no_side_channel_in_mirrors(self):
        for invalidate in (
            lambda v: v.update(domain="other"),
            lambda v: v["history"][2].update(version="old"),
            lambda v: v["history"][5].update(value=1),
            lambda v: v["history"][8].update(version="v"),
            lambda v: v["probes"].reverse(),
        ):
            row = pair()
            invalidate(row["visible"]["mirrors"][1])
            with self.assertRaises(ValueError):
                certify("III", row)
        row = pair()
        row["private"]["order"] = 0
        with self.assertRaises(ValueError):
            certify("III", row)

    def test_open_xor_mirrors(self):
        table = [[0, 1], [1, 0]]
        for sample, answer in (("10110", 1), ("10010", 0)):
            digits = list(map(int, sample))
            self.assertEqual(possibilities(table, digits), [answer])
            for index in range(5):
                digits_without_one = digits.copy()
                digits_without_one[index] = None
                self.assertEqual(possibilities(table, digits_without_one), [0, 1])

    def test_nonassociative_against_exhaustive_enumeration(self):
        # (a − b) − c mod 3, не a − (b − c).
        table = [[0, 2, 1], [1, 0, 2], [2, 1, 0]]
        validate_table(table, 3)
        for masked in product([None, 0, 1, 2], repeat=3):
            expected = {(a - b - c) % 3 for a, b, c in product(range(3), repeat=3)
                        if all(x is None or x == y for x, y in zip(masked, [a, b, c]))}
            self.assertEqual(possibilities(table, list(masked)), sorted(expected))

    def test_invalid_operation(self):
        for table in ([[0, 1], [0, 1]], [[False, 1], [1, 0]], [[0, 1], [1]]):
            with self.assertRaises(ValueError):
                validate_table(table, 2)
