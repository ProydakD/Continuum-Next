"""Переносится только ориентация трёх рёбер."""
from collections import Counter
from copy import deepcopy
from itertools import combinations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet, plan

METHODS = "abc"
NOW = packet(designs=[plan("a", cost=5), plan("b", seconds=8), plan("c", risk=4)])


def winner(history, present):
    result = choose(NOW, *history, max_cost=5 if "a" in present else 3,
                    max_seconds=8 if "b" in present else 5, max_risk=4 if "c" in present else 2)
    assert {r["id"] for r in result["ranked"]} == {"read-" + h for h in present}
    return result["recommended"][-1]


def duel(edges, present):
    unbeaten = set(present)
    for pair in combinations(present, 2):
        unbeaten.difference_update(set(pair) - {edges[pair]})
    return unbeaten.pop() if len(unbeaten) == 1 else None


stats = {case: Counter() for case in ("stable", "one_unavailable")}
for signs in product((False, True), repeat=3):
    history = [packet("past" + h, measurement(h, h, hit=hit)) for h, hit in zip(METHODS, signs)]
    edges = {pair: winner(history, pair) for pair in combinations(METHODS, 2)}
    leader = winner(history, METHODS)
    changed = deepcopy(history)
    changed[METHODS.index(leader)]["evidence"][0]["watch_issue"] = "unavailable"
    for case, donors in (("stable", history), ("one_unavailable", changed)):
        for size in (1, 2, 3):
            for present in combinations(METHODS, size):
                actual = winner(donors, present)
                predicted = duel(edges, present)
                fallback = leader if leader in present else present[0]
                stats[case]["cases"] += 1
                stats[case]["duel_errors"] += predicted != actual
                stats[case]["leader_errors"] += fallback != actual
                stats[case]["cycles"] += predicted is None
print(json.dumps(stats))
