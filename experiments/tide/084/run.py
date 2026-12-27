from importlib import import_module
import json

lab = import_module("experiments.tide.081.run")
rows = lab.events()
from collections import Counter
from itertools import combinations, product

age, seen = Counter(), set()
cases = []
for i, (_, files, tests, _) in enumerate(rows):
    pairs = set(combinations(files, 2))
    ticks = [1 + age[f] for f in files]
    if i >= len(rows)//3:
        cases.append((len(files), max(ticks)/min(ticks),
                      len(pairs - seen)/max(len(pairs), 1), len(tests) > 1))
    seen.update(pairs)
    age.update(files)
positive = [c for c in cases if c[-1]]
negative = [c for c in cases if not c[-1]]
out = {"positive": len(positive)}
for label in ("all", "equal"):
    compare = [(a, b) for a, b in product(positive, negative)
               if label == "all" or a[0] == b[0]]
    out[label] = {"pairs": len(compare)}
    for j, name in enumerate(("size", "stretch", "novelty")):
        wins = sum((a[j] > b[j]) + (a[j] == b[j])/2 for a, b in compare)
        out[label][name] = round(wins/len(compare), 4) if compare else None
print(json.dumps(out))
