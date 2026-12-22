"""Регрессии по независимой проверке 3.1. Данные не заимствуются из финала."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .codec import wire
from .e import execute, refund_plan
from .h.projects import _composition, compose
from .h.trial import manual
from .l.cases import slots_for
from .l.reading import assess, simulate
from .m.adapter import Graph
from .m.trace import _conflict


class Revision(unittest.TestCase):
    def test_new_evidence_after_dispute(self):
        with TemporaryDirectory() as tmp:
            graph = Graph(Path(tmp))
            graph.seed()
            states = _conflict(graph)
            args = {"quantity": 5, "price": 40}
            for stage, source in [("contested", "A"), ("stale_copy", "C")]:
                snapshot = states[stage]
                decision = execute(refund_plan(snapshot, args=args), lambda: snapshot)
                self.assertEqual((decision["action"], decision["requested"]), ("RECHECK", [source]))
            snapshot = states["restored"]
            plan = refund_plan(snapshot, args=args)
            observed = execute(plan, graph.snapshot, expected_args=args)
            self.assertEqual((observed["action"], observed["value"]), ("ANSWER", 65))
            self.assertEqual(observed["basis"][0]["ref"]["evidence_ids"], ["renewed.A"])
            for changed in ([], ["read.A"], [" "], [False], ["renewed.A", "read.A"]):
                altered = deepcopy(snapshot)
                altered["nodes"]["A"]["ref"]["evidence_ids"] = changed
                for sequence in ([altered], [snapshot, altered]):
                    stream = iter(sequence)
                    stopped = execute(plan, lambda: next(stream), expected_args=args)
                    self.assertEqual((stopped["action"], stopped["basis"]), ("RECHECK", []))
                if changed != ["read.A"]:
                    inconsistent = refund_plan(altered, args=args)
                    self.assertEqual(execute(inconsistent, lambda: altered)["action"], "RECHECK")

    def test_non_dsl_reader_uses_supplied_graph(self):
        values = [5, 6, 9, 2]
        for n in range(1, 5):
            self.assertEqual(manual(_composition(n), values[:n]), compose(values[:n]))
        graph = _composition(4)
        graph[1][2], graph[2][2] = graph[2][2], graph[1][2]
        self.assertNotEqual(manual(graph, values), compose(values))
        self.assertEqual(manual(graph, values), 64)
        for malformed in (["arg", "e"], ["sub", ["arg", "a"], ["arg", "b"]], ["arg"], []):
            with self.assertRaises(ValueError):
                manual(malformed, values)
        with self.assertRaises(ValueError):
            manual(["arg", "a"], [True])

    def test_inconsistent_card_is_not_a_reader_error(self):
        slots = slots_for("revision")
        for arm in ("R1", "R2"):
            original = next(s for s in slots if s["state"] == "valid" and s["arm"] == arm)
            proposal = simulate(original["request"])
            self.assertTrue(assess(original, proposal)["solved"])
            for kind in ("divisor", "ambiguous", "type", "parents", "basis"):
                slot = deepcopy(original)
                packet = json.loads(slot["request"]["input"])
                rules = {r["role"]: r for r in packet["rules"] if r["scope"] in packet["requested"]}
                examples = {m["id"]: m for m in packet["measurements"]}
                if kind == "divisor":
                    rules["B"]["divisor"] *= 2
                elif kind == "ambiguous":
                    packet["measurements"].append(packet["measurements"][0])
                elif kind == "type":
                    examples[rules["A"]["basis"][0]]["value"] = True
                elif kind == "parents":
                    rules["C"]["parents"].reverse()
                else:
                    rules["A"]["basis"] *= 2
                slot["request"]["input"] = wire(packet)
                with self.assertRaises(ValueError):
                    assess(slot, proposal)
