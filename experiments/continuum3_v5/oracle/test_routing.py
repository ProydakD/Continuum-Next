import unittest
from itertools import product

from . import certify, certify_many
from .validation import canonical


def warehouse(kind, route=1, reserve=3):
    history = [{"group": "g", "cue": cue, "before": 1, "after": 1-cue} for cue in [0, 1]]
    signal = {"absent": None, "false": [1-route], "delayed": [0]}.get(kind, [route])
    visible = {"domain": "warehouse", "task": "order", "scope": "stock", "version": "now",
               "slice": "today", "probes": ["L", "R"], "history": history, "path": ["g"],
               "old": 0, "signal": signal, "reserve": 2, "stock": [14, 8], "kit": [2, 1],
               "demand": 5, "allowed": kind != "forbidden"}
    replies = [{"status": "empty", "reserve": None}, {"status": "empty", "reserve": None}]
    if kind == "forbidden":
        replies = [{"status": "forbidden", "reserve": None} for _ in range(2)]
    else:
        replies[route] = {"status": "fresh", "reserve": reserve}
        if kind in ("delta", "foreign", "stale"):
            replies[1-route] = {"status": kind, "reserve": reserve-2 if kind == "delta" else reserve}
    private = {"family": "test", "origin": "base", "pair": "q", "twin": "t",
               "signal_kind": kind, "changed": route != 0, "value_changed": reserve != 2,
               "current": reserve, "actual": [route], "port": route, "responses": replies}
    return {"project": "test", "case": f"{route}-{reserve}", "visible": visible, "private": private}


class RoutingTests(unittest.TestCase):
    def test_open_warehouse(self):
        examples = [warehouse("absent", p, r) for p, r in product([0, 1], [2, 3])]
        self.assertEqual(len({canonical(row["visible"]) for row in examples}), 1)
        proofs = [certify("IV", row) for row in examples]
        self.assertEqual([p["action"] for p in proofs], ["confirm", "reject"] * 2)
        self.assertEqual([p["probe"] for p in proofs], ["L", "L", "R", "R"])
        for probe in ("L", "R"):
            self.assertEqual(sum(p["probe"] == probe for p in proofs), 2)
            self.assertEqual(sum(1 + (p["probe"] != probe) for p in proofs) / len(proofs), 1.5)
        for proof in proofs:
            self.assertIsNone(proof["guaranteed"])
            self.assertEqual(len(proof["worlds"]), 4)
            self.assertEqual(proof["after"], proofs[0]["after"])
            empty, = [leaf for leaf in proof["after"]["L"] if leaf["status"] == "empty"]
            self.assertIsNone(empty["action"])
            self.assertEqual(empty["second"], "R")
            self.assertEqual(len(empty["worlds"]), 2)
        with self.assertRaises(ValueError):
            certify_many("IV", examples)

    def test_unique_route_not_unique_decision(self):
        for kind in ("reliable", "rollback"):
            proof = certify("IV", warehouse(kind))
            self.assertEqual(proof["guaranteed"], "R")
            self.assertEqual(len(proof["worlds"]), 2)
            self.assertEqual({leaf["action"] for leaf in proof["after"]["R"]}, {"confirm", "reject"})
            self.assertIsNone(proof["after"]["L"][0]["action"])

    def test_unreliable_signal_not_an_oracle(self):
        for kind in ("false", "delayed"):
            proof = certify("IV", warehouse(kind))
            self.assertEqual(proof["implied"], ["L"])
            self.assertEqual(proof["probe"], "R")
            self.assertIsNone(proof["guaranteed"])

    def test_stale_foreign_and_delta_do_not_grant_permission(self):
        for kind in ("stale", "foreign", "delta"):
            proof = certify("IV", warehouse(kind))
            for leaf in proof["after"]["L"]:
                self.assertEqual(len(leaf["worlds"]), 1)
                self.assertIsNone(leaf["action"])
                self.assertEqual(leaf["second"], "R")

    def test_ban(self):
        proof = certify("IV", warehouse("forbidden"))
        for key in ("probe", "action", "guaranteed"):
            self.assertIsNone(proof[key])
        for leaves in proof["after"].values():
            leaf, = leaves
            self.assertIsNone(leaf["action"])
            self.assertIsNone(leaf["second"])

    def test_tampering(self):
        for invalidate in (
            lambda r: r["private"].update(port=0),
            lambda r: r["private"].update(current=2),
            lambda r: r["private"]["responses"][0].update(status="fresh", reserve=3),
            lambda r: r["visible"]["history"][1].update(after=1),
            lambda r: r["visible"].update(signal=[0]),
            lambda r: r["visible"].update(allowed=False),
            lambda r: r["visible"].update(demand=1),
        ):
            row = warehouse("reliable")
            invalidate(row)
            with self.assertRaises(ValueError):
                certify("IV", row)
