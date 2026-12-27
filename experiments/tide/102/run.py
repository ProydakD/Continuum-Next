import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from continuum_next.planning import parse_attempt

claims = {r["id"]: r for r in base.rows("plan") if r["kind"] == "claim"}


def accepts(row):
    try:
        parse_attempt(row, claims, base.plans)
    except ValueError:
        return False
    return True


def other(value, alt):
    if value != alt:
        return alt
    return value + (1 if isinstance(value, int) else "-different")


def train(pairs):
    links = base.learn(pairs)
    assert all(accepts(y) for _, y in pairs)
    return {k: v for k, v in links.items()
            if all(not accepts({**y, k: other(y[k], pairs[1-i][1][k])})
                   for i, (_, y) in enumerate(pairs))}


if __name__ == "__main__":
    pairs = base.history
    varying = {k: v for k, v in base.learn(pairs).items() if pairs[0][0][v] != pairs[1][0][v]}
    print(json.dumps({tag: [rule, base.score(rule, base.transfer)]
                      for tag, rule in [("varying", varying), ("teacher", train(pairs))]}))
