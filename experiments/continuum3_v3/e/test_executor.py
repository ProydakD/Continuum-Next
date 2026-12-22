"""Контрпримеры E; никакой пользовательской базы или сетевых запросов."""
from copy import deepcopy
from json import dumps, loads
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .executor import Recheck, evaluate, execute, refund_plan
from ..m.adapter import Graph


class LanguageTests(unittest.TestCase):
    def test_rounding_and_conversion(self):
        for n, d, expected in ((4, 3, 1), (5, 3, 2), (5, 2, 3), (-5, 2, -3), (2**80 + 1, 2, 2**79 + 1)):
            self.assertEqual(evaluate(["round_half_up", n, d], {}, {}), expected)
        converted = evaluate(["parse_int", ["format_int", 987]], {}, {})
        self.assertIs(type(converted), int)
        self.assertEqual(converted, 987)
        for invalid in ("01", "+1", "-0", " 1", "2.0", "١", "", "2\n"):
            with self.assertRaisesRegex(Recheck, "invalid_decimal"):
                evaluate(["parse_int", ["arg", "x"]], {"x": invalid}, {"x": "str"})

    def test_composition_and_exception(self):
        quantity = ["arg", "n"]
        apply_rebate = ["and", ["gt", quantity, 0], ["not", ["arg", "exempt"]]]
        rounded = ["round_half_up", ["mul", quantity, 5], 2]
        expr = ["add", 10, ["max", 0, ["sub", rounded, ["if", apply_rebate, 4, 0]]]]
        for n, exempt, expected in ((0, False, 10), (1, False, 10), (3, False, 14), (3, True, 18)):
            args = {"n": n, "exempt": exempt}
            self.assertEqual(evaluate(expr, args, {"n": "int", "exempt": "bool"}), expected)
        self.assertEqual(evaluate(["if", False, ["round_half_up", 1, 0], 8], {}, {}), 8)
        with self.assertRaisesRegex(Recheck, "type_mismatch"):
            evaluate(["if", True, 8, ["not", True]], {}, {})

    def test_type_arity_names_and_no_text_execution(self):
        for expr, reason in (
            (["eq", True, 1], "type_mismatch"), (["add", True, 1], "type_mismatch"),
            (["max", 2], "wrong_arity"), (["and", True, 0], "type_mismatch"),
            (["round_half_up", 1, 0], "invalid_divisor"), (["round_half_up", 1, -1], "invalid_divisor"),
            (["format_int", -1], "negative_decimal"), (["arg", "a"], "missing_argument"),
            (["if", True, 1, ["exec", 5]], "unknown_operation"), ("1+1", "invalid_node"),
            (["mul", 2**128, 2**128], "integer_limit"),
        ):
            with self.subTest(expr=expr), self.assertRaisesRegex(Recheck, reason):
                evaluate(expr, {}, {})
        for arg in (1.0, False, None, "1"):
            with self.assertRaises(Recheck):
                evaluate(["arg", "a"], {"a": arg}, {"a": "int"})
        with self.assertRaisesRegex(Recheck, "extra_argument"):
            evaluate(1, {"b": 1}, {})
        self.assertIs(evaluate(["eq", 3, 3], {}, {}), True)

    def test_depth_cycle_and_resource_limits(self):
        cyclic = ["not"]
        cyclic.append(cyclic)
        with self.assertRaisesRegex(Recheck, "cycle"):
            evaluate(cyclic, {}, {})
        expr = True
        for _ in range(31):
            expr = ["not", expr]
        self.assertIs(evaluate(expr, {}, {}), False)
        with self.assertRaisesRegex(Recheck, "expression_limit"):
            evaluate(["not", expr], {}, {})
        repeated = 1
        for _ in range(9):
            repeated = ["add", repeated, repeated]
        self.assertEqual(evaluate(repeated, {}, {}), 512)
        with self.assertRaisesRegex(Recheck, "expression_limit"):
            evaluate(["add", repeated, repeated], {}, {})
        with self.assertRaisesRegex(Recheck, "string_limit"):
            evaluate(["arg", "s"], {"s": "ж" * 129}, {"s": "str"})
        with self.assertRaisesRegex(Recheck, "argument_limit"):
            evaluate(True, {str(i): 1 for i in range(65)}, {})


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as root:
            graph = Graph(Path(root))
            graph.seed(divisor=2)
            snapshot = graph.snapshot()
            cls.blob = dumps(snapshot)
            cls.args = {"quantity": 3, "price": 5}
            cls.plan = refund_plan(snapshot, args=cls.args)
            cls.live = execute(cls.plan, graph.snapshot, expected_args=cls.args)
            graph.change("A", {"format": "int"})
            cls.revoked = graph.snapshot()
            graph.recover()
            cls.recovered = graph.snapshot()

    def read(self):
        return loads(self.blob)

    def rejected(self, result, source):
        self.assertEqual(result["action"], "RECHECK")
        self.assertIsNone(result["type"])
        self.assertIsNone(result["value"])
        self.assertEqual(result["basis"], [])
        self.assertEqual(result["next_source"], source)
        self.assertTrue(result["reason"])
        self.assertFalse(result["technical"])

    def test_identical_replay_json_and_store_and_cost(self):
        stats = {}
        result = execute(loads(dumps(self.plan)), self.read, expected_args=self.args, stats=stats)
        self.assertEqual(result, self.live)
        self.assertEqual((result["action"], result["type"], result["value"]), ("ANSWER", "int", 9))
        self.assertEqual(result["basis"], self.plan["basis"])
        self.assertEqual((stats["reads"], stats["operations"]), (2, 5))
        for key in ("read_ns", "bind_ns", "interpret_ns", "proof_ns"):
            self.assertGreater(stats[key], 0)
        self.assertLess(len(dumps(result).encode()), 8192)
        result["basis"][0]["ref"]["evidence_ids"].clear()
        self.assertEqual(execute(self.plan, self.read, stats=stats), self.live)
        self.assertEqual((stats["reads"], stats["operations"]), (4, 10))

    def test_same_number_does_not_restore_old_revisions(self):
        stats = {}
        for invalid in (self.revoked, self.recovered):
            result = execute(self.plan, lambda: invalid, stats=stats)
            self.rejected(result, "A")
            self.assertEqual(result["phase"], "before")
            self.assertEqual(result["requested"], ["A"])
            self.assertEqual(result["preserved"], [self.plan["basis"][1]])
        self.assertEqual((stats["reads"], stats["operations"]), (2, 0))
        renewed = refund_plan(self.recovered, args=self.args)
        self.assertNotEqual(renewed["basis"], self.plan["basis"])
        self.assertEqual(execute(renewed, lambda: self.recovered)["value"], self.live["value"])

    def test_revocation_after_calculation_discards_answer(self):
        stats = {}
        for key in ("A", "B", "C"):
            stale = self.read()
            stale["nodes"][key]["origin_action"] = "exclude"
            read = iter([self.read(), stale]).__next__
            result = execute(self.plan, read, stats=stats)
            self.rejected(result, key)
            self.assertEqual(result["phase"], "after")
            kept = [p for p in self.plan["basis"][:2] if p["id"] != key]
            self.assertEqual(result["preserved"], kept)
        self.assertEqual((stats["reads"], stats["operations"]), (6, 15))

    def test_no_silent_repair_of_selection_or_arguments(self):
        for ids in (["D", "B", "C"], ["A", "A", "C"], ["B", "A", "C"], ["A", "C"], ["missing"]):
            plan = refund_plan(self.read(), args=self.args, ids=ids)
            self.assertEqual(plan["ids"], ids)
            self.rejected(execute(plan, self.read), "ids")
        wrong = refund_plan(self.read(), args={"quantity": 3, "price": 6})
        self.assertEqual(execute(wrong, self.read)["value"], 9)
        self.rejected(execute(wrong, self.read, expected_args=self.args), "price")
        for value in (True, 1.0, "3", -1, None):
            plan = refund_plan(self.read(), args={"quantity": value, "price": 5})
            self.rejected(execute(plan, self.read), "quantity")
        self.rejected(execute(refund_plan(self.read(), args={"quantity": 3}), self.read), "args")
        bad = deepcopy(self.plan)
        bad["basis"][0] = None
        result = execute(bad, self.read)
        self.rejected(result, "A")
        self.assertEqual(result["preserved"], [self.plan["basis"][1]])

    def test_string_quantity_only_if_required(self):
        snapshot = self.read()
        snapshot["nodes"]["A"]["value"] = {"format": "str"}
        for quantity in (3, "03", "3"):
            plan = refund_plan(snapshot, args={"quantity": quantity, "price": 5})
            result = execute(plan, lambda: snapshot)
            if quantity == "3":
                self.assertEqual(result["value"], 9)
            else:
                self.rejected(result, "quantity")

    def test_conflicts_missing_dependency_and_cycles(self):
        cases = [
            ("missing_or_unknown_fields", lambda n: n.pop("B")),
            ("ambiguous", lambda n: n.update(shadow=deepcopy(n["B"]))),
            ("ambiguous", lambda n: n.update(B=[n["B"], n["B"]])),
            ("excluded", lambda n: n["B"].update(action="exclude")),
            ("cycle", lambda n: n["B"].update(requires=["C"])),
            ("wrong_dependencies", lambda n: n["B"].update(requires=["D"])),
            ("wrong_scope", lambda n: n["B"]["scope"].update(source="alien")),
            ("invalid_divisor", lambda n: n["B"].update(value={"divisor": True})),
            ("value_changed", lambda n: n["B"].update(value={"divisor": 3})),
        ]
        for reason, alter in cases:
            with self.subTest(reason=reason):
                snapshot = self.read()
                alter(snapshot["nodes"])
                result = execute(self.plan, lambda: snapshot)
                self.rejected(result, "B")
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["preserved"], [self.plan["basis"][0]])
        snapshot = self.read()
        snapshot["nodes"]["C"]["requires"] = ["A"]
        self.rejected(execute(self.plan, lambda: snapshot), "C")
        snapshot["nodes"].pop("A")
        snapshot["nodes"].pop("B")
        result = execute(self.plan, lambda: snapshot)
        self.assertEqual(result["requested"], ["A", "B"])
        self.assertEqual(result["preserved"], [])

    def test_every_revision_and_scope_pinned_but_unrelated_anchor_can_move(self):
        for key in ("A", "B", "C"):
            for name in self.plan["basis"][0]["ref"]:
                snapshot = self.read()
                ref = snapshot["nodes"][key]["ref"]
                ref[name] = ref[name] + 1 if type(ref[name]) is int else "0" * 64
                self.rejected(execute(self.plan, lambda: snapshot), key)
        plan = deepcopy(self.plan)
        plan["basis"][0]["ref"]["rule_revision"] = True
        self.rejected(execute(plan, self.read), "A")
        for name in ("checkout", "environment", "project_version"):
            snapshot = self.read()
            snapshot[name] = "new"
            self.rejected(execute(self.plan, lambda: snapshot), "snapshot")
        snapshot = self.read()
        snapshot.update(anchor="0" * 64)
        snapshot["nodes"]["D"].update(action="exclude")
        self.assertEqual(execute(self.plan, lambda: snapshot), self.live)

    def test_adapter_failures_are_not_domain_refusals(self):
        for read in (iter([self.read()]).__next__, lambda: None):
            result = execute(self.plan, read)
            self.assertEqual(result["action"], "RECHECK")
            self.assertTrue(result["technical"])
            self.assertEqual(result["preserved"], [])
            self.assertIsNone(result["value"])


if __name__ == "__main__":
    unittest.main()
