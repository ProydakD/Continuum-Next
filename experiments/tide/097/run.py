from collections import defaultdict
from itertools import permutations, product
import json

from continuum_next.selection import select_claims

grid = list(product(range(2), repeat=2))


def observe(history, queries=grid):
    packet = dict(task=dict(id="demo", revision=3, head="demo"),
                  claims=[dict(id="T", state="supported", requires=[], blocked_by=[],
                               conflicts_with=[], withdrawal=None)],
                  evidence=[dict(id=f"s{i}", source=f"source{i}", project_version=f"v{v}",
                                 conditions=f"e{e}", version="r1", stance="supports",
                                 claim="T", withdrawal=None) for i, (e, v) in enumerate(history)])
    for e, v in queries:
        result = select_claims(packet, ["T"], conditions=f"e{e}", version=f"v{v}", strict=True)
        yield "included" if result["included"] else result["excluded"][0]["reason"]


def histories():
    for length in range(1, len(grid) + 1):
        yield from permutations(grid, length)


def forced(rows, full):
    answers = defaultdict(set)
    keys = []
    for row in rows:
        values = tuple(x == "included" for x in row)
        for i, valid in enumerate(values):
            seen = row if full else values
            key = i, seen[:i] + seen[i+1:]
            keys.append(key)
            answers[key].add(valid)
    return sum(len(answers[k]) == 1 for k in keys)


if __name__ == "__main__":
    table = [tuple(observe(h)) for h in histories()]
    print(json.dumps(dict(trials=4*len(table), bits=forced(table, False), reasons=forced(table, True))))
