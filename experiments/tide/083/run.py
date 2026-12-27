from importlib import import_module
import json

lab = import_module("experiments.tide.081.run")
rows = lab.events()
from statistics import median_low
from collections import Counter

age = Counter()
past = []
out = Counter()
for i, (topic, files, tests, _) in enumerate(rows):
    tick = min(age[f] for f in files)
    if i >= len(rows)//3:
        peers = [r for r in past if r[0] != topic]
        base = median_low([r[-1] for r in peers])
        for name, pos, value in [("tick", 1, tick), ("size", 2, len(files))]:
            sample = [r[-1] for r in peers if r[pos] == value]
            estimate = median_low(sample) if sample else base
            out[name] += abs(estimate - len(tests))
            out[name + "_changes"] += estimate != base
            out[name + "_covered"] += bool(sample)
        out["base"] += abs(base - len(tests))
    age.update(files)
    past.append((topic, tick, len(files), len(tests)))
print(json.dumps(out))
