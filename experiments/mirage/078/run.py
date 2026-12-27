import json
from pathlib import Path

archive = Path(__file__).resolve().parents[2] / "wildwood"
trials = [archive / f"{n:03}" for n in range(1, 101)]

import math
import random
import re
from collections import Counter

plans = [set(re.findall(r"[а-яё]{5,}", (p / "PLAN.md").read_text(
    encoding="utf-8-sig").lower())) for p in trials]
signals = sum(json.loads((p / "record.json").read_text(
    encoding="utf-8-sig"))["verdict"] == "signal" for p in trials)
frequency = Counter(w for words in plans for w in words)
words = sorted((w for w in frequency if 5 <= frequency[w] <= 50),
               key=lambda w: (-frequency[w], w))
groups = [[i for i, bag in enumerate(plans) if w in bag] for w in words]
planted = next(g for g in groups if len(g) <= signals)
p = signals / len(plans)
normalizers = [(len(g) * p, math.sqrt(len(g) * p * (1 - p) *
                                      (100 - len(g)) / 99)) for g in groups]


def scores(labels):
    return [(len(labels.intersection(g)) - mean) / sd
            for g, (mean, sd) in zip(groups, normalizers)]


rng = random.Random(78)
indices = list(range(100))


def draw():
    return scores(set(rng.sample(indices, signals)))


train = [draw() for _ in range(500)]
single = sorted(row[0] for row in train)[474]
family = sorted(max(row) for row in train)[474]
test = [max(draw()) for _ in range(500)]
outside = sorted(set(indices) - set(planted))
strong = [max(scores(set(planted).union(rng.sample(outside, signals - len(planted)))))
          for _ in range(500)]
print(json.dumps({
    "words": len(words), "group_size": len(planted), "runs": len(test),
    "naive": sum(x > single for x in test),
    "adjusted": sum(x > family for x in test),
    "planted_detected": sum(x > family for x in strong),
    "thresholds": [round(x, 4) for x in (single, family)]}))
