import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

import re
from itertools import combinations


def numbers(node):
    if type(node) is int:
        yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from numbers(value)
    if isinstance(node, list):
        for value in node:
            yield from numbers(value)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


counts = {"direct": [0, 0], "addition": [0, 0]}
total = 0
examples = []
for p in trials:
    summary = read(p / "record.json")["summary"]
    cited = [int(x) for x in re.findall(r"(?<![\w.,])\d+(?!\w|[.,]\d)", summary)
             if int(x) >= 2]
    leaves = list(numbers(read(p / "result.json")))
    direct = set(leaves)
    expanded = direct | {x + y for x, y in combinations(leaves, 2)}
    for number in cited:
        total += 1
        for method, allowed in [("direct", direct), ("addition", expanded)]:
            for offset in range(2):
                counts[method][offset] += number + offset in allowed
        if number + 1 in expanded - direct and len(examples) < 3:
            pair = next(pair for pair in combinations(leaves, 2)
                        if sum(pair) == number + 1)
            examples.append([p.name, number, pair])
print(json.dumps({"mentions": total, "original_then_shift": counts,
                  "shifted_examples": examples}))
