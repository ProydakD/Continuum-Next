"""Переносится одна операция над индексами, но не содержимое списков."""
from collections import Counter
from itertools import combinations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import packet, plan, TARGET
from continuum_next.planning import recommend


def choose(current, **options):
    return recommend(current, objective="note_rank", **TARGET, **options)


def swap(items, i, j):
    out = items.copy()
    out[i], out[j] = out[j], out[i]
    return out


def weak(rows):
    return rows[0], len(rows)


def discover(seats):
    for i, j in combinations(range(len(seats)), 2):
        after = swap(seats, i, j)
        if weak(seats) == weak(after) and Counter(seats[:j] + after[j:]) != Counter(seats):
            return j - i
    raise AssertionError("Нет свидетеля")


def rows(report):
    return [r["id"] for r in report["ranked"]]


distance = discover(["ложа", "балкон", "партер", "ярус"])
stats = Counter()
for size in range(3, 10):
    panel = [plan("a", id="p" + str(k), text="probe" + str(k)) for k in range(size)]
    before = packet(designs=panel)
    report = choose(before)
    old = rows(report)
    for i in range(1, size - distance):
        new = packet(designs=swap(panel, i, i + distance))
        fresh = rows(choose(new))
        assert old != fresh and weak(old) == weak(fresh)
        for cut in range(1, size):
            opts = dict(offset=cut, snapshot=report["snapshot"])
            assert rows(choose(before, **opts)) == old[cut:]
            stats["unchanged_pass"] += 1
            mixed = old[:cut] + rows(choose(new, offset=cut, snapshot=choose(new)["snapshot"]))
            damaging = Counter(mixed) != Counter(fresh)
            stats["exact_fresh"] += mixed == fresh
            stats["weak_corruption"] += damaging
            stats["weak_intact"] += not damaging
            try:
                resumed = choose(new, **opts)
            except ValueError as exc:
                assert str(exc) == "planning snapshot changed; start with page one"
                stats["blocked_damage" if damaging else "blocked_intact"] += 1
            else:
                stats["missed"] += Counter(old[:cut] + rows(resumed)) != Counter(fresh)
print(json.dumps(dict(distance=distance, metrics=stats, missed=stats["missed"])))
