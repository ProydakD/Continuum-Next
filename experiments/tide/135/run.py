import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
s = import_module("experiments.tide.134.run")

def learn(batches):
    undo, = batches[-1]
    assert undo["kind"] == "withdraw"
    obj, = [r for r in batches[-2] if r["id"] == undo["target"]]
    return obj["kind"], obj["stance"]


def complete(prefix, role):
    candidates = [r for r in prefix[-1] if (r["kind"], r.get("stance")) == role]
    if len(candidates) != 1:
        return None
    return prefix + [[dict(kind="withdraw", target=candidates[0]["id"], reason="x")]]


def check(batches, target):
    try:
        return [r[target] for r in m.replay(batches)] == s.wave
    except ValueError:
        return False


if __name__ == "__main__":
    donor = p.project(t.capture(t.cases[0]))
    role = learn(donor)
    demo = p.project(m.demo)
    extra = dict(donor[1][1], id="extra", claim=demo[0][0]["id"])
    variants = [demo, [demo[0], demo[1]+[extra]], [demo[0], [extra]+demo[1]]]
    scores = []
    for prefix in variants:
        target = prefix[0][2]["id"]
        last = prefix + [[dict(kind="withdraw", target=prefix[-1][-1]["id"], reason="x")]]
        scores.append(dict(copy=check(prefix + donor[-1:], target), last=check(last, target),
                           role=check(complete(prefix, role), target)))
    print(json.dumps(dict(role=role, scores=scores)))
