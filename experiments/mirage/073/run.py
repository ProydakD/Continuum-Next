import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

import ast
import sys
from collections import Counter
from itertools import combinations


def instruments(folder):
    tree = ast.parse((folder / "run.py").read_text(encoding="utf-8-sig"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(item.name.split(".")[0] for item in node.names)
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module.split(".")[0])
    return modules.intersection(sys.stdlib_module_names) - {"json", "pathlib"}


def pairs(rows):
    return {pair for row in rows for pair in combinations(sorted(row), 2)}


rows = list(map(instruments, trials))
seen = pairs(rows[:60])
future = pairs(rows[60:]) - seen
count = Counter(name for row in rows[:60] for name in row)
friends = {name: set() for name in count}
for a, b in seen:
    friends[a].add(b)
    friends[b].add(a)
pool = set(combinations(sorted(count), 2)) - seen


def propose(score):
    shortlist = sorted(pool, key=lambda p: (-score(*p), p))[:10]
    return {"hits": len(set(shortlist) & future),
            "pairs": ["+".join(p) for p in shortlist]}


print(json.dumps({
    "pool": len(pool), "new": len(future), "reachable": len(pool & future),
    "meet": propose(lambda a, b: len(friends[a] & friends[b])),
    "frequent": propose(lambda a, b: count[a] * count[b]),
}))
