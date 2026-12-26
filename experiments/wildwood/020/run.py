"""Порядок правок внутри закрытой ветки из одного интеграционного diff."""
from collections import Counter
from itertools import combinations
import json
import subprocess

BASE = "e80a19d45e7eb390ac9c3c0a2fac820bc17e980e"


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8")


def graph():
    parents, generations, ancestors = {}, {}, {}
    for line in git("rev-list", "--topo-order", "--reverse", "--parents", BASE).splitlines():
        rev, *previous = line.split()
        parents[rev] = previous
        generations[rev] = 1 + max((generations[p] for p in previous), default=0)
        ancestors[rev] = set(previous).union(*(ancestors[p] for p in previous))
    order = sorted(parents, key=lambda rev: (generations[rev], rev))
    return order, parents, ancestors


def changes(*paths):
    raw = git("log", "--no-merges", "--no-renames", "--format=:%H",
              "--name-only", BASE, "--", *paths)
    for record in raw.split(":")[1:]:
        revision, *names = record.splitlines()
        yield revision, {name for name in names if name.endswith(".py")}


def forecast(rev):
    options = ["--no-renames", "--no-ext-diff", "--no-textconv", "--diff-algorithm=myers",
               "--no-indent-heuristic", rev + "^1", rev, "--", "continuum_next", "tests"]
    lines = git("diff", "--numstat", *options).splitlines()
    introduced = set(git("diff", "--name-only", "--diff-filter=A", *options).splitlines())
    weight = {}
    for line in lines:
        added, removed, path = line.split("\t")
        if path.endswith(".py") and added != "-" and int(added) + int(removed):
            weight[path] = int(added) + int(removed)
    votes = {}
    for a, b in combinations(sorted(weight), 2):
        if weight[a] != weight[b]:
            votes[a, b] = {"mass": int(weight[a] > weight[b]), "alphabet": 1, "coin": 0.5,
                           "old": (1 + int(b in introduced) - int(a in introduced)) / 2}
    return votes


merges = git("rev-list", "--merges", "--first-parent", BASE).splitlines()
sealed = {r: forecast(r) for r in merges}
order, parents, ancestors = graph()
patches = dict(changes("continuum_next", "tests"))


def first_touch(merge):
    main = parents[merge][0]
    side = ancestors[merge] - ancestors[main] - {main}
    visits = {}
    for r in order:
        if r not in side:
            continue
        for path in patches.get(r, set()):
            visits.setdefault(path, []).append(r)
    return {path: first for path, (first, *others) in visits.items()
            if all(first in ancestors[r] for r in others)}


total = Counter()
by_merge = {}
for merge, queries in sealed.items():
    first = first_touch(merge)
    scores = Counter()
    scores["predictions"] = len(queries)
    for (a, b), votes in queries.items():
        if a not in first or b not in first:
            continue
        earlier = first[a] in ancestors[first[b]]
        if not earlier and first[b] not in ancestors[first[a]]:
            continue
        scores["scored"] += 1
        for name, vote in votes.items():
            scores[name] += vote if earlier else 1 - vote
    by_merge[merge[:7]] = scores
    total.update(scores)
print(json.dumps({"scores": total, "merges": by_merge}))
