"""Одно объявление = одно целое число, в том числе одиночное."""
import json
from itertools import permutations, product


def partitions(items):
    if not items:
        yield []
        return
    first, *rest = items
    for tail in partitions(rest):
        yield [[first]] + tail
        for i in range(len(tail)):
            yield tail[:i] + [[first] + tail[i]] + tail[i+1:]


direct = shared = wrong = stale_wrong = checks = 0
for flags in product((False, True), repeat=6):
    knows = dict(zip(permutations(range(3), 2), flags))
    groups = min((p for p in partitions(range(3))
                  if all(knows[e] for g in p for e in permutations(g, 2))), key=len)
    direct += 3
    shared += len(groups)
    for values in product(range(4), repeat=3):
        for group in groups:
            announcement = sum(values[j] for j in group)
            for i in group:
                peers = [values[j] for j in group if j != i]
                checks += 1
                wrong += announcement - sum(peers) != values[i]
                if peers:
                    peers[0] += 1
                stale_wrong += announcement - sum(peers) != values[i]
print(json.dumps(dict(direct=direct, shared=shared, wrong=wrong,
                      stale_wrong=stale_wrong, checks=checks)))
