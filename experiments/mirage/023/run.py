"""Фазы фиксированы только в начале; нет обмена после коллизии."""
import json
from itertools import product


def scan(size, steps):
    total = starving = 0
    worst = size
    for phases in product(range(size), repeat=len(steps)):
        wins = [0] * len(steps)
        for t in range(size):
            positions = [(p + t * s) % size for p, s in zip(phases, steps)]
            for i, site in enumerate(positions):
                wins[i] += positions.count(site) == 1
        total += sum(wins)
        worst = min(worst, min(wins))
        starving += wins.count(0)
    return dict(total=total, worst=worst, starving=starving)


print(json.dumps({n: dict(equal=scan(n, (1, 1, 1)), rhythms=scan(n, (1, 2, 3)))
                  for n in (5, 6)}))
