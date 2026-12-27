import ast
import json
from collections import Counter
from pathlib import Path

from continuum_next import Store


def traces():
    for path in sorted(Path("tests").glob("test_*.py")):
        tree = ast.parse(path.read_bytes())
        for test in ast.walk(tree):
            if isinstance(test, ast.FunctionDef) and test.name.startswith("test_"):
                calls = sorted((node for node in ast.walk(test)
                                if isinstance(node, ast.Call)
                                and isinstance(node.func, ast.Attribute)
                                and ast.unparse(node.func.value) in {"self.store", "store"}
                                and not node.func.attr.startswith("_")
                                and hasattr(Store, node.func.attr)),
                               key=lambda c: (c.end_lineno, c.end_col_offset))
                if len(calls) >= 3:
                    yield path.name, calls


def predict(rows, prefix, size):
    for k in range(size, 0, -1):
        votes = Counter(row[-1] for row in rows if row[-1-k:-1] == prefix[-k:])
        if votes:
            return votes.most_common(1)[0][0]


if __name__ == "__main__":
    corpus = [(file, [c.func.attr for c in calls]) for file, calls in traces()]
    result = Counter()
    for file, row in corpus:
        train = [r for f, r in corpus if f != file]
        for k in (1, 2):
            result[str(k)] += predict(train, row[:-1], k) == row[-1]
    print(json.dumps(dict(files=len(set(f for f, _ in corpus)), n=len(corpus), correct=result)))
