"""Finite traces: A/B use, X cancels all remaining work, dot is idle."""
from itertools import permutations
import json


def replay(strategy, trace):
    live = True
    needed = set("AB")
    delivered = set()
    reads = tail = 0
    for tick, event in enumerate(trace):
        if event == "X":
            needed.clear()
        if event in needed:
            needed.remove(event)
            if live:
                delivered.add(event)
        reads += event in "AB" and live
        if strategy == "acks":
            live = live and len(delivered) < 2
        elif strategy == "reads":
            live = live and reads < 2
        else:
            live = live and tick < 2
        tail += live and not needed
    expected = set(trace.split("X")[0]) & set("AB")
    return len(expected - delivered), tail


def trial(template):
    traces = sorted(set("".join(p) + ".." for p in permutations(template)))
    metrics = {}
    for method in ("acks", "reads", "ttl"):
        misses, tail = zip(*(replay(method, t) for t in traces))
        metrics[method] = dict(traces=len(traces), missed=sum(misses), tail_ticks=sum(tail))
    return metrics


print(json.dumps(dict(normal=trial("AAB."), cancellation=trial("ABX."))))
