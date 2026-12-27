import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from collections import defaultdict
from itertools import product

from continuum_next.watch import summary


def trial(mode):
    outcomes = defaultdict(set)
    cases = []
    for bits in product(range(2), repeat=6):
        trace = [summary([], dict(affected_tasks=x, digest="preview", status="preview"))["pending"]
                 for x in bits]
        starts = [x and (not i or not trace[i-1]) for i, x in enumerate(trace)]
        target = min(sum(starts), 2)
        doubled = [x or (i > 0 and starts[i-1]) for i, x in enumerate(starts)]
        for lost in range(6):
            if mode == "last":
                signal = (trace[:lost] + trace[lost+1:])[-1]
            else:
                pulses = starts if mode == "single" else doubled
                signal = sum(pulses) - pulses[lost]
            outcomes[int(signal)].add(target)
            cases.append(signal)
    return dict(cases=len(cases), unique=sum(len(outcomes[s]) == 1 for s in cases),
                possible={s: sorted(labels) for s, labels in outcomes.items()})


print(json.dumps({mode: trial(mode) for mode in ("last", "single", "double")}))
