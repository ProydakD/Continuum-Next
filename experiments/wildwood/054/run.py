"""Язык отрицательных префиксов: состояния различимы одним продолжением."""
from itertools import product
import json

from continuum_next.freshness import SourceChecks


alphabet = "tTsS?"


def rejected(name, split, trace):
    rows = {name + key: dict(id=name + key, source=name, actor="author", conditions="lab",
                             version=name + str(int(split and key == "s"))) for key in "ts"}
    engine = SourceChecks()
    for row in rows.values():
        engine.register(row)
    for symbol in trace:
        target = name + (symbol.lower() if symbol != "?" else "t")
        event = dict(target=target, conditions="lab", actor="new", verdict="unavailable")
        if symbol != "?":
            version = int(rows[target]["version"][-1]) ^ int(symbol.isupper())
            event.update(verdict="checked", version=name + str(version))
        engine.apply(event, rows)
    return engine.state(name + "t") == "stale"


def traces(n):
    return map("".join, product(alphabet, repeat=n))


samples = {s: rejected("past" + str(n % 2), False, s) for n in range(4) for s in traces(n)}


def state(s):
    return tuple(samples[s + extra] for extra in ["", *alphabet])


edges = {}
for prefix in ["", *alphabet]:
    for symbol in alphabet:
        start, end = state(prefix), state(prefix + symbol)
        assert edges.setdefault((start, symbol), end) == end


def simulate(split):
    totals = {m: dict(missed_block=0, lost=0) for m in ("machine", "last", "eternal", "replay")}
    count = 0
    for trace in traces(5):
        node = state("")
        seen = False
        for size, symbol in enumerate(trace, 1):
            node = edges[node, symbol]
            truth = rejected("next", split, trace[:size])
            seen |= truth
            count += 1
            for method, block in dict(machine=node[0], last=samples[symbol], eternal=seen, replay=truth).items():
                totals[method]["lost"] += block and not truth
                totals[method]["missed_block"] += truth and not block
    return dict(decisions=count, errors=totals)


print(json.dumps(dict(samples=len(samples), states=len(set(edges.values())),
                      same=simulate(False), split=simulate(True))))
