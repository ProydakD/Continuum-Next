import itertools
import json
from dataclasses import dataclass


@dataclass
class Twin:
    past: int
    current: int

    def __sub__(self, value):
        return Twin(self.past - value, self.current - value)

    def __lt__(self, value):
        return self.current < value


def residual(size):
    return size - 4


def bounded(size):
    if size < 4:
        return 0
    return size - 4


def compare(fn):
    calls = {"paired": 0, "scalar": 0}
    differences = []

    def invoke(arg):
        calls["paired" if isinstance(arg, Twin) else "scalar"] += 1
        return fn(arg)

    for x, y in itertools.product((2, 4, 6), repeat=2):
        expected = Twin(invoke(x), invoke(y))
        observed = invoke(Twin(x, y))
        if not isinstance(observed, Twin):
            observed = Twin(observed, observed)
        if observed != expected:
            differences.append({"input": [x, y], "expected": vars(expected),
                                "actual": vars(observed)})
    return {"calls": calls, "differences": differences}


print(json.dumps({fn.__name__: compare(fn) for fn in (residual, bounded)}))
