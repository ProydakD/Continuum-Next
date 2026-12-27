import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

import re
from statistics import mean


def roots(text):
    return {word[:5] for word in re.findall("[а-яё]{5,}", text.lower())}


def load(folder):
    title, body = (folder / "PLAN.md").read_text(
        encoding="utf-8-sig").split("\n", 1)
    return roots(title), roots(body)


titles, bodies = zip(*(load(p) for p in trials))
control, radio = [], []
examples = {}
for i, query in enumerate(titles):
    pool = [j for j in range(len(trials)) if i // 10 != j // 10]
    first = max(pool, key=lambda j: len(query & bodies[j]))
    left = query - bodies[first]
    remote = [j for j in pool if first // 10 != j // 10]
    second = max(remote, key=lambda j: len(query & bodies[j]))

    def score(j):
        a, b = bodies[first], bodies[j]
        return len(left & b), -len(a & b) / len(a | b)

    other = max(remote, key=score)
    secret = bodies[i] - query
    for series, chosen in [(control, second), (radio, other)]:
        series.append(len(secret & (bodies[first] | bodies[chosen])) / len(secret))
    delta = radio[-1] - control[-1]
    if delta:
        examples.setdefault("win" if delta > 0 else "loss",
                            [trials[j].name for j in (i, first, second, other)])

print(json.dumps({
    "control": round(mean(control), 5), "radio": round(mean(radio), 5),
    "wins": sum(a > b for a, b in zip(radio, control)),
    "losses": sum(a < b for a, b in zip(radio, control)),
    "examples_target_first_control_radio": examples}))
