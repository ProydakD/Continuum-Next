"""Прогноз следующего соседа по реальным правкам; отсутствие партнёра не хит."""
from collections import Counter, defaultdict
import json
import re
import subprocess


def commits():
    raw = subprocess.check_output([
        "git", "log", "e80a19d", "--reverse", "--first-parent", "--name-only",
        "--no-renames", "--format=@@%H", "--", "continuum_next/"
    ]).decode("utf8")
    for block in raw.split("@@")[1:]:
        members = sorted(path for path in block.splitlines()[1:]
                         if re.fullmatch(r"continuum_next/\w+\.py", path)
                         and not path.endswith("/__init__.py"))
        if members:
            yield members


def top(counts, exclude):
    return min((x for x in counts if x != exclude), key=lambda x: (-counts[x], x), default=None)


def summarize(rows):
    scores = {}
    for arm in ("ring", "frequency", "pairs"):
        proposed = [(p[arm], actual) for p, actual in rows if p[arm]]
        hits = sum(guess in actual for guess, actual in proposed)
        scores[arm] = dict(hits=hits, false=len(proposed) - hits,
                           silent=len(rows) - len(proposed))
    return dict(n=len(rows), with_partners=sum(bool(actual) for _, actual in rows), scores=scores)


history = list(commits())
frequency = Counter()
pairs = defaultdict(Counter)
ring = {}
all_rows, tail = [], []
for index, group in enumerate(history):
    for name in group:
        if name in frequency:
            prediction = dict(ring=ring.get(name), frequency=top(frequency, name),
                              pairs=top(pairs[name], name))
            row = (prediction, set(group) - {name})
            all_rows.append(row)
            if index >= len(history) - 10:
                tail.append(row)
    frequency.update(group)
    for i, name in enumerate(group):
        ring[name] = group[(i + 1) % len(group)] if len(group) > 1 else None
        pairs[name].update(set(group) - {name})

print(json.dumps(dict(commits=len(history), all=summarize(all_rows), last_ten=summarize(tail),
                      occupied_edges=dict(ring=sum(bool(p) for p in ring.values()),
                                          pairs=sum(map(len, pairs.values()))))))
