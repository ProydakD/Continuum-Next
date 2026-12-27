import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
routes = import_module("experiments.tide.054.run")


def splice(rows):
    changed = []
    for row in rows:
        if row["node"] in "ABCD" and row["needs"]:
            bridge = "bridge_" + row["node"]
            changed.append(dict(row, node=bridge, source=bridge, withdrawn=False, stance="supports"))
            row = dict(row, needs=[bridge])
        changed.append(row)
    return changed


if __name__ == "__main__":
    counts = dict(tested=0, short_errors=0, allowed=0, depth_guard=0, wrong_allowed=0)
    for k, original, ram in routes.snapshots():
        if k[0] < 5:
            continue
        rows = splice(original)
        truth = routes.eligible(original, ram, 8)
        assert routes.eligible(rows, ram, 8) == truth
        answers = [routes.eligible(rows, ram, d) for d in (2, 3, 4)]
        ok = all(a == answers[0] for a in answers)
        shallow = all(routes.closure(rows, r, 2) == routes.closure(rows, r, 8) for r in "ABCD")
        counts["tested"] += 1
        counts["short_errors"] += answers[0] != truth
        counts["allowed"] += ok
        counts["depth_guard"] += shallow
        counts["wrong_allowed"] += ok and answers[0] != truth
    print(json.dumps(counts))
