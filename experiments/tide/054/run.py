import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
archive = import_module("experiments.tide.053.run")


def snapshots(folder="formats-01", arm="records"):
    for row in base.load("trials", folder):
        if row["role"] == "read" and row["arm"] == arm:
            payload = json.loads(row["request"]["input"])
            snapshot = payload["snapshot"]
            if arm == "records":
                rows = snapshot["records"]
            else:
                rows = [dict(zip(snapshot["fields"], values))
                        for group in snapshot["blocks"].values() for values in group]
                for r in rows:
                    r["stance"] = {"+": "supports", "-": "contradicts"}[r["stance"]]
            yield base.key(row), rows, payload["query"]["ram_budget"]


def closure(rows, runner, depth):
    nodes = {runner}
    for _ in range(depth):
        nodes |= {p for r in rows if r["node"] in nodes for p in r["needs"]}
    return nodes


def citations(rows, nodes):
    return {r["source"] for r in rows if r["node"] in nodes and not r["withdrawn"]
            and r["stance"] == "supports"}


def eligible(rows, budget, depth):
    good = {r["node"] for r in rows if not r["withdrawn"] and r["stance"] == "supports"}
    bad = {r["node"] for r in rows if not r["withdrawn"] and r["stance"] == "contradicts"}
    return {r["node"] for r in rows if r["node"] in "ABCD" and r["ram"] <= budget
            and closure(rows, r["node"], depth) <= good - bad}


if __name__ == "__main__":
    groups = archive.answers()
    data = list(snapshots())
    fit = {d: sum(any(citations(rows, closure(rows, r, d)) == set(groups[k]["table"]["sources"])
                      for r in "ABCD") for k, rows, _ in data if k[0] < 5) for d in range(5)}
    depth = max(fit, key=fit.get)
    test = {d: sum(eligible(rows, ram, d) == set(groups[k]["records"]["eligible"])
                   for k, rows, ram in data if k[0] >= 5) for d in (0, 1, depth, 8)}
    print(json.dumps(dict(fit=fit, chosen=depth, correct_of_10=test)))
