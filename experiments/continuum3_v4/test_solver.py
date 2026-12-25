"""Открытые контроли: ни генератор, ни судья, ни закрытые входы не нужны."""

import unittest
from itertools import permutations, product

from .solver import answer_i, choose_ii, derive_ii, evaluate_i, infer_i, one_ii, recall_i


def tariff_example():
    scope = {"scope": "open", "version": 1}
    probes = [[1, 1, 0], [1, 0, 1], [0, 1, 1]]
    facts = [
        dict(scope, id=label, session=label, x=x, y=y)
        for label, x, y in zip("ABC", probes, [2, 2, 1], strict=True)
    ]
    return dict(scope, family="tariff", probes=probes), facts


def serial_example():
    scope = {"scope": "open", "version": 1}
    stages = ["a", "b", "c"]
    task = dict(
        scope, family="serial", stages=stages, start=0, domain="delivery",
        probes=[{"id": s, "side": i, "cost": 1} for i, s in enumerate("LR")],
    )
    facts = [
        dict(scope, id=f"E{i:03}", session=f"S{i:03}", stage=stage, x=0, y=y)
        for i, (stage, y) in enumerate(zip(stages, [1, 0, 1], strict=True))
    ]
    return task, facts


class SynthesisTests(unittest.TestCase):
    def test_open_tariff_all_expressions_on_grid_and_every_subset(self):
        spec, facts = tariff_example()
        for a, b, c in product(range(3), repeat=3):
            expected = [
                max(a, b, c), max(a, b + c), max(a + c, b), c + max(a, b),
                max(a + b, c), b + max(a, c), a + max(b, c), a + b + c,
            ]
            for i, value in enumerate(expected):
                self.assertEqual(value, evaluate_i("tariff", f"{i:03b}", [a, b, c]))

        for i in range(8):
            rule = f"{i:03b}"
            world = [dict(e, y=int(bit) + 1) for e, bit in zip(facts, rule, strict=True)]
            for keep in product([True, False], repeat=3):
                selected = [e for j, e in enumerate(world) if keep[j]]
                decision = infer_i(spec, list(reversed(selected)))
                if all(keep):
                    self.assertEqual("unique", decision["reason"])
                    self.assertEqual(rule, decision["rule"])
                    self.assertEqual(list("ABC"), decision["support"])
                    self.assertCountEqual([f"{i ^ (1 << j):03b}" for j in range(3)], decision["alternatives"])
                    x = decision["probe"]
                    self.assertNotEqual(
                        evaluate_i("tariff", rule, x),
                        evaluate_i("tariff", decision["alternatives"][0], x),
                    )
                else:
                    self.assertEqual("ambiguous", decision["reason"])
                    self.assertIsNone(decision["rule"])
                    self.assertEqual([], decision["support"])
                    expected = [
                        f"{j:03b}" for j in range(8)
                        if all(not keep[k] or f"{j:03b}"[k] == rule[k] for k in range(3))
                    ]
                    self.assertEqual(expected, decision["alternatives"])
                    probe = decision["probe"]
                    self.assertIn(probe, spec["probes"])
                    self.assertEqual(2, len({evaluate_i("tariff", r, probe) for r in expected}))

    def test_false_success_and_independent_composition(self):
        spec, facts = tariff_example()
        decision = infer_i(spec, facts)
        repeat = facts[0]["x"]
        tests = [[2, 3, 5], [2, 5, 3], [6, 11, 6]]
        composition = [[2, 3, 5], [4, 8, 1]]
        self.assertEqual(
            {"repeat": 2, "tests": [7, 7, 17], "composition": 19},
            answer_i(decision, repeat, tests, composition),
        )
        self.assertEqual([7, 5], [evaluate_i("tariff", "010", x) for x in tests[:2]])
        missing = infer_i(spec, facts[1:])
        self.assertEqual(["010", "110"], missing["alternatives"])
        self.assertEqual(repeat, missing["probe"])
        self.assertEqual(
            {"repeat": None, "tests": [None] * 3, "composition": None},
            answer_i(missing, repeat, tests, composition),
        )
        self.assertIsNone(infer_i(dict(spec, probes=spec["probes"][1:]), facts[1:])["probe"])
        self.assertEqual(decision, infer_i(spec, facts[1:] + facts[:1]))

    def test_applicability_conflict_and_indistinguishable_false_clue(self):
        spec, facts = tariff_example()
        wrong = dict(facts[0], id="new", session="D", y=1)
        noise = [dict(wrong, version=0), dict(wrong, scope="other")]
        self.assertEqual(infer_i(spec, facts), infer_i(spec, facts + noise))
        conflict = infer_i(spec, facts + [wrong])
        self.assertEqual("conflict", conflict["reason"])
        self.assertIsNone(conflict["rule"])
        self.assertIsNone(conflict["probe"])
        self.assertEqual("010", infer_i(spec, facts[1:] + [wrong])["rule"])
        # Несколько опор могут кодировать один и тот же бит.
        duplicate = dict(facts[0], id="new", session="D")
        self.assertEqual(list("ABC"), infer_i(spec, facts + [duplicate])["support"])
        with self.assertRaises(ValueError):
            infer_i(spec, facts + [facts[0]])

    def test_shortest_support_and_balanced_clarification(self):
        spec, facts = tariff_example()
        # 111 можно доказать либо тремя отдельными точками, либо одним итогом.
        joint = dict(facts[0], id="D", session="D", x=[1, 1, 1], y=3)
        decision = infer_i(spec, facts[:2] + [dict(facts[2], y=2), joint])
        self.assertEqual("111", decision["rule"])
        self.assertEqual(["D"], decision["support"])
        # Первый x делит восемь правил как 1/6/1, второй — 4/4.
        spec["probes"] = [[1, 1, 1], [2, 2, 0]]
        self.assertEqual([2, 2, 0], infer_i(spec, [])["probe"])

    def test_exact_and_nearest_have_no_access_to_rule(self):
        spec, facts = tariff_example()
        repeat, fresh = [1, 1, 0], [2, 3, 5]
        queries = (repeat, [fresh], [repeat, fresh])
        self.assertEqual(
            {"repeat": 2, "tests": [None], "composition": None},
            recall_i(spec, facts, *queries, nearest=False),
        )
        self.assertEqual(
            {"repeat": 2, "tests": [1], "composition": 3},
            recall_i(spec, facts, *queries),
        )
        self.assertEqual([2], recall_i(spec, list(reversed(facts)), *queries)["tests"])
        self.assertIsNone(recall_i(spec, [], *queries)["repeat"])

    def test_independent_rounds_and_segments(self):
        for rule in product([0, 1], repeat=4):
            code = "".join(map(str, rule))
            for family in ("rebate", "zigzag"):
                spec = dict(family=family, scope="check", version=1, probes=[])
                facts = []
                for i, bit in enumerate(rule):
                    if family == "rebate":
                        x = [int(j in {i, (i + 1) % 4}) for j in range(4)]
                        y = 2 + bit
                    else:
                        x = [i, 1, 1]
                        y = ((-1) ** i + bit) % 3
                    spec["probes"].append(x)
                    facts.append(dict(id=str(i), session=str(i), scope="check", version=1, x=x, y=y))
                self.assertEqual(code, infer_i(spec, facts)["rule"])
                for i in range(4):
                    short = infer_i(spec, facts[:i] + facts[i + 1:])
                    self.assertEqual(spec["probes"][i], short["probe"])
                    self.assertEqual(2, len(short["alternatives"]))
            a, b, c, d = rule
            self.assertEqual(19 + 3 * a + 5 * b + 4 * c + 3 * d, evaluate_i("rebate", code, [3, 7, 5, 4]))
            self.assertEqual((a - b - c + d) % 3, evaluate_i("zigzag", code, [0, 4, 0]))
            self.assertEqual((-2 + b + c) % 3, evaluate_i("zigzag", code, [1, 2, 2]))
        self.assertEqual(0, evaluate_i("route", "101", [0, 3, 0]))

    def test_reject_out_of_language_rules_and_inputs(self):
        for rule in ["a + max(b,c)", "1101", "210", "11", " 11", None]:
            with self.assertRaises(ValueError):
                evaluate_i("tariff", rule, [1, 1, 0])
        for x in [[0, 0, 0], [2, 2, 0], [0, 3, 2], [-1, 1, 0], [0, 1, False], [0, 1]]:
            with self.assertRaises(ValueError):
                evaluate_i("route", "101", x)


class PilotControlsTests(unittest.TestCase):
    def test_all_open_mirrors_both_orders_and_every_missing_stage(self):
        task, facts = serial_example()
        for shifts in product([0, 1], repeat=3):
            observations = [dict(f, y=d) for f, d in zip(facts, shifts, strict=True)]
            mirror = observations[:-1] + [dict(observations[-1], y=1 - shifts[2])]
            for probes in permutations(task["probes"]):
                current = dict(task, probes=list(probes))
                self.assertEqual("LR"[sum(shifts) % 2], choose_ii(current, observations))
                self.assertNotEqual(choose_ii(current, observations), choose_ii(current, mirror))
                for i in range(3):
                    missing = observations[:i] + observations[i + 1:]
                    self.assertIsNone(choose_ii(current, missing))
                    self.assertEqual("ambiguous", derive_ii(current, missing)["reason"])
        invalid = dict(task, probes=[task["probes"][0]] * 2)
        self.assertIsNone(choose_ii(invalid, facts))

    def test_full_links_are_independent_of_current_route_and_probe_order(self):
        task, facts = serial_example()
        other = dict(task, start=1, probes=list(reversed(task["probes"])))
        decision = derive_ii(task, facts)
        self.assertEqual(
            dict(family="serial", scope="open", version=1, stages=list("abc"),
                 rule="101", support=["E000", "E001", "E002"], reason="unique"),
            decision,
        )
        self.assertEqual(decision, derive_ii(other, list(reversed(facts))))
        self.assertEqual("L", choose_ii(task, facts))
        self.assertEqual("R", choose_ii(other, facts))
        self.assertEqual(facts[2], one_ii(task, list(reversed(facts))))
        self.assertIsNone(choose_ii(task, [one_ii(task, facts)]))
        conflict = facts + [dict(facts[0], id="E044", session="S044", y=0)]
        self.assertEqual("conflict", derive_ii(task, conflict)["reason"])
        self.assertIsNone(choose_ii(task, conflict))

    def test_exact_direct_filter_ignores_twelve_newer_near_matches(self):
        base, facts = serial_example()
        task = dict(base, family="direct", stages=["a"], start=9)
        exact = dict(facts[0], x=9)
        noise = [
            dict(exact, id=f"E{i:03}", session=f"S{i:03}", y=0, **patch)
            for i, patch in enumerate([{"x": 8}, {"stage": "z"}, {"scope": "other"}, {"version": 0}] * 3, 1)
        ]
        self.assertIsNone(one_ii(task, noise))
        self.assertIsNone(choose_ii(task, noise))
        self.assertEqual(exact, one_ii(task, [exact, *noise]))
        self.assertEqual("R", choose_ii(task, [exact, *noise]))
        self.assertEqual("L", choose_ii(task, [dict(exact, y=0), *noise]))

    def test_check_ring_nonzero_inputs(self):
        base, facts = serial_example()
        task = dict(base, family="ring", stages=list("abcd"), start=2)
        observations = [
            dict(facts[0], id=f"E{i:03}", session=f"S{i:03}", stage=stage, x=2, y=y)
            for i, (stage, y) in enumerate(zip("abcd", (1, 0, 2, 0), strict=True))
        ]
        self.assertEqual("2101", derive_ii(task, observations)["rule"])
        self.assertEqual("L", choose_ii(task, observations))
        self.assertEqual("R", choose_ii(dict(task, start=1), observations))
