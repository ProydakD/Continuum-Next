from functools import cache
from itertools import permutations, product
import json
from importlib import import_module

lab = import_module("experiments.tide.091.run")


def compare(pool, worlds):
    def split(rows, i):
        return [tuple(w for w in rows if w[i] == b) for b in (0, 1)]

    @cache
    def cost(rows, order=None):
        if len({worlds[w] for w in rows}) < 2:
            return 0
        choices = range(len(pool)) if order is None else order[:1]
        return len(rows) + min(sum(cost(part, order[1:] if order else None)
                                   for part in split(rows, i)) for i in choices
                               if order or len({w[i] for w in rows}) > 1)

    rows = tuple(worlds)
    fixed = min(cost(rows, order) for order in permutations(range(len(pool))))
    return dict(adaptive=cost(rows), fixed=fixed, worlds=len(worlds), positive=sum(worlds.values()))


def measure(log, pool):
    return compare(pool, {w: lab.ready(log, [lab.read(s, "r1" if b else "r2")
                                            for s, b in zip(pool, w)])
                          for w in product((0, 1), repeat=len(pool))})


if __name__ == "__main__":
    print(json.dumps(measure(lab.target, lab.pool)))
