import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from itertools import combinations
import ast

tree = ast.parse((Path(__file__).resolve().parents[3] / "continuum_next/cli.py").read_text("utf-8"))
names = sorted({call.args[0].value for call in ast.walk(tree)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "add_parser" and call.args
                and isinstance(call.args[0], ast.Constant)})

width = max(map(len, names))


def label(name, positions):
    return "".join(name[i] if i < len(name) else "." for i in positions)


def distinct(group, positions):
    return len({label(name, positions) for name in group}) == len(group)


def stencil(group):
    for size in range(1, width + 1):
        for positions in combinations(range(width), size):
            if distinct(group, positions):
                return positions
    raise ValueError("duplicate names")


prefix = next(k for k in range(1, width + 1) if distinct(names, range(k)))
mask = stencil(names)
collisions = []
for name in names:
    frozen = stencil([other for other in names if other != name])
    if not distinct(names, frozen):
        collisions.append(name)
print(json.dumps(dict(commands=len(names), prefix=prefix, decimal=len(str(len(names))),
                      stencil=mask, unique=len({label(name, mask) for name in names}),
                      reintroduced_collisions=collisions)))
