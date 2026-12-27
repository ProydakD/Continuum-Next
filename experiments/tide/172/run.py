import json
from pathlib import Path
from math import isclose

root = Path("artifacts/cn-next-01")


def cells(groups, part):
    for group in groups:
        obj = json.loads((root / group / part / "metrics.json").read_bytes())
        for row in obj["comparisons"].values():
            for name, x in row.items():
                if name.endswith("_reduction"):
                    yield x["candidate"], x["control"], x["effect"]


def misses(rows, formula):
    errors = 0
    for a, b, actual in rows:
        value = None if None in (a, b) else formula(a, b)
        if value is None or actual is None:
            errors += value != actual
        else:
            errors += not isclose(value, actual, abs_tol=1e-12)
    return errors


groups = ["e5", "replay"]
train = list(cells(groups, "pilot/common"))
test = list(cells(groups + ["confirmation/study"], "long/own"))
rules = dict(delta=lambda a, b: b-a, relative=lambda a, b: (b-a)/b if b else None,
             filled=lambda a, b: (b-a)/b if b else 0)
fit = {k: misses(train, f) for k, f in rules.items()}
print(json.dumps(dict(train=len(train), fit=fit, chosen=[k for k in fit if not fit[k]],
                      test=len(test), undefined=sum(c is None for a, b, c in test),
                      errors={k: misses(test, f) for k, f in rules.items()})))
