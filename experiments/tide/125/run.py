"""Потеря одного контекстного измерения."""
from collections import defaultdict
import json
from pathlib import Path


def edges(values):
    result = set()
    for key, outcome in values.items():
        for i, bit in enumerate(key):
            if bit:
                continue
            other = key[:i] + (True,) + key[i + 1:]
            if other in values and values[other] != outcome:
                result.add((key, other, outcome))
    return result


def compare(rows, hidden):
    visible = [k for k in rows[0] if k not in (hidden, "action")]
    groups = defaultdict(list)
    gold = set()
    for bit in (False, True):
        layer = {}
        for row in rows:
            if row[hidden] == bit:
                layer[tuple(row[k] for k in visible)] = row["action"]
        gold.update(edges(layer))
    for row in rows:
        groups[tuple(row[k] for k in visible)].append(row["action"])
    last = edges({k: v[-1] for k, v in groups.items()})
    fixed = edges({k: v[0] for k, v in groups.items() if len(set(v)) == 1})
    return dict(gold=len(gold), last_true=len(last & gold), last_false=len(last - gold),
                fixed_true=len(fixed & gold), fixed_false=len(fixed - gold))


source = Path(__file__).resolve().parents[1] / "121/result.json"
rows = json.loads(source.read_text("utf-8"))["rows"]
results = {k: [compare(rows, k), compare(rows[::-1], k)] for k in rows[0] if k != "action"}
print(json.dumps(results))
