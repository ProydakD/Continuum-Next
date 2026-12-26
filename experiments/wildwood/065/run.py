"""Можно ли собрать всю цепочку из одной попарной проекции?"""
from itertools import combinations, product
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_applicability import proof
from continuum_next.ledger import Ledger
from continuum_next.selection import select_claims


def subsets(items):
    return [set(group) for n in range(1, len(items) + 1) for group in combinations(items, n)]


def lights(groups):
    return tuple(bool(a & b) for a, b in combinations(groups, 2))


def allowed(groups):
    ledger = Ledger()
    entries = []
    previous = []
    for key, group in zip("ABC", groups):
        entries.append(dict(kind="claim", id=key, text=key, requires=previous))
        previous = [key]
        entries.extend(proof(key + env, key, env) for env in sorted(group))
    ledger.publish(entries, "sampler", 2)
    packet = ledger.packet(dict(workspace="lab", id="calibration", revision=2, head="seed", version="v1"))
    return bool(select_claims(packet, previous)["included"])


def measure(size):
    # В календаре лишь два дня; изучаем достаточный рисунок по всем расписаниям.
    training = list(product(subsets(["пн", "ср"]), repeat=size))
    positives = {lights(groups) for groups in training if set.intersection(*groups)}
    assert all((lights(g) in positives) == bool(set.intersection(*g)) for g in training)
    collisions = {}
    total = false_ok = false_no = oracle_diff = 0
    for g in product(subsets(["prod", "stage", "edge"]), repeat=size):
        total += 1
        real = allowed(g)
        prediction = lights(g) in positives
        false_ok += prediction and not real
        false_no += not prediction and real
        oracle_diff += bool(set.intersection(*g)) != real
        key = (lights(g), tuple(map(len, g)))
        collisions.setdefault(key, {}).setdefault(str(real), list(map(sorted, g)))
    twins = [v for v in collisions.values() if len(v) > 1]
    return dict(cases=total, extra=false_ok, missed=false_no, joint_errors=oracle_diff,
                ambiguous=len(twins), example=next(iter(twins), None), calendars=len(training))


print(json.dumps({size: measure(size) for size in (2, 3)}))
