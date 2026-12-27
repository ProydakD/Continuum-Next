import json
from pathlib import Path
from itertools import permutations

root = Path("artifacts/cn-next-01")
gold = dict(quality=("solved", "solvable"), accuracy=("correct_actions", "assigned"),
            repeats_per_assignment=("repeats", "assigned"))


def infer(paths, metric):
    possible = None
    for path in paths:
        for row in json.loads((root / path / "metrics.json").read_bytes())["arms"].values():
            fields = [k for k, v in row.items() if type(v) is int]
            fits = {(a, b) for a, b in permutations(fields, 2)
                    if row[b] and row[a] / row[b] == row[metric]}
            possible = fits if possible is None else possible & fits
    return possible


target = ["confirmation/study/long/own"]
history = ["e5/pilot/common", "replay/pilot/common"]
out = {}
for metric, expected in gold.items():
    now = infer(target, metric)
    past = infer(history, metric)
    out[metric] = dict(local=sorted(now), history=sorted(past),
                       joint=sorted(now & past), exact=now & past == {expected})
print(json.dumps(out))
