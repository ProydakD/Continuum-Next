import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from copy import deepcopy


def issue(plan, rule, *, strict=True):
    frozen = deepcopy(plan)
    used = False

    def redeem(designs):
        nonlocal used
        found = [p for p in designs if p["id"] == frozen["id"]]
        if used or len(found) != 1 or (strict and found[0] != frozen):
            return None
        used = True
        return deepcopy(base.draft(rule, found[0]))

    return redeem


if __name__ == "__main__":
    plans, control, pairs = cycle(105).samples()
    all_plans = plans + [control]
    rule = cycle(102).train(base.history)
    scores = {}
    for strict in (True, False):
        totals = dict(dropped=0, changed=0, reordered=0, extra=0, repeat=0)
        for _, trial in pairs:
            original = next(p for p in all_plans if p["id"] == trial["experiment"])
            rest = [p for p in all_plans if p != original]
            for mode, designs in [
                ("dropped", rest), ("changed", rest + [dict(original, version="v3")]),
                ("reordered", all_plans[::-1]), ("extra", all_plans+[dict(original, id="added")]),
                ("repeat", all_plans)
            ]:
                form = issue(original, rule, strict=strict)
                if mode == "repeat":
                    assert form(all_plans)
                actual = form(designs)
                expected = {k: trial[k] for k in rule} if mode in ("reordered", "extra") else None
                totals[mode] += actual == expected
        scores["frozen" if strict else "id"] = totals
    print(json.dumps(scores))
