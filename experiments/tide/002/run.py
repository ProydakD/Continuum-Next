import json
from importlib import import_module

music = import_module("experiments.tide.001.run")

sessions = []
for file, calls in music.traces():
    a, b, c = [x.func.attr for x in calls[-3:]]
    sessions.append((file, (None, b, a == b), b == c))

scores = {}
for i, method in enumerate(["global", "name", "rhythm"]):
    errors = []
    for file, keys, outcome in sessions:
        sample = [y for f, k, y in sessions if f != file and keys[i] == k[i]]
        p = (1 + sum(sample)) / (2 + len(sample))
        errors.append((p - outcome) ** 2)
    scores[method] = round(sum(errors) / len(errors), 5)
print(json.dumps(dict(brier=scores, repeats=sum(y for _, _, y in sessions))))
