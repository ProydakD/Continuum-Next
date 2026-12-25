"""Контрфактические проверки предъявлений. Не открывают контрольную фазу."""

import itertools
import json
import unittest
from copy import deepcopy
from random import getstate
from unittest.mock import patch

from .worlds import WorldKey, generate
from .worlds_transfer import _accept, _conditions, _graphs, _routing


_PHASES = (("open", 41224), ("check", 53224))


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _redirect_hidden(*channels):
    """Вмешательство только в закрытые случайные величины, не в оформление."""
    original = WorldKey.rng

    def alternate(key, channel, *, block=None):
        if channel in channels:
            channel = f"counterfactual:{channel}"
        return original(key, channel, block=block)

    return patch.object(WorldKey, "rng", alternate)


def _surface(left, right):
    """Отличаться может только само значение одной улики (не его длина)."""
    if len(_encoded(left)) != len(_encoded(right)):
        raise ValueError("length")
    if [r["id"] for r in left] != [r["id"] for r in right]:
        if sorted(r["id"] for r in left) == sorted(r["id"] for r in right):
            raise ValueError("order")
        raise ValueError("id")
    masked = [{**r, "y": s["y"]} for r, s in zip(left, right, strict=True)]
    if _encoded(masked) != _encoded(right):
        raise ValueError("metadata")
    changed = [i for i in range(len(left)) if left[i] != right[i]]
    if len(changed) != 1:
        raise ValueError("clue count")
    return changed[0]


class WorldTests(unittest.TestCase):
    def test_serialization_and_independent_random_streams(self):
        initial = getstate()
        names = set()
        for direction in ("I", "II", "III", "IV", "V"):
            for phase, seed in _PHASES:
                public, private = generate(direction, phase, seed, 0)
                self.assertEqual(public["direction"], direction)
                self.assertNotIn(public["project"], names)
                names.add(public["project"])
                pair = [public, private]
                self.assertEqual(pair, json.loads(_encoded(pair)))
                self.assertEqual(_encoded(pair), _encoded(generate(direction, phase, seed, 0)))
        self.assertEqual(getstate(), initial)

    def test_reject_ambiguous_identity(self):
        for args in [("i", "open", 1, 0), ("I", "other", 1, 0),
                     ("I", "check", False, 0), ("II", "open", 1, -1)]:
            with self.assertRaises(ValueError):
                generate(*args)

    def test_open_eight_vectors_same_inputs_and_contrast(self):
        public, private = generate("I", "open", 41224, 0)
        bank = {r["id"]: r for r in public["episodes"]}
        basis = [bank[i] for i in private["support"]]
        self.assertEqual([r["x"] for r in basis], [[1, 1, 0], [1, 0, 1], [0, 1, 1]])
        self.assertEqual([r["y"] for r in basis], [2, 2, 1])
        self.assertEqual(private["rule"], "110")
        # Независимое перечисление обычных арифметических выражений.
        formulas = [
            lambda a, b, c: max(a, b, c), lambda a, b, c: max(a, b+c),
            lambda a, b, c: max(b, a+c), lambda a, b, c: c+max(a, b),
            lambda a, b, c: max(c, a+b), lambda a, b, c: b+max(a, c),
            lambda a, b, c: a+max(b, c), lambda a, b, c: a+b+c,
        ]
        vectors = [tuple(f(*r["x"]) for r in basis) for f in formulas]
        self.assertEqual(vectors, list(itertools.product((1, 2), repeat=3)))
        for mask in itertools.product((False, True), repeat=3):
            for truth in vectors:
                count = sum(all(not mask[i] or v[i] == truth[i] for i in range(3)) for v in vectors)
                self.assertEqual(count, 2 ** (3 - sum(mask)))
        for f, outputs in ((formulas[6], [7, 7]), (formulas[2], [7, 5])):
            self.assertEqual([f(*x) for x in private["tests"][:2]], outputs)
        parcels = private["composition"]
        self.assertEqual(sum(formulas[6](*x) for x in parcels), 19)
        self.assertEqual(formulas[6](*map(sum, zip(*parcels))), 17)

    def test_i_no_metadata_or_noise_channel(self):
        different = 0
        for phase, seed in _PHASES:
            for idx in range(1, 9):
                args = "I", phase, seed, idx
                public, private = generate(*args)
                with _redirect_hidden("truth"):
                    other, state = generate(*args)
                self.assertEqual(_encoded({**private, "rule": state["rule"]}), _encoded(state))
                self.assertEqual(len(_encoded(public)), len(_encoded(other)))
                for a, b in zip(public["episodes"], other["episodes"], strict=True):
                    if a["id"] in private["support"]:
                        a["y"] = b["y"]
                self.assertEqual(public, other)
                different += private["rule"] != state["rule"]
        self.assertGreater(different, 0)

    def test_ii_positions_domains_and_no_side_channel(self):
        for phase, seed in _PHASES:
            tasks = set()
            for group, start in (("A", 0), ("B", 13)):
                delivery = 0
                changed, slots = [], {}
                for idx in range(start, start + 13):
                    public, private = generate("II", phase, seed, idx)
                    self.assertEqual(public["group"], group)
                    task = public["task"]
                    self.assertNotIn(_encoded(task), tasks)
                    tasks.add(_encoded(task))
                    delivery += task["domain"] == "delivery"
                    changed.append(_surface(*public["mirrors"]))
                    left = public["mirrors"][0]
                    ids = [r["id"] for r in left]
                    self.assertEqual(len(set(ids)), 13)
                    self.assertNotIn(task["scope"], [r["scope"] for r in public["noise"]])
                    for j, entry in enumerate(private["mirrors"][0]["support"]):
                        pos = ids.index(entry)
                        slots.setdefault(j, []).append(pos)
                        self.assertEqual(public["noise"][pos]["scope"], public["noise_scope"])
                        self.assertEqual(public["noise"][pos]["stage"], task["stages"][j])
                    self.assertEqual(len(_encoded(left)), len(_encoded(public["noise"])))
                self.assertEqual(delivery, 7 if group == "A" else 6)
                self.assertEqual(sorted(changed), list(range(13)))
                for positions in slots.values():
                    self.assertEqual(sorted(positions), list(range(13)))

    def test_ii_intentionally_inserted_clues_are_caught(self):
        public, _ = generate("II", "open", 41224, 13)
        base, mirror = public["mirrors"]
        for mutation in ("order", "length", "id", "metadata"):
            damaged = deepcopy(mirror)
            if mutation == "order":
                damaged.reverse()
            elif mutation == "length":
                damaged[0]["id"] += "0"
            elif mutation == "id":
                damaged[0]["id"] = "e000"
            else:
                damaged[0]["session"] = "s000"
            with self.assertRaisesRegex(ValueError, mutation):
                _surface(base, damaged)

    def test_ii_every_clue_individually_needed(self):
        for phase, seed in _PHASES:
            for index in range(26):
                public, private = generate("II", phase, seed, index)
                task = public["task"]
                m = 2 if phase == "open" or public["group"] == "A" else 3
                occupied = []
                for rows, truth in zip(public["mirrors"], private["mirrors"], strict=True):
                    stage_ids = []
                    for stage in task["stages"]:
                        eligible = [r for r in rows if r["scope"] == task["scope"]
                                    and r["version"] == task["version"] and r["stage"] == stage
                                    and (public["group"] == "B" or r["x"] == task["start"])]
                        self.assertEqual(len(eligible), 1)
                        stage_ids.append(eligible[0]["id"])
                    self.assertEqual(stage_ids, truth["support"])
                    rule = list(map(int, truth["rule"]))

                    def side(digits):
                        if public["group"] == "A":
                            return digits[0]
                        return int((task["start"] + sum(digits)) % m != 0)

                    occupied.append(side(rule))
                    for i in range(len(rule)):
                        self.assertEqual({side(rule[:i] + [j] + rule[i+1:]) for j in range(m)}, {0, 1})
                self.assertEqual(set(occupied), {0, 1})

    def test_iii_external_history_and_stale_controls(self):
        for phase, seed in _PHASES:
            for idx in (0, 1):
                args = "III", phase, seed, idx
                public, private = generate(*args)
                with _redirect_hidden("placement", "rates"):
                    changed, state = generate(*args)
                self.assertEqual(public, changed)
                self.assertNotEqual(private, state)
                tasks = public["tasks"]
                truth = private["tasks"]
                self.assertEqual(len(tasks), 512)
                self.assertEqual([q["scope"] for q in tasks].count(tasks[0]["scope"]), 1)
                self.assertEqual(tasks[3]["values"], tasks[4]["values"])
                self.assertNotEqual(truth[3]["bit"], truth[4]["bit"])
                blocked, versions = {}, {}
                ids = {q["id"] for q in tasks}
                self.assertEqual(len(ids), 512)
                for step, (q, h) in enumerate(zip(tasks, truth, strict=True), 1):
                    scope, event = q["scope"], q["event"]
                    if event in ("false", "conflict"):
                        blocked[scope] = step
                    elif event == "reopen":
                        began = blocked.pop(scope)
                        if tasks[began - 1]["event"] == "false":
                            self.assertGreater(step - began, 32)
                    elif event == "blocked":
                        self.assertIn(scope, blocked)
                    else:
                        self.assertNotIn(scope, blocked)
                    if scope in versions:
                        v, b = versions[scope]
                        self.assertEqual(q["version"], v + int(event in ("rotate", "reopen")))
                        if v == q["version"]:
                            self.assertEqual(b, h["bit"])
                    versions[scope] = q["version"], h["bit"]
                    if 416 < step <= 480:
                        source = versions[q["source"]][1]
                        self.assertEqual(h["bit"], source ^ int(step > 448))
                    if step in (32, 64, 128, 256, 512):
                        snapshot = public["snapshots"][str(step)]
                        self.assertEqual(snapshot[0]["scope"], tasks[0]["scope"])
                        self.assertNotIn(tasks[2]["scope"], [r["scope"] for r in snapshot])
                        for item, actual in zip(snapshot, private["snapshots"][str(step)], strict=True):
                            self.assertNotIn(item["id"], ids)
                            ids.add(item["id"])
                            self.assertEqual(versions[item["scope"]], (item["version"], actual["bit"]))
                self.assertFalse(blocked)

    def test_iv_interventions_on_frozen_draws(self):
        for phase, seed in _PHASES:
            patterns = set()
            for idx in range(8):
                public, private = generate("IV", phase, seed, idx)
                patterns.add(tuple(private["shifts"].values()))
                start = private["s"] - 1
                self.assertIn(start, range(48, 65))
                baseline = public["scenarios"]["000"]
                initial = private["scenarios"]["000"]
                counts = [0, 0]
                for row in baseline:
                    counts[row["area"]] += 1
                    self.assertEqual(row["audit"], counts[row["area"]] % 4 == 0)
                self.assertEqual(counts, [64, 64])
                self.assertTrue(any(q["area"] == 0 for q in baseline[start:start+64]))
                for flags, tasks in public["scenarios"].items():
                    states = private["scenarios"][flags]
                    for i, (q, h) in enumerate(zip(tasks, states, strict=True)):
                        self.assertEqual(q["id"], baseline[i]["id"])
                        self.assertEqual(q["area"], baseline[i]["area"])
                        self.assertEqual(h["draw"], initial[i]["draw"])
                        self.assertEqual(h["outcomes"].count(None), 2)
                        self.assertEqual(h["outcomes"][h["method"]], h["cause"])
                        if i < start or q["area"] == 1:
                            self.assertEqual((q, h), (baseline[i], initial[i]))
                            continue
                        # Отделить смену цен от исходов при фиксированных остальных факторах.
                        self.assertEqual(h, private["scenarios"][flags[:2]+"0"][i])
                        pairs = list(zip(q["costs"], q["durations"]))
                        old = list(zip(baseline[i]["costs"], baseline[i]["durations"]))
                        self.assertCountEqual(pairs, old)
                        self.assertEqual(pairs != old, flags[2] == "1")
                        if flags[1] == "0":
                            self.assertEqual(h["cause"], initial[i]["cause"])
                        before = private["initial"][0]["methods"][h["cause"]]
                        self.assertEqual(h["method"] != before, flags[0] == "1")
            self.assertEqual(patterns, set(itertools.product((1, 2), repeat=3)))

    def test_iv_cause_draws_do_not_change_schedule_or_prices(self):
        public, private = generate("IV", "check", 53224, 0)
        with _redirect_hidden("draw-0"):
            alternate, hidden = generate("IV", "check", 53224, 0)
        self.assertEqual(public, alternate)
        self.assertNotEqual(private["scenarios"], hidden["scenarios"])
        self.assertEqual(private["initial"], hidden["initial"])

    def test_v_counterfactual_source_and_matched_donor(self):
        changed = 0
        donor_matches, donor_mismatches = 0, 0
        for phase, seed in _PHASES:
            for idx in range(26):
                args = "V", phase, seed, idx
                public, private = generate(*args)
                with _redirect_hidden("source-truth"):
                    alternate, hidden = generate(*args)
                self.assertEqual(public["variants"], alternate["variants"])
                self.assertEqual(public["donor"], alternate["donor"])
                self.assertEqual(len(_encoded(public["source"])), len(_encoded(public["donor"])))
                self.assertEqual(len(_encoded(public["source"])), len(_encoded(alternate["source"])))
                for r, s in zip(public["source"]["episodes"], alternate["source"]["episodes"], strict=True):
                    self.assertEqual({**r, "y": s["y"]}, s)
                if private["rule"] == private["donor_rule"]:
                    donor_matches += 1
                else:
                    donor_mismatches += 1
                for before, after in zip(private["variants"], hidden["variants"], strict=True):
                    if before["kind"] == "compatible":
                        changed += before["port"] != after["port"]
        self.assertGreater(min(changed, donor_matches, donor_mismatches), 0)

    def test_v_local_exception_and_reordering(self):
        for phase, seed in _PHASES:
            for idx in range(8):
                public, private = generate("V", phase, seed, idx)
                records = {h["kind"]: (q, h) for q, h in zip(public["variants"], private["variants"], strict=True)}
                first, second = records["compatible"], records["exception"]
                for field in ("focus", "limit", "reserve", "mechanism"):
                    self.assertEqual(first[0][field], second[0][field])
                self.assertCountEqual(first[0]["rows"], second[0]["rows"])
                self.assertEqual(first[1]["port"], second[1]["port"])
                self.assertNotEqual(first[1]["bit"], second[1]["bit"])
                self.assertNotEqual(first[0]["mechanism"], records["other"][0]["mechanism"])
                self.assertFalse(records["blind"][0]["enabled"])
                self.assertEqual(records["ambiguous"][1]["quality"], "delta")
                actions = {}
                for kind, (task, state) in records.items():
                    self.assertCountEqual([p["port"] for p in task["probes"]], range(5))
                    total = 0
                    for r in task["rows"]:
                        left, right = r["left"], r["right"]
                        options = [max(left, right), left+right] if task["mechanism"] == "merge" else [left, right]
                        self.assertEqual((options[1] - options[0]) % 5, 1)
                        k = r["span"] // 10
                        weights = (1, 2, 3) if phase == "open" else (2, 3, 1)
                        total += weights[k - 1] * options[int(private["rule"][k-1])]
                        if r["span"] == task["focus"]:
                            multiplier = 1 if phase == "open" else 2
                            actions[kind] = multiplier * options[state["bit"]] - task["reserve"] >= task["limit"]
                    self.assertEqual(total % 5, state["port"])
                self.assertNotEqual(actions["compatible"], actions["exception"])

    def test_v_pressure_on_explicit_rows_only(self):
        # Не создаём проект закрытой фазы. Сравнение должно опираться
        # на ранги, а не физический порядок, включая случай равенства.
        focus = {"span": 30, "left": 21, "right": 32}
        for left, expected, weights in ((25, True, (4, 3, 2)), (11, False, (3, 1, 2)),
                                        (16, False, (3, 1, 2))):
            rows = [focus, {"span": 20, "left": 30, "right": 16},
                    {"span": 10, "left": left, "right": 11 if left == 25 else 22}]
            for order in itertools.permutations(rows):
                self.assertEqual(_routing("net", list(order)), ((1, 2, 3), False))
                self.assertEqual(_routing("split", list(order)), ((2, 3, 1), False))
                self.assertEqual(_routing("batch", list(order)), (weights, expected))
            reserve, limit = _conditions("batch", "priority", focus, expected)
            self.assertEqual((reserve, limit), (63, 16))
            actual = [_accept((3 * y - reserve) // 2, limit, expected) for y in (21, 32)]
            self.assertEqual(actual, [expected, not expected])

    def test_v_pressure_is_a_new_dependency(self):
        for family in ("net", "split", "batch"):
            graphs = _graphs(family)
            self.assertFalse(any("pressure" in e for e in graphs["source"]))
            edges = [e for e in graphs["target"] if "pressure" in e]
            expected = [["left_0", "pressure"], ["right_1", "pressure"],
                        ["pressure", "weight_0"], ["pressure", "weight_1"],
                        ["pressure", "weight_2"], ["pressure", "decision"]]
            self.assertCountEqual(edges, expected if family == "batch" else [])
