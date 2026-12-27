import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

tasks = run_path(str(Path(__file__).parents[1] / "017/run.py"))["tasks"]

credits = Counter()
for _, docs, _, _, first, second, option in tasks():
    if first not in docs:
        credits[option] += option in docs
        credits[second] -= second in docs

print(json.dumps(dict(net=credits.total(), floor=credits.total()-max(credits.values()),
                      contributors=len(+credits), effects={d: n for d, n in credits.items() if n})))
