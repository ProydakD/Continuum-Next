from collections import Counter
from importlib import import_module
import json

git = import_module("experiments.tide.063.run").git


def issues():
    graph = {}
    for line in git('rev-list', '--parents', '--topo-order', '--reverse', '3013054').splitlines():
        sha, *parents = line.split()
        graph[sha] = parents
    changes = {}
    log = git('log', '--no-merges', '--format=%%%H', '--name-only', '--no-renames',
              '3013054', '--', 'continuum_next/*.py', 'tests/test_*.py')
    for block in log.split('%')[1:]:
        sha, *paths = block.split()
        files = sorted(f for f in paths if f.startswith('continuum_next/'))
        tests = sorted(f for f in paths if f.startswith('tests/'))
        if files:
            changes[sha] = files, tests
    past = {}
    for sha, parents in graph.items():
        past[sha] = set().union(*(past[p] for p in parents))
        if sha in changes:
            if len(past[sha]) >= 5:
                yield sha, *changes[sha], [changes[p] for p in sorted(past[sha])]
            past[sha].add(sha)


def top(counts, n=1):
    return sorted(counts, key=lambda x: (-counts[x], x))[:n]


if __name__ == '__main__':
    score = Counter()
    for sha, files, tests, history in issues():
        if len(files) < 2:
            continue
        delta = 0
        for anchor in files:
            plain, ink = Counter(), Counter()
            for group, _ in history:
                if anchor in group:
                    for other in group:
                        if other != anchor:
                            plain[other] += 1
                            ink[other] += 1/(len(group)-1)
            a, b = [int(bool(set(top(c)) & set(files))) for c in (plain, ink)]
            score.update(anchors=1, plain=a, ink=b)
            delta += b-a
        score.update(commits=1, wins=int(delta > 0), losses=int(delta < 0))
    print(json.dumps(score))
