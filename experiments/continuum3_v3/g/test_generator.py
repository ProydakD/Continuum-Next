"""Проверки на открытых, не финальных зернах."""

import json
import unittest
from collections import Counter
from copy import deepcopy

from . import generator as g


FAMILIES = ("shipping", "returns")


def wire(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def expected(packet, formula, x):
    n = formula["rate"] * x[formula["field"]]
    if packet["family"] == "returns":
        q, r = divmod(n, packet["divisor"])
        n = q + int(r * 2 >= packet["divisor"])
        n = max(0, n - (0 if x["exempt"] else packet["rebate"]))
    return packet["base"] + n


def compatible_fields(packet, pair):
    return {
        field for field in packet["fields"] for rate in packet["rates"]
        if all(expected(packet, {"field": field, "rate": rate}, row["x"]) == row["y"]
               for row in pair["rows"])
    }


class GeneratorTests(unittest.TestCase):
    def test_open_opposite_choices_and_wrong_probe(self):
        cases = g.block(0, "shipping", 1, canonical=True)
        p = cases[0]["packet"]
        self.assertEqual(p["fields"], ["weight", "volume"])
        self.assertEqual(p["rates"], [2, 5])
        self.assertEqual(p["target"], {"weight": 4, "volume": 7})
        self.assertEqual([c["history"][0]["rows"][1]["y"] for c in cases], [106, 106, 100, 100])
        self.assertEqual([c["calibration"]["y"] for c in cases], [122, 155, 126, 165])
        # Неподвижный выбор первой пробы оставляет два несовместимых ответа.
        rows = [[g.measure(p, c["truth"], probe["id"])["y"] for c in cases] for probe in p["probes"]]
        self.assertEqual(rows, [[106, 115, 100, 100], [100, 100, 106, 115]])
        self.assertEqual([expected(p, c["truth"], p["target"]) for c in cases], [108, 120, 114, 135])

    def test_returns_round_exempt_and_floor(self):
        c = g.block(0, "returns", 1, canonical=True)[1]
        p, truth = c["packet"], c["truth"]
        probe = p["probes"][0]
        self.assertEqual(g.measure(p, truth, probe["id"])["y"], 106)  # 7.5 → 8, затем −2
        probe["x"]["exempt"] = True
        self.assertEqual(g.measure(p, truth, probe["id"])["y"], 108)
        probe["x"]["exempt"] = False
        p["rebate"] = 9
        self.assertEqual(g.measure(p, truth, probe["id"])["y"], 100)

    def test_byte_identity_no_hints_balance_and_distinguishability(self):
        signatures = set()
        for family in FAMILIES:
            positions = Counter()
            for seed in range(256):
                cases = g.block(seed, family, 1 + seed % 2)
                p = cases[0]["packet"]
                self.assertEqual(set(p), set("family fields scope base rates divisor rebate initial probes target budget".split()))
                self.assertEqual(set(p["scope"]), {"project", "source", "version", "environment"})
                self.assertEqual(len({wire(c["packet"]) for c in cases}), 1)
                self.assertEqual(sorted(Counter(wire(c["history"]) for c in cases).values()), [2, 2])
                self.assertNotIn(g.signature(p), signatures)
                signatures.add(g.signature(p))
                self.assertEqual(len({c["calibration"]["y"] for c in cases}), 4)
                self.assertEqual(len({expected(p, c["truth"], p["target"]) for c in cases}), 4)
                previous = cases[0]["history"][0]
                nonzero = next(x for x in (r["x"] for r in previous["rows"]) if any(x[f] for f in p["fields"]))
                axis = next(f for f in p["fields"] if nonzero[f])
                index = next(i for i, probe in enumerate(p["probes"]) if probe["x"][axis])
                self.assertEqual(index, seed % 2)
                positions[index, p["fields"].index(axis)] += 1
                metadata = set()
                for c in cases:
                    self.assertEqual(set(c), {"packet", "truth", "history", "calibration"})
                    truth, pair, check = c["truth"], c["history"][0], c["calibration"]
                    self.assertEqual(compatible_fields(p, pair), {truth["field"]})
                    self.assertEqual(pair["scope"], p["scope"])
                    self.assertEqual(check["y"], expected(p, truth, check["x"]))
                    self.assertNotEqual(check["x"], p["target"])
                    metadata.add(wire([{**r, "y": None} for r in pair["rows"]]))
                    for probe in p["probes"]:
                        self.assertEqual(set(probe), {"id", "x", "cost"})
                        self.assertEqual(probe["cost"], 1)
                        row = g.measure(p, truth, probe["id"])
                        self.assertEqual(row["y"], expected(p, truth, probe["x"]))
                        self.assertEqual(row["y"] > p["base"], bool(probe["x"][truth["field"]]))
                self.assertEqual(len(metadata), 1)
                for probe in p["probes"]:
                    values = Counter(g.measure(p, c["truth"], probe["id"])["y"] for c in cases)
                    self.assertEqual(sorted(values.values()), [1, 1, 2])
            self.assertEqual(positions, {(i, j): 64 for i in range(2) for j in range(2)})

    def test_signature_is_structural(self):
        for family in FAMILIES:
            p = g.block(9, family, 1)[0]["packet"]
            q = g.block(9, family, 2)[0]["packet"]
            rename = dict(zip(q["fields"], ["север", "Юг"]))
            q["fields"] = list(rename.values())[::-1]
            q["rates"].reverse()
            q["probes"].reverse()
            q["scope"]["source"] = "elsewhere"
            for row in [q["initial"], *q["probes"], {"x": q["target"]}]:
                row["id"] = "new-" + row.get("id", "")
                for old, new in rename.items():
                    row["x"][new] = row["x"].pop(old)
            self.assertEqual(g.signature(q), g.signature(p))
            q["target"]["север"] += 1
            self.assertNotEqual(g.signature(q), g.signature(p))

    def test_irrelevant_neighbor_and_conflict(self):
        for family in FAMILIES:
            cases = g.block(23, family, 1)
            irrelevant = [g.variant(c, "irrelevant") for c in cases]
            self.assertEqual(len({wire(c["history"]) for c in irrelevant}), 1)
            self.assertNotEqual(irrelevant[0]["history"][0]["scope"]["source"], cases[0]["packet"]["scope"]["source"])
            for c in cases:
                self.assertFalse(g.variant(c, "empty")["history"])
                for kind in ("neighbor", "conflict"):
                    changed = g.variant(c, kind)
                    valid, extra = changed["history"]
                    self.assertEqual(changed["packet"], c["packet"])
                    self.assertEqual(valid, c["history"][0])
                    self.assertEqual(extra["scope"] == valid["scope"], kind == "conflict")
                    self.assertNotIn(c["truth"]["field"], compatible_fields(c["packet"], extra))

    def test_invalidation_recovery_and_new_rate(self):
        for family in FAMILIES:
            for c in g.block(31, family, 2):
                original = deepcopy(c)
                p, truth = c["packet"], c["truth"]
                rate = g.variant(c, "new_rate")
                self.assertEqual(rate["packet"], p)
                self.assertEqual(rate["history"], c["history"])
                self.assertNotEqual(rate["truth"]["rate"], truth["rate"])
                for kind, key in (("axis_change", "version"), ("reissue", "version"),
                                  ("environment", "environment"), ("project", "project")):
                    for same in ((True, False) if kind == "reissue" else (False,)):
                        stale = g.variant(c, kind, same_number=same)
                        q, new = stale["packet"], stale["truth"]
                        self.assertEqual(stale["history"], c["history"])
                        self.assertEqual({k for k in q["scope"] if q["scope"][k] != p["scope"][k]}, {key})
                        self.assertEqual(new["field"] != truth["field"], kind == "axis_change")
                        if kind == "reissue":
                            self.assertEqual(expected(q, new, q["target"]) == expected(p, truth, p["target"]), same)
                        check = stale["calibration"]
                        self.assertEqual(check["y"], expected(q, new, check["x"]))
                        fresh = g.recover(stale)
                        pair, = fresh["history"]
                        self.assertEqual(pair["scope"], q["scope"])
                        self.assertEqual(compatible_fields(q, pair), {new["field"]})
                        old_ids = {row["id"] for row in stale["history"][0]["rows"]}
                        self.assertTrue(old_ids.isdisjoint(row["id"] for row in pair["rows"]))
                self.assertEqual(c, original)

    def test_reject_out_of_contract_and_no_aliasing(self):
        for invalid in (0, 3, 1.0, True):
            with self.assertRaises(ValueError):
                g.block(0, "shipping", invalid)
        with self.assertRaises(TypeError):
            g.block(False, "shipping", 1)
        c, other, *_ = g.block(1, "shipping", 1)
        p = c["packet"]
        for row in (p["initial"], c["calibration"], *c["history"][0]["rows"]):
            with self.assertRaises(ValueError):
                g.measure(p, c["truth"], row["id"])
        g.measure(p, c["truth"], p["probes"][0]["id"])["x"].clear()
        self.assertEqual(p, other["packet"])
        p["probes"][0]["x"].clear()
        self.assertTrue(other["packet"]["probes"][0]["x"])
