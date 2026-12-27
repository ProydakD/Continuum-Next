"""Экран передаёт по одной карточке, вход в произвольной фазе."""
import json
from collections import Counter

alarms = ["recheck", "exclude"]
notes = [f"use:{i}" for i in range(9)]
front = alarms * 3 + notes
belt = []
for slot in range(0, len(notes), 3):
    belt.extend(alarms + notes[slot:slot + 3])
assert Counter(front) == Counter(belt)


def observe(loop, step):
    hits = 0
    for start in range(len(loop)):
        seen = {loop[(start + step * t) % len(loop)] for t in range(6)}
        hits += seen.issuperset(alarms) and not seen.isdisjoint(notes)
    return hits


print(json.dumps(dict(phases=len(front), success={
    step: dict(front=observe(front, step), belt=observe(belt, step))
    for step in (1, 2, 3)
})))
