import json
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path

tasks = run_path(str(Path(__file__).parents[1] / "017/run.py"))["tasks"]

score = defaultdict(Counter)
for _, docs, events, _, first, second, option in tasks():
    support = {i for i, row in events if option in row and first not in row}
    for key, buy in (("always", True), ("change", second != option), ("three", len(support) >= 3)):
        if buy:
            score[key]["reads"] += 1
            score[key]["hits"] += first not in docs and option in docs

for row in score.values():
    row["balance"] = (100*row["hits"] - 15*row["reads"])/100

print(json.dumps(score))
