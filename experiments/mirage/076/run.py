import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

from itertools import combinations


def tables(node, path=()):
    if isinstance(node, dict):
        items = sorted(node.items())
    elif isinstance(node, list):
        items = list(enumerate(node))
    else:
        return
    groups = {}
    for key, child in items:
        if isinstance(child, dict):
            groups.setdefault(tuple(sorted(child)), []).append(key)
        yield from tables(child, (*path, str(key)))
    for schema, keys in groups.items():
        fields = [k for k in schema if all(type(node[i][k]) in (int, float)
                                           for i in keys)]
        if len(keys) >= 2 and len(fields) >= 2:
            yield path, node, keys, fields


def tests(node, keys, fields):
    for i, j in combinations(keys, 2):
        for x, y in combinations(fields, 2):
            a, b = node[i], node[j]
            if (a[x] - b[x]) * (a[y] - b[y]) < 0:
                yield [i, j, x, y, [a[x], a[y]], [b[x], b[y]]]
            else:
                yield None


first, found, eligible = set(), {}, set()
for p in trials:
    obj = json.loads((p / "result.json").read_text(encoding="utf-8-sig"))
    for path, node, keys, fields in tables(obj):
        eligible.add(p.name)
        variants = tests(node, keys, fields)
        start = next(variants)
        if start:
            first.add(p.name)
        question = start or next(filter(None, variants), None)
        if question:
            found.setdefault(p.name, [path, question])

print(json.dumps({"eligible": len(eligible), "first": sorted(first),
                  "found": sorted(found), "examples": list(found.items())[:5]}))
