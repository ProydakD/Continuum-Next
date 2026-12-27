import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

from collections import Counter


def profile(value, depth=0):
    kind = type(value).__name__
    result = Counter({(depth, kind): 1})
    children = value.values() if isinstance(value, dict) else (
        value if isinstance(value, list) else ())
    for child in children:
        result.update(profile(child, depth + 1))
    return result


def distance(a, b):
    return (a - b).total() + (b - a).total()


def read(folder, name):
    return json.loads((folder / name).read_text(encoding="utf-8-sig"))


shapes = [profile(read(p, "result.json")) for p in trials]
labels = [read(p, "record.json")["verdict"] == "signal" for p in trials]
table = {"press": Counter(), "majority": Counter()}
for i, true in enumerate(labels):
    other = [j for j in range(len(labels)) if j // 10 != i // 10]
    nearest = sorted(other, key=lambda j: distance(shapes[i], shapes[j]))[:5]
    for method, group in [("press", nearest), ("majority", other)]:
        predicted = sum(labels[j] for j in group) * 2 > len(group)
        table[method]["tp" if true and predicted else "fn" if true else
                      "fp" if predicted else "tn"] += 1

for scores in table.values():
    scores["correct"] = scores["tp"] + scores["tn"]
    scores["balanced"] = round((scores["tp"] / sum(labels) +
                                scores["tn"] / labels.count(False)) / 2, 4)
print(json.dumps(table))
