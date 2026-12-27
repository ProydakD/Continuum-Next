import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from continuum_next.planning import parse_attempt


def neighbors(row, plans, claims):
    for key in plans:
        try:
            parse_attempt(dict(row, experiment=key), claims, plans)
        except ValueError:
            continue
        yield key


def alternatives(x, y, plans):
    return [p["id"] for p in plans.values() if p != x
            and set(p["hypotheses"]) == set(x["hypotheses"])
            and (p["version"], p["conditions"]) == (x["version"], x["conditions"])
            and ("outcome" not in y or y["outcome"] in {o["id"] for o in p["outcomes"]})]


if __name__ == "__main__":
    teacher = cycle(102)
    rule = teacher.train(base.history)
    result = {}
    for bank, plans, claims in [
        (base.history, base.plans, teacher.claims),
        (base.transfer, {x["id"]: x for x, _ in base.transfer}, dict.fromkeys(base.bench.HYPOTHESES)),
    ]:
        for x, y in bank:
            row = y | base.draft(rule, x)
            choices = list(neighbors(row, plans, claims))
            expected = alternatives(x, y, plans)
            result[x["id"]] = dict(parser=x["id"] in choices, pause=len(choices) != 1,
                                   alternatives=expected, exact=set(choices) == {x["id"], *expected})
    print(json.dumps(result))
