"""Переносим только жесты до первого оператора с проверкой."""
import ast
from collections import Counter, defaultdict
import json
from pathlib import Path
from random import Random


def family(method):
    if method.startswith(("assertRaises", "assertWarns")):
        return "exception"
    if method in ("assertTrue", "assertFalse", "assertIsNone", "assertIsNotNone"):
        return "predicate"
    if method.startswith(("assertIn", "assertNotIn", "assertCount", "assertRegex")):
        return "membership"
    return "comparison"


def gestures(body):
    prefix = []
    for statement in body:
        calls = [node for node in ast.walk(statement) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                 and node.func.value.id == "self" and node.func.attr.startswith("assert")]
        if calls:
            first = min(calls, key=lambda n: (n.lineno, n.col_offset))
            yield tuple(prefix), family(first.func.attr)
            break
        prefix.append(type(statement).__name__)


def corpus():
    for path in sorted(Path("tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        group = path.stem.split("_")[1]
        if group.isdecimal():
            group = "versioned"
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    for trace, target in gestures(node.body):
                        yield path.stem, group, trace, target


def majority(counter):
    return min(counter, key=lambda x: (-counter[x], x))


def score(grouping):
    totals = Counter()
    for hold in sorted({r[grouping] for r in records}):
        training = [(trace, label) for *_, trace, label in (r for r in records if r[grouping] != hold)]
        labels = [label for _, label in training]
        Random(681).shuffle(labels)
        prior = Counter(labels)
        lengths, traces, shuffled = (defaultdict(Counter) for _ in range(3))
        for (trace, label), placebo in zip(training, labels):
            lengths[len(trace)][label] += 1
            traces[trace][label] += 1
            shuffled[trace][placebo] += 1
        for row in records:
            if row[grouping] != hold:
                continue
            trace, target = row[-2:]
            totals["tested"] += 1
            totals["seen"] += bool(traces[trace])
            for method, votes in [("prior", prior), ("length", lengths[len(trace)]),
                                  ("motion", traces[trace]), ("shuffled", shuffled[trace])]:
                totals[method] += majority(votes or prior) == target
    return totals


records = list(corpus())
print(json.dumps(dict(files=len({row[0] for row in records}), groups=len({row[1] for row in records}),
                      labels=Counter(row[-1] for row in records), traces=len({row[-2] for row in records}),
                      without_file=score(0), without_series=score(1))))
