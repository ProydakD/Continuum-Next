import json
from pathlib import Path
from fractions import Fraction
from itertools import combinations


def rates(row):
    return (Fraction(row["solved"], row["solvable"]),
            Fraction(row["correct_refusals"], row["required_refusals"]))


def evaluate(part):
    arms = json.loads((Path("artifacts/cn-next-01") / part / "metrics.json").read_bytes())["arms"]
    errors = 0
    values = {}
    for name, row in arms.items():
        p = Fraction(row["required_refusals"], row["assigned"])
        a, b = values[name] = rates(row)
        errors += float((1-p)*a + p*b) != row["accuracy"]
    flips = []
    pairs = 0
    for left, right in combinations(values, 2):
        pairs += 1
        x, y = (a-b for a, b in zip(values[left], values[right]))
        if x*y < 0 and arms[left]["accuracy"] != arms[right]["accuracy"]:
            flips.append([left, right, str(x/(x-y))])
    return dict(pairs=pairs, errors=errors, flips=len(flips), example=flips[:1])


if __name__ == "__main__":
    print(json.dumps({g: evaluate(g) for g in ("e5/pilot/common", "replay/pilot/common",
                      "e5/long/own", "replay/long/own", "confirmation/study/long/own")}))
