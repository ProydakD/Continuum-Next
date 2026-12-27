"""Полный перебор взаимовыгодных перестановок."""
import json
from itertools import permutations, product


def best(needs, pairs_only):
    candidates = []
    for order in permutations(range(len(needs))):
        if pairs_only and any(order[j] != i for i, j in enumerate(order)):
            continue
        moved = [(i, j) for i, j in enumerate(order) if i != j]
        if all(needs[j] == i and needs[i] != i for i, j in moved):
            resets = sum(needs[j] != i for i, j in enumerate(order))
            candidates.append((resets, len(moved)))
    return min(candidates)


counts = dict(cases=0, improved=0, pair_resets=0, ring_resets=0, extra_moves=0)
for demand in product(range(4), repeat=4):
    a, b = best(demand, True)
    x, y = best(demand, False)
    counts["cases"] += 1
    counts["improved"] += x < a
    counts["pair_resets"] += a
    counts["ring_resets"] += x
    counts["extra_moves"] += y - b
print(json.dumps(counts))
