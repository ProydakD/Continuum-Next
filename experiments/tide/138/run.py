import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
a = import_module("experiments.tide.136.run")
u = import_module("experiments.tide.137.run")
from copy import deepcopy


def shrink(sample, anchor, queries):
    baseline = list(a.observe(sample, anchor, queries))
    candidate = deepcopy(sample)
    removed = []
    for batch in candidate:
        for item in batch:
            for field in ("version", "conditions", "project_version"):
                if field in item:
                    value = item.pop(field)
                    if list(a.observe(candidate, anchor, queries)) == baseline:
                        removed.append([item["id"], field])
                    else:
                        item[field] = value
    return candidate, removed


if __name__ == "__main__":
    sample, anchor, queries = u.color(a.fixture(), "v1", u.filters)
    reduced, dropped = shrink(sample, anchor, queries[:1])
    before = list(a.observe(sample, anchor, queries[1:]))
    after = list(a.observe(reduced, anchor, queries[1:]))
    differences = [[i,j] for i, row in enumerate(before) for j, action in enumerate(row)
                   if action != after[i][j]]
    print(json.dumps(dict(dropped=dropped, differences=differences, before=before, after=after)))
