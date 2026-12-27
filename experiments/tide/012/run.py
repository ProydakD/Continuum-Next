import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

history = run_path(str(Path(__file__).parents[1] / "011/run.py"))["history"]

def rate(xs):
    return (sum(xs) + 1) / (len(xs) + 2)


all_events, pool, seen = [], defaultdict(list), set()
loss, counts = Counter(), Counter()
for i, (_, source, tests, _) in enumerate(history()):
    fresh = bool(set(source) - seen)
    new = bool(set(tests) - seen)
    seen.update(source + tests)
    if not tests:
        continue
    if i >= 25:
        counts["n"] += 1
        counts["new"] += new
        counts["fresh"] += fresh
        for key, xs in (("general", all_events), ("recent", all_events[-10:]), ("pool", pool[fresh])):
            loss[key] += (rate(xs) - new)**2
    pool[fresh].append(new)
    all_events.append(new)

print(json.dumps(dict(counts=counts, mse={k: round(v/counts["n"], 5) for k, v in loss.items()})))
