import json
from pathlib import Path
from itertools import combinations
from importlib import import_module

rates = import_module("experiments.tide.179.run").rates


def read(part):
    path = Path("artifacts/cn-next-01/e5") / part / "metrics.json"
    return json.loads(path.read_bytes())["arms"]


def sign(x):
    return int(x > 0) - int(x < 0)


def stress(row):
    solved, refused = rates(row)
    return (3*solved + 2*refused)/5


pilots = [read("pilot/" + mode) for mode in ("common", "own")]
current = read("long/own")
queries = errors = baseline = ties = total = 0
receipt = []
opened = set()
single_queries = single_errors = 0
for left, right in combinations(current, 2):
    total += 1
    original = sign(current[left]["accuracy"] - current[right]["accuracy"])
    history = [sign(stress(p[left]) - stress(p[right])) for p in pilots]
    ask = not original or history != [original, original]
    queries += ask
    if ask:
        opened.update((left, right))
    single = not original or history[-1] != original
    single_queries += single
    actual = sign(stress(current[left]) - stress(current[right]))
    prediction = actual if ask else original
    single_errors += not single and original != actual
    errors += prediction != actual
    baseline += original != actual
    ties += actual == 0
    if original != actual:
        receipt.append(dict(pair=[left, right], queried=ask, pilots=history, before=original,
                            after=actual, gap=str(stress(current[left])-stress(current[right]))))
print(json.dumps(dict(total=total, queries=queries, errors=errors, baseline=baseline, ties=ties,
                      opened_arms=len(opened), total_arms=len(current),
                      own_only=dict(errors=single_errors, queries=single_queries),
                      full_read=dict(errors=0, queries=total), reversals=receipt[:5])))
