from importlib import import_module
import json

lab = import_module("experiments.tide.081.run")
rows = lab.events()
from collections import Counter
import re


def tokens(word):
    return set(re.findall("[a-z]+", word)) - {"continuum", "next", "test", "tests", "py"}


def trials(history, row):
    topic, files, tests, _ = row
    recent = list(dict.fromkeys(t for s, _, ts, _ in reversed(history) if s != topic for t in ts))
    query = tokens(topic + " " + " ".join(files))
    words = sorted(recent, key=lambda t: -len(query & tokens(t)))
    return [int(bool(set(list(dict.fromkeys(recent[:k] + words))[:3]) & set(tests)))
            for k in range(4)]


hits = Counter()
for i in range(len(rows)//3, len(rows)):
    past = [r for r in rows[:i] if r[0] != rows[i][0]]
    marks = [trials(past[:j], r) for j, r in enumerate(past)]
    depth = max(range(4), key=lambda k: sum(m[k] for m in marks))
    actual = trials(past, rows[i])
    hits["learned"] += actual[depth]
    hits[f"chosen{depth}"] += 1
    for k in range(4):
        hits[f"fixed{k}"] += actual[k]
print(json.dumps(hits))
