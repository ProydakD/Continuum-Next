from importlib import import_module
from collections import Counter, defaultdict
import json

episodes = import_module("experiments.tide.085.run").episodes
clock = import_module("experiments.tide.087.run")
step, pause = defaultdict(Counter), defaultdict(Counter)
test = []
for version, _, names in episodes():
    keys = list(clock.keys(names))
    for i, key in enumerate(keys):
        end = int(i+1 == len(keys))
        if version:
            test.append((key, end))
        else:
            step[key[0]][end] += 1
            pause[key][end] += 1
out = {}
for cost in (2, 3, 4):
    loss = Counter()
    for key, end in test:
        choices = {"always": True, "never": False,
                   "step": clock.predict(step[key[0]]) < 1/(1+cost),
                   "pause": clock.predict(pause[key]) < 1/(1+cost)}
        for name, expand in choices.items():
            loss[name] += cost * end if expand else 1-end
        loss["changes"] += choices["step"] != choices["pause"]
    out[cost] = loss
print(json.dumps(out))
