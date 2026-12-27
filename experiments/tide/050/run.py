from unittest.mock import patch
from copy import deepcopy
from importlib import import_module
import json

river = import_module("experiments.tide.047.run")
routes = river.learn(river.old)


def group(report, key):
    path = routes[key]
    return report[path[0]][key] if path else report[key]


def miniature():
    result = {"history_effect": {}}
    for key, path in routes.items():
        values = next(group(r, key) for _, r in river.old if key in r["totals"] and group(r, key))
        row = dict(list(values.items())[:1]) if isinstance(values, dict) else values[:1]
        (result[path[0]] if path else result)[key] = deepcopy(row)
    return result


def exchange(report):
    report["skipped"], report["warnings"] = report["warnings"], report["skipped"]


def page(source, offset, drift=False):
    data = deepcopy(source)
    if drift:
        exchange(data)
    result = river.planning_report.explain(data, data.pop("observations"), offset, "a" * 64)
    if drift:
        exchange(result)
        exchange(result["totals"])
    return result


def survey(source):
    alive = set(routes)
    order = []
    for offset in range(1, len(routes) + 1):
        view = page(source, offset)
        rest = {k for k in routes if group(view, k)}
        key, = alive - rest
        order.append(key)
        alive = rest
    return order


def town(size):
    source = miniature()
    for key in ("ranked", "attempts"):
        row, = source[key]
        source[key] = [dict(row, id=f"street-{i:04d}") for i in range(size)]
    return source


def find(source, target, order, drift):
    first = page(source, 0, drift)
    calls = 1
    if order and not group(first, target):
        totals = first["totals"]
        offset = sum(totals[k] for k in order[:order.index(target)])
        jump = page(source, offset, drift)
        calls += 1
        if len(group(jump, target)) == totals[target]:
            return group(jump, target)[0], calls
    while not group(first, target):
        first = page(source, first["next_offset"], drift)
        calls += 1
    return group(first, target)[0], calls


learned = survey(miniature())
scores = {}
for strategy, order in dict(walk=None, alphabet=sorted(routes), city=learned).items():
    costs = dict(fixed=0, moved=0, errors=0, queries=0)
    for size in (300, 450, 600):
        source = town(size)
        for moved in (False, True):
            with patch.object(river.planning_report, "_LIMIT", 10**7):
                reference = page(source, 0, moved)
                assert reference["next_offset"] is None
            for target in ("skipped", "warnings", "remaining_hypotheses", "excluded_hypotheses"):
                found, calls = find(source, target, order, moved)
                costs["fixed" if not moved else "moved"] += calls
                costs["errors"] += found != reference[target][0]
                costs["queries"] += 1
    costs["total"] = costs["fixed"] + costs["moved"] + (len(order) if strategy == "city" else 0)
    scores[strategy] = costs
print(json.dumps(dict(order=learned, scores=scores)))
