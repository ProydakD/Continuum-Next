from collections import Counter
from importlib import import_module
import json

paper = import_module("experiments.tide.064.run")

def frontier():
    # Обход 064 воспроизводим с явным рангом для всех предков.
    order = paper.git('rev-list', '--topo-order', '--reverse', '3013054').splitlines()
    ranks = {sha: i for i, sha in enumerate(order)}
    # Отдельный проход графа нужен и для первых пяти изменений.
    log = paper.git('log', '--no-merges', '--format=%%%H', '--name-only', '--no-renames',
                    '3013054', '--', 'continuum_next/*.py', 'tests/test_*.py')
    groups = {}
    for block in log.split('%')[1:]:
        sha, *paths = block.split()
        group = sorted(p for p in paths if p.startswith('continuum_next/'))
        if group:
            groups[sha] = group
    past = {}
    for line in paper.git('rev-list', '--parents', '--topo-order', '--reverse', '3013054').splitlines():
        sha, *parents = line.split()
        past[sha] = set().union(*(past[p] for p in parents))
        if sha in groups:
            if len(past[sha]) >= 5:
                latest = {path: groups[p] for p in sorted(past[sha], key=ranks.get)
                          for path in groups[p]}
                yield groups[sha], latest
            past[sha].add(sha)


score = Counter()
for files, latest in frontier():
    for path in files:
        score['total'] += 1
        group = latest.get(path, [])
        others = [x for x in group if x != path]
        if others:
            partner = others[0]
            kept = latest[partner] is group
            score.update(hit=int(partner in files), miss=int(partner not in files),
                         kept_hit=int(kept and partner in files),
                         kept_miss=int(kept and partner not in files))
print(json.dumps(score))
