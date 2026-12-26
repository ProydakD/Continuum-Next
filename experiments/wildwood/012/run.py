"""Долг пары: проверка на скрытых тестовых половинах Git-правок."""
from collections import defaultdict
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


def forecast(modules, past):
    counts, matches = defaultdict(int), defaultdict(list)
    for step, (changed, touched) in enumerate(past):
        for module in changed & modules:
            counts[module] += 1
            for test in touched:
                matches[module, test].append((step, counts[module]))
    votes = {"debt": [], "frequency": [], "recent": []}
    for (module, test), sightings in matches.items():
        step, last = sightings[-1]
        votes["debt"].append((counts[module] - last, test))
        votes["frequency"].append((len(sightings), test))
        votes["recent"].append((step, test))
    return {key: min(rows, key=lambda r: (-r[0], r[1])) if rows else (0, None)
            for key, rows in votes.items()}


order, parents, ancestors = graph()
events = {}
for rev, names in changes("continuum_next", "tests"):
    runtime = {name for name in names if name.startswith("continuum_next/")}
    if runtime:
        events[rev] = runtime, names - runtime
rows = []
for rev in order:
    if rev not in events:
        continue
    history = [events[r] for r in order if r in ancestors[rev] and r in events]
    if len(history) < 20:
        continue
    proposals = forecast(events[rev][0], history)
    truth = events[rev][1]
    rows.append((proposals, truth))


def results(subset):
    return {"n": len(subset), "no_tests": sum(not tests for _, tests in subset),
            "abstain": sum(p["debt"][1] is None for p, _ in subset),
            **{name: sum(p[name][1] in tests for p, tests in subset)
               for name in ("debt", "frequency", "recent")}}


print(json.dumps({"events": len(events), "all": results(rows),
                  "positive_debt": results([r for r in rows if r[0]["debt"][0] > 0])}))
