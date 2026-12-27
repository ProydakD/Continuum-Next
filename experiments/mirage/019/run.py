"""Два независимых прогона; единица ожидания = 1/16 ответа."""
import json
from itertools import product


def gain(p, own, peer):
    collision = p[own] * p[peer] if peer == own else 0
    return 4 * p[own] - 2 * collision


def coverage(p, i, j):
    return 4 * (p[i] + p[j]) - (p[i] * p[j] if i == j else 0)


indices = range(3)
worse = better = missing = 0
witness = None
for p in product((1, 2, 3), repeat=3):
    i = p.index(max(p))
    control = coverage(p, i, i)
    equilibria = [(coverage(p, a, b), a, b) for a, b in product(indices, repeat=2)
                  if all(gain(p, a, k2) >= gain(p, k, k2)
                         for a, k2 in ((a, b), (b, a)) for k in indices)]
    if not equilibria:
        missing += 1
        continue
    worst, a, b = min(equilibria)
    better += worst > control
    worse += worst < control
    if worst < control and witness is None:
        witness = dict(p=p, pair=[a, b], control=control, worst=worst)
print(json.dumps(dict(worse=worse, better=better, missing=missing, witness=witness)))
