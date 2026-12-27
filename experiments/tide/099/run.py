from collections import Counter
from importlib import import_module
from itertools import combinations
import json

from continuum_next.applicability import evaluate

drift = import_module("experiments.tide.098.run")
lab = drift.lab


def coupled(history, parent):
    log = dict(task={}, claims=[dict(id="A", requires=[], state="supported"),
                                dict(id="T", requires=["A"], state="supported")],
               evidence=[dict(id=f"{c}{i}", source=f"{c}{i}", project_version=f"v{v}",
                              conditions=f"e{e}", version="r1", stance="supports",
                              claim=c, withdrawal=None)
                         for c, measurements in [("A", parent), ("T", history)]
                         for i, (e, v) in enumerate(measurements)])
    for e, v in lab.grid:
        decision = evaluate(log, conditions=f"e{e}", version=f"v{v}", strict=True,
                            legacy_selection=True)["T"]
        yield "included" if decision["usable"] else decision["reasons"][0]


def trials():
    for h in lab.histories():
        for size in range(1, 5):
            for a in combinations(lab.grid, size):
                row = tuple(coupled(h, a))
                for i, x in enumerate(row):
                    yield (i, row[:i] + row[i+1:]), x == "included", h, a


if __name__ == "__main__":
    lookup = drift.train(lab.histories())
    counts = Counter()
    witness = None
    for k, x, h, a in trials():
        if k not in lookup:
            counts["skip"] += 1
        elif lookup[k] == x:
            counts["correct"] += 1
        else:
            counts["false_allow" if not x else "false_block"] += 1
            witness = witness or dict(key=k, history=h, parent=a, actual=x)
    print(json.dumps(dict(open=counts, witness=witness, guarded=dict(skip=counts.total(), wrong=0))))
