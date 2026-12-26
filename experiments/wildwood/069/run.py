"""Внешний отбор представителей в симуляции; не слияние записей продукта."""
from collections import Counter
from functools import lru_cache
from itertools import product
from random import Random
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, measurement, packet


# Один свидетель попал в четыре разных редакции. Ещё четыре независимы.
lineage = (0, 0, 0, 0, 1, 2, 3, 4)
aliases = "wind ore rose pine sky kiln flute dune".split()
current = packet()


@lru_cache(maxsize=None)
def donor(index, hit):
    key = aliases[index]
    return packet(key, measurement("b", key, source=key, hit=hit))


@lru_cache(maxsize=None)
def vote(signs, representatives):
    past = [donor(i, signs[lineage[i]]) for i in representatives]
    return choose(current, *past)["recommended"]


def leaders(signatures):
    first = {}
    for i, trace in enumerate(signatures):
        first.setdefault(trace, i)
    return tuple(first.values())


def evaluate(mode):
    rng = Random(690)
    counts = Counter()
    for _ in range(24):
        calibration = [rng.randrange(256) for _ in range(5)]
        tapes = [calibration[x] for x in lineage]
        if mode == "editing":
            for i in (1, 2, 3):
                tapes[i] ^= 1 << (i - 1)
        elif mode == "common":
            tapes = [calibration[0]] * len(tapes)
        guessed = leaders(tapes)
        counts["calibrations"] += 1
        counts["lost_independent"] += len(set(lineage)) - len({lineage[i] for i in guessed})
        counts["retained_clones"] += len(guessed) - len({lineage[i] for i in guessed})
        for signs in product((False, True), repeat=5):
            expected = vote(signs, leaders(lineage))
            raw = vote(signs, tuple(range(len(lineage))))
            edited = vote(signs, guessed)
            counts["queries"] += 1
            counts["raw_wrong"] += raw != expected
            counts["chorus_wrong"] += edited != expected
            counts["new_errors"] += raw == expected != edited
    return counts


print(json.dumps({arm: evaluate(arm) for arm in ("clean", "editing", "common")}))
