import itertools
import json
from collections import defaultdict


class Claim:
    def __init__(self, active, fresh):
        self.active = active
        self.fresh = fresh
        self.reads = []


class Ink(Claim):
    def __getattribute__(self, key):
        if key in ("active", "fresh"):
            self.reads.append(key)
        return super().__getattribute__(key)


def route(claim):
    match claim:
        case Claim(active=False):
            return "exclude"
        case Claim(fresh=True):
            return "use"
        case _:
            return "recheck"


by_trace = defaultdict(list)
changed = 0
for args in itertools.product((True, False), repeat=2):
    decision = route(Claim(*args))
    probe = Ink(*args)
    changed += route(probe) != decision
    by_trace[",".join(probe.reads)].append(decision)
print(json.dumps({"changed": changed, "explicit_by_trace": by_trace,
                  "ambiguous_inputs": sum(len(values) for values in by_trace.values()
                                          if len(set(values)) > 1)}))
