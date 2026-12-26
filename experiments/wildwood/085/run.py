"""Проверка монотонности отмены при пропаже свидетельств."""
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet


def table(signs):
    pairs = []
    for i, (method, hit) in enumerate(zip("aabb", signs)):
        active = packet("past" + str(i), measurement(method, str(i), hit=hit))
        offline = deepcopy(active)
        offline["evidence"][0]["watch_issue"] = "unavailable"
        pairs.append((active, offline))
    now = packet()
    results = {}
    for bits in product((0, 1), repeat=4):
        history = [pair[i] for pair, i in zip(pairs, bits)]
        mask = frozenset(i for i, bit in enumerate(bits) if bit)
        results[mask] = choose(now, *history)["recommended"]
    return results


counts = Counter()
example = None
for signs in product((False, True), repeat=4):
    if len(set(signs)) == 1:
        continue
    choices = table(signs)
    initial = choices[frozenset()]
    changed = [s for s, leader in choices.items() if leader != initial]
    minimum = [s for s in changed if not any(t < s for t in changed)]
    counts["joint_triggers"] += sum(len(s) > 1 for s in minimum)
    for lost, final in choices.items():
        if not lost:
            continue
        alarm = [s for s in minimum if s <= lost]
        switched = initial != final
        counts["cases"] += 1
        counts["switches"] += switched
        counts["strict_supersets"] += any(s < lost for s in alarm)
        for label, alert in dict(any_loss=True, coalitions=bool(alarm),
                                 single=any(len(s) == 1 for s in alarm)).items():
            counts[label + "_missed"] += switched and not alert
            counts[label + "_excess"] += alert and not switched
        for coalition in alarm:
            if not switched and len(lost) == len(coalition) + 1 and not example:
                example = dict(methods="aabb", hits=signs, initial=initial, lost=sorted(coalition),
                               after=choices[coalition], also_lost=sorted(lost-coalition), final=final)
print(json.dumps(dict(metrics=counts, cancellation=example)))
