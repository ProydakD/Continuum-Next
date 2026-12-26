"""Преемник знает целевую пару, сервер видит лишь полученные ответы."""
from collections import Counter
from itertools import product
import json

from continuum_next.applicability import evaluate
from continuum_next.ledger import Ledger

worlds = list(product(("dev", "test", "prod"), ("r1", "r2", "r3")))


def journal(mask):
    log = Ledger()
    log.publish([dict(kind="claim", text="Контракт подтверждён", id="api")], "writer", 1)
    for i, (env, version) in enumerate(worlds):
        if mask >> i & 1:
            log.publish([dict(kind="evidence", claim="api", id=f"o{i}", source=f"job{i}",
                              text="Успех", stance="supports", conditions=env, version="meter",
                              project_version=version)], "writer", i + 2)
    return log.packet(dict(id="past", head="local", workspace="lab", revision=12))


def interview(table, reply, first):
    pool = list(table)
    for turns, axis in enumerate((first, 1 - first)):
        if len({table[w] for w in pool}) == 1:
            return table[pool[0]], turns
        answer = reply(axis)
        pool = [w for w in pool if w[axis] == answer]
    return table[pool[0]], 2


def cost(table, first):
    return sum(interview(table, w.__getitem__, first)[1] for w in table)


totals = Counter()
for mask in range(1, 1 << len(worlds)):
    packet = journal(mask)
    table = {w: evaluate(packet, strict=True, conditions=w[0], version=w[1])["api"]["usable"]
             for w in worlds}
    assert [int(table[w]) for w in worlds] == [(mask >> i) & 1 for i in range(len(worlds))]
    # Однотонный срез гарантирует остановку без второго поля.
    def stops(axis):
        return sum(len({v for w, v in table.items() if w[axis] == a}) == 1
                   for a in {w[axis] for w in worlds})

    first = max((0, 1), key=stops)
    costs = [cost(table, axis) for axis in (0, 1)]
    totals.update(maps=1, fixed_env=costs[0], fixed_version=costs[1], per_map=min(costs))
    for world, truth in table.items():
        outcome, turns = interview(table, world.__getitem__, first)
        totals.update(targets=1, always_both=2, adaptive=turns, errors=int(outcome != truth))
        totals[f"stopped_after_{turns}"] += 1
print(json.dumps(totals))
