import json
import subprocess


def example(name):
    return json.loads(subprocess.check_output(["git", "show", "e80a19d:examples/" + name + ".json"]))

from itertools import product
from continuum_next.ledger import Ledger
from continuum_next.planning import recommend


def routes(pool, plans):
    if len(pool) == 1:
        yield {"stop": 0}, dict.fromkeys(pool, 0)
        return
    for p in plans:
        if not pool.issubset(p["hypotheses"]):
            continue
        branches = {row["id"]: pool.difference(row["excludes"]) for row in p["outcomes"]}
        branches = {k: v for k, v in branches.items() if v}
        if len(branches) < 2:
            continue
        assert sum(map(len, branches.values())) == len(pool)
        for sub in product(*(routes(group, plans) for group in branches.values())):
            tree = {p["id"]: {name: s[0] for name, s in zip(branches, sub)}}
            times = {key: p["seconds"] + elapsed for _, costs in sub for key, elapsed in costs.items()}
            yield tree, times


def run():
    rows = example("plan")
    plans = [p for p in rows if p["kind"] == "experiment" and not p["cost"]]
    pool = {r["id"] for r in rows if r["kind"] == "claim"}
    ledger = Ledger()
    ledger.publish(rows, "author", 2)
    packet = ledger.packet(dict(workspace="lab", id="new", revision=2, head="notes"))
    first = recommend(packet, version="v1", conditions="export-16", max_cost=0)["recommended"]
    paths = list(routes(pool, plans))
    policies = {}
    for mode, weights in [("uniform", dict.fromkeys(pool, 1)), ("late", dict.fromkeys(pool, 1) | {"writer": 20})]:
        def mean(costs):
            return sum(weights[k] * t for k, t in costs.items()) / sum(weights.values())
        policies[mode] = [dict(first=next(iter(tree)), seconds=costs, expected=mean(costs),
                               worst=max(costs.values())) for tree, costs in paths]
    uniform = policies["uniform"]
    full = min((i for i, (tree, _) in enumerate(paths)
                if all("stop" in s for s in next(iter(tree.values())).values())), key=lambda i: uniform[i]["worst"])
    return dict(policies=policies, recommended=first, shortest_full=full,
                minimax=min(range(len(paths)), key=lambda i: uniform[i]["worst"]),
                learned={m: min(range(len(paths)), key=lambda i: rows[i]["expected"]) for m, rows in policies.items()})


print(json.dumps(run()))
