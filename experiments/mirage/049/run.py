from functools import lru_cache
from collections import Counter
from itertools import combinations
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

def distances(start):
    queue = [start]
    dist = {start: 0}
    for u in queue:
        for v in graph[u]:
            if v not in dist:
                dist[v] = dist[u] + 1
                queue.append(v)
    return tuple(dist.get(v, -1) for v in nodes)


ranges = {u: distances(u) for u in nodes}


@lru_cache(maxsize=24000)
def unique(beacons):
    counts = Counter(zip(*(ranges[u] for u in beacons)))
    return sum(c == 1 for c in counts.values())


def score(beacons):
    return unique(beacons), min(map(unique, combinations(beacons, 3)))


hubs = sorted(nodes, key=lambda u: (-len(graph[u]), u))[:4]
best = max(combinations(nodes, 4), key=score)
print(json.dumps(dict(size=len(nodes), hubs=hubs, control=score(tuple(hubs)), best=best, optimum=score(best))))
