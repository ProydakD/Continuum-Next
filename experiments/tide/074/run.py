import ast
import json
from collections import Counter, defaultdict
from pathlib import Path


def corpus():
    files = {}
    vocab = {}
    for path in sorted(Path('tests').glob('test_*.py'), key=lambda p: p.name):
        tree = ast.parse(path.read_text('utf-8'))
        rows = []
        for test in ast.walk(tree):
            if not isinstance(test, ast.FunctionDef) or not test.name.startswith('test_'):
                continue
            calls = sorted((n for n in ast.walk(test) if isinstance(n, ast.Call)
                            and isinstance(n.func, ast.Attribute)
                            and ast.unparse(n.func.value) in {'store', 'db', 'self.store', 'self.db'}),
                           key=lambda n: (n.lineno, n.col_offset))
            if len(calls) >= 2:
                rows.append(tuple(vocab.setdefault(c.func.attr, len(vocab)) for c in calls))
        if rows:
            files[path.name] = rows
    return files


def index(groups):
    left, right, votes = (defaultdict(Counter) for _ in range(3))
    prior = Counter()
    for rows in groups:
        seen = set()
        for row in rows:
            prior.update(row)
            for x, y in zip(row, row[1:]):
                left[x][y] += 1
                right[y][x] += 1
            seen.update(zip(row, row[1:], row[2:]))
        for x, y, z in sorted(seen):
            votes[x, z][y] += 1
    return left, right, votes, prior


def suggest(indexed, a, c):
    left, right, votes, prior = indexed
    candidates = left[a].keys() | right[c].keys()
    base = max(candidates, default=None, key=lambda y: (
        (left[a][y] + 0.1) * (right[c][y] + 0.1) / prior[y], -y))
    local = votes[a, c]
    best = max(local, key=lambda y: (local[y], -y), default=None)
    return base, best if local[best] >= 2 else None


if __name__ == '__main__':
    files = corpus()
    scores = Counter()
    gains = []
    for path, rows in files.items():
        idx = index(v for k, v in files.items() if k != path)
        gain = 0
        for row in rows:
            for a, b, c in zip(row, row[1:], row[2:]):
                base, edit = suggest(idx, a, c)
                guess = base if edit is None else edit
                scores['total'] += 1
                scores['pair'] += edit is not None
                scores['editor'] += guess == b
                scores['product'] += base == b
                gain += (guess == b) - (base == b)
        gains.append(gain)
    scores.update(files=len(files), max_gain=max(gains), net_other=sum(gains)-max(gains))
    print(json.dumps(scores))
