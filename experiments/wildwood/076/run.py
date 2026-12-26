"""Сигнал measured означает прохождение ровно данной проверки Watch."""
from itertools import permutations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_cn_openapi import OpenAPITests, spec

checks = ["nonnegative_integer", "positive_integer", "integer", "number", "zero_allowed",
          "zero_forbidden", "nonnullable", "required"]


def run():
    case = OpenAPITests()
    case.setUp()
    try:
        watch = case.watch(*(spec(f"sensor{i}", check) for i, check in enumerate(checks)))

        def observe(schemas):
            for schema in schemas:
                case.schemas["Count"] = schema
                case.write()
                results = watch.observe()
                assert len(results) == len(checks)
                yield {name for name, result in zip(checks, results) if result["state"] == "measured"}

        waking = [dict(type="integer", minimum=m) for m in (0, 1)]
        dreams = [dict(type=t, minimum=m) for t, m in
                  product(["integer", "number", ["integer", "null"]], [-1, 0, 1])]
        transfer = [dict(type=t, **bounds) for t, bounds in product(
            ["integer", "number", ["integer", "null"]],
            [dict(enum=e) for e in [[-2], [0], [1, 3], [-3, 0], [-1, 1]]] +
            [dict(maximum=v) for v in [-2, 0, 1]])]
        awake = learn(list(observe(waking)))
        asleep = awake & learn(list(observe(dreams)))
        targets = list(observe(transfer))
        return dict(transfer=len(targets), awake=score(awake, targets), sleep=score(asleep, targets),
                    silent=score(set(), targets))
    finally:
        case.doCleanups()


def learn(sets):
    return {(a, b) for a, b in permutations(checks, 2)
            if any(a in s for s in sets) and all(a not in s or b in s for s in sets)}


def score(laws, targets):
    good = bad = 0
    witness = None
    for i, target in enumerate(targets):
        for a, b in sorted(laws):
            if a in target:
                if b in target:
                    good += 1
                else:
                    bad += 1
                    witness = witness or [i, a, b]
    return dict(rules=len(laws), true=good, false=bad, first_failure=witness)


print(json.dumps(run()))
