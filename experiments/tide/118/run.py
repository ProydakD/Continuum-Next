import json
from pathlib import Path
from runpy import run_path

kit = run_path(str(Path(__file__).parents[1] / "117/run.py"))
broken, candidates, replay = (kit[k] for k in ("broken", "candidates", "replay"))


def setup():
    rows, shocks, _, _ = broken()
    rows = sorted(rows, key=lambda row: (row["kind"] != "claim", row["id"].endswith("sla")))
    versions = dict(candidates(rows))
    return versions, shocks


def ask(rows, batch):
    return replay(rows, [batch])[5]


def partition(versions, batch):
    groups = {}
    for edge, rows in versions.items():
        key = tuple(sorted(ask(rows, batch).items()))
        groups.setdefault(key, []).append(edge)
    return groups


if __name__ == "__main__":
    versions, shocks = setup()
    true_edge = ("asla", "aclock")
    oracle = versions[true_edge]
    joint = sum(shocks, [])
    target = ask(oracle, joint)
    matches = {edge: rows for edge, rows in versions.items() if ask(rows, joint) == target}
    splits = [partition(matches, batch) for batch in shocks]
    costs = [max(map(len, split.values())) for split in splits]
    best = costs.index(min(costs))
    observation = tuple(sorted(ask(oracle, shocks[best]).items()))
    winners = splits[best][observation]
    parents = [row["id"] for row in oracle if row["kind"] == "claim"]
    nearest = parents[parents.index(true_edge[0])-1]
    print(json.dumps(dict(joint=list(matches), costs=costs, best=best, winners=winners,
                          exact=winners == [true_edge], nearest=nearest)))
