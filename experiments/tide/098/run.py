from collections import defaultdict, Counter
from importlib import import_module
import json

lab = import_module("experiments.tide.097.run")


def outside():
    for h in [(), *lab.histories()]:
        for i in range(len(h)+1):
            yield h[:i] + ((2, 0),) + h[i:]


def cases(histories):
    for history in histories:
        row = tuple(lab.observe(history))
        for i, x in enumerate(row):
            yield (i, row[:i] + row[i+1:]), x == "included", history


def train(histories):
    index = defaultdict(set)
    for k, x, _ in cases(histories):
        index[k].add(x)
    return {k: next(iter(v)) for k, v in index.items() if len(v) == 1}


if __name__ == "__main__":
    lookup = train(lab.histories())
    counts = Counter()
    witness = None
    for k, x, history in cases(outside()):
        if k not in lookup:
            counts["skip"] += 1
        elif lookup[k] == x:
            counts["correct"] += 1
        else:
            counts["wrong"] += 1
            witness = witness or dict(key=k, history=history, expected=x)
    print(json.dumps(dict(outcomes=counts, witness=witness, always_abstain=dict(skip=counts.total(), wrong=0))))
