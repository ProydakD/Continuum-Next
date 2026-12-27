import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()
paint = import_module("experiments.tide.077.run")

def order(idx, a, c):
    left, right, votes, prior = idx
    return sorted(prior, key=lambda y: (-votes[a, c][y],
                  -(left[a][y]+0.1)*(right[c][y]+0.1)/prior[y], y))


def send(ranked, b):
    return ranked.index(b) % 3 if b in ranked else None


def receive(ranked, slot):
    return None if slot is None else ranked[slot]


if __name__ == '__main__':
    score = Counter()
    for path, rows in files.items():
        idx = model.index(v for k, v in files.items() if k != path)
        prior = idx[-1]
        frequent = sorted(prior, key=lambda y: (-prior[y], y))
        for row in rows:
            for a, b, c in zip(row, row[1:], row[2:]):
                score['cases'] += 1
                for label, ranking in [('carousel', order(idx, a, c)), ('global', frequent)]:
                    slot = send(ranking, b)
                    score[label] += receive(ranking, slot) == b
                    score[label + '_unknown'] += slot is None
    print(json.dumps(score))
