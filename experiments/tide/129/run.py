"""Наличие замера в одном режиме, пары при фиксированной политике."""
from importlib import import_module
from itertools import product
import json

from experiments.tide.reversals import reversals

outcome = import_module("experiments.tide.128.run").outcome


def measure():
    rows, control = [], []
    changes = dearer = riskier = 0
    for support_a, cheap_a, risky_a in product([False, True], repeat=3):
        case = dict(support_a=support_a, cheap_a=cheap_a, risky_a=risky_a)
        before = outcome(**case, rank=True, donor=False)
        after = outcome(**case, rank=True, donor=True)
        for present in (False, True):
            row = dict(session="A" if support_a else "B",
                       factors=dict(case, recorded=present), outcome=after if present else before)
            rows.append(row)
            control.append(dict(row, outcome=before))
        if before != after:
            changes += 1
            dearer += after != cheap_a
            riskier += after == risky_a
    return dict(cards=reversals(rows), no_donor=reversals(control), changes=changes,
                dearer=dearer, riskier=riskier, rows=rows)


if __name__ == "__main__":
    print(json.dumps(measure()))
