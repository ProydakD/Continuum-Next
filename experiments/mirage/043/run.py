"""Each simulated owner holds their own receipt outside project memory."""
from itertools import product
import json


def fold(times):
    return sum(times), len(times), max(times)


def observe(state):
    total, n, peak = state
    return total / n, peak


def refund(state, receipt):
    total, n, peak = state
    subtotal, count, removed_peak = receipt
    return total - subtotal, n - count, peak if removed_peak < peak else None


scores = {k: dict(mean=0, maximum=0, abstain=0) for k in ("unchanged", "refund")}
cases = 0
for times in product((1, 3, 8), repeat=4):
    state = fold(times)
    target = observe(fold(times[2:]))
    for name, result in (("unchanged", state), ("refund", refund(state, fold(times[:2])))):
        mean, maximum = observe(result)
        scores[name]["mean"] += mean == target[0]
        scores[name]["maximum"] += maximum == target[1]
        scores[name]["abstain"] += maximum is None
    cases += 1
print(json.dumps(dict(cases=cases, methods=scores)))
