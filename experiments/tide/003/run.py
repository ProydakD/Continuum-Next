import ast
from collections import Counter
from pathlib import Path
import json
from importlib import import_module

music = import_module("experiments.tide.001.run")

bare = {}
sessions = []
for file, calls in music.traces():
    if file not in bare:
        tree = ast.parse((Path("tests") / file).read_bytes())
        bare[file] = {(x.value.lineno, x.value.col_offset) for x in ast.walk(tree)
                      if isinstance(x, ast.Expr) and isinstance(x.value, ast.Call)}
    last = calls[-2]
    sessions.append((file, [x.func.attr for x in calls], (last.lineno, last.col_offset) in bare[file]))

counts = Counter()
for file, row, empty in sessions:
    others = [(r, b) for f, r, b in sessions if f != file]
    base = music.predict([r for r, _ in others], row[:-1], 2)
    votes = Counter(r[-1] for r, b in others if b == empty and r[-3:-1] == row[-3:-1])
    guess = votes.most_common(1)[0][0] if votes else base
    counts["changed"] += base != guess
    counts["baseline"] += base == row[-1]
    counts["hands"] += guess == row[-1]
print(json.dumps(counts))
