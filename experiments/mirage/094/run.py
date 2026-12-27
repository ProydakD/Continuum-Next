import ast
import json
from pathlib import PurePosixPath
from subprocess import check_output

paths = check_output(["git", "ls-tree", "-r", "--name-only", "3a726c1", "continuum_next"],
                     encoding="utf-8").splitlines()
modules = [PurePosixPath(path).stem for path in paths if path.endswith(".py")]

modules.sort()
edges = {}
for name in modules:
    source = check_output(["git", "show", f"3a726c1:continuum_next/{name}.py"], encoding="utf-8")
    targets = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            targets.update([node.module] if node.module else [a.name for a in node.names])
    edges[name] = sorted(targets.intersection(modules) - {name})


def bounce(a, b, size):
    predicted = (2 * b - a) % (2 * size)
    return min(predicted, 2 * size - 1 - predicted)


def shoot(start, current, width):
    y, x = divmod(modules.index(start), width)
    v, u = divmod(modules.index(current), width)
    row = bounce(y, v, len(modules) // width)
    return modules[row * width + bounce(x, u, width)]


assert len(modules) == 50
routes = [(a, b, c) for a in modules for b in edges[a] for c in edges[b] if c != a]
print(json.dumps(dict(routes=len(routes), imports=sum(map(len, edges.values())),
                      next_alpha=sum(modules[(modules.index(b) + 1) % len(modules)] == c
                                     for a, b, c in routes),
                      table={w: sum(shoot(a, b, w) == c for a, b, c in routes) for w in (10, 5)})))
