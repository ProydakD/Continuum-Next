"""Действует, если не отозван ни одной действующей репликой."""
import json
from itertools import product

ids = range(3)
states = list(product((False, True), repeat=3))


def solutions(targets):
    return [s for s in states if all(
        s[i] == (not any(s[j] and targets[j] == i for j in ids)) for i in ids)]


def analyze(graphs):
    none = unique = multiple = linear_wrong = 0
    witnesses = {}
    for graph in graphs:
        fixed = solutions(graph)
        none += not fixed
        unique += len(fixed) == 1
        multiple += len(fixed) > 1
        if len(fixed) != 1:
            witnesses.setdefault("none" if not fixed else "multiple", [graph, fixed])
        # Безвозвратное удаление: каждую цель вычёркиваем один раз.
        elif tuple(i not in graph for i in ids) != fixed[0]:
            linear_wrong += 1
            witnesses.setdefault("linear_wrong", [graph, fixed])
    return dict(none=none, unique=unique, multiple=multiple,
                linear_wrong_on_unique=linear_wrong, examples=witnesses)


graphs = list(product((-1, *ids), repeat=3))  # -1: нет отмены
print(json.dumps({
    "past": analyze(g for g in graphs if all(t < i for i, t in enumerate(g))),
    "no_self": analyze(g for g in graphs if all(t != i for i, t in enumerate(g))),
    "all": analyze(graphs),
}))
