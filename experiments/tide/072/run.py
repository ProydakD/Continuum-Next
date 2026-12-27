import json
from collections import Counter
from importlib import import_module

source = import_module("experiments.tide.071.run")
rows = source.corpus()

def formulas(row):
    for i in range(3, len(row)):
        a, b, c = block = row[i-3:i]
        ref = next((j for j in (2, 1, 0) if block[j] == row[i]), -1)
        yield (a == b, b == c, a == c), ref, block, row[i]


total = Counter()
for row in rows:
    total.update((key, ref) for key, ref, *_ in formulas(row))

score = Counter()
for k, row in enumerate(rows):
    train = total - Counter((key, ref) for key, ref, *_ in formulas(row))
    _, edges = source.calendar(rows[:k] + rows[k+1:])
    for key, ref, block, target in formulas(row):
        rule = source.mode({j: train[key, j] for j in range(-1, 3)})
        base = source.mode(edges[block[-1]])
        guess = base if rule < 0 else block[rule]
        score['windows'] += 1
        score['relative'] += rule >= 0
        score['formula'] += guess == target
        score['transition'] += base == target
        score['copy'] += block[-1] == target
print(json.dumps(score))
