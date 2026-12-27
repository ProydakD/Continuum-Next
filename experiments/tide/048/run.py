import json
from copy import deepcopy
from importlib import import_module

river = import_module("experiments.tide.047.run")


def move(report, ambiguous):
    report = deepcopy(report)
    group = report["comparison"] = report.pop("history_effect")
    if ambiguous:
        report["shadow"] = {"skipped_as_repeat": []}
    return report


def detect(page, seed):
    names = set(page["totals"])
    zones = {(): page}
    zones.update({(k,): v for k, v in page.items() if isinstance(v, dict) and k != "totals"})
    addresses = {}
    visited = 0
    for name in sorted(names):
        for path in sorted(zones, key=lambda p: p != seed.get(name)):
            visited += 1
            if name in zones[path]:
                if name in addresses:
                    return None, visited
                addresses[name] = path
    return (addresses if addresses.keys() == names else None), visited


scores = {}
seeds = dict(fresh={}, city=river.learn(river.old))
for request, _ in river.new:
    if request["offset"] or not request["compare_history"]:
        continue
    parts = list(river.pages(request, 24576))
    if len(parts) < 2:
        continue
    full, = river.pages(request, 10**7)
    for name, seed in seeds.items():
        stats = scores.setdefault(name, dict(clear=0, blocked=0, visits=0, cases=0))
        for ambiguous in (False, True):
            changed = [move(p, ambiguous) for p in parts]
            paths, cost = detect(changed[0], seed)
            stats["visits"] += cost
            stats["cases"] += 1
            if ambiguous:
                stats["blocked"] += paths is None
            elif paths:
                stats["clear"] += river.merge(changed, paths) == move(full, False)
print(json.dumps(scores))
