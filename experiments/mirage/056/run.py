import ast
import io
import json
import subprocess
import tarfile
from pathlib import PurePosixPath


def imports():
    archive = subprocess.check_output(["git", "archive", "--format=tar", "3a726c1", "continuum_next"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        sources = {PurePosixPath(f.name).stem: files.extractfile(f).read()
                   for f in files if f.isfile() and f.name.endswith(".py") and f.name.count("/") == 1}
    graph = {name: set() for name in sorted(sources)}
    for name, source in sources.items():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                for target in ([node.module] if node.module else [a.name for a in node.names]):
                    if target in graph and target != name:
                        graph[name].add(target)
    return graph


outgoing = imports()
nodes = sorted(outgoing)

users = {u: sorted(v for v in nodes if u in outgoing[v]) for u in nodes}


def walk(roots):
    order = []

    def visit(u):
        if u not in order:
            order.append(u)
            for v in users[u]:
                visit(v)

    for root in roots:
        visit(root)
    return order


def light(points):
    gaps = [(b - a, a, b) for a, b in zip(points, points[1:])]
    _, end, start = max(gaps, default=(0, points[0], points[0]))
    lit = set(range(points[0], end + 1)) | set(range(start, points[-1] + 1))
    return len(lit - set(points)), len(set(points) - lit)


def measure(order):
    errors = [light(sorted(order.index(v) for v in walk([u]))) for u in nodes]
    excess, missed = zip(*errors)
    return dict(total=sum(excess), worst=max(excess), missed=sum(missed), exact=excess.count(0))


dfs = walk(sorted(nodes, key=lambda u: -len(users[u])))
print(json.dumps(dict(size=len(nodes), alpha=measure(nodes), dfs=measure(dfs),
                      alternating=light(list(range(0, len(nodes), 2))))))
