"""Декодирование места отказа через агрегаты графа предпосылок."""
from collections import Counter
from itertools import combinations
import json

from continuum_next.applicability import evaluate


leaves = range(8)
bundles = [[i for i in leaves if ((i >> bit) & 1) == side] for bit in range(3) for side in (0, 1)]


def inspect(name, broken, backup=False):
    claims, evidence = [], []
    for i, requires in enumerate([[] for _ in leaves] + bundles):
        key = name + str(i)
        claims.append(dict(id=key, state="supported", requires=[name + str(p) for p in requires]))
        observation = dict(id=key, claim=key, withdrawal=False, stance="supports",
                           conditions="stage" if i in broken else "prod", source=key, version="1")
        evidence.append(observation)
        if backup and i == 0:
            evidence.append(observation | dict(id="spare", source="new", conditions="prod"))
    rows = evaluate(dict(task=dict(version="v"), claims=claims, evidence=evidence),
                    version="v", conditions="prod", strict=True)
    failed = {i for i in range(len(rows)) if not rows[name + str(i)]["usable"]}
    return failed.difference(leaves), failed.intersection(leaves)


book = {i: inspect("past" + str(i), {i})[0] for i in leaves}
models = [set(group) for n in range(3) for group in combinations(leaves, n)]


def diagnose(syndrome, probe):
    candidates = [m for m in models if set().union(*(book[i] for i in m)) == syndrome]
    calls = 0
    if not candidates:
        return {i for i in leaves if probe(i)}, len(leaves)
    while len(candidates) > 1:
        key = min(leaves, key=lambda i: abs(sum(i in c for c in candidates) * 2 - len(candidates)))
        rejected = probe(key)
        calls += 1
        candidates = [m for m in candidates if (key in m) == rejected]
    return candidates[0], calls


def trial(backup):
    result = Counter()
    for broken in models[1:]:
        seen, expected = inspect("receiver", broken, backup)
        found, calls = diagnose(seen, expected.__contains__)
        result.update(dict(cases=1, mismatch=found != expected, detailed=calls, replay=len(leaves),
                           free_decoding=calls == 0, with_signals=len(bundles) + calls))
    return result


print(json.dumps(dict(donors=len(book), training_signals=len(bundles) * len(book),
                      plain=trial(False), spare=trial(True))))
