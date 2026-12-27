from collections import Counter
import gzip
import json
from pathlib import Path


def bounds(rows, candidate, control):
    a, b = rows[candidate], rows[control]
    assert a["assigned"] == b["assigned"]
    x, y = a["correct_actions"], b["correct_actions"]
    return max(0, x-y), min(x, a["assigned"]-y)


def score(group):
    root = Path("artifacts/cn-next-01") / group / "long/own"
    data = json.loads((root / "metrics.json").read_bytes())
    wins = Counter()
    with gzip.open(root / "pairs.jsonl.gz") as stream:
        for row in map(json.loads, stream):
            wins[row["control"]] += row["left"]["correct_final"] and not row["right"]["correct_final"]
    spans = ["1-20", "21-50", "51-100"]
    assert data["steps"] == 100
    changes = {}
    misses = 0
    for control, actual in wins.items():
        key = data["candidate"], control
        low, high = bounds(data["arms"], *key)
        parts = [bounds(data["slices"][s], *key) for s in spans]
        lo, hi = map(sum, zip(*parts))
        misses += not low <= lo <= actual <= hi <= high
        if lo > low or hi < high:
            changes[control] = [low, high, lo, hi, actual]
    return dict(pairs=len(wins), misses=misses, narrowed=len(changes),
                examples=list(changes.items())[:2])


if __name__ == "__main__":
    print(json.dumps({g: score(g) for g in ("e5", "replay", "confirmation/study")}))
