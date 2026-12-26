"""Карта отказов из чёрного ящика, синтетические DAG по docs/applicability.md."""
import json
from itertools import combinations

from continuum_next.applicability import evaluate


def cases(layout, copies):
    claims = [dict(id=k, requires=list(deps), state="supported") for k, deps in layout.items()]
    evidence = [dict(claim=k, id=str(i) + k, source=k + str(i), stance="supports",
                     withdrawal=None, version="meter", conditions="prod")
                for k in layout for i in range(copies.get(k, 1))]
    ports = [obs["id"] for obs in evidence]

    def oracle(lost, env):
        packet = dict(task=dict(version="v1"), claims=claims,
                      evidence=[obs for obs in evidence if obs["id"] not in lost])
        rows = evaluate(packet, strict=True, conditions=env, version="v1")
        return {key for key, row in rows.items() if row["usable"]}

    def losses(depth):
        for size in range(depth + 1):
            yield from map(set, combinations(ports, size))

    def sleep(depth):
        scars = {key: [] for key in layout}
        for cut in losses(depth):
            for key in layout.keys() - oracle(cut, "prod"):
                if not any(prev <= cut for prev in scars[key]):
                    scars[key].append(cut)
        return scars

    masks = list(losses(len(ports)))
    scores = {}
    for env in ["prod", "staging"]:
        answers = [oracle(cut, env) for cut in masks]
        for depth in (0, 1, 2):
            memory = sleep(depth)
            unsafe = missed = 0
            for cut, truth in zip(masks, answers):
                use = {k for k, scars in memory.items() if not any(s <= cut for s in scars)}
                unsafe += len(use - truth)
                missed += len(truth - use)
            scores[f"{env}/{depth}"] = dict(unsafe=unsafe, missed=missed,
                                            scars=sum(map(len, memory.values())))
    return dict(decisions_per_arm=len(masks) * len(layout), scores=scores)


print(json.dumps({
    "chain": cases({"A": "", "B": "A", "X": ""}, {"A": 2}),
    "diamond": cases({"A": "", "B": "A", "C": "A", "D": "BC", "X": ""}, {"B": 2, "C": 3})
}))
