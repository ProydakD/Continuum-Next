"""Проверка различимости до отправки агентам."""
from itertools import combinations
import json

from cards import HERE, card, distance, tutorials

sets = tutorials()
data = json.loads((HERE.parent / "121/result.json").read_text(encoding="utf-8"))
rows = [r for r in data["rows"] if not r["abroad"]]
options = [p for p in combinations(rows, 4) if sum(r["action"] == "use" for r in p) == 2]
best = [p for p in options if distance(p) == distance(sets["s"])]
same = 0
for seed in range(404, 407):
    for group, subset in sets.items():
        assert (HERE / f"{group}{seed}.txt").read_text("utf-8") == card(subset, seed)
    same += card(sets["r"], seed) == card(sets["s"], seed)
print(json.dumps(dict(balanced=len(options), best=len(best), max_distance=distance(best[0]),
                      identical_pairs=same, sessions=0)))
