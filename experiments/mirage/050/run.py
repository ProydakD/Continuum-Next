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
graph = {u: outgoing[u] | {v for v in nodes if u in outgoing[v]} for u in nodes}

from itertools import combinations

edges = sorted((u, v) for u in nodes for v in graph[u] if u < v)
cross = {e: set() for e in edges}
for e, f in combinations(edges, 2):
    if e[0] < f[0] < e[1] < f[1]:
        cross[e].add(f)
        cross[f].add(e)


def measure(pages):
    hits = sum(pages[e] == pages[f] for e in edges for f in cross[e]) // 2
    split = sum(len({pages[e] for e in edges if u in e}) > 1 for u in nodes)
    return dict(crossings=hits, split=split)


woven = {}
for e in sorted(edges, key=lambda x: -len(cross[x])):
    woven[e] = min((0, 1), key=lambda p: sum(woven.get(f) == p for f in cross[e]))
print(json.dumps(dict(edges=len(edges), nodes=len(nodes), woven=measure(woven),
                      one=measure(dict.fromkeys(edges, 0)),
                      alternate=measure({e: i % 2 for i, e in enumerate(edges)}))))
