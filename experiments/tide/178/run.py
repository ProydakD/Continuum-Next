from collections import Counter
import gzip
import json
from pathlib import Path
from importlib import import_module

bounds = import_module("experiments.tide.177.run").bounds
spans = ["1-20", "21-50", "51-100"]


def load(group, mode):
    root = Path("artifacts/cn-next-01") / group / "long" / mode
    data = json.loads((root / "metrics.json").read_bytes())
    wins = Counter()
    with gzip.open(root / "pairs.jsonl.gz") as stream:
        for x in map(json.loads, stream):
            index = (x["step"] > 20) + (x["step"] > 50)
            wins[x["control"], index] += x["left"]["correct_final"] and not x["right"]["correct_final"]
    cells = {}
    for key, actual in wins.items():
        control, i = key
        lo, hi = bounds(data["slices"][spans[i]], data["candidate"], control)
        cells[key] = (hi-lo, actual-lo)
    return cells


def score(group):
    past, now = load(group, "common"), load(group, "own")
    totals = Counter()
    for control in sorted({c for c, i in now}):
        choices = [((c, i), width, gain) for (c, i), (width, gain) in sorted(now.items()) if c == control]

        def predict(choice):
            key, width, _ = choice
            prior_width, prior_gain = past[key]
            return width * prior_gain / max(1, prior_width)

        totals["history"] += max(choices, key=predict)[2]
        totals["width"] += max(choices, key=lambda x: x[1])[2]
        totals["longest"] += choices[-1][2]
        totals["oracle"] += max(x[2] for x in choices)
    return totals


print(json.dumps({g: score(g) for g in ("e5", "replay", "confirmation/study")}))
