import json
from importlib import import_module

base = import_module("experiments.tide.051.run")
from collections import Counter
from itertools import product

checks = import_module("experiments.tide.057.run")
policies = list(product((0, 1, 2), (False, True), (False, True), (False, True)))


def predict(group, policy):
    depth, withdraw, veto, small = policy
    journal, query, prices = checks.unpack(group)
    rows = journal["initial"] + journal["changes"]
    gone = {r["target"] for r in rows if withdraw and r["kind"] == "withdraw"}
    deps = {r["id"]: set(r["requires"]) for r in rows if r["kind"] == "claim"}
    evidence = [r for r in rows if r["kind"] == "evidence" and r["id"] not in gone]
    live = {r["claim"] for r in evidence if r["stance"] == "supports"}
    if veto:
        live -= {r["claim"] for r in evidence if r["stance"] == "contradicts"}
    for _ in range(depth):
        live = {r for r in live if deps[r] <= live}
    active = live & set(prices)
    capacity = [prices[r][0] * query["hours"] for r in active]
    return active, sum(c for c in capacity if small or c >= query["demand"])


def test(groups, candidates):
    assert candidates
    correct = wrong = 0
    for group in groups:
        options = [predict(group, p)[0] for p in candidates]
        truth = checks.truth(group)
        for r in "ABCD":
            votes = {r in lines for lines in options}
            if len(votes) == 1:
                correct += (r in truth) in votes
                wrong += (r in truth) not in votes
    return dict(correct=correct, wrong=wrong, policies=len(candidates))


if __name__ == "__main__":
    groups = checks.worlds()
    pool = {}
    for i, g in enumerate(groups[:8]):
        if g["next"]["correct"]["total"]:
            pool[i] = {p: predict(g, p)[1] for p in policies}
    split = {i: sum(n*n for n in Counter(v.values()).values()) for i, v in pool.items()}
    chosen = min(split, key=split.get)
    results = {i: test(groups[8:], [p for p, t in v.items()
                                   if t == groups[i]["next"]["answer"]["total"]])
               for i, v in pool.items()}
    print(json.dumps(dict(split=split, chosen=chosen, results=results,
                          mean=sum(r["correct"] for r in results.values()) / len(results))))
