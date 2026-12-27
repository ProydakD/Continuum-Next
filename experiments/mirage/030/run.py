"""Каждый поток начинается после отказа; истинная новизна известна генератору."""
import json
from itertools import permutations

parents = {"old": None, "anchor": "old", "new": "anchor", "side": "anchor"}


def descendant(revision):
    while parents[revision]:
        revision = parents[revision]
        if revision == "anchor":
            return True
    return False


def measure(fresh_revision):
    events = [("mine", "old", False), ("other", "side", True),
              ("mine", "anchor", False), ("mine", fresh_revision, True)]
    strategies = {
        "arrival": lambda branch, rev: True,
        "branch": lambda branch, rev: branch == "mine",
        "lineage": lambda branch, rev: branch == "mine" and descendant(rev),
    }
    out = {}
    for key, accept in strategies.items():
        early = missed = correct = 0
        for stream in permutations(events):
            expected = next(i for i, (b, r, fresh) in enumerate(stream) if b == "mine" and fresh)
            actual = next((i for i, (b, r, _) in enumerate(stream) if accept(b, r)), len(stream))
            early += actual < expected
            missed += actual > expected
            correct += actual == expected
        out[key] = dict(early=early, missed=missed, correct=correct)
    return out


print(json.dumps({"advance": measure("new"), "rebuild": measure("anchor")}))
