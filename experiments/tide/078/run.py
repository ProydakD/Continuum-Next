import json
from collections import Counter
from importlib import import_module

model = import_module("experiments.tide.074.run")
files = model.corpus()
paint = import_module("experiments.tide.077.run")
from random import Random


rng = Random(7801)
ids = sorted({x for rows in files.values() for row in rows for x in row})
lottery = []
for _ in range(100):
    rng.shuffle(ids)
    lottery.append({a: i % 3 for i, a in enumerate(ids)})
scores = [0] * len(lottery)
trained = 0
for path, rows in files.items():
    idx = model.index(v for k, v in files.items() if k != path)
    mapping = paint.platforms(idx)[0]
    for row in rows:
        for a, b, c in zip(row, row[1:], row[2:]):
            if b not in mapping:
                continue
            trained += paint.pick(idx, a, c, mapping, mapping[b]) == b
            for i, random_map in enumerate(lottery):
                scores[i] += paint.pick(idx, a, c, random_map, random_map[b]) == b
scores.sort()
print(json.dumps(dict(trained=trained, blind_min=scores[0], blind_middle=scores[49:51],
                      blind_95=scores[94], blind_max=scores[-1],
                      blind_at_least=sum(s >= trained for s in scores))))
