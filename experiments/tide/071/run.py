import ast
import json
from collections import Counter, defaultdict
from pathlib import Path


def corpus():
    # Только прямые обращения к именам, типичным для хранилища.
    sessions = []
    vocab = {}
    for path in sorted(Path('tests').glob('test_*.py'), key=lambda p: p.name):
        tree = ast.parse(path.read_text('utf-8'))
        for test in ast.walk(tree):
            if not isinstance(test, ast.FunctionDef) or not test.name.startswith('test_'):
                continue
            calls = sorted((n for n in ast.walk(test) if isinstance(n, ast.Call)
                            and isinstance(n.func, ast.Attribute)
                            and ast.unparse(n.func.value) in {'store', 'db', 'self.store', 'self.db'}),
                           key=lambda n: (n.lineno, n.col_offset))
            if len(calls) >= 2:
                sessions.append([vocab.setdefault(c.func.attr, len(vocab)) for c in calls])
    return sessions


def mode(counter):
    return min(counter, key=lambda x: (-counter[x], x), default=None)


def calendar(rows):
    times = defaultdict(Counter)
    edges = defaultdict(Counter)
    for row in rows:
        last = {}
        for i, x in enumerate(row):
            if i:
                edges[row[i-1]][x] += 1
            if x in last:
                times[x][i-last[x]] += 1
            last[x] = i
    return times, edges


if __name__ == '__main__':
    rows = corpus()
    scores = Counter(sessions=len(rows))
    for k, row in enumerate(rows):
        times, edges = calendar(rows[:k] + rows[k+1:])
        last = {}
        for i, x in enumerate(row):
            if i:
                base = mode(edges[row[i-1]])
                due = {a: times[a][i-j] for a, j in last.items() if mode(times[a]) == i-j}
                scores['events'] += 1
                scores['due'] += bool(due)
                scores['transition'] += base == x
                scores['calendar_fallback'] += (mode(due) if due else base) == x
            last[x] = i
    print(json.dumps(scores))
