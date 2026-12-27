import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from itertools import product

teacher = cycle(102)
witness = cycle(108)


def direct(plan, proof):
    return dict(experiment=plan["id"], hypotheses=plan["hypotheses"],
                version=plan["version"], conditions=plan["conditions"],
                source=proof["source"], evidence_id=proof["id"])


def changed(value):
    if isinstance(value, list):
        return value[:-1]
    return value + ("-other" if isinstance(value, str) else 1)


def solo(pair, accepts, fixed=()):
    x, y = pair
    return {k: v for k, v in base.learn([pair]).items()
            if k not in fixed and not accepts(y | {k: changed(y[k])})}


def compose(a, b):
    return lambda plan, proof: base.draft(a, plan) | base.draft(b, proof)


def test(fill):
    plans, control, pairs = cycle(105).samples()
    correct = wrong = missing = 0
    for proof, trial in pairs:
        plan = next(p for p in plans+[control] if p["id"] == trial["experiment"])
        fields = fill(plan, proof)
        expected = {k: trial[k] for k in direct(plan, proof)}
        correct += sum(k in expected and expected[k] == v for k, v in fields.items())
        wrong += sum(k not in expected or expected[k] != v for k, v in fields.items())
        missing += len(expected.keys() - fields.keys())
    return dict(correct=correct, wrong=wrong, missing=missing)


if __name__ == "__main__":
    paired = compose(teacher.train(base.history), witness.learn(witness.training))
    singles = []
    for p, q in product(base.history, witness.training):
        a = solo(p, teacher.accepts)
        b = solo(q, lambda row: witness.publish(q[0], row), a)
        singles.append(test(compose(a, b)))
    print(json.dumps(dict(direct=test(direct), paired=test(paired), singles=singles)))
