import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)


def resolve(proof, designs):
    matches = []
    for plan in designs:
        for out in plan["outcomes"]:
            excluded = set(out["excludes"])
            target = set(plan["hypotheses"]) - excluded if proof["stance"] == "supports" else excluded
            if target == {proof["claim"]}:
                matches.append((plan["id"], out["id"]))
    return matches[0] if len(matches) == 1 else None


if __name__ == "__main__":
    scores = {}
    for mode in ("original", "renamed", "clone"):
        plans = [p if mode == "original" else dict(p, id=f"p{i}")
                 for i, (p, _) in enumerate(base.transfer)]
        if mode == "clone":
            plans += [dict(p, id="copy-" + p["id"]) for p in plans]
        exact = suffix = silent = 0
        for i, h in enumerate(base.bench.HYPOTHESES):
            for hit in (True, False):
                obs, trial = base.bench.measurement(h, h, hit=hit)
                pick = resolve(obs, plans)
                exact += pick == (plans[i]["id"], trial["outcome"])
                suffix += [p["id"] for p in plans if p["id"].endswith(h)] == [plans[i]["id"]]
                silent += pick is None
        scores[mode] = dict(exact=exact, suffix=suffix, silent=silent)
    print(json.dumps(scores))
