import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()
from itertools import combinations


def platforms(idx):
    _, _, votes, prior = idx
    costs = Counter()
    for alternatives in votes.values():
        for a, b in combinations(sorted(alternatives), 2):
            costs[a, b] += min(alternatives[a], alternatives[b])
    order = sorted(prior, key=lambda a: (-prior[a], a))
    color = {}
    for a in order:
        def price(slot):
            return sum(costs[min(a, b), max(a, b)] for b, s in color.items() if s == slot)
        color[a] = min(range(3), key=price)
    return color, {a: i % 3 for i, a in enumerate(order)}, {a: a % 3 for a in order}, dict.fromkeys(order, 0)


def pick(idx, a, c, colors, platform):
    left, right, votes, prior = idx
    choices = (y for y in prior if colors[y] == platform)
    return max(choices, default=None, key=lambda y: (
        votes[a, c][y], (left[a][y]+0.1)*(right[c][y]+0.1)/prior[y], -y))


if __name__ == '__main__':
    score = Counter()
    for path, rows in files.items():
        idx = model.index(v for k, v in files.items() if k != path)
        maps = platforms(idx)
        for row in rows:
            for a, b, c in zip(row, row[1:], row[2:]):
                score['cases'] += 1
                score['unseen'] += b not in maps[0]
                for label, mapping in zip(['paint', 'popular', 'modulo', 'none'], maps):
                    score[label] += pick(idx, a, c, mapping, mapping.get(b, -1)) == b
    print(json.dumps(score))
