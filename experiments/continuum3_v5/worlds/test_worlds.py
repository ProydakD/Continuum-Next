"""Контроли конструкции, не независимый судья результатов."""

import json
import unittest
from collections import Counter, defaultdict
from itertools import combinations, product

from . import PRICE_PAIRS, generate
from ._applicability import _GROUPS
from ._evidence import _WIDTHS
from ._models import _SHAPES, _composition
from ._routing import _PATHS
from .audit import structure


_STUDIES = {"I": 27, "II": 42, "III": 166, "IV": 144}


class WorldTests(unittest.TestCase):
    def test_bad_arguments(self):
        for args in (("V", "dev", 1, 1), ("I", "all", 2, 1), ("II", "dev", False, 2),
                     ("III", "check", 7, 0), ("IV", "dev", 1, 1.5)):
            with self.assertRaises(ValueError):
                list(generate(*args))

    def test_replay_is_prefix_stable_and_json_safe(self):
        for study, size in _STUDIES.items():
            rows = list(generate(study, "dev", 812, 2))
            self.assertEqual(len(rows), size * 2)
            self.assertEqual(len({(r["project"], r["case"]) for r in rows}), len(rows))
            self.assertEqual(len({r["private"]["origin"] for r in rows}), 2)
            self.assertEqual(json.loads(json.dumps(rows)), rows)
            self.assertEqual(rows[:size], list(generate(study, "dev", 812, 1)))
            self.assertNotEqual(rows[0], next(generate(study, "dev", 813, 1)))
            for row in rows:
                body = json.dumps(row["visible"])
                for secret in ("regime", "outcomes", "truth", "private", "project",
                               "case", "block", "family", "variant", "responses", "port"):
                    self.assertNotIn(f'"{secret}":', body)

    def test_split_templates_cannot_match_by_renaming(self):
        # Константы отложенных конструкций, без создания финальных проектов.
        shapes = {}
        for split in ("dev", "check", "final"):
            shapes[split] = {
                "I": {tuple(sorted(_GROUPS[split]))},
                "II": {(width,) for width in _WIDTHS[split]},
                "III": {(width, len(_composition(split, name == "extra")), length)
                        for name, (_, width, length) in _SHAPES.items()},
                "IV": {(len(path), len(set(path))) for _, path in _PATHS[split]},
            }
            if split != "final":
                for study in _STUDIES:
                    actual = {structure(study, row["visible"])
                              for row in generate(study, split, 941, 1)}
                    self.assertEqual(actual, shapes[split][study])
        for first, second in combinations(shapes, 2):
            for study in _STUDIES:
                self.assertTrue(shapes[first][study].isdisjoint(shapes[second][study]))

    def test_i_paired_factors_common_prefix_and_recovery(self):
        rows = list(generate("I", "check", 825, 1))
        first = rows[0]["visible"]
        width = len(first["history"])
        plans = set()
        for row in rows:
            view, meta = row["visible"], row["private"]
            steps = view["steps"]
            plans.add((meta["regime"], meta["frequency"], meta["price"]))
            self.assertEqual(view["history"], first["history"])
            self.assertEqual(steps[:width], first["steps"][:width])
            self.assertEqual(len(steps), 6 * width + 10 * int(meta["frequency"]))
            self.assertEqual(len(steps), len({step["object"] for step in steps}))
            self.assertEqual(sum(not step["allowed"] for step in steps), 1)
            self.assertTrue(all(tuple(step["prices"]) in PRICE_PAIRS for step in steps))
            if meta["regime"] == "return":
                after = steps[meta["end"]:]
                self.assertEqual({step["source"] for step in after},
                                 {event["source"] for event in view["history"]})
        main = ("stable", "single", "several", "group", "all", "independent")
        self.assertTrue(set(product(main, (False, True), (False, True))) <= plans)
        self.assertEqual(len(plans), 27)
        self.assertEqual(max(map(sum, PRICE_PAIRS)), 3)
        self.assertIsNot(rows[0]["visible"]["history"], rows[1]["visible"]["history"])

    def test_ii_physical_groups_hidden_twins_and_price(self):
        rows = list(generate("II", "check", 838, 1))
        twins = defaultdict(list)
        counts = Counter()
        for row in rows:
            view, meta = row["visible"], row["private"]
            counts[meta["family"], meta["kind"]] += 1
            twins[json.dumps(view)].append(meta["kind"])
            self.assertEqual(set(view["parts"]), set(view["goal"]["order"]))
            bad = [record for record in view["history"]
                   if record["active"] and record["bit"] != meta["bits"][record["part"]]]
            self.assertEqual(len({meta["origins"][r["id"]] for r in bad}),
                             int(meta["kind"] != "clean"))
            if meta["access"] == "trusted":
                probes = view["probes"]
                self.assertTrue(all(set(q["parts"]) < set(view["parts"]) for q in probes))
                self.assertGreater(len({q["cost"] for q in probes}), 1)
                visits = Counter(part for q in probes for part in q["parts"])
                self.assertEqual(set(visits), set(view["parts"]))
                self.assertEqual(len(set(visits.values())), 1)
        self.assertEqual(set(counts.values()), {7})
        self.assertEqual(Counter(tuple(sorted(kinds)) for kinds in twins.values()),
                         {("clean", "plausible"): 14, ("obvious",): 14})

    def test_iii_grid_layout_and_mirror_delta(self):
        cells, variants, domains = Counter(), Counter(), Counter()
        for row in generate("III", "check", 101, 1):
            meta = row["private"]
            left, right = row["visible"]["mirrors"]
            variant = meta["variant"]
            variants[variant] += 1
            domains[variant, left["domain"]] += 1
            if variant == "grid":
                cells[meta["component"], meta["position"], meta["order"]] += 1
            pos = meta["position"]
            first = left["history"][pos]
            second = right["history"][pos]
            self.assertEqual(first["input"], left["inputs"][meta["component"]])
            self.assertNotEqual(first["value"], second["value"])
            self.assertEqual(first["value"] > second["value"], bool(meta["order"]))
            second["value"] = first["value"]
            self.assertEqual(left, right)
        self.assertEqual(cells, Counter(product(range(5), range(13), range(2))))
        self.assertEqual(variants, {"grid": 130, "extra": 12, "exact": 12, "recover": 6, "refuse": 6})
        for (variant, _), n in domains.items():
            self.assertEqual(n * 2, variants[variant])

    def test_iii_operations_are_latin_and_extra_is_noncommutative(self):
        for split, extra in product(("dev", "check", "final"), (False, True)):
            table = _composition(split, extra)
            indices = range(len(table))
            for line in [*table, *zip(*table)]:
                self.assertEqual(sorted(line), list(indices))
            if extra:
                self.assertTrue(any(table[i][j] != table[j][i] for i, j in combinations(indices, 2)))
            if split == "final" and not extra:
                self.assertTrue(any(table[table[a][b]][c] != table[a][table[b][c]]
                                    for a, b, c in product(indices, repeat=3)))

    def test_iv_counterfactuals_and_no_signal_control(self):
        worlds, twins = defaultdict(list), defaultdict(list)
        for row in generate("IV", "dev", 941, 1):
            worlds[row["private"]["pair"]].append(row)
            twins[row["private"]["twin"]].append(row)
        self.assertEqual(len(worlds), 36)
        for group in worlds.values():
            cases = [row["private"] for row in group]
            self.assertEqual(Counter((m["changed"], m["value_changed"]) for m in cases),
                             Counter(product((False, True), repeat=2)))
            if cases[0]["signal_kind"] == "absent":
                self.assertEqual(len({json.dumps(row["visible"]) for row in group}), 1)
        for group in twins.values():
            views = [row["visible"] for row in group]
            self.assertEqual(len({json.dumps(v["history"]) for v in views}), 2)
            if group[0]["private"]["signal_kind"] == "reliable":
                combinations_seen = Counter((tuple(r["visible"]["signal"]), r["private"]["port"])
                                            for r in group)
                self.assertEqual(sorted(combinations_seen.values()), [2] * 4)
