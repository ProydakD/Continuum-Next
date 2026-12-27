from collections import Counter, defaultdict
from fractions import Fraction
import json
import runpy
from pathlib import Path

examples = runpy.run_path(str(Path(__file__).parents[1] / "031/run.py"))["examples"]

groups = defaultdict(set)
for file, keys, value in examples():
    groups[file, keys[0]].add(value)

scores = Counter()
for (file, name), values in sorted(groups.items()):
    if len(values) < 2:
        continue
    known = defaultdict(set)
    for (other, key), domain in groups.items():
        if other != file:
            known[key].update(domain)
    if name not in known:
        continue
    scores["eligible"] += 1
    counts = Counter(v for domain in known.values() for v in domain)
    overlap = {k: values & d for k, d in known.items()}
    if not any(overlap.values()):
        scores["abstain"] += 1
        continue
    simple = min(known, key=lambda k: (-len(overlap[k]), k))
    rare = min(known, key=lambda k: (-sum(Fraction(1, counts[v]) for v in overlap[k]), k))
    scores["simple"] += simple == name
    scores["rare"] += rare == name
    scores["changes"] += simple != rare
print(json.dumps(scores))
