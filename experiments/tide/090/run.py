from importlib import import_module
from collections import Counter, defaultdict
import json

episodes = import_module("experiments.tide.085.run").episodes
from pathlib import Path
import subprocess
import ast

lab = import_module("experiments.tide.089.run")
train = [seq for version, _, names in episodes()
         if not version and (seq := list(lab.gaps(names)))]
by_file = defaultdict(list)
# Совпадающие по маске локальные файлы не входят в отложенную выборку.
tracked = subprocess.check_output(
    ["git", "ls-tree", "-r", "--name-only", "30130542195075236973af375968b5cc1ff6d5e9", "tests_transfer6"],
    encoding="utf-8").splitlines()
for path in sorted((Path(p) for p in tracked if Path(p).match("tests_transfer6/test_*.py")),
                   key=lambda p: p.name):
    for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test_"):
            continue
        calls = sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)),
                       key=lambda n: (n.lineno, n.col_offset))
        names = [getattr(n.func, "attr", getattr(n.func, "id", "()")) for n in calls]
        if seq := list(lab.gaps(names)):
            by_file[path.name].append(seq)
test = sum(by_file.values(), [])
step = defaultdict(Counter)
for (phase, _), y in lab.examples(train, 0):
    step[phase][y] += 1


def baseline(series):
    return sum(3*y if lab.clock.predict(step[phase]) < 0.25 else 1-y
               for (phase, _), y in lab.examples(series, 0))


loss = lab.score(train, test, 0)
changes = [lab.score(train, series, 0) - baseline(series) for series in by_file.values()]
ends = [y for _, y in lab.examples(test, 0)]
print(json.dumps(dict(n=len(ends), sessions=len(test), train=len(train),
                      step=baseline(test), pause=loss, absolute=lab.score(train, test, None),
                      always=3*sum(ends), never=len(ends)-sum(ends),
                      better=sum(loss < lab.score(train, test, i) for i in range(1, 100)),
                      files=len(changes), wins=sum(x < 0 for x in changes),
                      losses=sum(x > 0 for x in changes))))
