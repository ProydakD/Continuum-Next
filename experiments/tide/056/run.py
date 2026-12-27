import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
routes = import_module("experiments.tide.054.run")
splice = import_module("experiments.tide.055.run").splice


def lengthen(rows, count):
    for i in range(count):
        renamed = {"bridge_" + r: f"step{i}_{r}" for r in "ABCD"}
        rows = [dict(r, node=renamed.get(r["node"], r["node"]),
                     needs=[renamed.get(p, p) for p in r["needs"]]) for r in splice(rows)]
    return rows


def certify(rows, ram, runner, depth):
    if runner not in routes.eligible(rows, ram, depth):
        return False
    if routes.closure(rows, runner, depth) == routes.closure(rows, runner, depth + 1):
        return True
    return None


if __name__ == "__main__":
    counts = dict(tested=0, agreed=0, wrong_agreed=0, certified=0, wrong_certified=0, shallow=0)
    for k, original, ram in routes.snapshots():
        if k[0] < 5:
            continue
        rows = lengthen(original, 4)
        truth = routes.eligible(original, ram, 8)
        assert routes.eligible(rows, ram, 8) == truth
        for r in "ABCD":
            votes = {r in routes.eligible(rows, ram, d) for d in (2, 3, 4)}
            answer = certify(rows, ram, r, 2)
            counts["tested"] += 1
            counts["agreed"] += len(votes) == 1
            counts["wrong_agreed"] += (r in truth) not in votes
            counts["certified"] += answer is not None
            counts["wrong_certified"] += answer is not None and answer != (r in truth)
            counts["shallow"] += routes.closure(rows, r, 2) == routes.closure(rows, r, 3)
    print(json.dumps(counts))
