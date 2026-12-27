import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from continuum_next.planning import parse_experiment


def signature(plan, rule, table=True):
    form = base.draft(rule, plan)
    form["hypotheses"] = sorted(form["hypotheses"])
    if table:
        form["remaining"] = {out["id"]: sorted(set(plan["hypotheses"]) - set(out["excludes"]))
                             for out in plan["outcomes"]}
    return form


if __name__ == "__main__":
    teacher = cycle(102)
    rule = teacher.train(base.history)
    lenses = dict(all=lambda x: x, fields=lambda x: signature(x, rule, False),
                  consequences=lambda x: signature(x, rule))
    scores = {name: dict(accepted=0, blocked=0) for name in lenses}
    for plan in base.plans.values():
        outs = plan["outcomes"]
        variants = [
            (True, dict(plan, hypotheses=plan["hypotheses"][::-1])),
            (True, dict(plan, outcomes=outs[::-1])),
            (True, dict(plan, outcomes=[dict(o, excludes=o["excludes"][::-1]) for o in outs])),
            (False, dict(plan, outcomes=[dict(o, id=outs[i-1]["id"]) for i, o in enumerate(outs)])),
            (False, dict(plan, conditions="stage")),
        ]
        for permit, changed in variants:
            parse_experiment(changed, teacher.claims)
            for name, lens in lenses.items():
                if (lens(changed) == lens(plan)) == permit:
                    scores[name]["accepted" if permit else "blocked"] += 1
    print(json.dumps(scores))
