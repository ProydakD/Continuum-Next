from collections import Counter, defaultdict
from pathlib import Path
import ast
import json
import re


def episodes():
    for path in sorted(Path("tests").glob("test_*.py"), key=lambda p: p.name):
        version = bool(re.match(r"test_\d", path.name))
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test_"):
                continue
            calls = sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)),
                           key=lambda n: (n.lineno, n.col_offset))
            names = [getattr(n.func, "attr", getattr(n.func, "id", "()")) for n in calls]
            yield version, path.name, names


def stream(names):
    prev = act = ""
    for name in names:
        if name.startswith("assert"):
            yield prev, act, name
            prev = name
        else:
            act = name


if __name__ == "__main__":
    table = defaultdict(Counter)
    evaluation = []
    for version, _, names in episodes():
        for prev, act, goal in stream(names):
            keys = [(), (prev,), (None, act), (prev, act)]
            if version:
                evaluation.append((keys, goal))
            else:
                for k in keys:
                    table[k][goal] += 1
    result = defaultdict(Counter)
    for keys, goal in evaluation:
        base, prev, act, both = map(table.get, keys)
        last = keys[1][0]
        for group in ["all"] + (["switch"] if last and last != goal else []):
            hits = result[group]
            hits["n"] += 1
            hits["copy"] += last == goal
            for key, counts in dict(base=base, prev=prev, act=act, both=both or prev).items():
                hits[key] += (counts or base).most_common(1)[0][0] == goal
    print(json.dumps(result))
