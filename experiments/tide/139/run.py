import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
a = import_module("experiments.tide.136.run")
u = import_module("experiments.tide.137.run")
from itertools import combinations
from copy import deepcopy

h = import_module("experiments.tide.138.run")


def panel(sample, version, queries):
    def signatures(batches):
        return list(zip(*a.observe(batches, version, queries), strict=True))

    expected = signatures(sample)
    sensitive = []
    for i, batch in enumerate(sample):
        for j, item in enumerate(batch):
            for field in ("version", "conditions", "project_version"):
                if field not in item:
                    continue
                mutant = deepcopy(sample)
                del mutant[i][j][field]
                alternative = signatures(mutant)
                impact = {k for k in range(len(queries)) if expected[k] != alternative[k]}
                if impact:
                    sensitive.append(impact)
    for count in range(1, len(queries)+1):
        for subset in combinations(range(len(queries)), count):
            if all(group.intersection(subset) for group in sensitive):
                return subset, len(sensitive)


def incubate():
    sample, anchor, queries = u.color(a.fixture(), "v1", u.filters)
    indices, detected = panel(sample, anchor, queries)
    reduced, dropped = h.shrink(sample, anchor, [queries[k] for k in indices])
    equal = list(a.observe(sample, anchor, queries)) == list(a.observe(reduced, anchor, queries))
    return reduced, anchor, queries, dict(panel=indices, detected=detected, dropped=dropped, equal=equal)


if __name__ == "__main__":
    print(json.dumps(incubate()[-1]))
