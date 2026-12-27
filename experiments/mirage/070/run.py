import json
from itertools import product


def apply(state, action):
    return state + 1 if action == "+" else int(action)


def clean(trace):
    actual = expected = 0
    undo = []
    for kind, op in trace:
        before = actual
        actual = apply(actual, op)
        if kind == "keep":
            expected = apply(expected, op)
        else:
            undo.append((before, actual))
    writes = 0
    for before, after in reversed(undo):
        if actual == after and before != after:
            actual = before
            writes += 1
    return expected, actual, writes


actions = list(product(("temp", "keep"), ("1", "2", "+")))
cases = errors = baseline = writes = harmed = 0
examples = {}
for trace in product(actions, repeat=3):
    if len({k for k, _ in trace}) != 2:
        continue
    cases += 1
    target, final, cost = clean(trace)
    writes += cost
    baseline += target != 0
    if target != final:
        errors += 1
        harmed += target != 0
        category = "relative" if ("keep", "+") in trace else "literal"
        examples.setdefault(category, dict(trace=trace, target=target, actual=final))

print(json.dumps(dict(cases=cases, snapshot_errors=baseline, errors=errors,
                      lost_intent=harmed, undo_writes=writes, examples=examples)))
