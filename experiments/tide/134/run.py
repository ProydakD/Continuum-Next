import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
from itertools import combinations

wave = ["supported", "needs_review", "supported"]


def subsets(batches):
    index = [(i, row) for i, batch in enumerate(batches) for row in batch]
    for size in range(len(index)+1):
        for subset in combinations(index, size):
            parts = [[] for _ in batches]
            for i, row in subset:
                parts[i].append(row)
            if all(parts):
                yield parts


def trajectory(batches, target):
    from continuum_next.ledger import Ledger
    ledger = Ledger()
    values = []
    for i, batch in enumerate(batches):
        try:
            ledger.publish(batch, "a", i+3)
        except ValueError:
            return []
        rows = ledger.packet(dict(workspace="lab", id="task", revision=i+3, head="0"*64, version="v"))
        values.append(next((r["state"] for r in rows["claims"] if r["id"] == target), None))
    return values


def size(batches):
    return sum(map(len, batches))


def first(batches, target, wanted):
    for n, parts in enumerate(subsets(batches), 1):
        if trajectory(parts, target) == wanted:
            return n, parts
    return 0, []


if __name__ == "__main__":
    sample = p.project(t.capture(t.cases[0]))
    target = sample[0][2]["id"]
    # В открытом тесте ровно одна независимая пара — other и её замер.
    closure = [[r for r in batch if r.get("id") != "r3" and r.get("claim") != "r3"] for batch in sample]
    count, best = first(sample, target, wave)
    print(json.dumps(dict(total=size(sample), closure=size(closure), best=size(best), tried=count,
                          original=trajectory(sample, target), replay=[s[target] for s in m.replay(best)],
                          ids=[[r.get("id", "w") for r in batch] for batch in best])))
