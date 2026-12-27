import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.display import render_impact

states = ("preview", "applied", "repeated", "unchanged")


def screen(state, project, count):
    return render_impact(dict(status=state, workspace=project, affected_tasks=count,
                              changes=[], tasks=[], digest="demo")).splitlines()[0]


def prefix(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return a[:i]
    return a[:min(len(a), len(b))]


book = {s: prefix(screen(s, "A", 0), screen(s, "B", 2)).strip() for s in states}
methods = {
    "literal": lambda s, line: s in line.casefold().split(),
    "separator": lambda s, line: line.partition(" · ")[0] == screen(s, "A", 0).partition(" · ")[0],
    "learned": lambda s, line: book[s] in line,
}
results = {}
for group, lines in {
    "clean": [(s, screen(s, w, 1)) for s in states for w in ("Atlas", "Зима")],
    "cropped": [(s, screen(s, "Atlas", 1)[:20]) for s in states],
    "decoy": [(s, screen(s, book[t], 0)) for s in states for t in states if t != s],
}.items():
    results[group] = {}
    for method, match in methods.items():
        scores = dict(correct=0, wrong=0, abstain=0)
        for actual, line in lines:
            hits = [s for s in states if match(s, line)]
            key = "abstain" if len(hits) != 1 else "correct" if actual == hits[0] else "wrong"
            scores[key] += 1
        results[group][method] = scores
print(json.dumps(dict(prefixes=book, scores=results)))
