from importlib import import_module
from collections import Counter, defaultdict
import json

episodes = import_module("experiments.tide.085.run").episodes
table = defaultdict(Counter)
test = []
for version, _, names in episodes():
    pauses = []
    gap = 0
    for name in names:
        if name.startswith("assert"):
            pauses.append((name, gap))
            gap = 0
        else:
            gap += 1
    for i, (name, wait) in enumerate(pauses):
        first = pauses[0][1]
        step = min(5, i + 1)
        keys = [(), (step,), (name,), (step, (wait > first) - (wait < first))]
        end = int(i + 1 == len(pauses))
        if version:
            test.append((i, keys, end))
        else:
            for k in keys:
                table[k][end] += 1
out = {}
for group in ["all", "later"]:
    scores = Counter()
    n = 0
    for i, keys, end in test:
        if group == "later" and not i:
            continue
        n += 1
        for model, k in zip(["constant", "step", "type", "pause"], keys):
            counts = table[k]
            scores[model] += ((1 + counts[1]) / (2 + sum(counts.values())) - end)**2
    out[group] = dict(n=n, **{m: round(v/n, 5) for m, v in scores.items()})
print(json.dumps(out))
