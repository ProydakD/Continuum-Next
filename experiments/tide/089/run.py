from importlib import import_module
from collections import Counter, defaultdict
import json

episodes = import_module("experiments.tide.085.run").episodes
clock = import_module("experiments.tide.087.run")


def gaps(names):
    wait = 0
    for name in names:
        if name.startswith("assert"):
            yield wait
            wait = 0
        else:
            wait += 1


def examples(series, shift):
    for i, sequence in enumerate(series):
        first = series[(i+(shift or 0)) % len(series)][0]
        for j, gap in enumerate(sequence):
            if j:
                phase = min(5, j+1)
                key = min(2, gap) if shift is None else (gap > first) - (gap < first)
                yield (phase, key), int(j+1 == len(sequence))


def score(train, test, shift, cost=3):
    model = defaultdict(Counter)
    for k, y in examples(train, shift):
        model[k][y] += 1
    return sum(cost*y if clock.predict(model[k]) < 1/(1+cost) else 1-y
               for k, y in examples(test, shift))


if __name__ == "__main__":
    train, test = [], []
    for version, _, names in episodes():
        if seq := list(gaps(names)):
            (test if version else train).append(seq)
    original = score(train, test, 0)
    fake = [score(train, test, shift) for shift in range(1, 100)]
    print(json.dumps(dict(train=len(train), test=len(test), original=original,
                          absolute=score(train, test, None),
                          better=sum(original < x for x in fake),
                          placebo=[min(fake), sorted(fake)[49], max(fake)])))
