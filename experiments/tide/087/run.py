from importlib import import_module
from collections import Counter, defaultdict
import json

episodes = import_module("experiments.tide.085.run").episodes
import ast
from pathlib import Path


def close_order():
    for path in sorted(Path("tests").glob("test_*.py"), key=lambda p: p.name):
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_"):
                calls = sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)),
                               key=lambda n: (n.end_lineno, n.end_col_offset))
                yield path.name, [getattr(n.func, "attr", getattr(n.func, "id", "()")) for n in calls]


def keys(names):
    gaps = []
    wait = 0
    for name in names:
        if name.startswith("assert"):
            gaps.append(wait)
            yield min(5, len(gaps)), (wait > gaps[0]) - (wait < gaps[0])
            wait = 0
        else:
            wait += 1


def predict(counts):
    return (counts[1]+1)/(2+sum(counts.values()))


if __name__ == "__main__":
    start, stop, step = [defaultdict(Counter) for _ in range(3)]
    test = []
    for (version, path, names), (other, closed) in zip(episodes(), close_order(), strict=True):
        assert path == other
        pairs = list(zip(keys(names), keys(closed), strict=True))
        for i, (a, b) in enumerate(pairs):
            y = int(i + 1 == len(pairs))
            if version:
                test.append((a, b, y))
            else:
                start[a][y] += 1
                stop[b][y] += 1
                step[a[0]][y] += 1
    out = {}
    for label in ["all", "changed"]:
        scores = Counter()
        n = 0
        for a, b, y in test:
            if label == "changed" and a == b:
                continue
            n += 1
            for name, counts in dict(frozen=start[b], refit=stop[b], step=step[b[0]]).items():
                scores[name] += (predict(counts)-y)**2
        out[label] = dict(n=n, **{k: round(v/n, 5) for k, v in scores.items()})
    print(json.dumps(out))
